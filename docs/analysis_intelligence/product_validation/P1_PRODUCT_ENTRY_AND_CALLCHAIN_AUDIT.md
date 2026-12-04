# P1 — Product Entry and Call-Chain Audit

## Product entries (code-verified)

| Entry | Location | Role |
| --- | --- | --- |
| FastAPI API server | api_server_langgraph.py | session create/restore, file upload, question submit, SSE stream |
| Agent session | langgraph_langchain/langgraph_agent.py::_Session (constructor) | session/context; plans deterministic analysis for uploaded files |
| Planning entry | langgraph_langchain/runtime/analysis_workflow.py::prepare_file_analysis | register asset -> plan -> initialize Runtime plan |
| SQLite entry | runtime/sqlite_workflow.py::prepare_sqlite_analysis | sqlite assets (out of scope here) |
| Runtime execution | AnalysisRuntime -> TaskExecutor -> StructuredTaskExecutor -> run_analysis_operation | real execution |
| Report gate | runtime/analysis_report.py | analysis report validation |
| Semantic layer | semantic/providers.py (SemanticContextProvider: LocalFile/Mock) -> SemanticResolution | semantic definitions (was prompt-text-only) |

## G1 finding F-1 (P0 product-integration gap, FIXED)

**Before remediation:** zero product code referenced the analysis_intelligence
package. `prepare_file_analysis` went straight to
`DeterministicAnalysisPlanner`; the V1.0 chain (semantic contracts, intent,
constraint-checked planning, exploration fold-back) existed only as internal
modules consumed by tests. The product entry therefore bypassed V1.0 entirely.

## G1 remediation (this branch)

1. NEW `analysis_intelligence/integration.py`:
   - `build_registry_from_resolution`: bridges the product `SemanticResolution`
     into a `SemanticRegistry`. Only definitions that bind to real asset
     columns are bridged; ambiguous definitions are skipped WITH recorded
     reasons (never guessed). Declared-but-undeclared-dimension compatibility
     is preserved as a domain fact; column existence is verified before any
     plan uses it.
   - `plan_with_intelligence`: full chain — intent -> bounded exploration ->
     fold-back -> IntentPlanner -> (authoritative) plan validation, with a
     single verified-time-column retry for trend. Any block degrades to the
     legacy planner with a full audit trace.
   - `coerce_semantic_resolution`: safe conversion of the session
     `semantic_context` payload; anything invalid -> None (legacy path).
2. `analysis_workflow.prepare_file_analysis`: optional `semantic_resolution`
   parameter; intelligence plan preferred when it validates; legacy planner
   otherwise. `PreparedFileAnalysis` gains additive fields
   `used_intelligence_plan` and `intelligence_trace`. No-resolution behavior is
   byte-identical to the frozen path.
3. `langgraph_agent._Session`: passes
   `coerce_semantic_resolution(semantic_context)` into the planning entry and
   records `file_analysis_intelligence`.

## G1 finding F-2 (legacy planner Chinese gap, DOCUMENTED)

`DeterministicAnalysisPlanner` parses Chinese questions with regexes that
capture trailing text as group_by (e.g. "每个部门的缺陷数量是多少" ->
group_by="部门的缺陷数量是多少") -> `PlanValidationError` -> the agent catches
and proceeds with no deterministic plan. The intelligence chain is what makes
Chinese planning work on this entry; the legacy failure is now documented by a
control test (not fixed in the legacy planner — the intelligence chain
supersedes it when semantic context exists).

## G1 finding F-3 (unresolvable goals)

Unresolvable goals raise `PlannerClarificationError` from the legacy planner
(pre-existing contract; the agent catches it and proceeds to the ReAct loop).
The intelligence chain refuses to plan such goals (intent NEEDS_CLARIFICATION
-> fallback) and never invents metrics. Test-documented.

## Real call chain (post-remediation, verified by tests)

```
User question (+ semantic_context from provider)
  -> _Session.__init__ (langgraph_agent.py)
  -> coerce_semantic_resolution(semantic_context)
  -> prepare_file_analysis(goal, semantic_resolution)
       -> register_file_asset (bounded read, SnapshotStore persistence)
       -> plan_with_intelligence:
            build_registry_from_resolution (bridge, skip-with-reason)
            IntentResolver.resolve (provenance per field)
            [NEEDS_EXPLORATION] SchemaExplorationEngine + ExplorationDecider fold-back
            IntentPlanner.plan_from_intent (compatibility/column/granularity gates,
                authoritative validate_general_plan, verified-time-column retry)
       -> fallback: DeterministicAnalysisPlanner (unchanged contract)
       -> general_plan_to_runtime_plan -> runtime.initialize_plan
  -> Runtime TaskExecutor (real allowlisted operations)
  -> Evidence/verification pipeline -> report gate
```

## Call-chain tests (tests/test_analysis_intelligence_product_integration.py)

1. `test_product_entry_consumes_intelligence_chain_and_computes_ground_truth` —
   intelligence plan consumed (used_intelligence_plan=True), plan
   inspect->group_aggregate(department, defect_count, sum), REAL execution
   matches hand-computed ground truth {dept_a: 12.0, dept_b: 16.0}.
2. `test_product_entry_without_semantic_resolution_keeps_legacy_path` — frozen
   behavior unchanged.
3. `test_unresolvable_goal_degrades_to_legacy_with_trace` — no invented metric;
   legacy clarification contract preserved.
4. `test_dynamic_dimension_discovered_by_exploration_changes_plan` —
   **divergence proof at product level**: undeclared `region` column discovered
   by real exploration, folded into the plan, real execution {east: 12.0,
   west: 16.0}.
5. `test_control_dataset_without_dimension_column_does_not_guess` — control
   experiment: same question without the region column -> no invented
   dimension; legacy validation error (documented).

## Capability boundary (honest)

The intelligence chain now plans deterministically ONLY when the semantic
context binds to real columns; for arbitrary user data without semantic
definitions the legacy path remains. Semantic-registry bootstrapping for
undefined datasets is deferred to the roadmap (it is new capability, not a
defect fix).

## G1 Gate: PASS (with documented limitations)
