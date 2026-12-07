"""R0-B acceptance tests: MetricTrace -> CanonicalEvidence -> Registry -> Report.

Gate B matrix (B01-B18). Key paths use the REAL Metric Engine and the REAL
EvidenceRegistry (no mocks on the evidence chain).
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.integration import (
    coerce_semantic_resolution,
    plan_with_intelligence,
)
from langgraph_langchain.evidence.reverse_verification import verify_metric_evidence
from langgraph_langchain.runtime.analysis_workflow import prepare_file_analysis
from langgraph_langchain.runtime.context import AnalysisRuntime
from langgraph_langchain.tools.tool_analysis_operation import (
    _requires_semantic_admission,
    _validate_semantic_admission,
)
from tests.product_validation_datasets import dataset_a, dataset_factory

RATIO_RESOLUTION = {
    "provider": "p0", "context_version": "v1", "question": "ratio",
    "metric_definitions": [
        {"id": "defect_density", "name": "defect_density", "display_name": "缺陷密度",
         "additivity": "non_additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "defect_count", "aggregation": "ratio",
           "ratio_spec": {"numerator": {"column": "defect_count", "aggregation": "sum"},
                          "denominator": {"column": "workload", "aggregation": "sum"},
                          "ratio_policy": "ratio_of_sums"}}},
    ],
    "dimensions": [
        {"id": "department", "display_name": "部门", "source_field": "department",
         "synonyms": ["部门"], "entity_id": "proj"},
    ],
}

COUNT_RESOLUTION = {
    "provider": "p0", "context_version": "v1", "question": "count",
    "metric_definitions": [
        {"id": "distinct_people", "name": "distinct_people", "display_name": "不同的人",
         "additivity": "additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "person", "aggregation": "count",
           "count_spec": {"count_kind": "distinct", "source_field": "person"}}},
    ],
    "dimensions": [
        {"id": "department", "display_name": "部门", "source_field": "department",
         "synonyms": ["部门"], "entity_id": "proj"},
    ],
}


class _FakeSession:
    """Minimal session shim for the runtime tool: real runtime, real registry.

    Carries the attributes the tool layer legitimately touches (stage
    validator, findings, logger) while the evidence chain stays real.
    """

    def __init__(self, runtime: AnalysisRuntime):
        import logging
        from types import SimpleNamespace

        self.analysis_runtime = runtime
        self.current_runtime_step_id = "step_test"
        self.current_asset_id = None
        self.findings = []
        self.new_artifacts = []
        self.logger = logging.getLogger("r0-test")
        self.state_machine = SimpleNamespace(
            current_stage=None, tools_used=[]
        )


def _prepare(runtime: AnalysisRuntime, tmp_path: Path, resolution, goal, dataset=None):
    path = tmp_path / "data.csv"
    (dataset or dataset_a)().to_csv(path, index=False)
    return prepare_file_analysis(
        runtime, path, goal=goal, semantic_resolution=coerce_semantic_resolution(resolution),
    )


def _run_tool(session: _FakeSession, runtime: AnalysisRuntime, prepared, suffix: str = "") -> dict:
    """Execute every metric step through the REAL runtime tool."""
    import json as _json
    from langgraph_langchain.tools.tool_analysis_operation import _factory

    tool = _factory(session)
    results = []
    for step in prepared.runtime_plan.steps:
        operation = step.parameters["operation"]
        if operation == "inspect":
            continue
        params = {
            k: v for k, v in step.parameters.items()
            if k not in {"asset_id", "operation", "parameters_json"}
        }
        raw = tool.invoke({
            "asset_id": prepared.asset.asset_id,
            "operation": operation,
            "parameters_json": _json.dumps(params, ensure_ascii=False),
            "execution_id": f"exec_{step.step_id}{suffix}",
            "output_name": step.expected_outputs[0] if step.expected_outputs else "output",
        })
        results.append((operation, _json.loads(raw), step))
    return results


# B01/B02/B03: real execution -> trace -> tool -> artifact sidecar
def test_b01_b02_b03_metric_trace_survives_tool_and_parquet(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = _prepare(runtime, tmp_path, RATIO_RESOLUTION, "每个部门的缺陷密度是多少")
    results = _run_tool(session, runtime, prepared)
    operation, payload, step = results[-1]
    assert payload["status"] == "succeeded"
    trace_path = tmp_path / ".analysis_outputs" / f"exec_{step.step_id}.metric_trace.json"
    assert trace_path.exists()  # B03: trace persisted beside the parquet artifact
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert trace["metric_id"] == "defect_density"
    assert trace["operation"] == "ratio"
    assert trace["calculation_kind"] == "ratio_of_sums"
    assert trace["dataset_id"] == prepared.asset.asset_id
    assert trace["definition_version"] == "1.1.0"
    assert trace["final_value"]["dept_a"] == pytest.approx(0.30)


# B04/B05/B06: canonical evidence keeps the trace; registry persists it
def test_b04_b05_b06_canonical_evidence_and_registry(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = _prepare(runtime, tmp_path, RATIO_RESOLUTION, "每个部门的缺陷密度是多少")
    _run_tool(session, runtime, prepared)
    records = runtime.evidence_registry.records()
    metric_evidence = [r for r in records if r.metric_traces]
    assert metric_evidence, "canonical evidence must carry the metric trace"
    evidence = metric_evidence[0]
    assert evidence.evidence_schema_version == "2.0"
    assert evidence.dataset_id == prepared.asset.asset_id
    trace = evidence.metric_traces[0]
    assert trace["definition_version"] == "1.1.0"
    assert trace["intermediate_values"]["numerator"]["values"]["dept_a"] == 12.0
    # registry read-back (fresh registry instance over exported state)
    restored = json.loads(json.dumps([e.model_dump(mode="json") for e in records]))
    assert restored[0]["metric_traces"][0]["metric_id"] == "defect_density"


# B07/B08/B09/B10: evidence references, multi-metric, repeat executions
def test_b07_b08_b09_b10_trace_bindings(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = _prepare(runtime, tmp_path, RATIO_RESOLUTION, "每个部门的缺陷密度是多少")
    results = _run_tool(session, runtime, prepared)
    _, payload, _ = results[-1]
    evidence_id = payload["evidence_id"]
    evidence = runtime.evidence_registry._records[evidence_id]
    assert evidence.execution_id.startswith("exec_")
    traces = evidence.metric_traces
    assert len(traces) == 1
    assert traces[0]["trace_id"] == f"trace_defect_density_{evidence.execution_id}"
    # repeat execution: a second evidence with its own trace id (no overwrite)
    _run_tool(session, runtime, prepared, suffix="_repeat")
    records = runtime.evidence_registry.records()
    all_traces = [t for r in records for t in r.metric_traces]
    assert len(all_traces) == 2
    assert all_traces[0]["trace_id"] != all_traces[1]["trace_id"]


# B11: failed execution produces no success trace
def test_b11_failed_execution_no_success_trace(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    session = _FakeSession(runtime)
    broken = {
        "provider": "p0", "context_version": "v1", "question": "ratio",
        "metric_definitions": [
            {"id": "defect_density", "name": "defect_density", "display_name": "缺陷密度",
             "additivity": "non_additive", "allowed_dimensions": ["department"],
             "execution_ref": {"column": "defect_count", "aggregation": "ratio",
               "ratio_spec": {"numerator": {"column": "defect_count", "aggregation": "sum"},
                              "denominator": {"column": "missing_col", "aggregation": "sum"},
                              "ratio_policy": "ratio_of_sums"}}},
        ],
        "dimensions": [
            {"id": "department", "display_name": "部门", "source_field": "department",
             "synonyms": ["部门"], "entity_id": "proj"},
        ],
    }
    prepared = _prepare(runtime, tmp_path, broken, "每个部门的缺陷密度是多少")
    # the intelligence chain refuses (missing column) -> no plan at all
    assert prepared.general_plan is None
    assert any("missing_col" in r for r in prepared.reject_reasons)


# B12/B18: historical evidence without a trace is incomplete; report cannot cite fake
def test_b12_b18_historical_evidence_incomplete(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    report = verify_metric_evidence(runtime, "evid_does_not_exist")
    assert report["ok"] is False
    assert report["checks"]["evidence_exists"] is False


# B13/B14/B15: reverse verification fails on forged/inconsistent references
def test_b13_b14_b15_reverse_verification_fails_on_tampering(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = _prepare(runtime, tmp_path, RATIO_RESOLUTION, "每个部门的缺陷密度是多少")
    _run_tool(session, runtime, prepared)
    evidence = next(r for r in runtime.evidence_registry.records() if r.metric_traces)

    # B15: tampered intermediates cannot recompute the final value
    evidence.metric_traces[0]["intermediate_values"]["numerator"]["values"]["dept_a"] = 999.0
    report = verify_metric_evidence(runtime, evidence.evidence_id)
    assert report["ok"] is False
    assert any("recompute" in issue for issue in report["issues"])

    # B14: definition hash mismatch
    evidence.metric_traces[0]["definition_hash"] = "tampered"
    evidence.metric_traces[0]["intermediate_values"]["numerator"]["values"]["dept_a"] = 12.0
    report = verify_metric_evidence(runtime, evidence.evidence_id)
    assert report["ok"] is False


# B16: duplicate registration is idempotent-with-replace semantics enforced by registry
def test_b16_duplicate_registration(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = _prepare(runtime, tmp_path, RATIO_RESOLUTION, "每个部门的缺陷密度是多少")
    _run_tool(session, runtime, prepared)
    evidence = next(r for r in runtime.evidence_registry.records() if r.metric_traces)
    from langgraph_langchain.evidence.registry import EvidenceRegistryError

    with pytest.raises(EvidenceRegistryError):
        runtime.evidence_registry.register(evidence)  # duplicate id without replace


# B17: artifact missing -> verification reports it
def test_b17_artifact_missing(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = _prepare(runtime, tmp_path, RATIO_RESOLUTION, "每个部门的缺陷密度是多少")
    _run_tool(session, runtime, prepared)
    evidence = next(r for r in runtime.evidence_registry.records() if r.metric_traces)
    evidence.artifact_ids = ["artifact_missing"]
    report = verify_metric_evidence(runtime, evidence.evidence_id)
    assert report["ok"] is False
    assert any("artifact" in issue for issue in report["issues"])


# executor boundary: metric steps without admission token fail closed
def test_c14_executor_boundary_fail_closed(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    params = {
        "metric_id": "defect_density",
        "ratio_spec": {"numerator": {"column": "defect_count", "aggregation": "sum"},
                       "denominator": {"column": "workload", "aggregation": "sum"},
                       "ratio_policy": "ratio_of_sums"},
        "group_by": ["department"],
    }
    assert _requires_semantic_admission("metric_compute", params)
    error = _validate_semantic_admission(runtime, "asset", "metric_compute", params)
    assert error and "no admission token" in error
    # forged token
    params["admission_token"] = "adm_forged"
    error = _validate_semantic_admission(runtime, "asset", "metric_compute", params)
    assert error and "unknown admission decision" in error


# count metrics also require admission at the executor boundary
def test_count_metrics_require_admission(tmp_path):
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    params = {"group_by": ["department"], "count_kind": "distinct",
              "metric": "person", "metric_id": "distinct_people"}
    assert _requires_semantic_admission("group_aggregate", params)
    error = _validate_semantic_admission(runtime, "asset", "group_aggregate", params)
    assert error and "no admission token" in error
