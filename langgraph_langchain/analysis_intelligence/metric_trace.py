"""MetricTrace — structured execution metadata for metric computations (R0-B).

The trace is produced from the REAL execution result (the Metric Engine's
calculation evidence attached to the output frame) enriched at the runtime
tool boundary with the execution instance and dataset identity. It is never
constructed from plans, LLM output, or report text.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field

from langgraph_langchain.runtime.analysis_operations import (
    metric_evidence_from_frame,
)


class MetricTrace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str
    execution_id: str
    metric_id: str
    definition_version: str
    definition_hash: Optional[str] = None
    dataset_id: str
    dataset_content_hash: Optional[str] = None
    operation: str
    calculation_kind: str          # count_kind or ratio_policy
    group_by: list[str] = Field(default_factory=list)
    predicate: Optional[dict[str, Any]] = None
    predicate_hash: Optional[str] = None
    intermediate_values: dict[str, Any] = Field(default_factory=dict)
    final_value: Any = None
    warnings: list[str] = Field(default_factory=list)
    execution_status: str = "computed"
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def build_metric_trace(
    output,
    *,
    execution_id: str,
    dataset_id: str,
    dataset_content_hash: Optional[str],
    definition_hash: Optional[str] = None,
) -> MetricTrace | None:
    """Build a MetricTrace from a real metric_compute/count execution result.

    Returns None when the frame carries no metric calculation evidence (a
    plain legacy operation) — the caller must not fabricate a trace.
    """
    evidence = metric_evidence_from_frame(output)
    if evidence is None:
        return None
    result = evidence.get("result")
    final_value: Any
    if isinstance(result, dict):
        final_value = result
    elif result is None:
        final_value = None
    else:
        final_value = result
    return MetricTrace(
        trace_id=f"trace_{evidence.get('metric_id')}_{execution_id}",
        execution_id=execution_id,
        metric_id=str(evidence.get("metric_id")),
        definition_version=str(evidence.get("definition_version") or "unknown"),
        definition_hash=definition_hash,
        dataset_id=dataset_id,
        dataset_content_hash=dataset_content_hash,
        operation=str(evidence.get("operation")),
        calculation_kind=str(
            evidence.get("count_kind") or evidence.get("ratio_policy") or "unknown"
        ),
        group_by=list(evidence.get("group_by") or []),
        predicate=evidence.get("predicate"),
        predicate_hash=(
            __import__("langgraph_langchain.analysis_intelligence.semantic_shared",
                       fromlist=["semantic_hash"]).semantic_hash(
                {"predicate": evidence.get("predicate"),
                 "dataset_id": dataset_id})
            if evidence.get("predicate") else None
        ),
        intermediate_values={
            "numerator": evidence.get("numerator"),
            "denominator": evidence.get("denominator"),
            "input_scope": evidence.get("input_scope"),
            "condition": evidence.get("condition"),
            "input_row_count": (evidence.get("input_scope") or {}).get("rows"),
            "filtered_row_count": evidence.get("filtered_row_count"),
            "null_excluded_count": evidence.get("null_excluded_count"),
            "count_kind": evidence.get("count_kind"),
        },
        final_value=final_value,
        warnings=list(evidence.get("warnings") or []),
        execution_status=str(evidence.get("status") or "computed"),
    )
