"""P0.4 Metric Engine tests: restricted AST / DAG validation + determinism."""
from __future__ import annotations

import pandas as pd
import pytest

from langgraph_langchain.runtime.analysis_operations import (
    execute_analysis_operation,
    metric_evidence_from_frame,
)
from langgraph_langchain.runtime.metric_engine import (
    MetricEngine,
    MetricEngineError,
    build_expression,
    validate_expression,
)
from tests.product_validation_datasets import dataset_a, dataset_ratio_demo

ROS = {
    "numerator": {"column": "defect_count", "aggregation": "sum"},
    "denominator": {"column": "workload", "aggregation": "sum"},
    "ratio_policy": "ratio_of_sums",
}
COLUMNS = ["defect_count", "workload"]


# ------------------------------------------------------------ AST whitelist --

def test_valid_ratio_expression_passes_validation():
    expression = build_expression(ROS)
    assert validate_expression(expression, COLUMNS) == []
    assert expression["op"] == "div"
    assert expression["args"][0] == {"op": "agg", "func": "sum", "column": "defect_count"}


def test_average_of_ratios_expression_is_row_expr_over_agg():
    expression = build_expression(dict(ROS, ratio_policy="average_of_ratios", entity_grain="person"))
    assert expression["op"] == "agg"
    assert expression["input"]["op"] == "row_div"
    assert validate_expression(expression, COLUMNS) == []


def test_unknown_operator_rejected():
    errors = validate_expression({"op": "eval", "code": "1+1"}, COLUMNS)
    assert any("not allowed" in e for e in errors)


def test_python_code_injection_rejected():
    errors = validate_expression(
        {"op": "agg", "func": "sum", "column": "__import__('os').system('rm -rf /')"},
        COLUMNS,
    )
    assert any("unknown column" in e for e in errors)


def test_sql_string_column_rejected():
    errors = validate_expression(
        {"op": "agg", "func": "sum", "column": "defect_count; DROP TABLE x"},
        COLUMNS,
    )
    assert any("unknown column" in e for e in errors)


def test_non_whitelisted_agg_func_rejected():
    errors = validate_expression({"op": "agg", "func": "std", "column": "defect_count"}, COLUMNS)
    assert any("not allowed" in e for e in errors)


def test_missing_column_rejected():
    errors = validate_expression(build_expression(ROS), ["defect_count"])
    assert any("workload" in e for e in errors)


def test_div_with_row_level_argument_rejected():
    errors = validate_expression(
        {
            "op": "div",
            "args": [
                {"op": "row_div", "args": [
                    {"op": "column", "column": "defect_count"},
                    {"op": "column", "column": "workload"},
                ]},
                {"op": "agg", "func": "sum", "column": "workload"},
            ],
        },
        COLUMNS,
    )
    assert any("row-level" in e or "scalar" in e for e in errors)


def test_deep_nesting_rejected():
    node = {"op": "agg", "func": "sum", "column": "defect_count"}
    for _ in range(40):
        node = {"op": "agg", "func": "mean", "input": node}
    errors = validate_expression(node, COLUMNS)
    assert any("nesting" in e for e in errors)


def test_unknown_keys_rejected():
    errors = validate_expression(
        {"op": "div", "args": [
            {"op": "agg", "func": "sum", "column": "defect_count"},
            {"op": "agg", "func": "sum", "column": "workload"},
        ], "eval": "evil"},
        COLUMNS,
    )
    assert any("unknown keys" in e for e in errors)


# ------------------------------------------------------ definition validation --

def test_validate_definition_rejects_ratio_without_policy():
    engine = MetricEngine()
    errors = engine.validate_definition(
        ratio_spec={
            "numerator": {"column": "defect_count", "aggregation": "sum"},
            "denominator": {"column": "workload", "aggregation": "sum"},
        },
        columns=COLUMNS,
    )
    assert errors


def test_validate_definition_rejects_both_specs():
    engine = MetricEngine()
    errors = engine.validate_definition(
        ratio_spec=ROS,
        count_spec={"count_kind": "row"},
        columns=COLUMNS,
    )
    assert any("exactly one" in e for e in errors)


def test_engine_execution_refuses_unvalidated_expression():
    engine = MetricEngine()
    with pytest.raises(MetricEngineError):
        engine.execute(
            dataset_a(),
            ratio_spec={"numerator": {"column": "missing", "aggregation": "sum"},
                        "denominator": {"column": "workload", "aggregation": "sum"},
                        "ratio_policy": "ratio_of_sums"},
            metric_id="x",
        )


# ---------------------------------------------------------------- determinism --

def _expected(frame, spec, group_by=None):
    return MetricEngine().execute(
        frame, ratio_spec=spec, group_by=group_by, metric_id="m"
    )


def test_same_input_same_definition_same_result():
    frame = dataset_ratio_demo()
    demo_spec = {
        "numerator": {"column": "defects", "aggregation": "sum"},
        "denominator": {"column": "workload", "aggregation": "sum"},
        "ratio_policy": "ratio_of_sums",
    }
    first = _expected(frame, demo_spec)
    second = _expected(frame.copy(), dict(demo_spec))
    assert first.iloc[0, 0] == second.iloc[0, 0] == 20.0 / 110.0


def test_engine_output_identical_through_operation_layer():
    frame = dataset_a()
    via_operation = execute_analysis_operation(
        frame, operation="metric_compute",
        parameters={"metric_id": "defect_density", "ratio_spec": ROS, "group_by": "department"},
    )
    direct = _expected(frame, ROS, group_by=["department"])
    direct = direct.rename(columns={"m": "defect_density"})
    pd.testing.assert_frame_equal(
        via_operation.reset_index(drop=True), direct.reset_index(drop=True)
    )


def test_engine_evidence_has_definition_version_and_intermediates():
    out = execute_analysis_operation(
        dataset_a(), operation="metric_compute",
        parameters={
            "metric_id": "defect_density", "ratio_spec": ROS,
            "group_by": "department", "definition_version": "1.1.0",
        },
    )
    evidence = metric_evidence_from_frame(out)
    assert evidence["definition_version"] == "1.1.0"
    assert evidence["numerator"]["values"]["dept_a"] == 12.0
    assert evidence["denominator"]["values"]["dept_a"] == 40.0
    assert evidence["expression"]["op"] == "div"
    assert evidence["status"] == "computed"


def test_engine_does_not_reimplement_filter_or_groupby_primitives():
    """The engine imports the allowlisted base primitives instead of copying them."""
    import inspect

    from langgraph_langchain.runtime import metric_engine

    source = inspect.getsource(metric_engine)
    assert "_numeric" in source and "groupby" in source
    assert "def _filter(" not in source
