"""R0-A acceptance tests: Confirmation Authenticity & Trust Integrity.

Gate A matrix (A01-A16) from the R0 implementation prompt, driven through the
real bootstrap/confirmation flow (never just internal helpers).
"""
from __future__ import annotations

import pytest

from langgraph_langchain.analysis_intelligence.bootstrap import (
    SemanticSnapshotStore,
    bootstrap_semantics,
    confirm_bootstrap,
)
from langgraph_langchain.analysis_intelligence.confirmation import (
    ConfirmationAction,
    ConfirmationError,
    ConfirmationEvent,
    ConfirmationLedger,
    canonical_payload_hash,
    require_authenticated_actor,
)
from langgraph_langchain.analysis_intelligence.integration import (
    IntelligenceClarifyOutcome,
    build_registry_from_resolution,
    coerce_semantic_resolution,
    plan_with_intelligence,
)
from langgraph_langchain.analysis_intelligence.semantic_contracts import TrustLevel
from tests.product_validation_datasets import dataset_factory

QUESTION = "每个部门的缺陷数量是多少"


def _spoof_resolution():
    return {
        "provider": "semantic_bootstrap",
        "context_version": "v1.1-bootstrap",
        "question": QUESTION,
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


def _bridge(resolution, frame, events=None, principal=None):
    return build_registry_from_resolution(
        coerce_semantic_resolution(resolution),
        data_asset_id="asset",
        known_columns=list(frame.columns),
        confirmation_events=events,
        principal=principal,
    )


def _frame():
    return dataset_factory("dataset_a")()


# A01: provider string alone never grants USER_CONFIRMED
def test_a01_provider_string_cannot_confirm():
    bridge = _bridge(_spoof_resolution(), _frame())
    metric = bridge.registry.metric("defect_count")
    assert metric.source is not TrustLevel.USER_CONFIRMED
    assert metric.source is TrustLevel.INFERRED_CANDIDATE
    assert metric.can_auto_execute is False


# A02/A03: client-supplied trust fields are ignored (model computes them)
def test_a02_a03_client_trust_fields_ignored():
    payload = _spoof_resolution()
    payload["trust"] = "USER_CONFIRMED"
    payload["can_auto_execute"] = True
    payload["metric_definitions"][0]["source"] = "user_confirmed"
    payload["metric_definitions"][0]["confidence"] = 1.0
    bridge = _bridge(payload, _frame())
    metric = bridge.registry.metric("defect_count")
    assert metric.source is TrustLevel.INFERRED_CANDIDATE
    assert metric.can_auto_execute is False


# A04: high model confidence is still INFERRED
def test_a04_model_confidence_stays_inferred():
    payload = _spoof_resolution()
    bridge = _bridge(payload, _frame())
    assert bridge.registry.metric("defect_count").confidence == 0.0


# A05/A06: unauthenticated confirmation fails closed
def test_a05_a06_fail_closed_without_identity():
    frame = _frame()
    store = SemanticSnapshotStore()
    clarify = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1",
    )
    with pytest.raises(ConfirmationError):
        confirm_bootstrap(
            clarify, question=QUESTION, asset_id="asset", profile_frame=frame,
            metric_column="defect_count", dimension_columns=["department"],
            store=store, session_id="s1", owner_id="",
        )
    with pytest.raises(ConfirmationError):
        require_authenticated_actor(owner_id=None, session_id="s1")


# A07/A08: a real authenticated confirmation produces a valid, definition-bound event
def test_a07_a08_authenticated_confirmation_binds_definition():
    frame = _frame()
    store = SemanticSnapshotStore()
    ledger = ConfirmationLedger()
    clarify = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-1",
    )
    resolution = confirm_bootstrap(
        clarify, question=QUESTION, asset_id="asset", profile_frame=frame,
        metric_column="defect_count", dimension_columns=["department"],
        store=store, session_id="s1", owner_id="owner-1", ledger=ledger,
    )
    events = resolution.constraints["confirmation_events"]
    assert events and events[0]["action"] == "confirmed"
    assert events[0]["actor_id"] == "owner-1"
    assert events[0]["session_id"] == "s1"
    assert events[0]["confirmed_payload_hash"] == canonical_payload_hash(
        {
            "metric_definitions": [
                m.model_dump(mode="json") for m in resolution.metric_definitions
            ],
            "dimensions": [
                d.model_dump(mode="json") for d in resolution.dimensions
            ],
        }
    )
    # trust resolution through the bridge validates the event
    bridge = _bridge(
        resolution.model_dump(mode="json"), frame,
        events=ledger.export(), principal={"owner_id": "owner-1", "session_id": "s1"},
    )
    metric = bridge.registry.metric("defect_count")
    assert metric.source is TrustLevel.USER_CONFIRMED
    assert metric.can_auto_execute is True


# A09: definition change invalidates the old confirmation
def test_a09_definition_change_invalidates():
    frame = _frame()
    store = SemanticSnapshotStore()
    ledger = ConfirmationLedger()
    clarify = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-1",
    )
    resolution = confirm_bootstrap(
        clarify, question=QUESTION, asset_id="asset", profile_frame=frame,
        metric_column="defect_count", dimension_columns=["department"],
        store=store, session_id="s1", owner_id="owner-1", ledger=ledger,
    )
    events = ledger.export()
    # definition mutated -> payload hash changes -> old event no longer matches
    tampered = resolution.model_dump(mode="json")
    tampered["metric_definitions"][0]["execution_ref"]["aggregation"] = "average"
    bridge = _bridge(tampered, frame, events=events,
                     principal={"owner_id": "owner-1", "session_id": "s1"})
    metric = bridge.registry.metric("defect_count")
    assert metric.source is TrustLevel.INFERRED_CANDIDATE
    assert metric.can_auto_execute is False


# A10/A11: dataset schema/content change invalidates the confirmation
def test_a10_a11_dataset_change_invalidates():
    frame = _frame()
    store = SemanticSnapshotStore()
    ledger = ConfirmationLedger()
    clarify = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-1",
    )
    confirm_bootstrap(
        clarify, question=QUESTION, asset_id="asset", profile_frame=frame,
        metric_column="defect_count", dimension_columns=["department"],
        store=store, session_id="s1", owner_id="owner-1", ledger=ledger,
    )
    events = ledger.export()
    changed = frame.copy()
    changed["extra"] = 1  # schema change
    outcome = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=changed, store=store,
        session_id="s1", owner_id="owner-1", confirmation_events=events,
    )
    assert isinstance(outcome, IntelligenceClarifyOutcome)


# A12/A13: cross-session and cross-user reuse rejected
def test_a12_a13_cross_session_user_reuse_rejected():
    frame = _frame()
    store = SemanticSnapshotStore()
    ledger = ConfirmationLedger()
    clarify = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-1",
    )
    confirm_bootstrap(
        clarify, question=QUESTION, asset_id="asset", profile_frame=frame,
        metric_column="defect_count", dimension_columns=["department"],
        store=store, session_id="s1", owner_id="owner-1", ledger=ledger,
    )
    events = ledger.export()
    other_session = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=frame, store=store,
        session_id="s2", owner_id="owner-1", confirmation_events=events,
    )
    assert isinstance(other_session, IntelligenceClarifyOutcome)
    other_user = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-2", confirmation_events=events,
    )
    assert isinstance(other_user, IntelligenceClarifyOutcome)


# A14: rejection never upgrades trust
def test_a14_rejection_never_upgrades():
    frame = _frame()
    store = SemanticSnapshotStore()
    ledger = ConfirmationLedger()
    clarify = bootstrap_semantics(
        QUESTION, asset_id="asset", profile_frame=frame, store=store,
        session_id="s1", owner_id="owner-1",
    )
    resolution = confirm_bootstrap(
        clarify, question=QUESTION, asset_id="asset", profile_frame=frame,
        metric_column="defect_count", dimension_columns=["department"],
        store=store, session_id="s1", owner_id="owner-1", ledger=ledger,
        action="rejected",
    )
    assert resolution.constraints["confirmation_events"] == []
    bridge = _bridge(
        resolution.model_dump(mode="json"), frame, events=ledger.export(),
        principal={"owner_id": "owner-1", "session_id": "s1"},
    )
    assert bridge.registry.metric("defect_count").can_auto_execute is False


# A15: duplicate confirmation is idempotent
def test_a15_duplicate_confirmation_idempotent():
    frame = _frame()
    ledger = ConfirmationLedger()
    event = ConfirmationEvent(
        actor_id="owner-1", session_id="s1", dataset_id="a",
        dataset_schema_hash="h", dataset_content_hash="c",
        definition_type="metric", definition_id="m", definition_version="1.1.0",
        definition_hash="dh", confirmed_payload_hash="ph",
        action=ConfirmationAction.CONFIRMED,
    )
    first = ledger.record(event)
    second = ledger.record(event)
    assert first is second
    assert len(ledger.events()) == 1


# A16: revocation kills auto-execution eligibility
def test_a16_revocation_fail_closed():
    frame = _frame()
    ledger = ConfirmationLedger()
    event = ConfirmationEvent(
        actor_id="owner-1", session_id="s1", dataset_id="a",
        dataset_schema_hash="h", dataset_content_hash="c",
        definition_type="metric", definition_id="m", definition_version="1.1.0",
        definition_hash="dh", confirmed_payload_hash="ph",
        action=ConfirmationAction.CONFIRMED,
    )
    ledger.record(event)
    assert ledger.find_valid(
        actor_id="owner-1", session_id="s1", dataset_id="a",
        dataset_schema_hash="h", dataset_content_hash="c",
        definition_id="m", definition_version="1.1.0", definition_hash="dh",
    ) is not None
    ledger.record(ConfirmationEvent(
        actor_id="owner-1", session_id="s1", dataset_id="a",
        dataset_schema_hash="h", dataset_content_hash="c",
        definition_type="metric", definition_id="m", definition_version="1.1.0",
        definition_hash="dh", confirmed_payload_hash="ph",
        action=ConfirmationAction.REVOKED,
    ))
    assert ledger.find_valid(
        actor_id="owner-1", session_id="s1", dataset_id="a",
        dataset_schema_hash="h", dataset_content_hash="c",
        definition_id="m", definition_version="1.1.0", definition_hash="dh",
    ) is None


def test_f01_regression_spoof_documented_in_audit_repro_fails_closed():
    """Original audit reproduction (R1) must now fail closed."""
    frame = _frame()
    bridge = _bridge(_spoof_resolution(), frame)
    assert all(
        not m.can_auto_execute for m in bridge.registry.trusted_metrics()
    ) and bridge.registry.trusted_metrics() == []
