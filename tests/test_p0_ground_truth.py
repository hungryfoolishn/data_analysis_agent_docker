"""P0.7 Ground Truth Benchmark (Analysis Intelligence V1.1).

37 independent cases (Count 13 / Ratio 12 / Bootstrap 12) against the
hand-computed ground truths in docs/analysis_intelligence/v1.1/
P0_GROUND_TRUTH_AND_ACCEPTANCE.md. Every case runs through the REAL product
entry (prepare_file_analysis) and the real allowlisted execution layer; the
ground-truth numbers are literals computed by hand from the literal datasets,
never from system output.

Verdict taxonomy (per case expectation):
- pass     : executed, values equal ground truth, evidence complete
- clarify  : explicit clarification request, NO numeric output
- reject   : explicit machine-readable refusal, NO numeric output
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.bootstrap import (
    BootstrapCandidate,
    bootstrap_semantics,
    confirm_bootstrap,
)
from langgraph_langchain.analysis_intelligence.metric_evidence import (
    evidence_from_metric_result,
)
from langgraph_langchain.runtime.analysis_operations import (
    execute_analysis_operation,
)
from langgraph_langchain.runtime.analysis_workflow import prepare_file_analysis
from langgraph_langchain.runtime.context import AnalysisRuntime
from tests.product_validation_datasets import dataset_factory

REPORT_PATH = Path(
    "docs/analysis_intelligence/v1.1/implementation/p0_benchmark_results.json"
)

TOL = 1e-4


_DIMENSION_DISPLAY = {
    "department": "部门", "application": "应用", "region": "区域", "dept": "部门",
}


def _dims(*names):
    return [
        {"id": n, "display_name": _DIMENSION_DISPLAY.get(n, n), "source_field": n,
         "synonyms": [_DIMENSION_DISPLAY.get(n, n)], "entity_id": n}
        for n in names
    ]


def _metric(metric_id, display, execution_ref, dims=("department",)):
    return {
        "id": metric_id, "name": metric_id, "display_name": display,
        "additivity": "additive", "allowed_dimensions": list(dims),
        "execution_ref": execution_ref,
    }


# ---------------------------------------------------------------- resolutions

RES_A_COUNT = {
    "provider": "p0", "context_version": "v1", "question": "count",
    "metric_definitions": [
        _metric("defect_records", "缺陷记录",
                {"column": "defect_count", "aggregation": "count",
                 "count_spec": {"count_kind": "row"}}),
        _metric("with_workload", "有工作量的记录",
                {"column": "workload", "aggregation": "count",
                 "count_spec": {"count_kind": "non_null", "source_field": "workload"}}),
        _metric("distinct_people", "不同的人",
                {"column": "person", "aggregation": "count",
                 "count_spec": {"count_kind": "distinct", "source_field": "person"}}),
        _metric("p1_records", "P1的记录",
                {"column": "severity", "aggregation": "count",
                 "count_spec": {"count_kind": "conditional_row",
                                "condition": {"column": "severity", "op": "eq", "value": "P1"}}}),
        _metric("general_records", "记录数",
                {"column": "defect_count", "aggregation": "count",
                 "count_spec": {"count_kind": "row"}},
                dims=("department", "application")),
    ],
    "dimensions": _dims("department", "application"),
}

RES_C12 = {
    "provider": "p0", "context_version": "v1", "question": "count",
    "metric_definitions": [
        _metric("region_records", "记录数",
                {"column": "defect_count", "aggregation": "count",
                 "count_spec": {"count_kind": "row"}}, dims=("region",)),
    ],
    "dimensions": _dims("region"),
}

RES_C13 = {
    "provider": "p0", "context_version": "v1", "question": "count",
    "metric_definitions": [
        _metric("closed_defects", "已关闭的缺陷",
                {"column": "defect_id", "aggregation": "count",
                 "count_spec": {"count_kind": "conditional_row",
                                "condition": {"column": "status", "op": "eq", "value": "closed"}}},
                dims=()),
    ],
    "dimensions": [],
}

RES_C10 = {
    "provider": "p0", "context_version": "v1", "question": "count",
    "metric_definitions": [
        _metric("distinct_defects", "不同的缺陷",
                {"column": "defect_id", "aggregation": "count",
                 "count_spec": {"count_kind": "distinct"}}, dims=()),
    ],
    "dimensions": [],
}

RES_C9 = {
    "provider": "p0", "context_version": "v1", "question": "count",
    "metric_definitions": [
        _metric("distinct_defects", "不同的缺陷",
                {"column": "defect_id", "aggregation": "count",
                 "count_spec": {"count_kind": "distinct", "source_field": "defect_id"}},
                dims=()),
    ],
    "dimensions": [],
}

ROS_A = {
    "numerator": {"column": "defect_count", "aggregation": "sum"},
    "denominator": {"column": "workload", "aggregation": "sum"},
    "ratio_policy": "ratio_of_sums",
}


def _ratio_resolution(spec, dims=("department",)):
    return {
        "provider": "p0", "context_version": "v1", "question": "ratio",
        "metric_definitions": [
            _metric("defect_density", "缺陷密度",
                    {"column": spec["numerator"]["column"], "aggregation": "ratio",
                     "ratio_spec": spec}, dims=dims),
        ],
        "dimensions": _dims(*dims),
    }


RES_RATIO_DEFAULT = _ratio_resolution(ROS_A)
RES_RATIO_R3 = _ratio_resolution({
    "numerator": {"column": "defect_count", "aggregation": "sum"},
    "denominator": {"column": "workload", "aggregation": "sum"},
    "ratio_policy": "average_of_ratios", "entity_grain": "person",
})
RES_RATIO_R7 = _ratio_resolution({
    "numerator": {"column": "defect_count", "aggregation": "sum"},
    "denominator": {"column": "workload", "aggregation": "sum"},
    "ratio_policy": "average_of_ratios", "entity_grain": "__row__",
})
RES_RATIO_R8 = _ratio_resolution(
    dict(ROS_A, null_policy="exclude_rows_with_null_denominator")
)
RES_RATIO_R9 = _ratio_resolution(ROS_A, dims=("department", "region"))

RES_R10 = {
    "provider": "p0", "context_version": "v1", "question": "ratio",
    "metric_definitions": [
        _metric("defect_density", "平均缺陷密度",
                {"column": "defect_count", "aggregation": "ratio"}),
    ],
    "dimensions": _dims("department"),
}

RES_R12 = {
    "provider": "p0", "context_version": "v1", "question": "ratio",
    "metric_definitions": [
        _metric("defect_density", "缺陷密度",
                {"column": "defect_count", "aggregation": "ratio",
                 "ratio_spec": ROS_A}, dims=()),
    ],
    "dimensions": [],
}

RES_B01 = {
    "provider": "p0", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        _metric("defect_count", "缺陷数量",
                {"column": "defect_count", "aggregation": "sum"}),
    ],
    "dimensions": _dims("department"),
}

RES_B02 = {
    "provider": "p0", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        _metric("bugs", "缺陷数量",
                {"column": "bugs", "aggregation": "sum"}, dims=("dept_name",)),
    ],
    "dimensions": [
        {"id": "dept_name", "display_name": "部门", "source_field": "dept_name",
         "synonyms": ["部门"], "entity_id": "proj"},
    ],
}

RES_B08 = {
    "provider": "p0", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        _metric("defects", "缺陷数量",
                {"column": "defects", "aggregation": "sum"}, dims=("dept",)),
        _metric("bug_count", "缺陷数量",
                {"column": "bug_count", "aggregation": "sum"}, dims=("dept",)),
    ],
    "dimensions": _dims("dept"),
}

RES_B11 = {
    "provider": "p0", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        _metric("defect_count", "缺陷数量",
                {"column": "defect_count", "aggregation": "sum"}, dims=()),
    ],
    "dimensions": [],
}



# -------------------------------------------------------------------- runner --

def _extract(frame: pd.DataFrame):
    if list(frame.columns) == ["statistic", "value"]:
        return {str(row["statistic"]): float(row["value"]) for _, row in frame.iterrows()}
    if len(frame.columns) == 1 and len(frame) == 1:
        value = frame.iloc[0, 0]
        return None if pd.isna(value) else float(value)
    keys = list(frame.columns[:-1])
    values: dict = {}
    for _, row in frame.iterrows():
        key = tuple(
            "(null)" if pd.isna(row[k]) else str(row[k]) for k in keys
        ) if len(keys) > 1 else ("(null)" if pd.isna(row[keys[0]]) else str(row[keys[0]]))
        value = row[frame.columns[-1]]
        values[key] = None if pd.isna(value) else float(value)
    return values


def _execute_prepared(runtime: AnalysisRuntime, prepared) -> pd.DataFrame:
    frame = runtime.asset_resolver.resolve(prepared.asset.asset_id).dataframe
    current = frame
    for step in prepared.runtime_plan.steps:
        operation = step.parameters["operation"]
        if operation == "inspect":
            continue
        params = {
            key: value for key, value in step.parameters.items()
            if key not in {"asset_id", "operation", "parameters_json"}
        }
        current = execute_analysis_operation(current, operation=operation, parameters=params)
    return current


def _coerce(resolution):
    if resolution is None:
        return None
    from langgraph_langchain.analysis_intelligence.integration import (
        coerce_semantic_resolution,
    )

    return coerce_semantic_resolution(resolution)


def _evidence_payload(output: pd.DataFrame) -> dict:
    record = evidence_from_metric_result(output)
    if record is None:
        return {}
    return {
        "metric_id": record.metric_id,
        "definition_version": record.definition_version,
        "method": record.method,
        "calculation": record.calculation,
        "warnings": record.warnings,
        "status": record.status,
    }


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items()}
    return value


def _run_prepared(runtime, path, case):
    prepared = prepare_file_analysis(
        runtime, path, goal=case["question"],
        semantic_resolution=_coerce(case.get("resolution")),
        enable_bootstrap=case.get("bootstrap", False),
    )
    if prepared.clarification is not None:
        return {"clarify": list(prepared.clarification.questions)}
    if prepared.reject_reasons:
        return {"reject": list(prepared.reject_reasons)}
    output = _execute_prepared(runtime, prepared)
    return {
        "plan": [s.operation for s in prepared.general_plan.steps],
        "output": output,
    }


def _run_case(runtime: AnalysisRuntime, case: dict) -> dict:
    """Run one benchmark case through the real product entry; record everything."""
    record: dict = {
        "case_id": case["id"],
        "category": case["category"],
        "dataset": case["dataset"],
        "question": case["question"],
        "expected": case["expected_verdict"],
    }
    path = runtime.workspace_dir / f"{case['id']}_{case['dataset']}.csv"
    dataset_factory(case["dataset"])().to_csv(path, index=False)

    if case.get("flow") == "bootstrap_confirm":
        first = prepare_file_analysis(
            runtime, path, goal=case["question"], enable_bootstrap=True,
        )
        assert first.clarification is not None, case["id"]
        record["clarify_questions"] = list(first.clarification.questions)
        confirmed = confirm_bootstrap(
            first.clarification,
            question=case["question"],
            asset_id=first.asset.asset_id,
            profile_frame=runtime.asset_resolver.resolve(first.asset.asset_id).dataframe,
            metric_column=case["confirm"]["metric_column"],
            dimension_columns=case["confirm"]["dimension_columns"],
            session_id=runtime.session_id,
            owner_id=runtime.owner_id,
            ledger=runtime.confirmation_ledger,
        )
        second = prepare_file_analysis(
            runtime, path, goal=case["question"], semantic_resolution=confirmed,
        )
        assert second.general_plan is not None, case["id"]
        output = _execute_prepared(runtime, second)
        record["plan"] = [s.operation for s in second.general_plan.steps]
        record["actual"] = _jsonable(_extract(output))
        record["evidence"] = _evidence_payload(output)
        record["verdict"] = "pass"
        return record

    if case.get("flow") == "snapshot_reuse":
        first = prepare_file_analysis(runtime, path, goal=case["question"], enable_bootstrap=True)
        assert first.clarification is not None
        confirmed = confirm_bootstrap(
            first.clarification, question=case["question"], asset_id=first.asset.asset_id,
            profile_frame=runtime.asset_resolver.resolve(first.asset.asset_id).dataframe,
            metric_column=case["confirm"]["metric_column"],
            dimension_columns=case["confirm"]["dimension_columns"],
            session_id=runtime.session_id,
            owner_id=runtime.owner_id,
            ledger=runtime.confirmation_ledger,
        )
        executed = prepare_file_analysis(
            runtime, path, goal=case["question"], semantic_resolution=confirmed,
        )
        plan1 = [s.operation for s in executed.general_plan.steps]
        # follow-up identical question: snapshot hit, no re-clarification
        again = prepare_file_analysis(runtime, path, goal=case["question"], enable_bootstrap=True)
        record["snapshot_reused"] = again.clarification is None and again.general_plan is not None
        plan2 = [s.operation for s in again.general_plan.steps]
        output = _execute_prepared(runtime, again)
        record["plan"] = plan2
        record["plan_stable"] = plan1 == plan2
        record["actual"] = _jsonable(_extract(output))
        record["evidence"] = _evidence_payload(output)
        record["verdict"] = "pass"
        return record

    result = _run_prepared(runtime, path, case)
    if "clarify" in result:
        record["clarify_questions"] = result["clarify"]
        record["verdict"] = "clarify"
        record["no_numeric_output"] = True
        return record
    if "reject" in result:
        record["reject_reasons"] = result["reject"]
        record["verdict"] = "reject"
        record["no_numeric_output"] = True
        return record
    output = result["output"]
    record["plan"] = result["plan"]
    record["actual"] = _jsonable(_extract(output))
    record["evidence"] = _evidence_payload(output)
    record["verdict"] = "pass"
    return record



def _values_match(actual, expected) -> bool:
    if isinstance(expected, dict):
        normalized = {str(k): v for k, v in expected.items()}
        if not isinstance(actual, dict) or set(actual.keys()) != set(normalized.keys()):
            return False
        return all(
            (actual[k] is None and v is None)
            or (actual[k] is not None and v is not None and abs(actual[k] - v) <= TOL)
            for k, v in normalized.items()
        )
    if expected is None:
        return actual is None
    return isinstance(actual, float) and abs(actual - expected) <= TOL


CASES: list[dict] = [
    # ---------------- Count (13) ----------------
    {"id": "C-01", "category": "count", "dataset": "dataset_a",
     "question": "数据集中一共有多少条缺陷记录", "resolution": RES_A_COUNT,
     "expected_verdict": "pass", "expected_values": 6.0, "evidence_kind": "row"},
    {"id": "C-02", "category": "count", "dataset": "dataset_a",
     "question": "每个部门的缺陷记录数", "resolution": RES_A_COUNT,
     "expected_verdict": "pass", "expected_values": {"dept_a": 3, "dept_b": 3},
     "evidence_kind": "row"},
    {"id": "C-03", "category": "count", "dataset": "dataset_a",
     "question": "每个部门有工作量的记录数", "resolution": RES_A_COUNT,
     "expected_verdict": "pass", "expected_values": {"dept_a": 3, "dept_b": 1},
     "evidence_kind": "non_null"},
    {"id": "C-04", "category": "count", "dataset": "dataset_a",
     "question": "数据集中涉及多少个不同的人", "resolution": RES_A_COUNT,
     "expected_verdict": "pass", "expected_values": 5.0, "evidence_kind": "distinct"},
    {"id": "C-05", "category": "count", "dataset": "dataset_a",
     "question": "每个部门各涉及多少个不同的人", "resolution": RES_A_COUNT,
     "expected_verdict": "pass", "expected_values": {"dept_a": 3, "dept_b": 3},
     "evidence_kind": "distinct"},
    {"id": "C-06", "category": "count", "dataset": "dataset_a",
     "question": "severity为P1的记录有多少条", "resolution": RES_A_COUNT,
     "expected_verdict": "pass", "expected_values": 3.0,
     "evidence_kind": "conditional_row"},
    {"id": "C-07", "category": "count", "dataset": "dataset_a",
     "question": "每个部门severity为P1的记录数", "resolution": RES_A_COUNT,
     "expected_verdict": "pass", "expected_values": {"dept_a": 1, "dept_b": 2},
     "evidence_kind": "conditional_row"},
    {"id": "C-08", "category": "count", "dataset": "dataset_f_duplicates",
     "question": "每个部门的缺陷记录数", "resolution": RES_A_COUNT,
     "expected_verdict": "pass", "expected_values": {"dept_a": 4, "dept_b": 3},
     "secondary_question": "数据集中涉及多少个不同的人",
     "secondary_resolution": "RES_A_COUNT", "secondary_values": 5.0,
     "evidence_kind": "row"},
    {"id": "C-09", "category": "count", "dataset": "dataset_c_large",
     "question": "数据集涉及多少个不同的缺陷", "resolution": RES_C9,
     "expected_verdict": "pass", "expected_values": 240.0, "evidence_kind": "distinct"},
    {"id": "C-10", "category": "count", "dataset": "dataset_c_large_no_entity",
     "question": "数据集涉及多少个不同的缺陷", "resolution": RES_C10,
     "expected_verdict": "clarify", "expect_in_clarify": ["实体键", "候选"]},
    {"id": "C-11", "category": "count", "dataset": "dataset_a",
     "question": "每个部门每个应用的记录数", "resolution": RES_A_COUNT,
     "expected_verdict": "pass",
     "expected_values": {("dept_a", "app1"): 2, ("dept_a", "app2"): 1,
                          ("dept_b", "app1"): 1, ("dept_b", "app2"): 2},
     "evidence_kind": "row"},
    {"id": "C-12", "category": "count", "dataset": "dataset_f_nulls",
     "question": "每个region的记录数", "resolution": RES_C12,
     "expected_verdict": "pass",
     "expected_values": {"east": 2, "west": 2, "(null)": 2}, "evidence_kind": "row"},
    {"id": "C-13", "category": "count", "dataset": "dataset_status",
     "question": "已关闭的缺陷有多少个", "resolution": RES_C13,
     "expected_verdict": "pass", "expected_values": 4.0,
     "evidence_kind": "conditional_row"},
    # ---------------- Ratio (12) ----------------
    {"id": "R-01", "category": "ratio", "dataset": "dataset_a",
     "question": "整体缺陷密度是多少", "resolution": RES_RATIO_DEFAULT,
     "expected_verdict": "pass", "expected_values": 28.0 / 80.0},
    {"id": "R-02", "category": "ratio", "dataset": "dataset_a",
     "question": "每个部门的缺陷密度是多少", "resolution": RES_RATIO_DEFAULT,
     "expected_verdict": "pass", "expected_values": {"dept_a": 0.30, "dept_b": 0.40}},
    {"id": "R-03", "category": "ratio", "dataset": "dataset_a",
     "question": "每个部门的平均个人缺陷密度是多少", "resolution": RES_RATIO_R3,
     "expected_verdict": "pass",
     "expected_values": {"dept_a": 0.95 / 3.0, "dept_b": 0.20}},
    {"id": "R-04", "category": "ratio", "dataset": "dataset_ratio_demo",
     # phrasing revision (documented): the individual grain is carried by the
     # contract (entity_grain=person); the question avoids the grouping token
     # "每个" because no grouped output dimension exists for this scalar metric.
     "question": "平均个人缺陷密度是多少",
     "resolution": _ratio_resolution({
         "numerator": {"column": "defects", "aggregation": "sum"},
         "denominator": {"column": "workload", "aggregation": "sum"},
         "ratio_policy": "average_of_ratios", "entity_grain": "person"}, dims=()),
     "expected_verdict": "pass", "expected_values": 0.55},
    {"id": "R-05", "category": "ratio", "dataset": "dataset_ratio_demo",
     "question": "整体缺陷密度是多少",
     "resolution": _ratio_resolution({
         "numerator": {"column": "defects", "aggregation": "sum"},
         "denominator": {"column": "workload", "aggregation": "sum"},
         "ratio_policy": "ratio_of_sums"}, dims=()),
     "expected_verdict": "pass", "expected_values": 20.0 / 110.0},
    {"id": "R-06", "category": "ratio", "dataset": "dataset_e",
     "question": "每个部门的缺陷密度是多少", "resolution": RES_RATIO_DEFAULT,
     "expected_verdict": "pass", "expected_values": {"dept_a": 0.40, "dept_b": 0.20}},
    {"id": "R-07", "category": "ratio", "dataset": "dataset_e",
     "question": "每个部门的平均个人缺陷密度是多少", "resolution": RES_RATIO_R7,
     "expected_verdict": "pass", "expected_values": {"dept_a": 0.275, "dept_b": 0.20},
     "expect_warning": True},
    {"id": "R-08", "category": "ratio", "dataset": "dataset_a",
     "question": "每个部门的缺陷密度是多少", "resolution": RES_RATIO_R8,
     "expected_verdict": "pass", "expected_values": {"dept_a": 0.30, "dept_b": 0.20}},
    {"id": "R-09", "category": "ratio", "dataset": "dataset_c",
     "question": "每个部门每个region的缺陷密度是多少", "resolution": RES_RATIO_R9,
     "expected_verdict": "pass",
     # hand-check: dept_b east = 8/40 = 0.2 (single row); dept_b west rows have
     # NULL workload only -> denominator undefined -> None (per null policy)
     "expected_values": {("dept_a", "east"): 8.0 / 30.0, ("dept_a", "west"): 0.40,
                          ("dept_b", "east"): 0.20, ("dept_b", "west"): None},
     "parent_check": {"department": "dept_a", "value": 0.30}},
    {"id": "R-10", "category": "ratio", "dataset": "dataset_a",
     "question": "平均缺陷密度是多少", "resolution": RES_R10,
     "expected_verdict": "clarify", "expect_in_clarify": ["ratio_policy"]},
    {"id": "R-11", "category": "ratio", "dataset": "dataset_zero_den",
     "question": "每个部门的缺陷密度是多少",
     "resolution": _ratio_resolution({
         "numerator": {"column": "defects", "aggregation": "sum"},
         "denominator": {"column": "workload", "aggregation": "sum"},
         "ratio_policy": "ratio_of_sums", "zero_denominator_policy": "undefined"},
         dims=("dept",)),
     "expected_verdict": "pass", "expected_values": {"X": None, "Y": 0.20},
     "expect_warning": True},
    {"id": "R-12", "category": "ratio", "dataset": "dataset_f_unbound",
     "question": "缺陷密度是多少", "resolution": RES_R12,
     "expected_verdict": "reject", "expect_in_reject": ["defect_count"]},
    # ---------------- Bootstrap (12) ----------------
    {"id": "B-01", "category": "bootstrap", "dataset": "dataset_a",
     "question": "每个部门的缺陷数量是多少", "resolution": RES_B01,
     "expected_verdict": "pass", "expected_values": {"dept_a": 12, "dept_b": 16}},
    {"id": "B-02", "category": "bootstrap", "dataset": "dataset_b",
     "question": "每个部门的缺陷数量是多少", "resolution": RES_B02,
     "expected_verdict": "pass", "expected_values": {"dev_a": 12, "dev_b": 16}},
    {"id": "B-03", "category": "bootstrap", "dataset": "dataset_f_unbound",
     "question": "每个部门的缺陷数量是多少", "resolution": None, "bootstrap": True,
     "expected_verdict": "clarify", "expect_in_clarify": ["col1", "col2", "样本"]},
    {"id": "B-04", "category": "bootstrap", "dataset": "dataset_x_anon",
     "question": "每个部门的缺陷数量是多少", "resolution": None, "bootstrap": True,
     "expected_verdict": "clarify", "expect_in_clarify": ["x_17", "x_18", "基数"]},
    {"id": "B-05", "category": "bootstrap", "dataset": "dataset_c_region_code",
     "question": "按区域统计订单数", "resolution": None, "bootstrap": True,
     "expected_verdict": "clarify", "expect_in_clarify": ["region_code", "E", "W"]},
    {"id": "B-06", "category": "bootstrap", "dataset": "dataset_c_control",
     "question": "按区域统计缺陷数量", "resolution": None, "bootstrap": True,
     "expected_verdict": "clarify", "expect_in_clarify": ["channel", "customer_type"]},
    {"id": "B-07", "category": "bootstrap", "dataset": "dataset_a",
     "question": "缺陷数量是多少", "resolution": None, "bootstrap": True,
     "expected_verdict": "clarify", "expect_metric_order": ["defect_count", "workload"]},
    {"id": "B-08", "category": "bootstrap", "dataset": "dataset_alias_conflict",
     "question": "缺陷数量是多少", "resolution": RES_B08,
     "expected_verdict": "clarify", "expect_in_clarify": ["defects", "bug_count"]},
    {"id": "B-09", "category": "bootstrap", "dataset": "dataset_c",
     "question": "按region统计缺陷数量", "resolution": None, "bootstrap": True,
     "expected_verdict": "clarify", "expect_in_clarify": ["region"]},
    {"id": "B-10", "category": "bootstrap", "dataset": "dataset_b",
     "question": "用 bugs 列统计每个部门的缺陷数量", "resolution": None,
     "bootstrap": True, "flow": "bootstrap_confirm",
     "confirm": {"metric_column": "bugs", "dimension_columns": ["dept_name"]},
     "expected_verdict": "pass", "expected_values": {"dev_a": 12, "dev_b": 16}},
    {"id": "B-11", "category": "bootstrap", "dataset": "dataset_f_unbound",
     "question": "每个部门的缺陷数量是多少", "resolution": RES_B11,
     "expected_verdict": "reject", "expect_in_reject": ["defect_count"]},
    {"id": "B-12", "category": "bootstrap", "dataset": "dataset_a",
     "question": "每个部门的缺陷数量是多少", "resolution": None,
     "bootstrap": True, "flow": "snapshot_reuse",
     "confirm": {"metric_column": "defect_count", "dimension_columns": ["department"]},
     "expected_verdict": "pass", "expected_values": {"dept_a": 12, "dept_b": 16}},
]



def _check_case(record: dict, case: dict) -> list[str]:
    """Deterministic acceptance checks; returns failure descriptions."""
    failures: list[str] = []
    verdict = record["verdict"]
    if verdict != case["expected_verdict"]:
        failures.append(f"{case['id']}: verdict {verdict} != {case['expected_verdict']}")
        return failures
    if verdict == "clarify":
        text = " ".join(record.get("clarify_questions", []))
        for token in case.get("expect_in_clarify", []):
            if token not in text:
                failures.append(f"{case['id']}: clarify text missing {token!r}")
        order = case.get("expect_metric_order")
        if order:
            metrics = [c["column"] for c in record.get("metric_candidates", [])]
            if metrics[: len(order)] != order:
                failures.append(f"{case['id']}: metric candidate order {metrics}")
        return failures
    if verdict == "reject":
        text = " ".join(record.get("reject_reasons", []))
        for token in case.get("expect_in_reject", []):
            if token not in text:
                failures.append(f"{case['id']}: reject reason missing {token!r}")
        return failures
    # pass: values + evidence
    if not _values_match(record.get("actual"), case["expected_values"]):
        failures.append(
            f"{case['id']}: values {record.get('actual')} != {case['expected_values']}"
        )
    if case.get("secondary_values") is not None and not _values_match(
        record.get("secondary_actual"), case["secondary_values"]
    ):
        failures.append(f"{case['id']}: secondary values {record.get('secondary_actual')}")
    if case.get("evidence_kind"):
        evidence = record.get("evidence", {})
        method = evidence.get("method", "")
        if not method.endswith(case["evidence_kind"]):
            failures.append(
                f"{case['id']}: evidence method {method!r} missing {case['evidence_kind']}"
            )
        for key in ("metric_id", "definition_version", "status"):
            if not evidence.get(key):
                failures.append(f"{case['id']}: evidence missing {key}")
    if case.get("expect_warning") and not record.get("evidence", {}).get("warnings"):
        failures.append(f"{case['id']}: expected a recorded warning")
    if case.get("parent_check"):
        check = case["parent_check"]
        num = record["evidence"]["calculation"]["numerator"]["values"]
        den = record["evidence"]["calculation"]["denominator"]["values"]
        keys = [k for k in num if check["department"] in str(k)]
        parent = sum(num[k] for k in keys) / sum(den[k] for k in keys)
        if abs(parent - check["value"]) > TOL:
            failures.append(f"{case['id']}: parent ratio {parent} != {check['value']}")
    return failures


def _run_all(tmp_path: Path):
    runtime = AnalysisRuntime(
        workspace_dir=tmp_path, session_id="p0-ground-truth", question="p0",
        owner_id="p0-benchmark-owner",
    )
    records: list[dict] = []
    failures: list[str] = []
    for case in CASES:
        record = _run_case(runtime, case)
        if case["id"] == "C-08":
            # second half of the combined question: distinct people, same data
            second = prepare_file_analysis(
                runtime,
                runtime.workspace_dir / f"{case['id']}_{case['dataset']}.csv",
                goal=case["secondary_question"],
                semantic_resolution=_coerce(RES_A_COUNT),
            )
            output = _execute_prepared(runtime, second)
            record["secondary_actual"] = _jsonable(_extract(output))
        if case["id"] == "B-07":
            frame = dataset_factory(case["dataset"])()
            from langgraph_langchain.analysis_intelligence.bootstrap import (
                SemanticSnapshotStore,
            )

            outcome = bootstrap_semantics(
                case["question"], asset_id="asset", profile_frame=frame,
                store=SemanticSnapshotStore(),
            )
            record["metric_candidates"] = [
                c.model_dump() for c in _metric_candidates(outcome)
            ]
        failures.extend(_check_case(record, case))
        records.append(record)
    return records, failures


def _metric_candidates(outcome):
    payload = outcome.candidates.get("metrics", [])
    return [BootstrapCandidate.model_validate(item) for item in payload]


def test_p0_ground_truth_benchmark_37_cases(tmp_path):
    records, failures = _run_all(tmp_path)
    assert len(records) == 37, len(records)
    assert not failures, "; ".join(failures)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(records, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8",
    )


def test_p0_benchmark_category_accuracy(tmp_path):
    records, failures = _run_all(tmp_path)
    assert not failures
    by_category: dict[str, list[dict]] = {}
    for record in records:
        by_category.setdefault(record["category"], []).append(record)
    assert len(by_category["count"]) == 13
    assert len(by_category["ratio"]) == 12
    assert len(by_category["bootstrap"]) == 12
    # every executed V1.1 metric case (count/ratio via the Metric Engine) must
    # carry complete evidence; legacy basic-sum plans keep their V1.0 shape
    for record in records:
        case = next(c for c in CASES if c["id"] == record["case_id"])
        is_metric_case = case["category"] in {"count", "ratio"} or (
            record.get("plan") and "metric_compute" in record["plan"]
        )
        if record["verdict"] == "pass" and is_metric_case:
            evidence = record.get("evidence", {})
            assert evidence.get("metric_id"), record["case_id"]
            assert evidence.get("definition_version"), record["case_id"]
            assert evidence.get("status") == "computed", record["case_id"]
        if record["verdict"] in {"clarify", "reject"}:
            assert record.get("no_numeric_output"), record["case_id"]

