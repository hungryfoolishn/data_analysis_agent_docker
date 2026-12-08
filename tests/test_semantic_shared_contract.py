"""P1 shared semantic contract tests (Gate A)."""
from __future__ import annotations

import pytest

from langgraph_langchain.analysis_intelligence.semantic_shared import (
    FieldResolver,
    LimitExceededError,
    SemanticDataType,
    SemanticErrorCode,
    SemanticValidationResult,
    TriBool,
    ValidationStatus,
    check_ast_budget,
    literal_semantic_type,
    outcome_for_error,
    semantic_hash,
    tri_and,
    tri_or,
    types_compatible,
)


def _resolver(**overrides):
    columns = {"department": "object", "amount": "float64", "created_at": "datetime64[ns]",
               "region": "object", "count": "int64"}
    aliases = {"department": ["部门"], "region": ["区域"], "amount": ["金额"]}
    roles = {"created_at": "created_at"}
    return FieldResolver(dataset_id="ds1", columns=overrides.get("columns", columns),
                         aliases=overrides.get("aliases", aliases),
                         semantic_roles=overrides.get("roles", roles),
                         table_id=overrides.get("table_id"))


def test_field_ref_resolution_and_identity():
    resolver = _resolver()
    ref, error = resolver.resolve("department")
    assert error == "" and ref is not None
    assert ref.canonical_name == "department"
    assert ref.data_type is SemanticDataType.STRING
    assert ref.identity == ("ds1", "", "department")


def test_field_alias_resolution():
    resolver = _resolver()
    ref, error = resolver.resolve("部门")
    assert error == "" and ref.canonical_name == "department"


def test_same_name_different_tables_are_distinct():
    left = _resolver(table_id="orders")
    right = _resolver(table_id="customers")
    left_ref, _ = left.resolve("amount")
    right_ref, _ = right.resolve("amount")
    assert left_ref.identity != right_ref.identity
    assert left_ref.identity[1] == "orders"
    assert right_ref.identity[1] == "customers"


def test_missing_field_rejected():
    resolver = _resolver()
    ref, error = resolver.resolve("not_there")
    assert ref is None and error == "MISSING_FIELD"


def test_ambiguous_alias_never_picks_first():
    resolver = _resolver(aliases={"amount": ["指标"], "count": ["指标"]})
    ref, error = resolver.resolve("指标")
    assert ref is None and error == "AMBIGUOUS_FIELD"


def test_unknown_declared_type_is_unknown_not_trusted():
    assert SemanticDataType.from_declared("weird_type") is SemanticDataType.UNKNOWN


def test_numeric_family_compatible():
    assert types_compatible(SemanticDataType.INTEGER, SemanticDataType.FLOAT)
    assert types_compatible(SemanticDataType.DECIMAL, SemanticDataType.INTEGER)


def test_string_number_incompatible():
    assert types_compatible(SemanticDataType.STRING, SemanticDataType.INTEGER) is False


def test_temporal_family_compatible():
    assert types_compatible(SemanticDataType.DATE, SemanticDataType.DATETIME)


def test_literal_types():
    assert literal_semantic_type(3) is SemanticDataType.INTEGER
    assert literal_semantic_type(True) is SemanticDataType.BOOLEAN
    assert literal_semantic_type("x") is SemanticDataType.STRING
    assert literal_semantic_type(None) is SemanticDataType.UNKNOWN


def test_tri_and_or_semantics():
    assert tri_and([TriBool.TRUE, TriBool.TRUE]) is TriBool.TRUE
    assert tri_and([TriBool.TRUE, TriBool.UNKNOWN]) is TriBool.UNKNOWN
    assert tri_and([TriBool.FALSE, TriBool.UNKNOWN]) is TriBool.FALSE
    assert tri_or([TriBool.FALSE, TriBool.FALSE]) is TriBool.FALSE
    assert tri_or([TriBool.FALSE, TriBool.UNKNOWN]) is TriBool.UNKNOWN
    assert tri_or([TriBool.TRUE, TriBool.UNKNOWN]) is TriBool.TRUE


def test_error_outcome_taxonomy():
    assert outcome_for_error(SemanticErrorCode.AMBIGUOUS_FIELD) is ValidationStatus.CLARIFY
    assert outcome_for_error(SemanticErrorCode.INVALID_TEMPORAL_RANGE) is ValidationStatus.CLARIFY
    assert outcome_for_error(SemanticErrorCode.MISSING_FIELD) is ValidationStatus.REJECT
    assert outcome_for_error(SemanticErrorCode.INTERNAL_ERROR) is ValidationStatus.REJECT


def test_internal_error_never_degrades_to_clarify():
    result = SemanticValidationResult(status=ValidationStatus.CLARIFY)
    tightened = result.add_issue(SemanticErrorCode.INTERNAL_ERROR, "boom")
    assert tightened.status is ValidationStatus.REJECT


def test_ast_budget_depth_and_nodes():
    deep = {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": 1}}}}}}}}}}
    with pytest.raises(LimitExceededError):
        check_ast_budget(deep, max_depth=8, max_nodes=32)
    wide = {"args": [{"op": "x"} for _ in range(40)]}
    with pytest.raises(LimitExceededError):
        check_ast_budget(wide)
    check_ast_budget({"op": "eq", "column": "a", "value": 1})


def test_semantic_hash_stable_and_binding_aware():
    payload = {"dataset_id": "ds1", "predicate": {"op": "eq", "column": "a", "value": 1}}
    assert semantic_hash(payload) == semantic_hash(dict(reversed(list(payload.items()))))
    other = dict(payload, dataset_id="ds2")
    assert semantic_hash(payload) != semantic_hash(other)
    with pytest.raises(ValueError):
        semantic_hash({"predicate": {"op": "eq"}})


def test_validation_result_add_issue_tightens():
    result = SemanticValidationResult(status=ValidationStatus.ALLOW)
    tightened = result.add_issue(SemanticErrorCode.AMBIGUOUS_FIELD, "two candidates")
    assert tightened.status is ValidationStatus.CLARIFY
    stricter = tightened.add_issue(SemanticErrorCode.MISSING_FIELD, "gone")
    assert stricter.status is ValidationStatus.REJECT
