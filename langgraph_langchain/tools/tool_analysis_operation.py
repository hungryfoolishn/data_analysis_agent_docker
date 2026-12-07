"""Structured, deterministic dataframe analysis operation tool."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from langchain_core.tools import tool

from langgraph_langchain.evidence import (
    canonical_from_operation_evidence,
    collect_operation_evidence,
)
from langgraph_langchain.runtime import SessionExecutionRecorder
from langgraph_langchain.analysis_intelligence.metric_trace import build_metric_trace
from langgraph_langchain.runtime.analysis_operations import (
    AnalysisOperationError,
    execute_analysis_operation,
)
from langgraph_langchain.tools._shared import _validate_tool_stage_factory
from langgraph_langchain.tools.registry import registry, tool_error

logger = logging.getLogger(__name__)


def _factory(session):
    _validate = _validate_tool_stage_factory(session)

    @tool
    def run_analysis_operation(
        asset_id: str,
        operation: str,
        parameters_json: str = "{}",
        execution_id: str = "",
        output_name: str = "output",
    ) -> str:
        """Run one allowlisted dataframe analysis operation and register its output.

        Args:
            asset_id: Registered input DataAsset ID.
            operation: One of the planner allowlist operations.
            parameters_json: JSON object with operation parameters.
            execution_id: Canonical execution id injected by the Runtime (v3 §5.2).
            output_name: Declared output name injected by the Runtime (B4.2.1
                §8.3) so the emitted output key matches the plan declaration.
        """
        error_msg = _validate("run_analysis_operation")
        recorder = SessionExecutionRecorder(
            session,
            tool_name="run_analysis_operation",
            code_or_query=json.dumps(
                {"asset_id": asset_id, "operation": operation},
                ensure_ascii=False,
                sort_keys=True,
            ),
            execution_id=execution_id or None,
        )
        if error_msg:
            recorder.fail(error_msg, error_type="StageValidationError")
            return tool_error(error_msg)
        try:
            parameters = json.loads(parameters_json or "{}")
            if not isinstance(parameters, dict):
                raise ValueError("parameters_json must contain a JSON object")
        except Exception as exc:
            message = f"Invalid parameters_json: {exc}"
            recorder.fail(message, error_type="RequestError")
            return tool_error(message)

        runtime = getattr(session, "analysis_runtime", None)
        if runtime is None:
            message = "AnalysisRuntime is unavailable"
            recorder.fail(message, error_type="RuntimeUnavailable")
            return tool_error(message)

        # R0-C: semantic admission re-validation at the execution boundary.
        # Metric-carrying steps (metric_compute / contract-driven counts) must
        # carry an admission token bound to a registered ALLOW decision that
        # matches the asset and the exact definition content hash. Basic
        # legacy operations do not require semantic admission.
        if _requires_semantic_admission(operation, parameters):
            admission_error = _validate_semantic_admission(
                runtime, asset_id, operation, parameters
            )
            if admission_error:
                recorder.fail(admission_error, error_type="SemanticAdmissionError")
                return tool_error(admission_error)

        try:
            resolved = runtime.asset_resolver.resolve(asset_id)
            output = execute_analysis_operation(
                resolved.dataframe,
                operation=operation,
                parameters=parameters,
            )
        except AnalysisOperationError as exc:
            message = str(exc)
            recorder.fail(message, error_type="AnalysisOperationError")
            return tool_error(message)
        except Exception as exc:
            message = f"Input asset resolution failed"
            logger.warning("analysis_operation_failed asset=%s error=%s", asset_id, exc)
            recorder.fail(message, error_type="AssetResolutionError")
            return tool_error(message)

        execution_id = recorder.execution_id
        output_dir = runtime.workspace_dir / ".analysis_outputs"
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{execution_id}.parquet"
        output.to_parquet(output_path, index=False)

        # R0-B: build the MetricTrace from the real execution result and
        # persist it as structured execution metadata alongside the parquet
        # artifact (DataFrame attrs do not survive serialization; the trace
        # rides in an explicit artifact-side JSON file and the evidence).
        metric_trace_payload = None
        if _requires_semantic_admission(operation, parameters):
            asset_record = runtime.assets.get(asset_id)
            trace = build_metric_trace(
                output,
                execution_id=execution_id,
                dataset_id=asset_id,
                dataset_content_hash=getattr(asset_record, "content_hash", None),
                definition_hash=parameters.get("definition_hash"),
            )
            if trace is not None:
                metric_trace_payload = trace.model_dump(mode="json")
                trace_path = output_dir / f"{execution_id}.metric_trace.json"
                trace_path.write_text(
                    json.dumps(metric_trace_payload, ensure_ascii=False, indent=1),
                    encoding="utf-8",
                )
        asset = runtime.register_dataframe(
            dataframe=output,
            source_path=output_path,
            source_type="parquet",
            source_metadata={
                "operation": operation,
                "parameters": parameters,
                "input_asset_ids": [asset_id],
                "execution_id": execution_id,
            },
        )
        metadata = recorder.register_artifact(output_path)
        operation_evidence = collect_operation_evidence(
            execution_id=execution_id,
            operation=operation,
            parameters=parameters,
            input_asset_ids=[asset_id],
            output_asset=asset,
            numeric_values={
                "row_count": float(len(output)),
                "column_count": float(len(output.columns)),
            },
        )
        canonical_evidence = canonical_from_operation_evidence(
            operation_evidence,
            task_id=session.current_runtime_step_id,
            artifact_ids=[metadata.get("artifact_id")],
        )
        # R0-B: bind the metric trace and dataset identity to the canonical
        # evidence (additive schema; absent on historical evidence).
        canonical_evidence.evidence_schema_version = "2.0"
        canonical_evidence.dataset_id = asset_id
        canonical_evidence.dataset_content_hash = getattr(asset, "content_hash", None)
        if metric_trace_payload is not None:
            canonical_evidence.metric_traces = [metric_trace_payload]
        session.current_asset_id = asset.asset_id
        preview = output.head(20).to_string(index=False)
        result_payload = {
            "status": "succeeded",
            "operation": operation,
            "execution_id": execution_id,
            "output_asset_id": asset.asset_id,
            "output_assets": {output_name: asset.asset_id},
            "row_count": len(output),
            "column_count": len(output.columns),
            "evidence_id": canonical_evidence.evidence_id,
            "artifact": metadata,
            "preview": preview,
        }
        recorder.succeed(json.dumps(result_payload, ensure_ascii=False))
        runtime.register_canonical_evidence(
            canonical_evidence,
            artifact_ids=[metadata.get("artifact_id")],
        )
        return json.dumps(
            {
                "status": "succeeded",
                "operation": operation,
                "execution_id": execution_id,
                "output_asset_id": asset.asset_id,
                "output_assets": {output_name: asset.asset_id},
                "row_count": len(output),
                "column_count": len(output.columns),
                "evidence_id": canonical_evidence.evidence_id,
                "artifact_id": metadata.get("artifact_id"),
            },
            ensure_ascii=False,
        )

    return run_analysis_operation


registry.register(
    name="run_analysis_operation",
    toolset="analysis",
    factory=_factory,
    description="Execute one deterministic dataframe analysis operation from a structured plan.",
    emoji="🧮",
)


def _requires_semantic_admission(operation: str, parameters: dict) -> bool:
    """Metric-carrying steps require semantic admission (R0-C)."""
    if operation == "metric_compute":
        return True
    if operation == "group_aggregate" and parameters.get("count_kind"):
        return True
    return False


def _validate_semantic_admission(
    runtime,
    asset_id: str,
    operation: str,
    parameters: dict,
) -> str | None:
    """Re-validate the admission decision at execution time. Fail closed."""
    token = parameters.get("admission_token")
    if not token:
        return (
            "SemanticAdmissionError: metric-carrying step has no admission "
            "token; the plan must be admitted before execution"
        )
    decision = runtime.get_semantic_approval(str(token))
    if decision is None:
        return (
            f"SemanticAdmissionError: unknown admission decision {token!r}; "
            "execution refused"
        )
    if decision.get("status") != "allow":
        return f"SemanticAdmissionError: admission decision is {decision.get('status')!r}"
    if decision.get("dataset_id") != asset_id:
        return "SemanticAdmissionError: admission dataset does not match the asset"
    metric_id = parameters.get("metric_id")
    definition_hash = parameters.get("definition_hash")
    approved = {
        item.get("metric_id"): item for item in decision.get("approved_metrics", [])
    }
    item = approved.get(metric_id)
    if item is None:
        return f"SemanticAdmissionError: metric {metric_id!r} was not admitted"
    if definition_hash and item.get("definition_hash") != definition_hash:
        return (
            f"SemanticAdmissionError: definition hash mismatch for metric "
            f"{metric_id!r}; the approved definition changed"
        )
    return None
