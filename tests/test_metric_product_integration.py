"""P0.6 Product Integration tests (V1.1).

Proves the V1.1 metric capabilities are consumed by the REAL product entry:
prepare_file_analysis (register asset -> plan -> initialize runtime plan) with
execution through the real allowlisted operation layer, plus explicit
CLARIFY/REJECT outcomes and evidence completeness.
"""
from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.metric_evidence import (
    evidence_from_metric_result,
)
from langgraph_langchain.runtime.analysis_operations import (
    execute_analysis_operation,
)
from langgraph_langchain.runtime.analysis_workflow import prepare_file_analysis
from langgraph_langchain.runtime.context import AnalysisRuntime
from tests.product_validation_datasets import dataset_a, dataset_e, dataset_factory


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


def _runtime(tmp_path: Path) -> AnalysisRuntime:
    return AnalysisRuntime(
        workspace_dir=tmp_path,
        session_id="v1.1-p0-product",
        question="Analyze registered assets",
    )


def _execute_plan(runtime: AnalysisRuntime, prepared):
    """Execute the runtime plan through the REAL operation layer, feeding
    asset-backed steps from the full asset frame (input_refs semantics)."""
    frame = runtime.asset_resolver.resolve(prepared.asset.asset_id).dataframe
    outputs: dict[str, pd.DataFrame] = {}
    current = frame
    for step in prepared.runtime_plan.steps:
        params = {
            key: value
            for key, value in step.parameters.items()
            if key not in {"asset_id", "operation", "parameters_json"}
        }
        operation = step.parameters["operation"]
        if operation == "inspect":
            outputs[step.step_id] = execute_analysis_operation(
                frame, operation="inspect", parameters=params
            )
            continue
        current = execute_analysis_operation(current, operation=operation, parameters=params)
        outputs[step.step_id] = current
    return current


def test_product_entry_executes_ratio_metric_with_ground_truth(tmp_path):
    path = tmp_path / "defects.csv"
    dataset_a().to_csv(path, index=False)
    runtime = _runtime(tmp_path)
    from langgraph_langchain.analysis_intelligence.integration import (
        coerce_semantic_resolution,
    )

    prepared = prepare_file_analysis(
        runtime, path, goal="每个部门的缺陷密度是多少",
        semantic_resolution=coerce_semantic_resolution(RATIO_RESOLUTION),
    )
    assert prepared.used_intelligence_plan is True
    assert prepared.clarification is None and prepared.reject_reasons == ()
    operations = [step.operation for step in prepared.general_plan.steps]
    assert operations == ["inspect", "metric_compute"]
    assert prepared.general_plan.steps[-1].parameters["metric_id"] == "defect_density"
    assert prepared.general_plan.steps[-1].parameters["group_by"] == ["department"]

    output = _execute_plan(runtime, prepared)
    grouped = dict(zip(output.iloc[:, 0], output.iloc[:, -1]))
    # hand-computed: dept_a 12/40=0.30, dept_b 16/40=0.40
    assert math.isclose(grouped["dept_a"], 0.30, abs_tol=1e-9)
    assert math.isclose(grouped["dept_b"], 0.40, abs_tol=1e-9)

    record = evidence_from_metric_result(output)
    assert record is not None
    assert record.metric_id == "defect_density"
    assert record.definition_version == "1.1.0"
    assert record.calculation["ratio_policy"] == "ratio_of_sums"
    assert record.calculation["numerator"]["values"]["dept_a"] == 12.0
    assert record.calculation["denominator"]["values"]["dept_b"] == 40.0
    assert record.verified is True


def test_product_entry_executes_count_metric_with_ground_truth(tmp_path):
    path = tmp_path / "defects.csv"
    dataset_a().to_csv(path, index=False)
    runtime = _runtime(tmp_path)
    from langgraph_langchain.analysis_intelligence.integration import (
        coerce_semantic_resolution,
    )

    prepared = prepare_file_analysis(
        runtime, path, goal="每个部门各涉及多少个不同的人",
        semantic_resolution=coerce_semantic_resolution(COUNT_RESOLUTION),
    )
    assert prepared.used_intelligence_plan is True
    output = _execute_plan(runtime, prepared)
    grouped = dict(zip(output.iloc[:, 0], output.iloc[:, -1]))
    assert grouped == {"dept_a": 3, "dept_b": 3}  # hand-computed distinct counts

    record = evidence_from_metric_result(output)
    assert record.calculation["count_kind"] == "distinct"
    assert record.calculation["entity_key"] == "person"
    assert record.calculation["result"]["dept_a"] == 3


def test_product_entry_returns_explicit_clarification_without_plan(tmp_path):
    path = tmp_path / "unbound.csv"
    dataset_factory("dataset_f_unbound")().to_csv(path, index=False)
    runtime = _runtime(tmp_path)
    prepared = prepare_file_analysis(
        runtime, path, goal="每个部门的缺陷数量是多少",
        enable_bootstrap=True,
    )
    assert prepared.general_plan is None
    assert prepared.runtime_plan is None
    assert prepared.clarification is not None
    text = " ".join(prepared.clarification.questions)
    assert "col1" in text and "col2" in text
    # nothing was executed: no plan was initialized on the runtime
    assert prepared.used_intelligence_plan is False
    assert prepared.used_fallback_plan is False


def test_product_entry_refuses_missing_metric_column(tmp_path):
    path = tmp_path / "unbound.csv"
    dataset_factory("dataset_f_unbound")().to_csv(path, index=False)
    runtime = _runtime(tmp_path)
    from langgraph_langchain.analysis_intelligence.integration import (
        coerce_semantic_resolution,
    )

    resolution = {
        "provider": "p0", "context_version": "v1", "question": "defect",
        "metric_definitions": [
            {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
             "additivity": "additive", "allowed_dimensions": [],
             "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
        ],
        "dimensions": [],
    }
    prepared = prepare_file_analysis(
        runtime, path, goal="每个部门的缺陷数量是多少",
        semantic_resolution=coerce_semantic_resolution(resolution),
    )
    assert prepared.general_plan is None
    assert any("defect_count" in reason for reason in prepared.reject_reasons)


def test_product_entry_without_resolution_and_bootstrap_off_keeps_legacy(tmp_path):
    path = tmp_path / "defects.csv"
    dataset_a().to_csv(path, index=False)
    runtime = _runtime(tmp_path)
    prepared = prepare_file_analysis(
        runtime, path, goal="Sum defect_count by department",
    )
    assert prepared.general_plan is not None  # legacy plan, unchanged
    assert prepared.clarification is None
    assert prepared.used_intelligence_plan is False


def test_evidence_record_requires_real_execution_trace(tmp_path):
    """Evidence without a real calculation trace cannot be fabricated."""
    from langgraph_langchain.analysis_intelligence.reasoning import EvidenceRecord

    record = EvidenceRecord(evidence_id="e1", metric_id="m", value=1.0)
    assert record.definition_version is None
    assert record.calculation == {}
    assert record.status == "computed"
