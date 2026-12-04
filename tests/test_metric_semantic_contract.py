"""P0.1 Metric Semantic Contract unit tests (Analysis Intelligence V1.1).

Covers: structured count/ratio specs, provenance/status/trust separation,
V1.0 -> V1.1 compatibility and serialization round-trips. Ground-truth-free:
these tests validate the contract layer only.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from langgraph_langchain.analysis_intelligence.semantic_contracts import (
    CountKind,
    CountSpec,
    MetricContract,
    MetricKind,
    ProvenanceKind,
    RatioPolicy,
    RatioSpec,
    SemanticStatus,
    TrustLevel,
    ZeroDenominatorPolicy,
)


def _count_contract(**overrides) -> MetricContract:
    payload = dict(
        metric_id="closed_defect_count",
        name="closed_defect_count",
        metric_kind=MetricKind.COUNT,
        definition_version="1.1.0",
        count_spec={
            "count_kind": "conditional_row",
            "condition": {"column": "status", "op": "eq", "value": "closed"},
        },
        required_columns=["status"],
        source="user_definition",
        confidence=1.0,
    )
    payload.update(overrides)
    return MetricContract(**payload)


def _ratio_contract(**overrides) -> MetricContract:
    payload = dict(
        metric_id="defect_density",
        name="defect_density",
        metric_kind=MetricKind.RATIO,
        definition_version="1.1.0",
        numerator="defect_count",
        denominator="workload",
        ratio_spec={
            "numerator": {"column": "defect_count", "aggregation": "sum"},
            "denominator": {"column": "workload", "aggregation": "sum"},
            "ratio_policy": "ratio_of_sums",
        },
        required_columns=["defect_count", "workload"],
        source="user_definition",
        confidence=1.0,
    )
    payload.update(overrides)
    return MetricContract(**payload)


# ------------------------------------------------------------- count specs --

def test_count_spec_four_kinds_accepted():
    row = CountSpec(count_kind="row")
    non_null = CountSpec(count_kind="non_null", source_field="workload")
    distinct = CountSpec(count_kind="distinct", source_field="person")
    conditional = CountSpec(
        count_kind="conditional_row",
        condition={"column": "status", "op": "eq", "value": "closed"},
    )
    assert row.count_kind is CountKind.ROW
    assert non_null.entity_key is None
    assert distinct.entity_key == "person"
    assert conditional.condition.column == "status"


def test_v11_count_contract_requires_count_spec():
    with pytest.raises(ValidationError, match="count_spec"):
        MetricContract(
            metric_id="bad_count",
            name="bad_count",
            metric_kind=MetricKind.COUNT,
            definition_version="1.1.0",
            required_columns=["defect_count"],
            source="user_definition",
            confidence=1.0,
        )


def test_distinct_count_without_entity_key_rejected():
    with pytest.raises(ValidationError, match="source_field"):
        CountSpec(count_kind="distinct")


def test_row_count_with_source_field_rejected():
    with pytest.raises(ValidationError, match="row count"):
        CountSpec(count_kind="row", source_field="defect_count")


def test_conditional_count_requires_restricted_condition():
    with pytest.raises(ValidationError, match="condition"):
        CountSpec(count_kind="conditional_row")
    with pytest.raises(ValidationError, match="in"):
        CountSpec(
            count_kind="conditional_row",
            condition={"column": "severity", "op": "in", "value": "P1"},
        )


def test_arbitrary_condition_operator_rejected():
    with pytest.raises(ValidationError):
        CountSpec(
            count_kind="conditional_row",
            condition={"column": "status", "op": "regex", "value": ".*"},
        )


# ------------------------------------------------------------- ratio specs --

def test_v11_ratio_contract_requires_ratio_spec():
    with pytest.raises(ValidationError, match="ratio_spec"):
        MetricContract(
            metric_id="bad_ratio_v11",
            name="bad_ratio_v11",
            metric_kind=MetricKind.RATIO,
            definition_version="1.1.0",
            numerator="a",
            denominator="b",
            required_columns=["a", "b"],
            source="user_definition",
            confidence=1.0,
        )


def test_ratio_policy_missing_rejected():
    with pytest.raises(ValidationError):
        RatioSpec(
            numerator={"column": "defect_count"},
            denominator={"column": "workload"},
        )


def test_ratio_policy_invalid_rejected():
    with pytest.raises(ValidationError):
        RatioSpec(
            numerator={"column": "defect_count"},
            denominator={"column": "workload"},
            ratio_policy="sum_of_ratios",
        )


def test_average_of_ratios_requires_entity_grain():
    with pytest.raises(ValidationError, match="entity_grain"):
        RatioSpec(
            numerator={"column": "defect_count"},
            denominator={"column": "workload"},
            ratio_policy="average_of_ratios",
        )
    spec = RatioSpec(
        numerator={"column": "defect_count"},
        denominator={"column": "workload"},
        ratio_policy="average_of_ratios",
        entity_grain="person",
    )
    assert spec.entity_grain == "person"


def test_ratio_policies_and_zero_denominator_policies_distinct():
    sums = RatioSpec(
        numerator={"column": "a"},
        denominator={"column": "b"},
        ratio_policy="ratio_of_sums",
        zero_denominator_policy="exclude_group",
    )
    assert sums.zero_denominator_policy is ZeroDenominatorPolicy.EXCLUDE_GROUP
    assert sums.null_policy.value == "include_null_denominator_rows"


def test_ratio_count_mutually_exclusive():
    with pytest.raises(ValidationError, match="both count_spec and ratio_spec"):
        _ratio_contract(
            count_spec={"count_kind": "row"},
        )


# --------------------------------------- provenance / status / trust rules --

def test_provenance_status_trust_are_separate_fields():
    contract = _ratio_contract()
    assert contract.provenance is ProvenanceKind.USER_DECLARED
    assert contract.semantic_status is SemanticStatus.RESOLVED
    assert contract.can_auto_execute is True


def test_inferred_candidate_is_candidate_status_and_never_auto_executes():
    contract = _ratio_contract(source=TrustLevel.INFERRED_CANDIDATE, confidence=0.0)
    assert contract.provenance is ProvenanceKind.RULE_INFERENCE
    assert contract.semantic_status is SemanticStatus.CANDIDATE
    assert contract.can_auto_execute is False
    assert contract.trusts_definition() is False


def test_inferred_candidate_cannot_carry_confidence():
    with pytest.raises(ValidationError, match="trusted confidence"):
        _ratio_contract(source=TrustLevel.INFERRED_CANDIDATE, confidence=0.9)


def test_domain_pack_maps_to_domain_provenance():
    contract = _ratio_contract(source=TrustLevel.TRUSTED_DEFINITION)
    assert contract.provenance is ProvenanceKind.DOMAIN_PACK
    assert contract.can_auto_execute is True


# ------------------------------------------------------------- V1.0 compat --

def test_v10_ratio_contract_still_validates_with_validation_rules():
    contract = MetricContract(
        metric_id="legacy_ratio",
        name="legacy_ratio",
        metric_kind=MetricKind.RATIO,
        numerator="a",
        denominator="b",
        required_columns=["a", "b"],
        validation_rules=["no-direct-average"],
        source="user_definition",
        confidence=1.0,
    )
    assert contract.definition_version == "1.0.0"
    assert contract.is_v11 is False
    assert contract.ratio_spec is None


def test_v10_count_contract_without_spec_still_validates():
    contract = MetricContract(
        metric_id="legacy_count",
        name="legacy_count",
        metric_kind=MetricKind.COUNT,
        aggregation="count",
        required_columns=["order_id"],
        source="user_definition",
        confidence=1.0,
    )
    assert contract.is_v11 is False


def test_unknown_version_format_rejected():
    with pytest.raises(ValidationError):
        _count_contract(definition_version="latest")


def test_future_version_accepted_as_structured_data():
    contract = _count_contract(definition_version="2.0.0")
    assert contract.is_v11 is True


# ------------------------------------------------------- serialization ------

def test_contract_json_round_trip_preserves_specs():
    contract = _ratio_contract(
        unit_spec={"kind": "ratio", "display": "percent", "precision": 4}
    )
    payload = contract.model_dump(mode="json")
    restored = MetricContract.model_validate(payload)
    assert restored.ratio_spec.ratio_policy is RatioPolicy.RATIO_OF_SUMS
    assert restored.ratio_spec.numerator.column == "defect_count"
    assert restored.unit_spec.display == "percent"
    assert restored.definition_version == "1.1.0"


def test_count_contract_json_round_trip():
    contract = _count_contract()
    restored = MetricContract.model_validate(contract.model_dump(mode="json"))
    assert restored.count_spec.count_kind is CountKind.CONDITIONAL_ROW
    assert restored.count_spec.condition.value == "closed"
