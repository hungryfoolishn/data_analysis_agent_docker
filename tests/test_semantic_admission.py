"""R0-C acceptance tests: Unified Semantic Admission Gate (C01-C18).

Also covers the DB boundary (C15-C17) and legacy fallback safety (C09-C13).
"""
from __future__ import annotations

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.integration import (
    IntelligenceClarifyOutcome,
    IntelligenceRejectOutcome,
    IntelligenceUnsupportedOutcome,
    coerce_semantic_resolution,
    plan_with_intelligence,
)
from langgraph_langchain.runtime.analysis_workflow import prepare_file_analysis
from langgraph_langchain.runtime.context import AnalysisRuntime
from langgraph_langchain.runtime.sqlite_workflow import SqliteGoalUnsupportedError
from tests.product_validation_datasets import (
    dataset_a,
    dataset_factory,
    dataset_f_unbound,
    resolution_factory,
)

SUM_RESOLUTION = resolution_factory("A")
PRINCIPAL = {"owner_id": "owner-1", "session_id": "s1"}


def _plan(frame, question, resolution=None, bootstrap=False, principal=None):
    return plan_with_intelligence(
        question,
        asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=coerce_semantic_resolution(resolution) if resolution else None,
        profile_frame=frame,
        bootstrap=bootstrap,
        principal=principal or PRINCIPAL,
    )


# C01: valid declared definition -> plan (admission allow inside outcome)
def test_c01_valid_definition_allowed(tmp_path):
    frame = dataset_a()
    # contract-driven count question -> metric-carrying step -> admitted
    outcome = _plan(frame, "每个部门的缺陷数量计数", SUM_RESOLUTION)
    assert not isinstance(outcome, (IntelligenceClarifyOutcome, IntelligenceRejectOutcome))
    assert outcome.admission is not None
    assert outcome.admission.status.value == "allow"
    approved = outcome.admission.approved_metrics[0]
    assert approved.metric_id == "defect_count"
    assert approved.definition_hash


# C09/C10: clarify / reject are explicit outcomes and never legacy-eligible
def test_c09_clarify_is_explicit(tmp_path):
    frame = dataset_a()
    outcome = _plan(frame, "客户满意度是多少", SUM_RESOLUTION)
    assert isinstance(outcome, IntelligenceClarifyOutcome)


def test_c10_reject_is_explicit(tmp_path):
    frame = dataset_factory("dataset_f_unbound")()
    outcome = _plan(frame, "每个部门的缺陷数量是多少", resolution_factory("F_UNBOUND"))
    assert isinstance(outcome, IntelligenceRejectOutcome)
    assert "defect_count" in " ".join(outcome.reasons)


# C11: explicitly unsupported -> legacy fallback allowed (legacy raises its
# historical clarification contract for forecast goals)
def test_c11_unsupported_allows_legacy(tmp_path):
    frame = dataset_a()
    outcome = _plan(frame, "预测下个季度的缺陷数量", SUM_RESOLUTION)
    assert isinstance(outcome, IntelligenceUnsupportedOutcome)


# C12: internal chain exceptions are not wrapped into unsupported outcomes
def test_c12_internal_error_not_silent(tmp_path, monkeypatch):
    frame = dataset_a()
    from langgraph_langchain.analysis_intelligence import integration as integration_mod

    def boom(*args, **kwargs):
        raise RuntimeError("internal failure")

    monkeypatch.setattr(integration_mod.IntentPlanner, "plan_from_intent", boom)
    # R0-C: internal errors propagate as exceptions at the chain boundary
    # (the product layer catches them and degrades explicitly — they are
    # never wrapped into an ALLOW/UNSUPPORTED outcome).
    with pytest.raises(RuntimeError):
        _plan(frame, "每个部门的缺陷数量是多少", SUM_RESOLUTION)


# C13: None only means "no semantic signal" (no resolution, bootstrap off)
def test_c13_none_only_without_semantic_signal(tmp_path):
    frame = dataset_a()
    outcome = _plan(frame, "Sum defect_count by department", None, bootstrap=False)
    assert outcome is None


# C15/C16/C17: DB boundary
def test_c17_sqlite_silent_guessing_removed(tmp_path):
    from langgraph_langchain.runtime.sqlite_workflow import (
        SqliteGoalUnsupportedError,
        build_sqlite_plan,
    )
    from langgraph_langchain.runtime.sqlite_workflow import SqliteSchemaContext

    schema = SqliteSchemaContext(
        database_asset_id="db",
        tables={"defects": {"region": "TEXT", "amount": "REAL"},
                "customers": {"name": "TEXT"}},
    )
    # ambiguous goal (no table/column match) must fail closed
    with pytest.raises(SqliteGoalUnsupportedError):
        build_sqlite_plan(goal="神秘查询", database_asset_id="db", schema=schema)
    # ranking without a determinable metric fails closed (no sorted() guess)
    with pytest.raises(SqliteGoalUnsupportedError):
        build_sqlite_plan(
            goal="排名", database_asset_id="db", schema=schema
        )


def test_c15_db_semantic_metric_never_generated(tmp_path):
    """The DB planner can never emit metric_compute; nothing can bypass admission."""
    from langgraph_langchain.runtime.sqlite_workflow import build_sqlite_plan
    from langgraph_langchain.runtime.sqlite_workflow import SqliteSchemaContext

    schema = SqliteSchemaContext(
        database_asset_id="db", tables={"defects": {"region": "TEXT", "amount": "REAL"}}
    )
    plan = build_sqlite_plan(
        goal="每个region的amount是多少", database_asset_id="db", schema=schema
    )
    assert all(step.method == "run_sqlite_query" for step in plan.steps)


# C18: evidence completeness is part of admission outcomes (trace tests cover);
# here we assert clarify outcomes never produce plans (nothing executes)
def test_c02_c03_c04_c05_no_execution_on_clarify_or_reject(tmp_path):
    frame = dataset_a()
    outcome = _plan(frame, "客户满意度是多少", SUM_RESOLUTION)
    assert isinstance(outcome, IntelligenceClarifyOutcome)
    assert not hasattr(outcome, "general_plan")

    frame_unbound = dataset_factory("dataset_f_unbound")()
    outcome = _plan(frame_unbound, "每个部门的缺陷数量是多少", resolution_factory("F_UNBOUND"))
    assert isinstance(outcome, IntelligenceRejectOutcome)
    assert not hasattr(outcome, "general_plan")


def test_c06_c07_dataset_definition_mismatch_fail_closed(tmp_path):
    # USER_CONFIRMED definition executed against a different dataset id is
    # refused by the admission gate (dataset binding).
    from langgraph_langchain.runtime.semantic_admission import (
        SemanticAdmissionDecision,
        AdmissionStatus,
    )
    frame = dataset_a()
    decision = SemanticAdmissionDecision(
        plan_id="plan_x",
        status=AdmissionStatus.ALLOW,
        dataset_id="other_asset",
        approved_metrics=[{
            "metric_id": "defect_count", "definition_hash": "h",
            "definition_version": "1.1.0", "trust_source": "user_confirmed",
        }],
    )
    # runtime stores decisions bound to their dataset; execution validates
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    runtime.register_semantic_approval(decision)
    from langgraph_langchain.tools.tool_analysis_operation import (
        _validate_semantic_admission,
    )

    error = _validate_semantic_admission(
        runtime,
        "asset",  # different dataset
        "metric_compute",
        {"metric_id": "defect_count", "admission_token": decision.decision_id},
    )
    assert error and "dataset" in error


def test_c07_definition_version_hash_mismatch_fail_closed(tmp_path):
    frame = dataset_a()
    from langgraph_langchain.runtime.semantic_admission import (
        SemanticAdmissionDecision,
        AdmissionStatus,
    )
    runtime = AnalysisRuntime(workspace_dir=tmp_path, session_id="s", question="q",
                              owner_id="owner-1")
    decision = SemanticAdmissionDecision(
        plan_id="plan_x",
        status=AdmissionStatus.ALLOW,
        dataset_id="asset",
        approved_metrics=[{
            "metric_id": "defect_count", "definition_hash": "original_hash",
            "definition_version": "1.1.0", "trust_source": "trusted_definition",
        }],
    )
    runtime.register_semantic_approval(decision)
    from langgraph_langchain.tools.tool_analysis_operation import (
        _validate_semantic_admission,
    )

    error = _validate_semantic_admission(
        runtime,
        "asset",
        "metric_compute",
        {
            "metric_id": "defect_count",
            "admission_token": decision.decision_id,
            "definition_hash": "changed_hash",
        },
    )
    assert error and "definition hash mismatch" in error
