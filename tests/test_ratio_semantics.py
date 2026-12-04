"""P0.3 Ratio semantics unit + product-chain tests (V1.1).

All ground truths are hand-computed (P0_GROUND_TRUTH_AND_ACCEPTANCE.md §2/§3.2).
"""
from __future__ import annotations

import math

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.integration import (
    IntelligenceClarifyOutcome,
    IntelligenceRejectOutcome,
    coerce_semantic_resolution,
    plan_with_intelligence,
)
from langgraph_langchain.runtime.analysis_operations import (
    AnalysisOperationError,
    execute_analysis_operation,
    metric_evidence_from_frame,
)
from tests.product_validation_datasets import (
    dataset_a,
    dataset_e,
    dataset_factory,
)

ROS = {
    "numerator": {"column": "defect_count", "aggregation": "sum"},
    "denominator": {"column": "workload", "aggregation": "sum"},
    "ratio_policy": "ratio_of_sums",
}
AOR = dict(ROS, ratio_policy="average_of_ratios", entity_grain="person")
ROW_AOR = dict(ROS, ratio_policy="average_of_ratios", entity_grain="__row__")


def _run(frame, spec, group_by=None, metric_id="defect_density"):
    return execute_analysis_operation(
        frame, operation="metric_compute",
        parameters={"metric_id": metric_id, "ratio_spec": spec, "group_by": group_by},
    )


# ---------------------------------------------------------------- executor --

def test_ratio_of_sums_overall_ground_truth():
    out = _run(dataset_a(), ROS)
    assert math.isclose(out.iloc[0, 0], 28.0 / 80.0, abs_tol=1e-9)
    evidence = metric_evidence_from_frame(out)
    assert evidence["numerator"]["values"] == 28.0
    assert evidence["denominator"]["values"] == 80.0
    assert evidence["ratio_policy"] == "ratio_of_sums"


def test_ratio_of_sums_grouped_ground_truth():
    out = _run(dataset_a(), ROS, group_by=["department"])
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert math.isclose(grouped["dept_a"], 12.0 / 40.0, abs_tol=1e-9)
    assert math.isclose(grouped["dept_b"], 16.0 / 40.0, abs_tol=1e-9)
    evidence = metric_evidence_from_frame(out)
    assert evidence["numerator"]["values"]["dept_a"] == 12.0
    assert evidence["denominator"]["values"]["dept_b"] == 40.0


def test_average_of_ratios_vs_ratio_of_sums_diverge():
    demo = dataset_factory("dataset_ratio_demo")()
    demo_spec = {
        "numerator": {"column": "defects", "aggregation": "sum"},
        "denominator": {"column": "workload", "aggregation": "sum"},
    }
    overall = _run(demo, dict(demo_spec, ratio_policy="ratio_of_sums"))
    per_person = _run(
        demo, dict(demo_spec, ratio_policy="average_of_ratios", entity_grain="person")
    )
    assert math.isclose(overall.iloc[0, 0], 20.0 / 110.0, abs_tol=1e-4)  # 0.1818
    assert math.isclose(per_person.iloc[0, 0], (0.1 + 1.0) / 2.0, abs_tol=1e-9)  # 0.55


def test_average_of_ratios_excludes_null_denominator_entities():
    out = _run(dataset_a(), AOR, group_by=["department"])
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert math.isclose(grouped["dept_a"], 0.95 / 3.0, abs_tol=1e-4)  # 0.3167
    assert math.isclose(grouped["dept_b"], 0.20, abs_tol=1e-9)
    evidence = metric_evidence_from_frame(out)
    assert any("excluded" in w for w in evidence["warnings"])


def test_zero_denominator_individual_excluded_with_warning():
    out = _run(dataset_e(), ROW_AOR, group_by=["department"])
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert math.isclose(grouped["dept_a"], (0.30 + 0.25) / 2.0, abs_tol=1e-4)  # 0.275
    assert math.isclose(grouped["dept_b"], 0.20, abs_tol=1e-9)
    evidence = metric_evidence_from_frame(out)
    assert len(evidence["warnings"]) == 1


def test_zero_denominator_group_undefined_policy_keeps_null():
    frame = dataset_factory("dataset_zero_den")()
    spec = dict(ROS, numerator={"column": "defects", "aggregation": "sum"},
                denominator={"column": "workload", "aggregation": "sum"})
    out = _run(frame, spec, group_by=["dept"])
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert pd.isna(grouped["X"])  # undefined, never silently 0
    assert math.isclose(grouped["Y"], 0.20, abs_tol=1e-9)
    assert any("zero denominator" in w for w in metric_evidence_from_frame(out)["warnings"])


def test_zero_denominator_group_exclude_group_policy():
    frame = dataset_factory("dataset_zero_den")()
    spec = dict(ROS, numerator={"column": "defects", "aggregation": "sum"},
                denominator={"column": "workload", "aggregation": "sum"},
                zero_denominator_policy="exclude_group")
    out = _run(frame, spec, group_by=["dept"])
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert set(grouped) == {"Y"}
    assert any("excluded" in w for w in metric_evidence_from_frame(out)["warnings"])


def test_zero_denominator_group_error_policy_raises():
    frame = dataset_factory("dataset_zero_den")()
    spec = dict(ROS, numerator={"column": "defects", "aggregation": "sum"},
                denominator={"column": "workload", "aggregation": "sum"},
                zero_denominator_policy="error")
    with pytest.raises(AnalysisOperationError):
        _run(frame, spec, group_by=["dept"])


def test_null_policy_exclude_rows_with_null_denominator():
    out = _run(dataset_a(), dict(ROS, null_policy="exclude_rows_with_null_denominator"),
               group_by=["department"])
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert math.isclose(grouped["dept_a"], 12.0 / 40.0, abs_tol=1e-9)
    assert math.isclose(grouped["dept_b"], 8.0 / 40.0, abs_tol=1e-9)  # only the 5th row
    assert any("null denominator" in w for w in metric_evidence_from_frame(out)["warnings"])


def test_parent_ratio_recomputed_from_aggregates_not_child_average():
    frame = dataset_factory("dataset_c")()
    out = _run(frame, ROS, group_by=["department", "region"])
    evidence = metric_evidence_from_frame(out)
    num = evidence["numerator"]["values"]
    den = evidence["denominator"]["values"]
    # dept_a children: east 8/30, west 4/10 — child average would be 0.3333
    dept_a_keys = sorted(str(k) for k in num if "dept_a" in str(k))
    assert len(dept_a_keys) == 2  # east and west children
    assert math.isclose(sum(num[k] for k in dept_a_keys), 12.0, abs_tol=1e-9)
    assert math.isclose(sum(den[k] for k in dept_a_keys), 40.0, abs_tol=1e-9)
    parent = sum(num[k] for k in dept_a_keys) / sum(den[k] for k in dept_a_keys)
    assert math.isclose(parent, 0.30, abs_tol=1e-9)
    child_ratios = [num[k] / den[k] for k in dept_a_keys]  # 8/30, 4/10
    child_average = sum(child_ratios) / len(child_ratios)
    assert math.isclose(child_average, 1 / 3.0, abs_tol=1e-3)
    assert not math.isclose(parent, child_average, abs_tol=1e-3)


def test_missing_numerator_column_rejected():
    with pytest.raises(AnalysisOperationError):
        _run(dataset_a(), dict(ROS, numerator={"column": "not_there", "aggregation": "sum"}))


def test_engine_never_rounds_values():
    out = _run(dataset_a(), ROS)
    value = out.iloc[0, 0]
    assert value == 28.0 / 80.0  # full float precision, display rounding only


# ------------------------------------------------- planner + product chain --

_RATIO_RESOLUTION = {
    "provider": "p0", "context_version": "v1", "question": "ratio",
    "metric_definitions": [
        {"id": "defect_density", "name": "defect_density", "display_name": "缺陷密度",
         "additivity": "non_additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "defect_count", "aggregation": "ratio",
           "ratio_spec": ROS}},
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
        resolution=coerce_semantic_resolution(resolution or _RATIO_RESOLUTION),
        profile_frame=frame,
    )


def _execute(frame, outcome):
    current = frame
    for step in outcome.general_plan.steps:
        current = execute_analysis_operation(
            current, operation=step.operation, parameters=step.parameters
        )
    return current


def test_planner_generates_metric_compute_plan():
    frame = dataset_a()
    outcome = _plan(frame, "每个部门的缺陷密度是多少")
    step = outcome.general_plan.steps[-1]
    assert step.operation == "metric_compute"
    assert step.parameters["ratio_spec"]["ratio_policy"] == "ratio_of_sums"
    assert step.parameters["group_by"] == ["department"]
    output = _execute(frame, outcome)
    grouped = dict(zip(output.iloc[:, 0], output.iloc[:, -1]))
    assert math.isclose(grouped["dept_a"], 0.30, abs_tol=1e-9)
    assert math.isclose(grouped["dept_b"], 0.40, abs_tol=1e-9)


def test_ratio_policy_ambiguity_requires_clarification():
    frame = dataset_a()
    ambiguous = {
        "provider": "p0", "context_version": "v1", "question": "ratio",
        "metric_definitions": [
            {"id": "defect_density", "name": "defect_density", "display_name": "缺陷密度",
             "additivity": "non_additive", "allowed_dimensions": ["department"],
             "execution_ref": {"column": "defect_count", "aggregation": "ratio"}},
        ],
        "dimensions": [
            {"id": "department", "display_name": "部门", "source_field": "department",
             "synonyms": ["部门"], "entity_id": "proj"},
        ],
    }
    outcome = _plan(frame, "每个部门的缺陷密度是多少", ambiguous)
    assert isinstance(outcome, IntelligenceClarifyOutcome)
    text = " ".join(outcome.questions)
    assert "ratio_policy" in text


def test_ratio_with_missing_column_rejected():
    frame = dataset_factory("dataset_f_unbound")()
    outcome = _plan(frame, "每个部门的缺陷密度是多少")
    assert isinstance(outcome, IntelligenceRejectOutcome)
    text = " ".join(outcome.reasons)
    assert "defect_count" in text


# --------------------------------------------- cross-domain (blueprint §12) --

def test_sales_domain_uses_same_engine_and_code_path():
    """Sales conversion_rate runs the SAME metric_compute/MetricEngine path as
    the R&D defect density: domain difference lives only in the contract."""
    frame = pd.DataFrame({
        "region_name": ["east", "east", "west"],
        "orders": [10.0, 5.0, 8.0],
        "visits": [100.0, 50.0, 40.0],
    })
    sales_spec = {
        "numerator": {"column": "orders", "aggregation": "sum"},
        "denominator": {"column": "visits", "aggregation": "sum"},
        "ratio_policy": "ratio_of_sums",
    }
    out = execute_analysis_operation(
        frame, operation="metric_compute",
        parameters={"metric_id": "conversion_rate", "ratio_spec": sales_spec,
                    "group_by": "region_name"},
    )
    grouped = dict(zip(out.iloc[:, 0], out.iloc[:, -1]))
    assert math.isclose(grouped["east"], 15.0 / 150.0, abs_tol=1e-9)  # 0.1
    assert math.isclose(grouped["west"], 8.0 / 40.0, abs_tol=1e-9)    # 0.2
    evidence = metric_evidence_from_frame(out)
    assert evidence["metric_id"] == "conversion_rate"
    assert evidence["ratio_policy"] == "ratio_of_sums"
