# Datasets and Golden Benchmark (G2)

## Overview

Deterministic, reproducible synthetic business datasets with INDEPENDENT
hand-computed ground truths. No randomness; no ground truth is ever derived
from agent/planner logic. Runner: `tests/test_product_validation_benchmark.py`
(+ `tests/product_validation_datasets.py`).

## Dataset matrix (6 categories, 15 variants)

| Dataset | Business theme | Schema style | Known quality issues |
| --- | --- | --- | --- |
| A | 软件缺陷分析 (standard naming) | department/application/product_line/person/month/defect_count/workload/severity | null workload rows |
| B | 软件缺陷分析 (完全不同命名) | dept_name/app_code/product/engineer/report_date/bugs/man_days | schema drift vs A |
| C (+control, +large 240-row) | 缺陷分析 + 未声明维度 | A + region/channel/customer_type (+ defect_id high-cardinality ID) | undeclared dims; identifier column; control without region |
| D (+gap, +multi_time, +growth, +zero_base) | 时间序列 | month/defect_count/workload | missing month, duplicate month, 3 plausible time fields, zero-base month |
| E | 复杂指标 | department/defect_count/workload | zero denominator, ratio semantics |
| F (+nulls, +dups, +unbound) | 低质量/歧义 | various | null-heavy dims, exact duplicates, unbindable metric, ambiguous col1/col2 |
| G | 销售与客户分析 (第二业务领域) | region_name(中文值)/channel_name/salesman/order_month/revenue/order_count/customer_type | Chinese dimension values |

## Case counts (57 total)

| Category | Count | Requirement |
| --- | --- | --- |
| Real analysis tasks (executed) | 43 (31 pass + 12 incorrect) | >= 30 |
| Negative / ambiguous / refusals | 14 rejected | >= 10 |
| Multi-turn | 5 (MT1a/b, MT2, MT3, MT5) | >= 5 |
| Dynamic exploration | 7 (C01-C07 + divergence-pair tests) | >= 5 |
| Business domains | 2 (缺陷分析 + 销售分析) | >= 2 |
| **Total** | **57** | >= 50 |

## Ground truth mechanism

Every `BenchmarkCase.expected*` is a hand-computed literal with the derivation
in a comment (e.g. `dept_a: 3+5+4=12`). Ground truths were audited against the
literal rows; one transcription error (C01 east/west) was caught by the
independent verification itself and corrected. Floating comparisons use a
1e-9 tolerance; rankings compare exact order; trend cases verify periods,
values, time-column binding and pct_change semantics.

## Verdict taxonomy (honest classification)

- `pass` — executed and equals ground truth (or refusal IS the specified correct behavior).
- `rejected` — the intelligence chain refused to plan; nothing executed.
- `incorrect` — executed but wrong; a DOCUMENTED known limitation (never hidden, never counted as pass).

## Machine-readable artifact

`docs/analysis_intelligence/product_validation/datasets/benchmark_results.json`
(written by the runner; includes per-case verdict, plan, actual values).
