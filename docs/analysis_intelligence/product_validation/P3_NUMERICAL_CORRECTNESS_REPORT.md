# P3 — Numerical Correctness Report (G3)

Command: `python -m pytest tests/test_product_validation_benchmark.py -q -s`
Artifact: `docs/analysis_intelligence/product_validation/datasets/benchmark_results.json`

## Result

**57 cases: 31 pass / 14 rejected / 12 incorrect (documented limitations).**
Every executed case was compared against INDEPENDENT hand-computed ground truth
(1e-9 tolerance). Ground truths are literals in
`tests/product_validation_datasets.py`; the runner never reuses planner logic.

## Per-metric-type correctness

| Metric type | Cases | Result |
| --- | --- | --- |
| Sum (group by, incl. Chinese values + monthly) | A01-A03, A12, B01, B02, E01, E05, G01, G02, G05 | PASS |
| Average (null handling) | A06, B05, E02 | PASS — nulls excluded by documented mean rule; zero-workload row included |
| Count | A07, B04, C07, E03, F04 | INCORRECT — question-level count semantics not honored; metric contract aggregation (sum) executes. Known limitation F-8 |
| Ranking (top-N, desc) | A08, B03, G03 | PASS — order exact, aggregated-column binding correct (`{metric}_{agg}` + producer-output ref) |
| Filter + aggregate | A09, A13 | PASS (after fix F-5: alias filter column resolves to physical column; filter step emitted before aggregation) |
| Multi-dim aggregation (multi-key) | A10 | PASS |
| Drill-down (declared VERIFIED path) | A10, F05(refused without relationship), C04(refused for dynamic dim) | PASS/refusals correct — see F-14 |
| Dynamic dimension sums | C01-C03, C07, F03, G04 | PASS — exploration-discovered dims produce correct numbers (post-fix F-4) |
| Trend (row-level op) | A11, D01, D02 | INCORRECT — op runs row-wise on raw rows; monthly aggregate intent not met; duplicate months and missing months not detected. F-10 |
| MoM growth (one row/month) | D03 | PASS — value_pct_change matches ground truth |
| Growth with zero base | E06 | INCORRECT — system outputs inf where growth is undefined. F-11 |
| Ratio (defect density) | E04 | INCORRECT — planner computes mean(defect_count) instead of SUM(numerator)/SUM(denominator). F-9 |
| Cross-domain sales (Chinese values) | G01-G07 | PASS (7/7) |

## Silent-wrongness defects found and FIXED during G3

1. **F-4 silent dimension binding** — exploration fold-back bound
   `candidates[0]` when the requested dimension had no candidate: "group by
   defect_id" silently answered "group by department". Fixed: refusal with
   explicit ambiguity (NEEDS_CLARIFICATION). Regression test in exploration suite.
2. **F-5 silent filter drop** — intent parsed user filters but the planner
   ignored them (wrong numbers with no warning). Fixed: filter steps emitted
   from parsed filters; unknown filter columns BLOCK planning; alias filter
   terms resolve to physical columns via the registry.
3. **F-6 summarize output contract** — hardcoded `expected_output="dataframe"`
   made every summary plan invalid. Fixed: output type taken from
   PLAN_OPERATIONS spec.
4. **F-7 overlapping alias matches** — 销售 inside 销售区域 resolved two
   dimensions and poisoned the intent (UNSUPPORTED). Fixed: longest match kept,
   subsumed matches dropped.

## Incorrect-classified cases are defects, not failures of the benchmark

The 12 `incorrect` verdicts are real product limitations deliberately kept
visible (count semantics, ratio semantics, trend granularity, zero-base
growth, scope narrowing, time-field correction). Each maps to a roadmap entry;
none is masked as a pass.

## G3 Gate: PASS (with documented incorrect-classified limitations)
