"""P1 independent audit: dynamic verification script (audit-only, no prod changes)."""
import json, math, sqlite3, tempfile, traceback
from datetime import datetime
from pathlib import Path

import pandas as pd

from langgraph_langchain.analysis_intelligence.semantic_shared import (
    FieldResolver, SemanticDataType, SemanticErrorCode, SemanticValidationResult,
    ValidationStatus, semantic_hash, check_ast_budget, LimitExceededError,
    tri_and, tri_or, tri, types_compatible, literal_semantic_type,
)
from langgraph_langchain.analysis_intelligence.predicate import (
    PredicateNode, DataFramePredicateEvaluator, SqlPredicateCompiler,
    execute_predicate_sqlite, PredicateValidator, PredicateNormalizer,
    PredicateContractBuilder,
)
from langgraph_langchain.analysis_intelligence.temporal import (
    TemporalContract, TemporalField, TemporalGrain, MissingPeriodPolicy,
    TemporalValidator, resolve_temporal_field, resolve_temporal_range,
    TemporalFieldType,
)

results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(("PASS" if ok else "FAIL"), name, detail)


# ===== Section 1: semantic_hash coverage =====
print("=== semantic_hash ===")
base = {"dataset_id": "ds1",
        "temporal": {"grain": "month", "selected": "created_at",
                     "range": {"start": "2026-01-01", "end": "2026-03-15", "timezone": "UTC"}},
        "predicate": {"op": "eq", "column": "region", "value": "华东"}}
h1 = semantic_hash(base)
reordered = {"predicate": base["predicate"],
             "temporal": {"selected": "created_at",
                          "range": {"end": "2026-03-15", "start": "2026-01-01", "timezone": "UTC"},
                          "grain": "month"},
             "dataset_id": "ds1"}
check("hash.key-order-stable", semantic_hash(reordered) == h1)
tz_changed = json.loads(json.dumps(base)); tz_changed["temporal"]["range"]["timezone"] = "Asia/Shanghai"
check("hash.timezone-covered", semantic_hash(tz_changed) != h1)
rng = json.loads(json.dumps(base)); rng["temporal"]["range"]["end"] = "2026-03-14"
check("hash.range-end-covered", semantic_hash(rng) != h1)
lit = json.loads(json.dumps(base)); lit["predicate"]["value"] = "华南"
check("hash.literal-covered", semantic_hash(lit) != h1)
# include_start/include_end boundary flags
bnd = json.loads(json.dumps(base)); bnd["temporal"]["range"]["include_start"] = False
check("hash.boundary-flags-covered", semantic_hash(bnd) != h1)
try:
    semantic_hash({"temporal": {"grain": "month"}})
    check("hash.unbound-rejected", False)
except ValueError:
    check("hash.unbound-rejected", True)

# ===== Section 2: type edges =====
print("=== types ===")
check("type.int-float-compat", types_compatible(SemanticDataType.INTEGER, SemanticDataType.FLOAT))
check("type.str-int-incompat", not types_compatible(SemanticDataType.STRING, SemanticDataType.INTEGER))
check("type.date-timestamp-compat", types_compatible(SemanticDataType.DATE, SemanticDataType.TIMESTAMP))
check("type.nan-is-float", literal_semantic_type(float("nan")) is SemanticDataType.FLOAT)
check("type.inf-is-float", literal_semantic_type(float("inf")) is SemanticDataType.FLOAT)

# ===== Section 3: AST circular / budget =====
print("=== ast budget ===")
circular = {"op": "and"}
circular["args"] = [circular]
caught = False
try:
    check_ast_budget(circular)
except (LimitExceededError, RecursionError):
    caught = True
check("ast.circular-caught", caught)
try:
    check_ast_budget({"op": "and", "args": [{"x": 1}] * 40}, max_nodes=32)
    check("ast.node-budget", False)
except LimitExceededError:
    check("ast.node-budget", True)

# ===== Section 4: dual backend extended parity =====
print("=== parity ===")
frame = pd.DataFrame({
    "id": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    "region": ["华东", "华东", "华北", None, "华南", "华东", "华东", "华北", "华东", None],
    "amount": [100.0, 50.0, 0.0, 80.0, None, 100.5, -1.0, 0.0, 1e10, None],
    "status": ["已完成", "进行中", "已完成", "已完成", None, "已完成", "已完成", "已完成", "已完成", "已完成"],
    "flag": [True, False, True, None, False, True, False, True, None, False],
})
resolver = FieldResolver(dataset_id="ds1", columns={
    "region": "object", "amount": "float64", "status": "object", "flag": "object", "id": "int64"})
tmp = tempfile.mkdtemp()
db = tmp + "/parity.db"
conn = sqlite3.connect(db)
frame.to_sql("events", conn, index=False)
conn.execute("CREATE UNIQUE INDEX idx_id ON events(id)")
conn.commit(); conn.close()

cases = {
    "eq_null_excluded": PredicateNode(op="eq", column="region", value="华东"),
    "ne_null_excluded": PredicateNode(op="ne", column="region", value="华东"),
    "gt_null_excluded": PredicateNode(op="gt", column="amount", value=50),
    "in_null_excluded": PredicateNode(op="in", column="region", value=["华东", "华北"]),
    "empty_in": PredicateNode(op="in", column="region", value=[]),
    "in_with_null_literal": PredicateNode(op="in", column="region", value=["华东", None]),
    "and_null": PredicateNode(op="and", args=[
        PredicateNode(op="is_not_null", column="region"),
        PredicateNode(op="eq", column="status", value="已完成")]),
    "or_null": PredicateNode(op="or", args=[
        PredicateNode(op="eq", column="region", value="华南"),
        PredicateNode(op="is_null", column="amount")]),
    "deep_and_or": PredicateNode(op="and", args=[
        PredicateNode(op="eq", column="region", value="华东"),
        PredicateNode(op="or", args=[
            PredicateNode(op="gt", column="amount", value=10),
            PredicateNode(op="eq", column="status", value="已完成")])]),
    "bool_true": PredicateNode(op="eq", column="flag", value=True),
    "bool_false": PredicateNode(op="eq", column="flag", value=False),
    "negative_amount": PredicateNode(op="lt", column="amount", value=0),
    "large_amount": PredicateNode(op="gt", column="amount", value=1e9),
    "empty_string": PredicateNode(op="eq", column="region", value=""),
}
parity_pass = 0; parity_fail = 0; parity_details = []
for name, node in cases.items():
    try:
        mask = DataFramePredicateEvaluator().evaluate(frame, node, resolver)
        file_ids = sorted(frame.loc[mask, "id"].tolist())
    except Exception as exc:
        file_ids = ["ERROR:" + str(exc)]
    try:
        sql_ids = sorted(execute_predicate_sqlite(db, "events", node, resolver))
    except Exception as exc:
        sql_ids = ["ERROR:" + str(exc)]
    ok = file_ids == sql_ids
    if ok: parity_pass += 1
    else:
        parity_fail += 1
        parity_details.append((name, file_ids, sql_ids))
    check(f"parity.{name}", ok, f"file={file_ids} sql={sql_ids}" if not ok else "")

# ===== Section 5: SQL injection =====
print("=== sql injection ===")
for name, node in [
    ("drop-injection", PredicateNode(op="eq", column="region", value="x'; DROP TABLE events;--")),
    ("or-1-eq-1", PredicateNode(op="eq", column="region", value="华东' OR '1'='1")),
    ("semicolon", PredicateNode(op="eq", column="region", value="a;b")),
]:
    where, params = SqlPredicateCompiler().compile(node, resolver)
    ids = execute_predicate_sqlite(db, "events", node, resolver)
    conn2 = sqlite3.connect(db)
    tables = [r[0] for r in conn2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    rows = conn2.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    conn2.close()
    check(f"sqlsafe.{name}", "events" in tables and rows == 10,
          f"where={where[:50]} tables={tables} rows={rows}")

# quoted column name
frame2 = pd.DataFrame({'weird"col': [1, 2], "id": [1, 2]})
conn3 = sqlite3.connect(db)
frame2.to_sql("quoted", conn3, index=False)
conn3.commit(); conn3.close()
r2 = FieldResolver(dataset_id="ds1", columns={'weird"col': "int64", "id": "int64"})
node2 = PredicateNode(op="gt", column='weird"col', value=1)
try:
    ids = sorted(execute_predicate_sqlite(db, "quoted", node2, r2))
    check("sqlsafe.quoted-column", ids == [2], f"ids={ids}")
except Exception as exc:
    check("sqlsafe.quoted-column", False, str(exc))

# ===== Section 6: temporal semantics =====
print("=== temporal ===")
ANCHOR = datetime(2026, 3, 15, 12, 0, 0)
r = FieldResolver(dataset_id="ds1", columns={
    "created_at": "datetime64[ns]", "closed_at": "datetime64[ns]",
    "updated_at": "datetime64[ns]", "paid_at": "datetime64[ns]",
    "completed_at": "datetime64[ns]", "order_date": "object", "region": "object"})

field, result = resolve_temporal_field(question="按创建时间统计", resolver=r, declared_field="created_at")
check("temporal.explicit-field", field is not None and field.field_ref.canonical_name == "created_at")

field, result = resolve_temporal_field(question="按时间统计", resolver=r)
check("temporal.multi-field-clarify", field is None and result.status is ValidationStatus.CLARIFY)

for term in ["最近7天", "过去7天", "本周", "上周"]:
    rng, err = resolve_temporal_range(term, anchor_time=ANCHOR, grain=TemporalGrain.DAY)
    if rng is None:
        print(f"  {term}: UNSUPPORTED (clarify)")
    else:
        print(f"  {term}: {rng.start}..{rng.end}")

# leap year / DST
rng, err = resolve_temporal_range("2024-02-01~2024-03-31", anchor_time=ANCHOR, grain=TemporalGrain.DAY)
check("temporal.leap-year-parsed", rng is not None and rng.end.startswith("2024-03-31"))

# ZERO policy on non-additive
try:
    resolver2 = FieldResolver(dataset_id="ds1", columns={"created_at": "datetime64[ns]"})
    field, _ = resolve_temporal_field(question="按创建时间统计", resolver=resolver2, declared_field="created_at")
    TemporalContract(dataset_id="ds1", fields=[field], selected_field=field.field_ref.field_id,
                     grain=TemporalGrain.MONTH, missing_period_policy=MissingPeriodPolicy.ZERO,
                     metric_additivity="non_additive")
    check("temporal.zero-non-additive-rejected", False)
except ValueError:
    check("temporal.zero-non-additive-rejected", True)

# contract hash covers missing_period_policy
resolver2 = FieldResolver(dataset_id="ds1", columns={"created_at": "datetime64[ns]"})
field, _ = resolve_temporal_field(question="按创建时间统计", resolver=resolver2, declared_field="created_at")
c1 = TemporalContract(dataset_id="ds1", fields=[field], selected_field=field.field_ref.field_id,
                      grain=TemporalGrain.MONTH, missing_period_policy=MissingPeriodPolicy.OMIT)
c2 = TemporalContract(dataset_id="ds1", fields=[field], selected_field=field.field_ref.field_id,
                      grain=TemporalGrain.MONTH, missing_period_policy=MissingPeriodPolicy.NULL)
from langgraph_langchain.analysis_intelligence.temporal import semantic_hash as _thash
check("temporal.policy-in-hash", _thash(c1) != _thash(c2))

# ===== Section 7: FieldRef cross-dataset =====
print("=== fieldref ===")
r_ds1 = FieldResolver(dataset_id="ds1", columns={"region": "object"})
r_ds2 = FieldResolver(dataset_id="ds2", columns={"region": "object"})
f1, _ = r_ds1.resolve("region")
f2, _ = r_ds2.resolve("region")
check("fieldref.dataset-distinct", f1.identity != f2.identity)

print("\n=== SUMMARY ===")
passed = sum(1 for _, ok, _ in results if ok)
failed = sum(1 for _, ok, _ in results if not ok)
print(f"{passed} passed / {failed} failed / {len(results)} total")
for name, ok, detail in results:
    if not ok:
        print("  FAIL:", name, detail)
Path("/tmp/audit_results.json").write_text(json.dumps(
    [{"name": n, "ok": o, "detail": d} for n, o, d in results], ensure_ascii=False, indent=1))
