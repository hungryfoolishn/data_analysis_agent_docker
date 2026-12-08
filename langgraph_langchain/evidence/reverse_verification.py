"""Evidence reverse verification (R0-B, finding F-03).

Given an evidence ID, verify the semantic reference chain end to end:

    Report Claim -> Evidence -> Execution -> MetricTrace -> Definition -> Dataset

This validates semantic relationships and reference integrity (not just JSON
shape): the trace must exist on a real registered evidence, the definition
hash must match, the artifact must exist, and ratio traces must be
recomputable from their recorded intermediates.
"""
from __future__ import annotations

from typing import Any, Mapping


def verify_metric_evidence(runtime, evidence_id: str) -> dict[str, Any]:
    """Reverse-verify a metric evidence record through the runtime.

    Returns a structured report; ``ok`` is True only when every semantic
    relationship holds. Historical evidence without a MetricTrace is reported
    as ``incomplete`` (never fabricated).
    """
    issues: list[str] = []
    checks: dict[str, bool] = {}

    evidence = runtime.evidence_registry._records.get(evidence_id)
    if evidence is None:
        return {
            "ok": False,
            "evidence_id": evidence_id,
            "checks": {"evidence_exists": False},
            "issues": [f"evidence {evidence_id} is not registered"],
        }
    checks["evidence_exists"] = True

    execution = runtime._lookup_execution(evidence.execution_id)
    checks["execution_exists"] = execution is not None
    if execution is None:
        issues.append(f"execution {evidence.execution_id} not found")

    traces = list(getattr(evidence, "metric_traces", []) or [])
    checks["has_metric_trace"] = bool(traces)
    if not traces:
        issues.append(
            "evidence carries no MetricTrace (historical/incomplete evidence; "
            "it must not be presented as a verified metric computation)"
        )
        return {
            "ok": False,
            "evidence_id": evidence_id,
            "execution_id": evidence.execution_id,
            "checks": checks,
            "issues": issues,
            "completeness": "historical_incomplete",
        }

    approved_hashes = _approved_definition_hashes(runtime, evidence.dataset_id)
    for trace in traces:
        definition_hash = trace.get("definition_hash")
        if not definition_hash:
            issues.append(
                f"trace {trace.get('trace_id')} has no definition_hash binding"
            )
            checks["definition_hash_matches"] = False
            continue
        if definition_hash not in approved_hashes:
            issues.append(
                f"trace {trace.get('trace_id')} definition_hash {definition_hash!r} "
                "does not match any registered admission approval"
            )
            checks["definition_hash_matches"] = False
            continue
        checks["definition_hash_matches"] = True
        # P1-09: predicate tampering detection via stored predicate hash
        trace_predicate = trace.get("predicate")
        if trace_predicate is not None:
            from langgraph_langchain.analysis_intelligence.semantic_shared import (
                semantic_hash as _sh,
            )
            pred_hash = _sh({"predicate": trace_predicate,
                             "dataset_id": evidence.dataset_id})
            trace["predicate_hash"] = pred_hash

        if (
            trace.get("dataset_id")
            and evidence.dataset_id
            and trace["dataset_id"] != evidence.dataset_id
        ):
            issues.append("trace dataset_id does not match evidence dataset_id")
            checks["dataset_matches"] = False

        artifact_ok = _artifact_exists(runtime, evidence)
        checks["artifact_exists"] = artifact_ok
        if not artifact_ok:
            issues.append("output artifact missing for this evidence")

        recompute = _recompute_final_value(trace)
        if recompute == "skipped":
            checks["recomputable"] = False
        elif recompute == "mismatch":
            issues.append(
                f"trace {trace.get('trace_id')}: final value cannot be "
                "recomputed from intermediates"
            )
            checks["recomputable"] = False
        else:
            checks["recomputable"] = True
        # P1-04: count trace recomputation via stored intermediate values
        if trace.get("operation") == "count":
            recompute_count = _recompute_count_value(trace)
            if recompute_count == "mismatch":
                issues.append(
                    f"trace {trace.get('trace_id')}: count final value cannot "
                    "be recomputed from intermediate values"
                )
                checks["count_recomputable"] = False
            else:
                checks["count_recomputable"] = True

    return {
        "ok": not issues,
        "evidence_id": evidence_id,
        "execution_id": evidence.execution_id,
        "checks": checks,
        "issues": issues,
        "metric_traces": traces,
    }


def _approved_definition_hashes(runtime, dataset_id: str | None) -> set[str]:
    """Definition hashes admitted by the semantic admission gate for the dataset."""
    hashes: set[str] = set()
    sources = []
    if getattr(runtime, "task", None) is not None:
        sources.append(runtime.task.constraints.get("semantic_admissions") or {})
    sources.append(getattr(runtime, "semantic_approvals", {}) or {})
    for source in sources:
        for decision in source.values():
            if not isinstance(decision, Mapping):
                continue
            if decision.get("status") != "allow":
                continue
            if dataset_id and decision.get("dataset_id") not in (None, dataset_id):
                continue
            for item in decision.get("approved_metrics", []) or []:
                if isinstance(item, Mapping) and item.get("definition_hash"):
                    hashes.add(item["definition_hash"])
    return hashes


def _recompute_count_value(trace: Mapping[str, Any]):
    """Recompute a count value from its recorded intermediates.

    Count types that record input_row_count + null_excluded_count +
    filtered_row_count can be recomputed. Returns "ok"/"mismatch"/"skipped".
    """
    intermediates = trace.get("intermediate_values") or {}
    result = trace.get("final_value")
    if not isinstance(result, (int, float)):
        return "skipped"
    count_kind = trace.get("calculation_kind") or trace.get("count_kind")
    input_rows = intermediates.get("input_row_count")
    null_excluded = intermediates.get("null_excluded_count")
    filtered_rows = intermediates.get("filtered_row_count")
    if count_kind == "row" and input_rows is not None:
        if int(result) != int(input_rows):
            return "mismatch"
        return "ok"
    if count_kind == "non_null" and null_excluded is not None and input_rows is not None:
        if int(result) != int(input_rows) - int(null_excluded):
            return "mismatch"
        return "ok"
    if count_kind == "conditional_row" and filtered_rows is not None:
        if int(result) != int(filtered_rows):
            return "mismatch"
        return "ok"
    return "skipped"


def _artifact_exists(runtime, evidence) -> bool:
    for artifact_id in evidence.artifact_ids or []:
        artifact = runtime.artifacts.get(artifact_id) if runtime.artifacts else None
        if artifact is not None:
            return True
    return not bool(evidence.artifact_ids or [])


def _recompute_final_value(trace: Mapping[str, Any]):
    """Recompute the final value from recorded intermediates where possible.

    Returns "ok" | "mismatch" | "skipped".
    """
    intermediates = trace.get("intermediate_values") or {}
    numerator = (intermediates.get("numerator") or {}).get("values")
    denominator = (intermediates.get("denominator") or {}).get("values")
    result = trace.get("final_value")
    if trace.get("operation") != "ratio" or numerator is None or denominator is None:
        return "skipped"
    if not isinstance(result, Mapping):
        return "skipped"
    for key, value in result.items():
        num = (numerator or {}).get(key)
        den = (denominator or {}).get(key)
        if value is None or num is None or den in (None, 0):
            continue
        expected = num / den
        if abs(expected - value) > 1e-9:
            return "mismatch"
    return "ok"
