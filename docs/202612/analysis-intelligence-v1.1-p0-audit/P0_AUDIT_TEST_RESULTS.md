# P0_AUDIT_TEST_RESULTS — Stage A 测试实测记录

> 环境：docker-host `/python/pragrams/data_analysis_agent_v11_p0_audit_design`，
> Conda env `analysis`（Python 3.10 / pytest）。
> 审计基线 `072d43e6`；本轮未修改生产代码与测试。

## 1. 聚焦测试（审计首轮）

命令：`python -m pytest tests/test_p0_ground_truth.py tests/test_product_validation_benchmark.py
tests/test_metric_semantic_contract.py tests/test_count_semantics.py tests/test_ratio_semantics.py
tests/test_metric_engine.py tests/test_semantic_bootstrap.py tests/test_metric_product_integration.py -q`

结果：**98 passed**（约 84.67s）。

| 套件 | 覆盖 |
|---|---|
| test_p0_ground_truth.py | 37-case P0 Ground Truth（2 套件级测试） |
| test_product_validation_benchmark.py | 57-case 回归（5 测试） |
| test_metric_semantic_contract.py | 契约 22 |
| test_count_semantics.py | 17 |
| test_ratio_semantics.py | 16 |
| test_metric_engine.py | 17 |
| test_semantic_bootstrap.py | 14 |
| test_metric_product_integration.py | 6 |

## 2. 完整 pytest（审计轮）

命令：`python -m pytest tests -q --no-header -p no:cacheprovider`（完整输出
`/tmp/audit_full_pytest.log`）。

结果：**2149 passed / 2 failed / 13 skipped**（34m45s，完整日志 `/tmp/audit_full_pytest.log`）。

| 项 | 值 | 与历史基线差异 |
|---|---|---|
| passed | 2149 | 与 P0 交付时实测一致 |
| failed | 2 | 仅冻结 Dashboard 对（test_dashboard.py::test_individual_metrics_endpoints、test_dashboard_display_format），与 P0 基线完全相同，在 072d43e 复现；无新增失败 |
| skipped | 13 | 一致 |
| 新增失败/跳过 | 0 | — |
| 37-case / 57-case | 37/37 通过；57-case 37/14/6 | 与 P0 报告一致 |

## 3. 动态复现记录（审计脚本，非生产代码修改）

| # | 复现 | 结果 |
|---|---|---|
| R1 | provider="semantic_bootstrap" 伪造 semantic_context → build_registry | 产出 USER_CONFIRMED 契约，can_auto_execute=True（F-01 成立） |
| R2 | v1.0 legacy ratio 契约（无 ratio_spec）进入 IntentPlanner | PlanningBlockedError（拒绝规划，无 mean 回归） |
| R3 | intelligence None-outcome（未知指标 N01）→ legacy planner | legacy 抛 PlannerClarificationError（该场景安全） |
| R4 | 英文 goal + 声明 incompatible_dimensions → 链路与 legacy | 链路未拒绝（incompatible 被忽略，F-11）；legacy 生成同结果计划 |
| R5 | DB 入口审读（sqlite_workflow.py） | 无语义链；sorted() 静默猜测回退（F-04） |
| R6 | tool 层 CanonicalEvidence 构造审读 | numeric_values 仅 rows/cols；metric attrs 未进入（F-03） |

## 4. 与历史基线差异

- P0 交付时（072d43e 提交前实测）：2149 passed / 2 failed / 13 skipped。
- 审计轮聚焦测试：98 passed，与 P0 记录一致。
- 完整 pytest：见 §2 最终填写；两个已知 Dashboard 失败与 13 skipped 应维持。

## 5. 已知不稳定/共享状态说明

- `DEFAULT_SNAPSHOT_STORE` 为进程级全局（bootstrap.py:137）：37-case 的 B-12 依赖其
  进程内持久性；测试间通过每次注册生成的唯一 asset_id 隔离，实测无顺序依赖；
  长驻进程存在无界增长风险（F-07）。
- 宏观/financial_agent 集成测试运行较慢（数百秒），审计轮未并行执行其他 pytest 进程
  以避免资源竞争型误报（首轮经验：并行运行曾出现仅并发环境下可复现的失败，
  单文件隔离复跑全部通过）。
