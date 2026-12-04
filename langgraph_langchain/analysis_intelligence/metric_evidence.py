"""Metric evidence extraction (V1.1 P0.6).

Bridges the real Metric Engine execution trace (attached to result frames by
the executor) into EvidenceRecords. Evidence is produced by the real
execution; this module only reads it and can never invent numbers.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from langgraph_langchain.analysis_intelligence.reasoning import EvidenceRecord
from langgraph_langchain.runtime.analysis_operations import metric_evidence_from_frame


def evidence_from_metric_result(
    frame: Any,
    *,
    data_scope: str = "",
    evidence_id: str = "evidence_metric_result",
) -> Optional[EvidenceRecord]:
    """Build an EvidenceRecord from a metric_compute / count execution result.

    Returns None when the frame carries no metric evidence (e.g. a plain
    group_aggregate step) — the caller decides whether that is acceptable.
    """
    evidence = metric_evidence_from_frame(frame)
    if evidence is None:
        return None
    return EvidenceRecord(
        evidence_id=evidence_id,
        metric_id=evidence.get("metric_id"),
        data_scope=data_scope
        or (
            ", ".join(evidence.get("group_by") or [])
            or "overall"
        ),
        value=_first_scalar(evidence.get("result")),
        method=(
            "metric_engine:"
            f"{evidence.get('operation')}:"
            f"{evidence.get('count_kind') or evidence.get('ratio_policy') or 'unknown'}"
        ),
        definition_version=evidence.get("definition_version"),
        calculation=dict(evidence),
        warnings=list(evidence.get("warnings") or []),
        status=str(evidence.get("status", "computed")),
        verified=True,
    )


def _first_scalar(result: Any) -> Optional[float]:
    if isinstance(result, Mapping):
        for value in result.values():
            if isinstance(value, (int, float)):
                return float(value)
        return None
    if isinstance(result, (int, float)):
        return float(result)
    return None
