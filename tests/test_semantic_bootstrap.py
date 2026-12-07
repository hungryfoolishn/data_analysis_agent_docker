"""P0.5 Semantic Bootstrap tests (V1.1).

Covers: candidate generation, provenance/trust assignment, clarification,
confirmation upgrade, snapshot reuse/invalidation, dataset isolation, dynamic
field binding and low-trust refusal. Ground truths per
P0_GROUND_TRUTH_AND_ACCEPTANCE.md §3.3.
"""
from __future__ import annotations

import pytest

from langgraph_langchain.analysis_intelligence.bootstrap import (
    DEFAULT_SNAPSHOT_STORE,
    SemanticSnapshotStore,
    bootstrap_semantics,
    confirm_bootstrap,
)
from langgraph_langchain.analysis_intelligence.integration import (
    IntelligenceClarifyOutcome,
    coerce_semantic_resolution,
    plan_with_intelligence,
)
from langgraph_langchain.runtime.analysis_operations import (
    execute_analysis_operation,
)
from tests.product_validation_datasets import dataset_factory


def _clarify(frame, question, asset_id="asset", store=None):
    return bootstrap_semantics(
        question, asset_id=asset_id, profile_frame=frame,
        store=store or SemanticSnapshotStore(),
    )


# ------------------------------------------------------------- candidates --

def test_b03_unbound_dataset_lists_candidates_with_samples():
    frame = dataset_factory("dataset_f_unbound")()
    outcome = _clarify(frame, "每个部门的缺陷数量是多少")
    assert isinstance(outcome, IntelligenceClarifyOutcome)
    text = " ".join(outcome.questions)
    assert "col1" in text and "col2" in text
    assert "样本" in text  # samples listed
    metrics = [c["column"] for c in outcome.candidates["metrics"]]
    assert metrics == ["col2"]


def test_b04_anonymous_fields_surface_statistics():
    frame = dataset_factory("dataset_x_anon")()
    outcome = _clarify(frame, "每个部门的缺陷数量是多少")
    text = " ".join(outcome.questions)
    assert "x_17" in text and "x_18" in text
    assert "基数" in text  # cardinality listed


def test_b05_encoded_dimension_candidate_shows_encoded_values():
    frame = dataset_factory("dataset_c_region_code")()
    outcome = _clarify(frame, "按区域统计订单数")
    text = " ".join(outcome.questions)
    assert "region_code" in text
    assert "E" in text and "W" in text  # encoded values surfaced


def test_b06_multiple_dimension_candidates_all_listed():
    frame = dataset_factory("dataset_c_control")()
    outcome = _clarify(frame, "按区域统计缺陷数量")
    dims = [c["column"] for c in outcome.candidates["dimensions"] if c["role"] == "dimension"]
    assert "channel" in dims and "customer_type" in dims
    assert "region" not in [c["column"] for c in outcome.candidates["dimensions"]]


def test_b07_metric_candidates_ordered_with_count_column_first():
    frame = dataset_factory("dataset_a")()
    outcome = _clarify(frame, "缺陷数量是多少")
    metrics = [c["column"] for c in outcome.candidates["metrics"]]
    assert metrics[0] == "defect_count"  # name-token ranking, deterministic
    assert "workload" in metrics


def test_b09_unconfirmed_candidate_never_executes():
    frame = dataset_factory("dataset_c")()
    outcome = plan_with_intelligence(
        "按region统计缺陷数量",
        asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=None,
        profile_frame=frame,
        bootstrap=True,
    )
    assert isinstance(outcome, IntelligenceClarifyOutcome)
    text = " ".join(outcome.questions)
    assert "region" in text  # candidate surfaced with samples


# --------------------------------------------------- explicit user binding --

def _run_resolution(frame, outcome_or_resolution):
    if isinstance(outcome_or_resolution, IntelligenceClarifyOutcome):
        raise AssertionError("expected a resolution, got clarification")
    outcome = plan_with_intelligence(
        "用 bugs 列统计每个部门的缺陷数量",
        asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=coerce_semantic_resolution(outcome_or_resolution),
        profile_frame=frame,
        principal={"owner_id": "owner-1", "session_id": "s1"},
        confirmation_events=getattr(outcome_or_resolution, "constraints", {}).get(
            "confirmation_events", []
        ),
    )
    current = frame
    for step in outcome.general_plan.steps:
        current = execute_analysis_operation(
            current, operation=step.operation, parameters=step.parameters
        )
    return outcome, current


def test_b10_user_explicit_binding_passes_directly():
    frame = dataset_factory("dataset_b")()
    store = SemanticSnapshotStore()
    outcome = bootstrap_semantics(
        "用 bugs 列统计每个部门的缺陷数量",
        asset_id="asset",
        profile_frame=frame,
        user_bindings={"metric_column": "bugs", "dimension_columns": ["dept_name"]},
        store=store,
        session_id="s1",
        owner_id="owner-1",
    )
    assert not isinstance(outcome, IntelligenceClarifyOutcome)
    assert outcome.metric_definitions[0].execution_ref["column"] == "bugs"
    plan, output = _run_resolution(frame, outcome)
    assert plan.general_plan.steps[-1].operation == "group_aggregate"
    grouped = dict(zip(output.iloc[:, 0], output.iloc[:, -1]))
    assert grouped == {"dev_a": 12, "dev_b": 16}


def test_b11_declared_missing_column_rejected():
    frame = dataset_factory("dataset_f_unbound")()
    resolution = {
        "provider": "p0", "context_version": "v1", "question": "defect",
        "metric_definitions": [
            {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
             "additivity": "additive", "allowed_dimensions": [],
             "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
        ],
        "dimensions": [],
    }
    outcome = plan_with_intelligence(
        "每个部门的缺陷数量是多少",
        asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=coerce_semantic_resolution(resolution),
        profile_frame=frame,
    )
    assert not isinstance(outcome, IntelligenceClarifyOutcome)
    assert "defect_count" in str(outcome.reasons)


def test_b08_alias_conflict_clarifies_instead_of_guessing():
    frame = dataset_factory("dataset_alias_conflict")()
    resolution = {
        "provider": "p0", "context_version": "v1", "question": "defect",
        "metric_definitions": [
            {"id": "defects", "name": "defects", "display_name": "缺陷数量",
             "additivity": "additive", "allowed_dimensions": ["dept"],
             "execution_ref": {"column": "defects", "aggregation": "sum"}},
            {"id": "bug_count", "name": "bug_count", "display_name": "缺陷数量",
             "additivity": "additive", "allowed_dimensions": ["dept"],
             "execution_ref": {"column": "bug_count", "aggregation": "sum"}},
        ],
        "dimensions": [
            {"id": "dept", "display_name": "部门", "source_field": "dept",
             "synonyms": ["部门"], "entity_id": "proj"},
        ],
    }
    outcome = plan_with_intelligence(
        "缺陷数量是多少",
        asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=coerce_semantic_resolution(resolution),
        profile_frame=frame,
    )
    assert isinstance(outcome, IntelligenceClarifyOutcome)
    text = " ".join(outcome.questions)
    assert "defects" in text and "bug_count" in text


# ------------------------------------------------------------ snapshots ----

def test_b12_snapshot_reuse_avoids_repeated_clarification():
    frame = dataset_factory("dataset_a")()
    store = SemanticSnapshotStore()
    question = "每个部门的缺陷数量是多少"

    first = bootstrap_semantics(
        question, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-1",
    )
    assert isinstance(first, IntelligenceClarifyOutcome)

    confirmed = confirm_bootstrap(
        first, question=question, asset_id="asset", profile_frame=frame,
        metric_column="defect_count", dimension_columns=["department"], store=store,
        session_id="s1", owner_id="owner-1",
    )
    plan1 = plan_with_intelligence(
        question, asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=coerce_semantic_resolution(confirmed.model_dump(mode="json")),
        profile_frame=frame,
        principal={"owner_id": "owner-1", "session_id": "s1"},
        confirmation_events=confirmed.constraints.get("confirmation_events", []),
    )

    # identical follow-up question: snapshot hit, no re-clarification
    second = bootstrap_semantics(
        question, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-1",
        confirmation_events=confirmed.constraints.get("confirmation_events", []),
    )
    assert not isinstance(second, IntelligenceClarifyOutcome)
    snapshot = next(iter(store._snapshots.values()))
    assert snapshot.snapshot_version.startswith("snap_")
    plan2 = plan_with_intelligence(
        question, asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=coerce_semantic_resolution(second),
        profile_frame=frame,
        principal={"owner_id": "owner-1", "session_id": "s1"},
        confirmation_events=confirmed.constraints.get("confirmation_events", []),
    )
    assert [s.operation for s in plan1.general_plan.steps] == [
        s.operation for s in plan2.general_plan.steps
    ]
    assert plan2.general_plan.steps[-1].parameters["metric"] == "defect_count"


def test_snapshot_invalidated_on_schema_change():
    frame = dataset_factory("dataset_a")()
    store = SemanticSnapshotStore()
    first = bootstrap_semantics(
        "每个部门的缺陷数量是多少", asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-1",
    )
    confirmed = confirm_bootstrap(
        first, question="x", asset_id="asset", profile_frame=frame,
        metric_column="defect_count", dimension_columns=["department"], store=store,
        session_id="s1", owner_id="owner-1",
    )
    # schema change (extra column) must invalidate the snapshot
    changed = frame.copy()
    changed["new_col"] = 1
    second = bootstrap_semantics(
        "每个部门的缺陷数量是多少", asset_id="asset", profile_frame=changed, store=store,
        session_id="s1", owner_id="owner-1",
    )
    assert isinstance(second, IntelligenceClarifyOutcome)


def test_snapshots_never_cross_dataset_identity():
    store = SemanticSnapshotStore()
    frame_a = dataset_factory("dataset_a")()
    first = bootstrap_semantics(
        "q", asset_id="asset", profile_frame=frame_a, store=store,
        session_id="s1", owner_id="owner-1",
    )
    confirmed = confirm_bootstrap(
        first, question="q", asset_id="asset", profile_frame=frame_a,
        metric_column="defect_count", dimension_columns=["department"], store=store,
        session_id="s1", owner_id="owner-1",
    )
    # different dataset content under the SAME asset id must not reuse semantics
    frame_b = dataset_factory("dataset_b")()
    other = bootstrap_semantics(
        "q", asset_id="asset", profile_frame=frame_b, store=store,
        session_id="s1", owner_id="owner-1",
    )
    assert isinstance(other, IntelligenceClarifyOutcome)


def test_bootstrap_confirmed_semantics_carry_user_confirmed_provenance():
    frame = dataset_factory("dataset_a")()
    store = SemanticSnapshotStore()
    first = bootstrap_semantics(
        "每个部门的缺陷数量是多少", asset_id="asset", profile_frame=frame, store=store,
    )
    confirmed = confirm_bootstrap(
        first, question="每个部门的缺陷数量是多少", asset_id="asset", profile_frame=frame,
        metric_column="defect_count", dimension_columns=["department"], store=store,
        session_id="s1", owner_id="owner-1",
    )
    assert confirmed.provider == "semantic_bootstrap"
    outcome = plan_with_intelligence(
        "每个部门的缺陷数量是多少",
        asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=coerce_semantic_resolution(confirmed.model_dump(mode="json")),
        profile_frame=frame,
        principal={"owner_id": "owner-1", "session_id": "s1"},
        confirmation_events=confirmed.constraints.get("confirmation_events", []),
    )
    assert outcome is not None and not isinstance(outcome, IntelligenceClarifyOutcome)
    # trust/provenance separation visible in the bridged contract
    metric = outcome.general_plan.steps[-1]
    assert metric.parameters["metric"] == "defect_count"


def test_bootstrap_disabled_keeps_legacy_behavior():
    frame = dataset_factory("dataset_f_unbound")()
    outcome = plan_with_intelligence(
        "每个部门的缺陷数量是多少",
        asset_id="asset",
        asset_columns={"asset": list(frame.columns)},
        resolution=None,
        profile_frame=frame,
        bootstrap=False,
    )
    assert outcome is None  # legacy fallback, unchanged


def test_a01_spoofed_bootstrap_provider_is_not_trusted():
    """F-01 regression: provider string alone can never grant USER_CONFIRMED."""
    from langgraph_langchain.analysis_intelligence.integration import (
        build_registry_from_resolution,
        coerce_semantic_resolution,
    )
    from langgraph_langchain.analysis_intelligence.semantic_contracts import (
        TrustLevel,
    )

    frame = dataset_factory("dataset_a")()
    spoof = {
        "provider": "semantic_bootstrap", "context_version": "v1.1-bootstrap",
        "question": "每个部门的缺陷数量是多少",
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
    bridge = build_registry_from_resolution(
        coerce_semantic_resolution(spoof),
        data_asset_id="asset",
        known_columns=list(frame.columns),
    )
    metric = bridge.registry.metric("defect_count")
    assert metric.source is TrustLevel.INFERRED_CANDIDATE
    assert metric.can_auto_execute is False


def test_a05_confirmation_without_identity_fails_closed():
    """F-02: session-only or anonymous confirmation can never produce trust."""
    import pytest as _pytest

    from langgraph_langchain.analysis_intelligence.bootstrap import (
        ConfirmationError,
    )

    frame = dataset_factory("dataset_a")()
    from langgraph_langchain.analysis_intelligence.bootstrap import (
        SemanticSnapshotStore as _SnapshotStore,
    )

    store = _SnapshotStore()
    first = bootstrap_semantics(
        "每个部门的缺陷数量是多少", asset_id="asset", profile_frame=frame, store=store,
        session_id="s1",
    )
    with _pytest.raises(ConfirmationError):
        confirm_bootstrap(
            first, question="每个部门的缺陷数量是多少", asset_id="asset",
            profile_frame=frame, metric_column="defect_count",
            dimension_columns=["department"], store=store,
            session_id="s1", owner_id="",  # no authenticated owner
        )
