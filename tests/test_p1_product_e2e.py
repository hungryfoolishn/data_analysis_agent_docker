"""P1 product entry E2E (Gate D): temporal contract + predicate AST through
the REAL product path (prepare_file_analysis → plan → admission → tool →
CanonicalEvidence → reverse verification)."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.integration import (
    coerce_semantic_resolution,
)
from langgraph_langchain.evidence.reverse_verification import verify_metric_evidence
from langgraph_langchain.runtime.analysis_workflow import prepare_file_analysis
from langgraph_langchain.runtime.context import AnalysisRuntime

PREDICATE_COUNT_RESOLUTION = {
    "provider": "p0", "context_version": "v1", "question": "conditional count",
    "metric_definitions": [
        {"id": "north_done_count", "name": "north_done_count",
         "display_name": "北区已完成数量",
         "additivity": "additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "status", "aggregation": "count",
           "count_spec": {"count_kind": "conditional_row",
             "predicate": {"op": "and", "args": [
                 {"op": "eq", "column": "region", "value": "华东"},
                 {"op": "eq", "column": "status", "value": "已完成"}]}}}},
    ],
    "dimensions": [
        {"id": "department", "display_name": "部门", "source_field": "department",
         "synonyms": ["部门"], "entity_id": "proj"},
    ],
}

FRAME = pd.DataFrame({
    "department": ["dept_a", "dept_a", "dept_b", "dept_b", "dept_a"],
    "region": ["华东", "华东", "华北", "华东", "华南"],
    "status": ["已完成", "进行中", "已完成", "已完成", "已完成"],
    "amount": [100.0, 50.0, 30.0, 80.0, 20.0],
})


class _FakeSession:
    def __init__(self, runtime):
        import logging
        from types import SimpleNamespace

        self.analysis_runtime = runtime
        self.current_runtime_step_id = "step_e2e"
        self.current_asset_id = None
        self.findings = []
        self.new_artifacts = []
        self.logger = logging.getLogger("p1-e2e")
        self.state_machine = SimpleNamespace(current_stage=None, tools_used=[])


def _run_metric_steps(runtime, session, prepared):
    import json as _json
    from langgraph_langchain.tools.tool_analysis_operation import _factory

    tool = _factory(session)
    frame = runtime.asset_resolver.resolve(prepared.asset.asset_id).dataframe
    outputs = {}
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
            "execution_id": f"exec_{step.step_id}",
            "output_name": step.expected_outputs[0] if step.expected_outputs else "output",
        })
        payload = _json.loads(raw)
        assert payload["status"] == "succeeded", payload
        outputs[step.step_id] = payload
    return outputs


def test_predicate_count_through_product_entry_with_evidence(tmp_path):
    path = tmp_path / "orders.csv"
    FRAME.to_csv(path, index=False)
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="p1-e2e",
                              question="北区已完成数量", owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = prepare_file_analysis(
        runtime, path, goal="每个部门北区已完成数量是多少",
        semantic_resolution=coerce_semantic_resolution(PREDICATE_COUNT_RESOLUTION),
    )
    assert prepared.used_intelligence_plan is True
    step = prepared.general_plan.steps[-1]
    assert step.parameters["predicate"]["op"] == "and"
    assert "admission_token" in step.parameters

    outputs = _run_metric_steps(runtime, session, prepared)
    payload = list(outputs.values())[-1]
    evidence_id = payload["evidence_id"]
    evidence = runtime.evidence_registry._records[evidence_id]
    trace = evidence.metric_traces[0]
    assert trace["calculation_kind"] == "conditional_row"
    assert trace["predicate"]["op"] == "and"
    # dept_a: rows 1 (华东+已完成) and 2 (进行中) and 5 (华南) -> 1; dept_b: row 4 (华东+已完成) -> 1
    assert trace["final_value"] == {"dept_a": 1, "dept_b": 1}

    # reverse verification through the runtime
    report = runtime.verify_metric_evidence(evidence_id)
    assert report["ok"] is True, report["issues"]
    assert report["checks"]["has_metric_trace"] is True
    assert report["checks"]["definition_hash_matches"] is True


def test_predicate_schema_drift_fails_closed(tmp_path):
    path = tmp_path / "orders.csv"
    FRAME.to_csv(path, index=False)
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="p1-e2e",
                              question="北区已完成数量", owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = prepare_file_analysis(
        runtime, path, goal="每个部门北区已完成数量是多少",
        semantic_resolution=coerce_semantic_resolution(PREDICATE_COUNT_RESOLUTION),
    )
    # schema drift: the predicate column disappears from the dataset
    drifted = FRAME.drop(columns=["region"])
    drifted_path = tmp_path / "drifted.csv"
    drifted.to_csv(drifted_path, index=False)
    drifted_runtime = AnalysisRuntime(workspace_dir=tmp_path / "w2", session_id="p1-e2e",
                                      question="q", owner_id="owner-1")
    drifted_session = _FakeSession(drifted_runtime)
    drifted_prepared = prepare_file_analysis(
        drifted_runtime, drifted_path, goal="每个部门北区已完成数量是多少",
        semantic_resolution=coerce_semantic_resolution(PREDICATE_COUNT_RESOLUTION),
    )
    # fail closed: no executable plan / no evidence for a contract referencing
    # a column absent from the current schema
    assert drifted_prepared.general_plan is None or not _run_metric_steps_succeeds(
        drifted_runtime, drifted_session, drifted_prepared
    )
    assert prepared.general_plan is not None  # original unaffected


def _run_metric_steps_succeeds(runtime, session, prepared) -> bool:
    try:
        outputs = _run_metric_steps(runtime, session, prepared)
        return bool(outputs)
    except Exception:  # noqa: BLE001 - fail closed on any execution error
        return False


def test_invalid_predicate_rejected_not_executed(tmp_path):
    broken = {
        "provider": "p0", "context_version": "v1", "question": "q",
        "metric_definitions": [
            {"id": "bad_count", "name": "bad_count", "display_name": "bad",
             "additivity": "additive", "allowed_dimensions": ["department"],
             "execution_ref": {"column": "status", "aggregation": "count",
               "count_spec": {"count_kind": "conditional_row",
                 "predicate": {"op": "regex", "column": "region", "value": ".*"}}}},
        ],
        "dimensions": [
            {"id": "department", "display_name": "部门", "source_field": "department",
             "synonyms": ["部门"], "entity_id": "proj"},
        ],
    }
    path = tmp_path / "orders.csv"
    FRAME.to_csv(path, index=False)
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    prepared = prepare_file_analysis(
        runtime, path, goal="每个部门北区已完成数量是多少",
        semantic_resolution=coerce_semantic_resolution(broken),
    )
    # R0-C: an invalid predicate is a semantic refusal — no plan, no execution
    assert prepared.general_plan is None
    assert (
        prepared.clarification is not None
        or prepared.reject_reasons
        or "predicate" in " ".join(prepared.intelligence_trace)
    )
