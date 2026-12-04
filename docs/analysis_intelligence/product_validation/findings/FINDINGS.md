# Findings

## F-1 (P0 product integration — FIXED, e9f9b2e)
Product planning entry bypassed the V1.0 intelligence chain entirely
(zero references in product code). Fixed via integration bridge +
prepare_file_analysis + agent session wiring; fallback semantics unchanged.
Evidence: tests/test_analysis_intelligence_product_integration.py (5 tests incl.
product-level divergence proof).

## F-2 (P1 — documented, superseded)
Legacy DeterministicAnalysisPlanner produces invalid plans for Chinese
questions (group_by captures trailing text) -> PlanValidationError. The
intelligence chain supersedes it when semantic context exists. Control test
documents the legacy behavior; legacy rewrite intentionally NOT done.

## F-3 (P2 — documented)
Unresolvable goals raise PlannerClarificationError (pre-existing agent
contract; agent catches and proceeds to ReAct). Test-documented.

## F-4 (P1 correctness — FIXED, c6064b5)
Exploration fold-back silently bound dimension_candidates[0] when the
requested dimension had no candidate ("group by defect_id" answered "group by
department"). Fixed: explicit NEEDS_CLARIFICATION. Regression test added.

## F-5 (P1 correctness — FIXED, c6064b5 + e9f9b2e follow-ups)
User filters were parsed by the intent but silently dropped by the planner
(wrong numbers without warning). Fixed: filter steps emitted from parsed
filters; unknown filter columns block planning; alias filter terms resolve to
physical columns via the registry. Regression tests added.

## F-6 (P1 correctness — FIXED)
Planner hardcoded expected_output="dataframe"; summarize requires "metric" ->
every summary plan invalid. Fixed from PLAN_OPERATIONS spec. Regression test.

## F-7 (P1 correctness — FIXED)
Overlapping dimension alias matches (销售 inside 销售区域) resolved two
dimensions and made the intent UNSUPPORTED. Fixed: longest match kept, subsumed
matches dropped. Regression test added.

## F-8 (P1 — OPEN, benchmark-verified)
Question-level count semantics (计数) not honored; metric contract aggregation
(sum) executes. 5 benchmark cases classified incorrect.

## F-9 (P0 for ratio products — OPEN)
Ratio metrics execute as mean(value column): defect_density ground truth
SUM/SUM=0.4/0.2 vs computed mean 4.0/2.0. Roadmap R-P0-2.

## F-10 (P1 — OPEN)
Trend runs row-wise on raw rows: no pre-aggregation to declared granularity,
duplicate months and time gaps undetected. Roadmap R-P1-1.

## F-11 (P1 — OPEN)
Zero-base growth outputs inf where growth is undefined. Roadmap R-P1-2.

## F-12 (P2 — OPEN)
No multi-turn session state: scope narrowing silently ignored (MT2 incorrect),
anaphora refused (MT3), time-field corrections unhonored (MT5).

## F-13 (P2 — OPEN)
Parser quirks: 每个月 captures 个 into the group segment; single-char aliases
(月) skipped by the len>=2 guard; 按+granularity markers captured as dimension
terms. Workaround phrasings documented in benchmark cases.

## F-14 (P2 — OPEN)
Drill-down requires a pre-declared VERIFIED relationship; exploration-discovered
dimensions cannot join drill-down (C04 refused honestly).

## F-15 (P0 enabler — OPEN)
No semantic registry bootstrapping for datasets without semantic definitions;
those datasets remain on the legacy path (B06/F06 refusals).

## F-16 (P1 — OPEN)
Claims not yet emitted on the product execution path; claim/evidence binding is
proven at harness level only.
