# FINAL PRODUCT CAPABILITY ASSESSMENT (G7)

## Verdict: **ACCEPTED_WITH_LIMITATIONS**

## 1. Current product entry

`api_server_langgraph.py` -> `langgraph_agent._Session` ->
`prepare_file_analysis` (analysis_workflow.py) -> intelligence chain (when
semantic context exists) or legacy deterministic planner -> Runtime plan ->
TaskExecutor (real allowlisted operations) -> evidence/report gate.

## 2. Are the V1.0 seven stages really called by the product?

| Stage | Called by product? | Proof |
| --- | --- | --- |
| Semantic contracts | YES (via registry bridge from SemanticResolution) | integration tests |
| Intent understanding | YES (IntentResolver in plan_with_intelligence) | integration tests |
| Constraint-checked planning | YES (IntentPlanner + validate_general_plan) | integration tests |
| Dynamic exploration | YES (dimension candidates + time columns, fold-back) | integration + benchmark tests |
| Plan revision | PARTIAL (bounded ledger exists; product path retries once on time-column blocks) | harness tests |
| Evidence reasoning | NO on product path (harness-level only) — F-16 | P6 report |
| Evaluation | YES as CI regression (benchmark + V1.0 suite) | benchmark runner |

## 3. End-to-end closed loops (proven)

- Group aggregation (sum/avg) with filters, ranking, monthly totals, drill-down
  on declared relationships — across 2 business domains (缺陷/销售) and 15
  dataset variants, verified against independent ground truth.
- Dynamic dimension discovery -> fold-back -> execution (C01-C03, G04).
- Honest refusals: unknown metric/dimension, identifier columns, missing
  relationships, no semantic context (14 rejected cases).

## 4. Module-only / no product-level proof (yet)

- Claim/AnalysisState emission on the product response path (F-16).
- Multi-turn session semantic state (F-12).
- Distinct-value / null-rate / distribution exploration (P4 inventory).

## 5. Numerical correctness

57-case benchmark: 31 pass / 14 rejected / 12 incorrect (all documented).
Sum/avg/ranking/filter/multi-key/monthly totals: fully correct across domains.
Known incorrect: count semantics (F-8), ratio semantics (F-9), trend
granularity (F-10), zero-base growth (F-11), scope narrowing (F-12a).

## 6. Dynamic exploration

Real divergence proven at product level (6 proofs, P4 report); breadth limited
(no distinct-value/null-rate/distribution exploration yet).

## 7. Multi-turn

NOT implemented (no session semantic state); replacement-style follow-ups work
by construction; anaphora/scope/corrections honestly refuse or mis-scope.

## 8. Evidence sufficiency

Harness-level: strong (wrong-claim rejection proven). Product-path: gap
(F-16). Benchmark numeric evidence: complete for all pass cases.

## 9. Cross-dataset generalization

Achieved via the semantic bridge over 15 variants incl. full schema drift (B)
and a second domain with Chinese dimension values (G, 7/7). No semantic
context -> refusal (no guessing). Registry bootstrapping for undefined
datasets is the next unlock (F-15).

## 10. Maturity level

**Level 2 (Verified Analysis) achieved with documented limitations.**
- Level 1 (Executable Analysis): achieved — real product entry plans and executes.
- Level 2: achieved — core metric types verified against independent ground truth.
- Level 3 (Adaptive): NOT yet — exploration adaptivity is narrow (dimensions +
  time columns only); multi-turn feedback loops absent.
- Level 4/5: not assessed (prerequisites missing).

## 11. Top 5 product problems (priority order)

1. **F-15** semantic bootstrapping for semantic-less datasets (biggest usage blocker).
2. **F-9** ratio metric semantics wrong (density-class questions give wrong numbers).
3. **F-12** no multi-turn session state (core conversational analysis scenarios).
4. **F-10** trend granularity semantics (monthly trend questions mis-served).
5. **F-16** claims not emitted on the product path (conclusions not self-verifying at API level).

## 12. Next-stage priorities

See NEXT_PHASE_ROADMAP.md (R-P0-1..3 first).

## 13. Keep frozen

security.py, execution_policy.py, container_manager.py, path_safety.py,
capability_adapter.py, executor budget semantics, RUNTIME_V2_ENABLED default,
B11 contracts, Identity/Path/Worker isolation contracts. The additive runtime
fixes from this round (list group_by, output contract) stay as-is.

## 14. Future standalone projects (not this round)

Runtime V2 enablement; finance pack changes; multi-agent redesign; LLM intent
parsing under deterministic gates (roadmap R-P3-3).

## 15. Unresolved / unverifiable in this round

- Full API/UI E2E with real SSE streaming (planning-path verified via
  _Session; full server startup E2E deferred — no blocking defect expected).
- LLM-assisted intent parsing (out of scope by design).
- Statistical generalization (benchmark is a deterministic floor).
