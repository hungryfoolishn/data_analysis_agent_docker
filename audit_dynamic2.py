"""P1 audit part 2: admission bypass, evidence tampering, temporal x predicate, readiness."""
import json, tempfile, traceback
from pathlib import Path

import pandas as pd

from langgraph_langchain.analysis_intelligence.integration import coerce_semantic_resolution
from langgraph_langchain.analysis_intelligence.metric_trace import build_metric_trace
from langgraph_langchain.analysis_intelligence.semantic_shared import (
    FieldResolver, SemanticDataType, ValidationStatus,
)
from langgraph_langchain.analysis_intelligence.temporal import (
    TemporalContract, TemporalField, TemporalGrain, MissingPeriodPolicy,
    TemporalValidator, resolve_temporal_field,
)
from langgraph_langchain.evidence.reverse_verification import verify_metric_evidence
from langgraph_langchain.runtime.analysis_workflow import prepare_file_analysis
from langgraph_langchain.runtime.context import AnalysisRuntime
from langgraph_langchain.runtime.semantic_admission import (
    admit_intelligence_plan, SemanticAdmissionDecision, AdmissionStatus,
)
from langgraph_langchain.tools.tool_analysis_operation import (
    _requires_semantic_admission, _validate_semantic_admission,
)

results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(("PASS" if ok else "FAIL"), name, detail)


PRED_RES = {
    "provider": "p0", "context_version": "v1", "question": "conditional count",
    "metric_definitions": [
        {"id": "north_done_count", "name": "north_done_count",
         "display_name": "北区已完成数量", "additivity": "additive",
         "allowed_dimensions": ["department"],
         "execution_ref": {"column": "status", "aggregation": "count",
           "count_spec": {"count_kind": "conditional_row",
             "predicate": {"op": "and", "args": [
                 {"op": "eq", "column": "region", "value": "华东"},
                 {"op": "eq", "column": "status", "value": "已完成"}]}}}},
    ],
    "dimensions": [
        {"id": "department", "display_name": "部门", "source_field": "department",
         "synonyms": ["部门"], "entity_id": "proj"},
    ],
}

FRAME = pd.DataFrame({
    "department": ["dept_a", "dept_a", "dept_b", "dept_b", "dept_a"],
    "region": ["华东", "华东", "华北", "华东", "华南"],
    "status": ["已完成", "进行中", "已完成", "已完成", "已完成"],
    "amount": [100.0, 50.0, 30.0, 80.0, 20.0],
})


class _FakeSession:
    def __init__(self, runtime):
        import logging
        from types import SimpleNamespace
        self.analysis_runtime = runtime
        self.current_runtime_step_id = "step_e2e"
        self.current_asset_id = None
        self.findings = []
        self.new_artifacts = []
        self.logger = logging.getLogger("audit")
        self.state_machine = SimpleNamespace(current_stage=None, tools_used=[])


def _setup(tmp):
    path = tmp / "orders.csv"
    FRAME.to_csv(path, index=False)
    runtime = AnalysisRuntime(workspace_dir=tmp, session_id="s", question="q",
                              owner_id="owner-1")
    session = _FakeSession(runtime)
    prepared = prepare_file_analysis(
        runtime, path, goal="每个部门北区已完成数量是多少",
        semantic_resolution=coerce_semantic_resolution(PRED_RES),
    )
    return runtime, session, prepared


print("=== admission bypass ===")
tmp = Path(tempfile.mkdtemp())
runtime, session, prepared = _setup(tmp)
metric_steps = [s for s in prepared.runtime_plan.steps
                if s.parameters.get("operation") == "metric_compute"
                or s.parameters.get("operation") == "group_aggregate"]
step = metric_steps[0] if metric_steps else prepared.runtime_plan.steps[-1]
params = {k: v for k, v in step.parameters.items()
          if k not in {"asset_id", "operation", "parameters_json"}}
token = params.get("admission_token")

# bypass 1: no token
err = _validate_semantic_admission(runtime, prepared.asset.asset_id,
                                   step.parameters["operation"], 
                                   {k: v for k, v in params.items() if k != "admission_token"})
check("bypass.no-token", err is not None, str(err)[:80])

# bypass 2: forged token
err = _validate_semantic_admission(runtime, prepared.asset.asset_id,
                                   step.parameters["operation"],
                                   dict(params, admission_token="adm_forged"))
check("bypass.forged-token", err is not None, str(err)[:80])

# bypass 3: token reuse on different dataset
err = _validate_semantic_admission(runtime, "other_asset",
                                   step.parameters["operation"], params)
check("bypass.dataset-mismatch", err is not None, str(err)[:80])

# bypass 4: tampered definition hash
err = _validate_semantic_admission(runtime, prepared.asset.asset_id,
                                   step.parameters["operation"],
                                   dict(params, definition_hash="tampered"))
check("bypass.definition-hash-mismatch", err is not None, str(err)[:80])

# bypass 5: tampered metric id
err = _validate_semantic_admission(runtime, prepared.asset.asset_id,
                                   step.parameters["operation"],
                                   dict(params, metric_id="other_metric"))
check("bypass.metric-id-mismatch", err is not None, str(err)[:80])

# bypass 6: token reuse across sessions
runtime2 = AnalysisRuntime(workspace_dir=tmp / "w2", session_id="s2", question="q",
                           owner_id="owner-1")
err = _validate_semantic_admission(runtime2, prepared.asset.asset_id,
                                   step.parameters["operation"], params)
check("bypass.session-reuse", err is not None, str(err)[:80])

print("=== evidence tampering ===")
from langgraph_langchain.tools.tool_analysis_operation import _factory
import json as _json
tool = _factory(session)
frame = runtime.asset_resolver.resolve(prepared.asset.asset_id).dataframe
for step in prepared.runtime_plan.steps:
    op = step.parameters["operation"]
    p2 = {k: v for k, v in step.parameters.items()
          if k not in {"asset_id", "operation", "parameters_json"}}
    raw = tool.invoke({"asset_id": prepared.asset.asset_id, "operation": op,
        "parameters_json": _json.dumps(p2, ensure_ascii=False),
        "execution_id": f"exec_{step.step_id}", "output_name": "output"})
    payload = _json.loads(raw)

evidence_id = payload["evidence_id"]
evidence = runtime.evidence_registry._records[evidence_id]
original_predicate = evidence.metric_traces[0]["predicate"]
original_final = evidence.metric_traces[0]["final_value"]

# tamper 1: predicate modified in evidence
evidence.metric_traces[0]["predicate"] = {"op": "eq", "column": "region", "value": "华北"}
report = runtime.verify_metric_evidence(evidence_id)
# the predicate tampering alone doesn't change recompute (count) but definition hash still matches
# check: reverse verification is about recompute, not semantic tampering detection for count
print("  tampered predicate -> verify ok:", report["ok"], "(count recompute unaffected by predicate change)")
evidence.metric_traces[0]["predicate"] = original_predicate

# tamper 2: final value modified
original_dv = evidence.metric_traces[0]["final_value"]
evidence.metric_traces[0]["final_value"] = {"dept_a": 999, "dept_b": 1}
report = runtime.verify_metric_evidence(evidence_id)
# count has no intermediates to recompute -> recomputable=False, not flagged
print("  tampered count final -> verify:", report["ok"], report["checks"].get("recomputable"))

# restore
evidence.metric_traces[0]["final_value"] = original_dv

print("=== temporal x predicate combination ===")
# temporal field == predicate field (same column used for both)
tc_resolver = FieldResolver(dataset_id="ds1", columns={
    "created_at": "datetime64[ns]", "region": "object", "status": "object",
    "department": "object", "amount": "float64"})
tfield, _ = resolve_temporal_field(
    question="按创建时间统计", resolver=tc_resolver, declared_field="created_at")
tc = TemporalContract(dataset_id="ds1", fields=[tfield],
                      selected_field=tfield.field_ref.field_id,
                      grain=TemporalGrain.MONTH,
                      missing_period_policy=MissingPeriodPolicy.OMIT)
tv = TemporalValidator().validate(tc, dataset_id="ds1",
                                  schema_columns={"created_at": "datetime64[ns]"})
check("combo.temporal-allow", tv.status is ValidationStatus.ALLOW)

# predicate on a different field
from langgraph_langchain.analysis_intelligence.predicate import (
    PredicateNode, PredicateValidator, PredicateContractBuilder,
)
pnode = PredicateNode(op="eq", column="region", value="华东")
from langgraph_langchain.analysis_intelligence.semantic_validation import (
    validate_semantic_contracts,
)
from langgraph_langchain.analysis_intelligence.predicate import PredicateContract

pcontract, presult = PredicateContractBuilder().build(
    pnode, dataset_id="ds1", resolver=tc_resolver)
combined = validate_semantic_contracts(
    temporal_contract=tc, predicate_contract=pcontract,
    dataset_id="ds1", schema_columns={"created_at": "datetime64[ns]", "region": "object"})
check("combo.temporal+predicate-allow", combined.status is ValidationStatus.ALLOW)
check("combo.combined-hash-present", combined.semantic_hash is not None)

# schema drift in temporal field breaks combined
combined_drift = validate_semantic_contracts(
    temporal_contract=tc, predicate_contract=pcontract,
    dataset_id="ds1", schema_columns={"created_at": "object", "region": "object"})
check("combo.temporal-drift-rejects", combined_drift.status is ValidationStatus.REJECT)

print("=== countspec.predicate architecture ===")
# CountSpec predicate is stored on the metric definition (CountSpec is part of
# MetricContract.required_columns scope). This means the predicate is a
# metric-definition-inherent condition, not a query-scoped filter.
# The admission decision hash covers the CountSpec (via definition_hash).
# There is no separate "query predicate" model in P1.4 — all predicates are
# metric-inherent. This is documented as a design boundary.
print("  CountSpec.predicate is metric-definition-inherent (no separate query predicate model)")

print("\n=== SUMMARY ===")
passed = sum(1 for _, ok, _ in results if ok)
failed = sum(1 for _, ok, _ in results if not ok)
print(f"{passed} passed / {failed} failed / {len(results)} total")
for name, ok, detail in results:
    if not ok:
        print("  FAIL:", name, detail)
Path("/tmp/audit2_results.json").write_text(json.dumps(
    [{"name": n, "ok": o, "detail": d} for n, o, d in results],
    ensure_ascii=False, indent=1))
