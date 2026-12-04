"""G1 product-entry call-chain integration tests (product validation).

Proves the Analysis Intelligence V1.0 chain is really consumed by the product
planning entry: semantic resolution -> registry bridge -> intent -> exploration
fold-back -> constraint-checked plan -> runtime plan -> REAL execution compared
against independently computed ground truth. Also proves the legacy fallback
behavior is unchanged when no resolution is available or the intent cannot be
resolved.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from langgraph_langchain.runtime.analysis_workflow import prepare_file_analysis
from langgraph_langchain.runtime.analysis_operations import execute_analysis_operation
from langgraph_langchain.runtime.context import AnalysisRuntime


DEFECT_FRAME = pd.DataFrame(
    {
        "department": ["dept_a", "dept_a", "dept_b", "dept_b", "dept_a", "dept_b"],
        "application": ["app1", "app2", "app1", "app2", "app1", "app2"],
        "region": ["east", "east", "west", "west", "east", "west"],
        "month": ["2026-01", "2026-01", "2026-01", "2026-02", "2026-02", "2026-02"],
        "defect_count": [3, 5, 2, 8, 4, 6],
        "workload": [10.0, 20.0, None, 40.0, 8.0, 30.0],
    }
)

SEMANTIC_CONTEXT = {
    "provider": "test",
    "context_version": "v1",
    "question": "每个部门的缺陷数量是多少",
    "metric_definitions": [
        {
            "id": "defect_count",
            "name": "defect_count",
            "display_name": "缺陷数量",
            "additivity": "additive",
            "allowed_dimensions": ["department", "region"],
            "execution_ref": {"column": "defect_count", "aggregation": "sum"},
        }
    ],
    "dimensions": [
        {
            "id": "department",
            "display_name": "部门",
            "source_field": "department",
            "synonyms": ["部门"],
            "entity_id": "project",
        }
    ],
    "entities": [
        {"id": "project", "name": "project", "display_name": "项目", "dimensions": ["department"]}
    ],
}


def _runtime(tmp_path: Path) -> AnalysisRuntime:
    return AnalysisRuntime(
        workspace_dir=tmp_path,
        session_id="product-validation",
        question="Analyze registered assets",
    )


def _execute_plan(runtime: AnalysisRuntime, prepared) -> pd.DataFrame:
    """Execute the runtime plan steps through the REAL operation layer."""
    current = runtime.asset_resolver.resolve(prepared.asset.asset_id).dataframe
    for step in prepared.runtime_plan.steps:
        current = execute_analysis_operation(
            current,
            operation=step.parameters["operation"],
            parameters={
                key: value
                for key, value in step.parameters.items()
                if key not in {"asset_id", "operation", "parameters_json"}
            },
        )
    return current


def test_product_entry_consumes_intelligence_chain_and_computes_ground_truth(tmp_path):
    path = tmp_path / "defects.csv"
    DEFECT_FRAME.to_csv(path, index=False)
    runtime = _runtime(tmp_path)

    prepared = prepare_file_analysis(
        runtime,
        path,
        goal="每个部门的缺陷数量是多少",
        semantic_resolution=__import__(
            "langgraph_langchain.analysis_intelligence.integration",
            fromlist=["coerce_semantic_resolution"],
        ).coerce_semantic_resolution(SEMANTIC_CONTEXT),
    )

    assert prepared.used_intelligence_plan is True
    assert prepared.used_fallback_plan is False
    # constraint-checked intelligence plan: inspect -> group_aggregate
    operations = [step.operation for step in prepared.general_plan.steps]
    assert operations == ["inspect", "group_aggregate"]
    agg = prepared.general_plan.steps[-1]
    assert agg.parameters["group_by"] == "department"
    assert agg.parameters["metric"] == "defect_count"
    assert agg.parameters["agg"] == "sum"
    # runtime plan initialized on the real runtime
    assert prepared.asset.asset_id in runtime.task.input_asset_ids

    # REAL execution compared against INDEPENDENT ground truth
    output = _execute_plan(runtime, prepared)
    assert output.columns[0] == "department"
    value_col = output.columns[-1]
    grouped = dict(zip(output["department"], output[value_col]))
    expected = {"dept_a": 12.0, "dept_b": 16.0}  # computed by hand, not by the agent
    for key, value in expected.items():
        assert abs(grouped[key] - value) < 1e-9


def test_product_entry_without_semantic_resolution_keeps_legacy_path(tmp_path):
    path = tmp_path / "defects.csv"
    DEFECT_FRAME.to_csv(path, index=False)
    runtime = _runtime(tmp_path)

    prepared = prepare_file_analysis(runtime, path, goal="Sum defect_count by department")

    assert prepared.used_intelligence_plan is False
    assert prepared.intelligence_trace == ()
    assert prepared.runtime_plan.steps  # legacy plan still initialized


def test_unresolvable_goal_degrades_to_legacy_with_trace(tmp_path):
    path = tmp_path / "defects.csv"
    DEFECT_FRAME.to_csv(path, index=False)
    runtime = _runtime(tmp_path)
    resolution = __import__(
        "langgraph_langchain.analysis_intelligence.integration",
        fromlist=["coerce_semantic_resolution"],
    ).coerce_semantic_resolution(SEMANTIC_CONTEXT)

    # The intelligence chain refuses to plan (intent unresolvable) and the
    # legacy planner raises its historical clarification contract — the agent
    # catches this and proceeds to the ReAct loop (behavior unchanged).
    from langgraph_langchain.runtime.general_planner import PlannerClarificationError

    with pytest.raises(PlannerClarificationError):
        prepare_file_analysis(
            runtime,
            path,
            goal="预测下个季度的客户流失率",
            semantic_resolution=resolution,
        )


def test_dynamic_dimension_discovered_by_exploration_changes_plan(tmp_path):
    """Divergence proof at the product level: the undeclared `region` column is
    discovered by real exploration and folded into the plan."""
    path = tmp_path / "defects.csv"
    DEFECT_FRAME.to_csv(path, index=False)
    runtime = _runtime(tmp_path)
    integration = __import__(
        "langgraph_langchain.analysis_intelligence.integration",
        fromlist=["coerce_semantic_resolution"],
    )
    resolution = integration.coerce_semantic_resolution(SEMANTIC_CONTEXT)

    prepared = prepare_file_analysis(
        runtime,
        path,
        goal="每个region的缺陷数量是多少",
        semantic_resolution=resolution,
    )

    assert prepared.used_intelligence_plan is True
    assert any("exploration" in line for line in prepared.intelligence_trace)
    agg = prepared.general_plan.steps[-1]
    assert agg.parameters["group_by"] == "region"
    output = _execute_plan(runtime, prepared)
    value_col = output.columns[-1]
    grouped = dict(zip(output[output.columns[0]], output[value_col]))
    expected = {"east": 12.0, "west": 16.0}  # hand-computed
    for key, value in expected.items():
        assert abs(grouped[key] - value) < 1e-9


def test_control_dataset_without_dimension_column_does_not_guess(tmp_path):
    """Control experiment: same question, no region column -> no invented
    dimension; the product path degrades to the legacy planner."""
    frame = DEFECT_FRAME.drop(columns=["region"])
    path = tmp_path / "defects_no_region.csv"
    frame.to_csv(path, index=False)
    runtime = _runtime(tmp_path)
    integration = __import__(
        "langgraph_langchain.analysis_intelligence.integration",
        fromlist=["coerce_semantic_resolution"],
    )
    resolution = integration.coerce_semantic_resolution(SEMANTIC_CONTEXT)

    # The intelligence chain refuses to invent the dimension; the legacy
    # planner cannot parse the Chinese goal and raises its historical
    # validation error (pre-existing product behavior, now documented — the
    # intelligence chain is what fixes Chinese planning on this entry).
    from langgraph_langchain.runtime.general_planner import PlanValidationError

    with pytest.raises(PlanValidationError):
        prepare_file_analysis(
            runtime,
            path,
            goal="每个region的缺陷数量是多少",
            semantic_resolution=resolution,
        )
