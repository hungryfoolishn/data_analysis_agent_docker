"""Register assets and convert structured plans into Runtime plans."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from langgraph_langchain.config import MAX_IN_MEMORY_ROWS
from langgraph_langchain.data.assets import DataAsset
from langgraph_langchain.data.sources import FileDataSource
from langgraph_langchain.runtime.context import AnalysisRuntime
from langgraph_langchain.runtime.general_planner import (
    DeterministicAnalysisPlanner,
    GeneralAnalysisPlan,
    GeneralPlanStep,
    PlannerClarificationError,
    PlanValidationError,
)
from typing import Optional

from langgraph_langchain.analysis_intelligence.integration import (
    IntelligenceClarifyOutcome,
    IntelligenceRejectOutcome,
    IntelligenceUnsupportedOutcome,
    plan_with_intelligence,
)
from langgraph_langchain.runtime.models import RuntimePlanStep
from langgraph_langchain.runtime.plans import AnalysisPlan
from langgraph_langchain.semantic.models import SemanticResolution


@dataclass(frozen=True)
class PreparedFileAnalysis:
    asset: DataAsset
    # V1.1 P0.6: planning can now legitimately end in an explicit CLARIFY or
    # REJECT. When either happens no plan is produced (nothing executes); the
    # fields are Optional only in those outcomes — every legacy call site that
    # receives a plan keeps the exact previous shape.
    general_plan: Optional[GeneralAnalysisPlan]
    runtime_plan: Optional[AnalysisPlan]
    row_estimate: int
    used_fallback_plan: bool = False
    # Product-validation G1: the Analysis Intelligence V1.0 chain (semantic
    # contracts -> intent -> constraint-checked plan -> exploration fold-back)
    # is now consumed by the product planning entry whenever a semantic
    # resolution is available. Additive fields only; the legacy fallback
    # semantics above are unchanged.
    used_intelligence_plan: bool = False
    intelligence_trace: tuple[str, ...] = ()
    # V1.1 P0.6 additive outcome channels (never wrapped into a fake plan):
    clarification: Any = None
    reject_reasons: tuple[str, ...] = ()


def register_file_asset(
    runtime: AnalysisRuntime,
    path: Path,
    *,
    sheet_name: str | None = None,
) -> tuple[DataAsset, FileDataSource]:
    """Register a bounded file asset and return it with its source adapter."""
    source = FileDataSource(path, sheet_name=sheet_name)
    scan = source.scan_schema()
    preview_rows = min(MAX_IN_MEMORY_ROWS, 10_000)
    dataframe = source.materialize(max_rows=preview_rows)
    suffix = path.suffix.lower().lstrip(".") or "unknown"
    asset = runtime.register_dataframe(
        dataframe=dataframe,
        source_path=path,
        source_type=suffix,
        sheet_name=sheet_name if suffix in {"xlsx", "xls"} else None,
        source_metadata={
            "format": suffix,
            "row_estimate": scan.estimated_rows,
            "registered_row_cap": preview_rows,
            "schema_columns": [column.name for column in scan.schema_snapshot.columns],
            "source_hash": scan.source_hash,
        },
    )
    # B4.2.1 §6: auxiliary DataProfile — failure degrades planning but never
    # invalidates the registered asset.
    from langgraph_langchain.runtime.analysis_operations import attach_profile

    attach_profile(asset, dataframe)
    # B4.2.1.1 fix 3: register_dataframe persisted the asset before the profile
    # was attached; persist again so Asset + Profile are guaranteed to be in
    # the Runtime snapshot when register_file_asset returns.  The original
    # registration transaction semantics are unchanged.
    runtime._persist()
    return asset, source


def general_plan_to_runtime_plan(plan: GeneralAnalysisPlan) -> AnalysisPlan:
    steps: list[RuntimePlanStep] = []
    previous_step_id: str | None = None
    for item in plan.steps:
        operation_parameters = {
            key: value
            for key, value in item.parameters.items()
            if key not in {"asset_id", "parameters_json"}
        }
        step = RuntimePlanStep(
            step_id=item.step_id,
            objective=f"{item.operation}: {plan.user_goal}",
            method="run_analysis_operation",
            # B4.2.1 §8: a step consumes exactly what it declares — initial
            # assets and/or upstream `{step_id}.{output_name}` logical refs
            # (resolved by the B11.2.1 runtime input chain).
            required_inputs=list(item.input_refs),
            expected_outputs=[item.output_name],
            parameters={
                "asset_id": item.input_refs[0],
                "operation": item.operation,
                **operation_parameters,
                "parameters_json": json.dumps(
                    operation_parameters, ensure_ascii=False, sort_keys=True
                ),
            },
            depends_on=(
                list(item.depends_on)
                if item.depends_on
                else ([previous_step_id] if previous_step_id else [])
            ),
        )
        steps.append(step)
        previous_step_id = step.step_id
    return AnalysisPlan(
        goal=plan.user_goal,
        input_asset_ids=list(plan.input_asset_ids),
        steps=steps,
        success_criteria=[
            "Each analysis step uses an allowlisted deterministic operation.",
            "Numeric findings are traceable to registered assets and evidence.",
        ],
    )


def prepare_file_analysis(
    runtime: AnalysisRuntime,
    path: Path,
    *,
    goal: str,
    sheet_name: str | None = None,
    semantic_resolution: SemanticResolution | None = None,
    enable_bootstrap: bool = False,
) -> PreparedFileAnalysis:
    """Register a file asset, plan it, and initialize the Runtime plan.

    When a semantic resolution is provided, the Analysis Intelligence V1.0
    chain plans first; a legacy deterministic plan is used whenever the
    intelligence chain cannot produce a validated plan (including when no
    resolution is provided and bootstrap is disabled — the historical
    behavior, unchanged).

    V1.1 P0.6: explicit CLARIFY/REJECT outcomes return without a plan instead
    of silently degrading to the legacy planner (which would guess columns).
    """
    asset, source = register_file_asset(runtime, path, sheet_name=sheet_name)
    asset_columns = {
        asset.asset_id: [column.name for column in source.scan_schema().schema_snapshot.columns]
    }
    general_plan: GeneralAnalysisPlan | None = None
    used_intelligence_plan = False
    intelligence_trace: tuple[str, ...] = ()
    clarification = None
    reject_reasons: tuple[str, ...] = ()
    # R0-A: the trusted principal comes from the runtime identity context
    # (server-derived owner + session), never from request data.
    principal = {
        "owner_id": runtime.identity.owner_id,
        "session_id": runtime.identity.session_id,
    }
    try:
        preview_rows = min(MAX_IN_MEMORY_ROWS, 10_000)
        profile_frame = source.materialize(max_rows=preview_rows)
        outcome = plan_with_intelligence(
            goal,
            asset_id=asset.asset_id,
            asset_columns=asset_columns,
            resolution=semantic_resolution,
            profile_frame=profile_frame,
            bootstrap=enable_bootstrap,
            principal=principal,
            confirmation_events=(
                (
                    runtime.confirmation_ledger.export()
                    + runtime.workspace_confirmation_events()
                )
                if runtime.confirmation_ledger is not None
                else runtime.workspace_confirmation_events()
            ),
        )
    except Exception as exc:  # noqa: BLE001 - planning must never crash the product path
        outcome = None
        intelligence_trace = (f"intelligence chain error: {exc}",)
    if isinstance(outcome, IntelligenceClarifyOutcome):
        clarification = outcome
        intelligence_trace = tuple(outcome.trace)
        # R0-A: persist the pending clarification for the session confirmation
        # API (real user confirmation entry; nothing auto-executes).
        from langgraph_langchain.analysis_intelligence.bootstrap import (
            compute_content_hash,
            compute_schema_hash,
        )

        runtime.persist_pending_clarification(
            outcome,
            question=goal,
            dataset_id=asset.asset_id,
            schema_hash=compute_schema_hash(profile_frame),
            content_hash=compute_content_hash(profile_frame),
            known_columns=list(asset_columns.get(asset.asset_id, [])),
        )
    elif isinstance(outcome, IntelligenceRejectOutcome):
        # R0-C: semantic refusals never fall back to the legacy planner.
        reject_reasons = tuple(outcome.reasons)
        intelligence_trace = tuple(outcome.trace)
    elif isinstance(outcome, IntelligenceUnsupportedOutcome):
        # Explicitly out of intelligence scope: the historical legacy fallback
        # is allowed for exactly this outcome class (F-05 remediation).
        intelligence_trace = tuple(outcome.trace)
    elif outcome is not None:
        general_plan = outcome.general_plan
        used_intelligence_plan = True
        intelligence_trace = tuple(outcome.trace)
        # R0-C: register the admission decision with the runtime so the
        # execution tool can re-validate it (executor cannot bypass).
        admission = getattr(outcome, "admission", None)
        if admission is not None and admission.status.value == "allow":
            runtime.register_semantic_approval(admission)
    # R0-C (F-05): legacy fallback runs only when the intelligence chain
    # produced no structured outcome (no semantic signal / explicit
    # unsupported). CLARIFY and REJECT outcomes never reach this branch.
    if general_plan is None and clarification is None and not reject_reasons:
        result = DeterministicAnalysisPlanner().plan(
            goal=goal,
            input_asset_ids=[asset.asset_id],
            asset_columns=asset_columns,
        )
        general_plan = result.plan
    if general_plan is not None:
        runtime_plan = general_plan_to_runtime_plan(general_plan)
        runtime.initialize_plan(runtime_plan)
    else:
        runtime_plan = None
    scan = source.scan_schema()
    return PreparedFileAnalysis(
        asset=asset,
        general_plan=general_plan,
        runtime_plan=runtime_plan,
        row_estimate=scan.estimated_rows,
        used_fallback_plan=False,
        used_intelligence_plan=used_intelligence_plan,
        intelligence_trace=intelligence_trace,
        clarification=clarification,
        reject_reasons=reject_reasons,
    )
