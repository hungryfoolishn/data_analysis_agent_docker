"""Bridge the product semantic layer into the Analysis Intelligence V1.0 chain.

Product-validation G1 remediation: before this module existed, the V1.0
intelligence chain (semantic contracts -> intent -> constraint-checked plan ->
exploration fold-back) was consumed only by tests and the evaluation harness —
the product planning entry (`analysis_workflow.prepare_file_analysis`) went
straight to the legacy DeterministicAnalysisPlanner.

This module closes that gap without changing any frozen behavior:

1. The product's `SemanticResolution` (already produced by the
   SemanticContextProvider protocol) is bridged into a `SemanticRegistry`.
   Only definitions that bind to real asset columns are bridged; everything
   ambiguous is skipped with an explicit reason (never guessed).
2. The user goal is resolved into an intent; NEEDS_EXPLORATION unknowns are
   verified against the real asset profile through the SAME exploration trust
   path used everywhere else, and folded back into the intent.
3. The IntentPlanner emits a GeneralAnalysisPlan that the authoritative
   `validate_general_plan` accepts; any block or unresolved unknown degrades
   to the legacy planner with the full trace preserved for auditability.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence

import pandas as pd

from langgraph_langchain.analysis_intelligence.constraints import (
    IntentPlanner,
    PlanningBlockedError,
)
from langgraph_langchain.analysis_intelligence.exploration import (
    ExplorationDecider,
    ExplorationLedger,
    ExplorationQuestion,
    SchemaExplorationEngine,
    SchemaProfile,
)
from langgraph_langchain.analysis_intelligence.intent import (
    AnalysisIntent,
    IntentResolver,
    IntentStatus,
)
from langgraph_langchain.analysis_intelligence.semantic_contracts import (
    DimensionContract,
    DimensionRelationship,
    MetricContract,
    MetricKind,
    RelationshipType,
    SemanticRegistry,
    TrustLevel,
    ValidationStatus,
)
from langgraph_langchain.runtime.general_planner import GeneralAnalysisPlan
from langgraph_langchain.semantic.models import SemanticResolution

_ADDITIVE_AGGREGATIONS = {"additive": "sum", "semi_additive": "sum"}
_KIND_BY_AGGREGATION = {"count": MetricKind.COUNT, "average": MetricKind.AVERAGE}


def _identifier(value: str) -> Optional[str]:
    """Normalize an external id into a contract-safe identifier, or None."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")
    if not cleaned or not re.match(r"^[a-z][a-z0-9_]{1,63}$", cleaned):
        return None
    return cleaned


@dataclass(frozen=True)
class RegistryBridge:
    registry: SemanticRegistry
    skipped: list[str] = field(default_factory=list)


def build_registry_from_resolution(
    resolution: SemanticResolution,
    *,
    data_asset_id: str,
    known_columns: Sequence[str],
) -> RegistryBridge:
    """Bridge a product SemanticResolution into a V1.0 SemanticRegistry.

    Only definitions that bind unambiguously to physical asset columns are
    bridged; ambiguous definitions are skipped with recorded reasons instead of
    being guessed (semantic honesty invariant).
    """
    registry = SemanticRegistry()
    skipped: list[str] = []
    columns = {str(column) for column in known_columns}

    dimension_ids_by_entity: dict[str, list[str]] = {}
    bridged_dimensions: dict[str, str] = {}  # entity_id -> first source column
    for entity in resolution.entities:
        mapped = [
            _identifier(dim_id)
            for dim_id in (entity.dimensions or entity.grain or [])
        ]
        mapped = [m for m in mapped if m]
        if mapped:
            dimension_ids_by_entity[entity.id] = mapped

    # --- dimensions ---
    for dimension in resolution.dimensions:
        source_field = dimension.source_field
        if not source_field or source_field not in columns:
            skipped.append(
                f"dimension {dimension.id}: source_field {source_field!r} not in asset columns"
            )
            continue
        dimension_id = _identifier(source_field)
        if dimension_id is None:
            skipped.append(f"dimension {dimension.id}: unusable source_field identifier")
            continue
        aliases = [
            alias
            for alias in (dimension.display_name, dimension.id, *dimension.synonyms)
            if alias
        ]
        registry.register_dimension(
            DimensionContract(
                dimension_id=dimension_id,
                name=dimension.display_name or dimension.id,
                aliases=aliases,
                source="dataset_defined",
                source_column=source_field,
                data_asset_id=data_asset_id,
                confidence=1.0,
                validation_status=ValidationStatus.VERIFIED,
            )
        )
        if entity_id := dimension.entity_id:
            bridged_dimensions.setdefault(entity_id, dimension_id)

    # --- relationships (entity-level declarations mapped to verified
    # dimension paths only when both sides resolve to bridged columns) ---
    for relationship in resolution.relationships:
        if relationship.cardinality != "one-to-many":
            skipped.append(
                f"relationship {relationship.id}: unsupported cardinality {relationship.cardinality}"
            )
            continue
        parent_dim = bridged_dimensions.get(relationship.from_entity)
        child_dim = bridged_dimensions.get(relationship.to_entity)
        if not parent_dim or not child_dim or parent_dim == child_dim:
            skipped.append(
                f"relationship {relationship.id}: cannot map both entities to bridged dimensions"
            )
            continue
        registry.register_relationship(
            DimensionRelationship(
                relation_id=relationship.id,
                parent_dimension=parent_dim,
                child_dimension=child_dim,
                relationship_type=RelationshipType.PARENT_CHILD,
                mapping_key=parent_dim,
                validation_status=ValidationStatus.VERIFIED,
            )
        )

    # --- metrics ---
    for metric in resolution.metric_definitions:
        execution_ref = metric.execution_ref or {}
        value_column = execution_ref.get("column") or execution_ref.get("value_column")
        if not value_column or value_column not in columns:
            skipped.append(
                f"metric {metric.id}: execution_ref does not bind a real asset column"
            )
            continue
        aggregation = execution_ref.get("aggregation")
        if not aggregation:
            aggregation = _ADDITIVE_AGGREGATIONS.get(metric.additivity, "average")
        if aggregation not in {"sum", "count", "average", "distinct_count", "ratio"}:
            skipped.append(f"metric {metric.id}: unsupported aggregation {aggregation!r}")
            continue
        compatible = []
        for dim_id in metric.allowed_dimensions:
            mapped = _identifier(dim_id)
            entity_mapped = bridged_dimensions.get(dim_id)
            candidate = None
            if mapped and registry.dimension(mapped) is not None:
                candidate = mapped  # declared dimension bridged to the asset
            elif entity_mapped and registry.dimension(entity_mapped) is not None:
                candidate = entity_mapped  # entity-level mapping
            elif mapped and mapped in columns:
                # Domain-declared compatibility (semantic model fact); the
                # column exists in the asset. Whether the column is usable as
                # a dimension is proven by exploration before any plan uses it.
                candidate = mapped
            if candidate:
                compatible.append(candidate)
            else:
                skipped.append(
                    f"metric {metric.id}: allowed dimension {dim_id!r} not bridged to the asset"
                )
        aliases = [
            alias for alias in (metric.display_name, metric.name, metric.id) if alias
        ]
        metric_identifier = _identifier(metric.id) or _identifier(metric.name)
        if metric_identifier is None:
            skipped.append(f"metric {metric.id}: unusable metric identifier")
            continue
        registry.register_metric(
            MetricContract(
                metric_id=metric_identifier,
                name=metric.name,
                aliases=aliases,
                metric_kind=_KIND_BY_AGGREGATION.get(aggregation, MetricKind.BASIC),
                aggregation=aggregation,
                required_columns=[value_column],
                compatible_dimensions=compatible,
                supported_granularity=["monthly", "daily", "quarterly", "yearly"],
                source=TrustLevel.TRUSTED_DEFINITION,
                confidence=1.0,
            )
        )

    return RegistryBridge(registry=registry, skipped=skipped)


@dataclass(frozen=True)
class IntelligencePlanOutcome:
    general_plan: GeneralAnalysisPlan
    intent_status: str
    trace: list[str] = field(default_factory=list)


def plan_with_intelligence(
    goal: str,
    *,
    asset_id: str,
    asset_columns: Mapping[str, Sequence[str]],
    resolution: SemanticResolution,
    profile_frame: pd.DataFrame,
) -> Optional[IntelligencePlanOutcome]:
    """Run the full V1.0 intelligence chain for a product planning request.

    Returns None when the chain cannot produce a validated plan (unresolvable
    intent, exploration dead-end, planning block) — the caller then falls back
    to the legacy deterministic planner. All intermediate decisions are
    recorded in the trace for auditability.
    """
    columns = list(next(iter(asset_columns.values()))) if asset_columns else []
    bridge = build_registry_from_resolution(
        resolution, data_asset_id=asset_id, known_columns=columns
    )
    trace = [f"registry: {len(bridge.registry.trusted_metrics())} metrics bridged"]
    trace.extend(f"skipped: {reason}" for reason in bridge.skipped)
    if not bridge.registry.trusted_metrics():
        trace.append("no executable metric bridged; legacy planner required")
        return None

    resolver = IntentResolver(bridge.registry, known_columns=columns)
    intent = resolver.resolve(goal, intent_id="intent_product_planning")
    trace.append(f"intent_status={intent.status.value}")

    profile = SchemaProfile(
        data_asset_id=asset_id,
        columns={name: str(dtype) for name, dtype in profile_frame.dtypes.items()},
        cardinalities={c: int(profile_frame[c].nunique()) for c in profile_frame.columns},
    )
    decider = ExplorationDecider(bridge.registry)
    ledger = ExplorationLedger()
    time_column: Optional[str] = None
    while intent.status is IntentStatus.NEEDS_EXPLORATION and not ledger.exhausted:
        question = decider.next_question(intent, data_asset_id=asset_id)
        if question is None:
            trace.append("exploration: no further questions")
            break
        result = SchemaExplorationEngine().explore(question, profile, bridge.registry)
        ledger.record(result)
        decider.apply_result(intent, result, data_asset_id=asset_id)
        if result.time_column:
            time_column = result.time_column
        trace.append(
            f"exploration {result.exploration_id} decision={result.decision.value}"
        )

    if intent.status not in (IntentStatus.READY, IntentStatus.READY_WITH_ASSUMPTIONS):
        trace.append(f"intent not plannable ({intent.status.value}); legacy planner required")
        return None

    planner = IntentPlanner(bridge.registry)
    try:
        outcome = planner.plan_from_intent(
            intent,
            input_asset_ids=[asset_id],
            asset_columns=dict(asset_columns),
            time_column=time_column,
        )
    except PlanningBlockedError as exc:
        # Planning contract: trend requires a verified time column. Follow the
        # same exploration trust path, then retry planning exactly once.
        if not any("verified time column" in reason for reason in exc.reasons):
            trace.append(f"planning blocked: {exc.reasons}")
            return None
        time_question = ExplorationQuestion(
            question_id="q_time_product_planning",
            question="Which column is a usable time column for the trend?",
            target="time_column",
            data_asset_id=asset_id,
        )
        time_result = SchemaExplorationEngine().explore(time_question, profile, bridge.registry)
        ledger.record(time_result)
        if not time_result.time_column:
            trace.append("time-column exploration could not verify a time column")
            return None
        time_column = time_result.time_column
        trace.append(f"time_column verified: {time_column}")
        try:
            outcome = planner.plan_from_intent(
                intent,
                input_asset_ids=[asset_id],
                asset_columns=dict(asset_columns),
                time_column=time_column,
            )
        except PlanningBlockedError as exc_retry:
            trace.append(f"planning blocked after retry: {exc_retry.reasons}")
            return None

    trace.append(f"plan_steps={[step.operation for step in outcome.plan.steps]}")
    return IntelligencePlanOutcome(
        general_plan=outcome.plan,
        intent_status=intent.status.value,
        trace=trace,
    )


def coerce_semantic_resolution(value: object) -> Optional[SemanticResolution]:
    """Best-effort conversion of the product semantic_context into a resolution.

    The agent receives `semantic_context` as a payload from the session layer;
    when it carries a valid SemanticResolution contract the intelligence chain
    can be used. Anything else returns None (legacy planner path, unchanged).
    """
    if isinstance(value, SemanticResolution):
        return value
    if isinstance(value, dict):
        try:
            return SemanticResolution.model_validate(value)
        except Exception:  # noqa: BLE001 - degrade to legacy path deliberately
            return None
    return None
