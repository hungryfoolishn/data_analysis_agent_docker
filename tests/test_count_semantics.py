"""P0.2 Count semantics unit + product-chain tests (V1.1).

Each ground-truth value is hand-computed from the literal datasets in
tests/product_validation_datasets.py (see P0_GROUND_TRUTH_AND_ACCEPTANCE.md).
"""
from __future__ import annotations

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.integration import (
    coerce_semantic_resolution,
    plan_with_intelligence,
)
from langgraph_langchain.runtime.analysis_operations import (
    AnalysisOperationError,
    execute_analysis_operation,
    metric_evidence_from_frame,
)
from tests.product_validation_datasets import dataset_a, dataset_factory


# ---------------------------------------------------------------- executor --

def test_row_count_scalar_ground_truth():
    out = execute_analysis_operation(
        dataset_a(), operation="group_aggregate",
        parameters={"group_by": None, "count_kind": "row", "metric_id": "records"},
    )
    assert out.iloc[0, 0] == 6.0  # 6 literal rows
    evidence = metric_evidence_from_frame(out)
    assert evidence["count_kind"] == "row"
    assert evidence["result"] == 6.0
    assert evidence["input_scope"]["rows"] == 6


def test_row_count_grouped_ground_truth():
    out = execute_analysis_operation(
        dataset_a(), operation="group_aggregate",
        parameters={"group_by": "department", "count_kind": "row", "metric_id": "records"},
    )
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert grouped == {"dept_a": 3, "dept_b": 3}


def test_non_null_count_grouped_ground_truth():
    # workload non-null: dept_a 10/20/10 -> 3; dept_b None/40/None -> 1
    out = execute_analysis_operation(
        dataset_a(), operation="group_aggregate",
        parameters={"group_by": "department", "count_kind": "non_null",
                    "metric": "workload", "metric_id": "with_workload"},
    )
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert grouped == {"dept_a": 3, "dept_b": 1}


def test_distinct_count_ground_truth():
    # person: alice/bob/cara/dan/eve/alice -> 5 distinct overall
    out = execute_analysis_operation(
        dataset_a(), operation="group_aggregate",
        parameters={"group_by": None, "count_kind": "distinct",
                    "metric": "person", "metric_id": "people"},
    )
    assert out.iloc[0, 0] == 5.0
    assert metric_evidence_from_frame(out)["entity_key"] == "person"


def test_distinct_count_grouped_ground_truth():
    out = execute_analysis_operation(
        dataset_a(), operation="group_aggregate",
        parameters={"group_by": "department", "count_kind": "distinct",
                    "metric": "person", "metric_id": "people"},
    )
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert grouped == {"dept_a": 3, "dept_b": 3}


def test_conditional_count_ground_truth():
    # severity P1 rows: indices 0, 3, 4 -> 3 rows
    out = execute_analysis_operation(
        dataset_a(), operation="group_aggregate",
        parameters={"group_by": None, "count_kind": "conditional_row",
                    "condition": {"column": "severity", "op": "eq", "value": "P1"},
                    "metric_id": "p1_records"},
    )
    assert out.iloc[0, 0] == 3.0
    evidence = metric_evidence_from_frame(out)
    assert evidence["condition"] == {"column": "severity", "op": "eq", "value": "P1"}


def test_conditional_count_grouped_ground_truth():
    out = execute_analysis_operation(
        dataset_a(), operation="group_aggregate",
        parameters={"group_by": "department", "count_kind": "conditional_row",
                    "condition": {"column": "severity", "op": "eq", "value": "P1"},
                    "metric_id": "p1_records"},
    )
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert grouped == {"dept_a": 1, "dept_b": 2}


def test_conditional_count_zero_groups_surface_as_zero():
    frame = pd.DataFrame({
        "dept": ["a", "a", "b", "b"],
        "status": ["closed", "closed", "open", "open"],
    })
    out = execute_analysis_operation(
        frame, operation="group_aggregate",
        parameters={"group_by": "dept", "count_kind": "conditional_row",
                    "condition": {"column": "status", "op": "eq", "value": "closed"}},
    )
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert grouped == {"a": 2, "b": 0}  # group b exists with zero matches


def test_multi_dimension_count_ground_truth():
    # (dept, app) row counts: (a,app1)=2 (a,app2)=1 (b,app1)=1 (b,app2)=2
    out = execute_analysis_operation(
        dataset_a(), operation="group_aggregate",
        parameters={"group_by": ["department", "application"], "count_kind": "row"},
    )
    keys = list(zip(out.iloc[:, 0], out.iloc[:, 1]))
    values = list(out.iloc[:, -1])
    assert dict(zip(keys, values))[("dept_a", "app1")] == 2
    assert dict(zip(keys, values))[("dept_b", "app2")] == 2


def test_null_dimension_group_surfaced():
    frame = dataset_factory("dataset_f_nulls")()
    out = execute_analysis_operation(
        frame, operation="group_aggregate",
        parameters={"group_by": "region", "count_kind": "row"},
    )
    keys = out.iloc[:, 0].tolist()
    values = out.iloc[:, -1].tolist()
    result = {
        ("(null)" if pd.isna(k) else str(k)): v for k, v in zip(keys, values)
    }
    assert result == {"east": 2, "west": 2, "(null)": 2}


def test_distinct_without_field_rejected_not_degraded():
    with pytest.raises(AnalysisOperationError):
        execute_analysis_operation(
            dataset_a(), operation="group_aggregate",
            parameters={"group_by": None, "count_kind": "distinct"},
        )


def test_unknown_count_kind_rejected():
    with pytest.raises(AnalysisOperationError):
        execute_analysis_operation(
            dataset_a(), operation="group_aggregate",
            parameters={"group_by": None, "count_kind": "everything"},
        )


# ------------------------------------------------- planner + product chain --

_COUNT_RESOLUTION = {
    "provider": "p0", "context_version": "v1", "question": "count",
    "metric_definitions": [
        {"id": "distinct_people", "name": "distinct_people", "display_name": "不同的人",
         "additivity": "additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "person", "aggregation": "count",
           "count_spec": {"count_kind": "distinct", "source_field": "person"}}},
        {"id": "p1_records", "name": "p1_records", "display_name": "P1的记录",
         "additivity": "additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "severity", "aggregation": "count",
           "count_spec": {"count_kind": "conditional_row",
                          "condition": {"column": "severity", "op": "eq", "value": "P1"}}}},
    ],
    "dimensions": [
        {"id": "department", "display_name": "部门", "source_field": "department",
         "synonyms": ["部门"], "entity_id": "proj"},
    ],
}


def _plan(frame, question, resolution=None):
    return plan_with_intelligence(
        question,
        asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=coerce_semantic_resolution(resolution or _COUNT_RESOLUTION),
        profile_frame=frame,
    )


def _execute(frame, outcome):
    current = frame
    for step in outcome.general_plan.steps:
        current = execute_analysis_operation(
            current, operation=step.operation, parameters=step.parameters
        )
    return current


def test_planner_generates_distinct_count_plan():
    frame = dataset_a()
    outcome = _plan(frame, "每个部门各涉及多少个不同的人")
    step = outcome.general_plan.steps[-1]
    assert step.operation == "group_aggregate"
    assert step.parameters["count_kind"] == "distinct"
    assert step.parameters["metric"] == "person"
    assert step.parameters["group_by"] == ["department"]
    output = _execute(frame, outcome)
    grouped = dict(zip(output.iloc[:, 0], output.iloc[:, -1]))
    assert grouped == {"dept_a": 3, "dept_b": 3}


def test_planner_generates_conditional_count_plan():
    frame = dataset_a()
    outcome = _plan(frame, "每个部门P1的记录有多少条")
    step = outcome.general_plan.steps[-1]
    assert step.parameters["count_kind"] == "conditional_row"
    output = _execute(frame, outcome)
    grouped = dict(zip(output.iloc[:, 0], output.iloc[:, -1]))
    assert grouped == {"dept_a": 1, "dept_b": 2}
    evidence = metric_evidence_from_frame(output)
    assert evidence["metric_id"] == "p1_records"
    assert evidence["condition"]["column"] == "severity"


def test_explicit_count_keyword_overrides_sum_contract_to_row_count():
    frame = dataset_a()
    sum_resolution = {
        "provider": "p0", "context_version": "v1", "question": "defect",
        "metric_definitions": [
            {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
             "additivity": "additive", "allowed_dimensions": ["department"],
             "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
        ],
        "dimensions": [
            {"id": "department", "display_name": "部门", "source_field": "department",
             "synonyms": ["部门"], "entity_id": "proj"},
        ],
    }
    outcome = _plan(frame, "每个部门的缺陷数量计数", sum_resolution)
    step = outcome.general_plan.steps[-1]
    assert step.parameters["count_kind"] == "row"  # user explicit, never guessed distinct
    output = _execute(frame, outcome)
    grouped = dict(zip(output.iloc[:, 0], output.iloc[:, -1]))
    assert grouped == {"dept_a": 3, "dept_b": 3}


def test_sum_question_still_uses_sum_aggregation():
    frame = dataset_a()
    sum_resolution = {
        "provider": "p0", "context_version": "v1", "question": "defect",
        "metric_definitions": [
            {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
             "additivity": "additive", "allowed_dimensions": ["department"],
             "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
        ],
        "dimensions": [
            {"id": "department", "display_name": "部门", "source_field": "department",
             "synonyms": ["部门"], "entity_id": "proj"},
        ],
    }
    outcome = _plan(frame, "每个部门的缺陷数量是多少", sum_resolution)
    step = outcome.general_plan.steps[-1]
    assert step.operation == "group_aggregate"
    assert step.parameters["agg"] == "sum"
    output = _execute(frame, outcome)
    grouped = dict(zip(output.iloc[:, 0], output.iloc[:, -1]))
    assert grouped == {"dept_a": 12, "dept_b": 16}
