# Test Execution Summary

## Commands (executed on docker-host, conda env `analysis`)

1. Targeted suites (each phase gate):
   - `python -m pytest tests/test_analysis_intelligence_product_integration.py tests/test_phase1_runtime_integration.py tests/test_b11_1_runtime_closure.py -q` -> 27 passed
   - intelligence + planner suites + dashboard baseline -> 2 failed (frozen pair) / 97 passed / 1 skipped
   - `python -m pytest tests/test_product_validation_benchmark.py -q -s` -> **5 passed; benchmark: total=57 pass=31 rejected=14 incorrect=12 datasets=15**
2. FULL regression: `python -m pytest tests/ -q` -> **2 failed, 2056 passed, 13 skipped** in 1208.39s (20:08).

## Full-regression accounting vs V1.0 freeze baseline (2040 passed / 2 failed / 13 skipped)

| Item | Count |
| --- | --- |
| New tests added this round | 16 (5 product-integration + 1 exploration regression + 4 planning regression + 1 intent regression + 5 benchmark) |
| New failures | **0** |
| New skips | **0** |
| Baseline dashboard failures (NOT new) | test_dashboard.py::test_individual_metrics_endpoints, test_dashboard.py::test_dashboard_display_format |

2056 = 2040 (freeze) + 16 (new). The two dashboard failures are the frozen
baseline pair, identical in nature; they are NOT counted as new.

## Benchmark suite-level acceptance (spec 4.4 / 12)

| Requirement | Threshold | Actual |
| --- | --- | --- |
| Total cases with explicit expected results | >= 50 | 57 |
| Negative / ambiguous tasks | >= 10 | 14 rejected |
| Executed analysis tasks | >= 30 | 43 (31 pass + 12 incorrect) |
| Multi-turn tasks | >= 5 | 5 |
| Dynamic exploration tasks | >= 5 | 7 + 2 divergence-pair tests |
| Business domains | >= 2 | 2 (缺陷分析 + 销售分析) |
| Independent datasets | >= 6 | 6 categories / 15 variants |
| Real product entry E2E | >= 1 | yes (5 product-integration tests incl. _Session-level chain consumption) |
