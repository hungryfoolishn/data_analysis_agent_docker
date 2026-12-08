"""P1.4 Predicate AST tests (Gate C): validation, normalization, DataFrame
evaluator and SQLite compiler on the same dataset (three-valued semantics)."""
from __future__ import annotations

import sqlite3

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.predicate import (
    DataFramePredicateEvaluator,
    PredicateContractBuilder,
    PredicateNode,
    PredicateValidator,
    SqlPredicateCompiler,
    execute_predicate_sqlite,
)
from langgraph_langchain.analysis_intelligence.semantic_shared import (
    FieldResolver,
    SemanticErrorCode,
    ValidationStatus,
)

FRAME = pd.DataFrame({
    "region": ["华东", "华东", "华北", None, "华南"],
    "status": ["已完成", "进行中", "已完成", "已完成", None],
    "amount": [100.0, 50.0, 0.0, 80.0, None],
    "id": [1, 2, 3, 4, 5],
})

RESOLVER = FieldResolver(dataset_id="ds1",
                         columns={"region": "object", "status": "object",
                                  "amount": "float64", "id": "int64"})


def _eval(node):
    return DataFramePredicateEvaluator().evaluate(FRAME, node, RESOLVER)


def _selected_ids(node):
    mask = _eval(node)
    return sorted(FRAME.loc[mask, "id"].tolist())


# ------------------------------------------------------------ comparisons ----

def test_eq_with_null_excluded():
    node = PredicateNode(op="eq", column="region", value="华东")
    assert _selected_ids(node) == [1, 2]


def test_ne_null_is_unknown_not_satisfied():
    node = PredicateNode(op="ne", column="region", value="华东")
    # NULL region (id 4) is UNKNOWN -> NOT selected (SQL semantics alignment)
    assert _selected_ids(node) == [3, 5]


def test_gt_gte_lt_lte_numeric_null_excluded():
    gt = PredicateNode(op="gt", column="amount", value=50)
    assert _selected_ids(gt) == [1, 4]
    gte = PredicateNode(op="gte", column="amount", value=50)
    assert _selected_ids(gte) == [1, 2, 4]
    lt = PredicateNode(op="lt", column="amount", value=50)
    assert _selected_ids(lt) == [3]
    lte = PredicateNode(op="lte", column="amount", value=50)
    assert _selected_ids(lte) == [2, 3]


def test_is_null_and_is_not_null():
    assert _selected_ids(PredicateNode(op="is_null", column="region")) == [4]
    assert sorted(_selected_ids(PredicateNode(op="is_not_null", column="region"))) == [1, 2, 3, 5]
    assert _selected_ids(PredicateNode(op="is_null", column="amount")) == [5]


def test_in_with_null_excluded():
    node = PredicateNode(op="in", column="region", value=["华东", "华北"])
    assert _selected_ids(node) == [1, 2, 3]


# ------------------------------------------------------------ logic ---------
def test_and_combination():
    node = PredicateNode(op="and", args=[
        PredicateNode(op="eq", column="region", value="华东"),
        PredicateNode(op="eq", column="status", value="已完成"),
    ])
    assert _selected_ids(node) == [1]


def test_or_combination_null_semantics():
    node = PredicateNode(op="or", args=[
        PredicateNode(op="eq", column="region", value="华东"),
        PredicateNode(op="eq", column="status", value="已完成"),
    ])
    # rows 1,2,3,4 (row 4: region NULL but status 已完成 -> TRUE); row 5: NULL status, 华南 region -> FALSE
    assert _selected_ids(node) == [1, 2, 3, 4]


def test_null_or_false_is_unknown_not_selected():
    node = PredicateNode(op="and", args=[
        PredicateNode(op="eq", column="region", value="华南"),
        PredicateNode(op="is_null", column="status"),
    ])
    assert _selected_ids(node) == [5]


# ------------------------------------------------------------ validation ----
def test_missing_field_rejected():
    node = PredicateNode(op="eq", column="missing", value="x")
    result = PredicateValidator(RESOLVER).validate(node)
    assert result.status is ValidationStatus.REJECT
    assert result.issues[0].code is SemanticErrorCode.MISSING_FIELD


def test_incompatible_type_rejected():
    node = PredicateNode(op="gt", column="region", value=100)
    result = PredicateValidator(RESOLVER).validate(node)
    assert result.status is ValidationStatus.REJECT
    assert result.issues[0].code is SemanticErrorCode.INVALID_TYPE


def test_inconsistent_in_list_rejected():
    node = PredicateNode(op="in", column="amount", value=[1.0, "x"])
    result = PredicateValidator(RESOLVER).validate(node)
    assert result.status is ValidationStatus.REJECT


def test_string_number_coercion_never_implied():
    node = PredicateNode(op="gt", column="amount", value="100")
    result = PredicateValidator(RESOLVER).validate(node)
    assert result.status is ValidationStatus.REJECT


def test_ambiguous_column_clarifies():
    resolver = FieldResolver(dataset_id="ds1",
                             columns={"a": "float64", "b": "float64"},
                             aliases={"a": ["指标"], "b": ["指标"]})
    node = PredicateNode(op="gt", column="指标", value=1.0)
    result = PredicateValidator(resolver).validate(node)
    assert result.status is ValidationStatus.CLARIFY
    assert result.issues[0].code is SemanticErrorCode.AMBIGUOUS_FIELD


def test_structure_violations_rejected():
    with pytest.raises(ValueError):
        PredicateNode(op="and", args=[PredicateNode(op="is_null", column="region")])
    with pytest.raises(ValueError):
        PredicateNode(op="eq", column="region")  # missing value
    with pytest.raises(ValueError):
        PredicateNode(op="is_null", column="region", value="x")


def test_depth_and_node_budget_enforced():
    deep = PredicateNode(op="and", args=[
        PredicateNode(op="and", args=[
            PredicateNode(op="and", args=[
                PredicateNode(op="and", args=[
                    PredicateNode(op="and", args=[
                        PredicateNode(op="and", args=[
                            PredicateNode(op="and", args=[
                                PredicateNode(op="and", args=[
                                    PredicateNode(op="is_null", column="region"),
                                    PredicateNode(op="is_null", column="status"),
                                ]),
                                PredicateNode(op="is_null", column="amount"),
                            ]),
                            PredicateNode(op="is_null", column="id"),
                        ]),
                        PredicateNode(op="eq", column="region", value="华东"),
                    ]),
                    PredicateNode(op="eq", column="status", value="已完成"),
                ]),
                PredicateNode(op="gt", column="amount", value=1.0),
            ]),
            PredicateNode(op="lt", column="amount", value=999.0),
        ]),
        PredicateNode(op="is_not_null", column="id"),
    ])
    result = PredicateValidator(resolver=RESOLVER).validate(deep)
    assert result.status is ValidationStatus.REJECT
    assert any(i.code is SemanticErrorCode.LIMIT_EXCEEDED for i in result.issues)


# -------------------------------------------------------- normalization -----
def test_normalization_resolves_aliases_and_stabilizes_hash():
    resolver = FieldResolver(dataset_id="ds1",
                             columns={"region": "object", "amount": "float64"},
                             aliases={"region": ["区域"], "amount": ["金额"]})
    from langgraph_langchain.analysis_intelligence.predicate import PredicateNormalizer

    node = PredicateNode(op="and", args=[
        PredicateNode(op="eq", column="区域", value="华东"),
        PredicateNode(op="gt", column="金额", value=10),
    ])
    normalized, fields = PredicateNormalizer(resolver).normalize(node)
    assert normalized["args"][0]["column"] == "region"
    assert normalized["args"][1]["column"] == "amount"
    same, _ = PredicateNormalizer(resolver).normalize(
        PredicateNode(op="and", args=[
            PredicateNode(op="eq", column="region", value="华东"),
            PredicateNode(op="gt", column="amount", value=10),
        ])
    )
    assert normalized == same


# ------------------------------------------------------ sqlite compiler -----
def test_sql_compiler_parameterized():
    node = PredicateNode(op="and", args=[
        PredicateNode(op="eq", column="region", value="华东'; DROP TABLE x;--"),
        PredicateNode(op="gt", column="amount", value=10),
    ])
    where, params = SqlPredicateCompiler().compile(node, RESOLVER)
    assert "DROP" not in where
    assert "华东'; DROP TABLE x;--" in params
    assert "10" in [str(p) for p in params]


# ---------------------------------------------------- dual backend parity ---
def _setup_sqlite(tmp_path):
    db = tmp_path / "parity.db"
    connection = sqlite3.connect(db)
    FRAME.to_sql("events", connection, index=False)
    connection.execute("CREATE UNIQUE INDEX idx_id ON events(id)")
    connection.commit()
    connection.close()
    return str(db)


def test_dual_backend_parity(tmp_path):
    db = _setup_sqlite(tmp_path)
    cases = [
        PredicateNode(op="eq", column="region", value="华东"),
        PredicateNode(op="ne", column="region", value="华东"),
        PredicateNode(op="gt", column="amount", value=50),
        PredicateNode(op="lte", column="amount", value=50),
        PredicateNode(op="is_null", column="region"),
        PredicateNode(op="is_not_null", column="status"),
        PredicateNode(op="in", column="region", value=["华东", "华北"]),
        PredicateNode(op="and", args=[
            PredicateNode(op="eq", column="status", value="已完成"),
            PredicateNode(op="gt", column="amount", value=10),
        ]),
        PredicateNode(op="or", args=[
            PredicateNode(op="eq", column="region", value="华南"),
            PredicateNode(op="is_null", column="amount"),
        ]),
    ]
    for node in cases:
        file_ids = sorted(_selected_ids(node))
        sql_ids = sorted(execute_predicate_sqlite(db, "events", node, RESOLVER))
        assert file_ids == sql_ids, f"parity mismatch for {node.op}: {file_ids} vs {sql_ids}"


def test_sqlite_readonly_boundary(tmp_path):
    db = _setup_sqlite(tmp_path)
    node = PredicateNode(op="eq", column="region", value="华东")
    ids_before = sorted(execute_predicate_sqlite(db, "events", node, RESOLVER))
    # a second execution returns the same rows and the file is unchanged in row count
    ids_after = sorted(execute_predicate_sqlite(db, "events", node, RESOLVER))
    assert ids_before == ids_after
    connection = sqlite3.connect(db)
    count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    connection.close()
    assert count == 5


def test_predicate_contract_builder(tmp_path):
    from langgraph_langchain.analysis_intelligence.predicate import (
        PredicateContractBuilder,
    )

    node = PredicateNode(op="eq", column="region", value="华东")
    contract, result = PredicateContractBuilder().build(
        node, dataset_id="ds1", resolver=RESOLVER
    )
    assert result.status is ValidationStatus.ALLOW
    assert contract.predicate_hash
    assert contract.dataset_id == "ds1"
    assert contract.field_refs[0]["canonical_name"] == "region"


def test_contract_hash_is_dataset_bound():
    from langgraph_langchain.analysis_intelligence.predicate import (
        PredicateContractBuilder,
    )

    node = PredicateNode(op="eq", column="region", value="华东")
    contract_a, _ = PredicateContractBuilder().build(node, dataset_id="ds1", resolver=RESOLVER)
    contract_b, _ = PredicateContractBuilder().build(node, dataset_id="ds2", resolver=RESOLVER)
    assert contract_a.predicate_hash != contract_b.predicate_hash
