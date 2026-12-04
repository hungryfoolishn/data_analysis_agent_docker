# P0_BASELINE — Analysis Intelligence V1.1 P0.0 现状与契约冻结报告

> 阶段：P0.0。本报告冻结实施基线；后续阶段以此为兼容性边界。
> Worktree：`/python/pragrams/data_analysis_agent_v11_p0`，分支 `codex/analysis-intelligence-v1.1-p0`。

## 1. Git 基线（实测）

| 项 | 值 |
|---|---|
| Repository | `hungryfoolishn/data_analysis_agent_docker`（origin，SSH） |
| Blueprint branch | `codex/analysis-intelligence-v1.1-blueprint` @ `eb70de64882a057f324965c551d98009da9d44fb`（实测一致，工作区干净） |
| 上游产品验证基线 | `0032208c`（`codex/analysis-intelligence-product-validation`，worktree `/python/pragrams/data_analysis_agent_product_validation`） |
| 实施分支 | `codex/analysis-intelligence-v1.1-p0`（自 `eb70de6` 新建） |
| 主 checkout | `/python/pragrams/data_analysis_agent`（用户活跃工作区，存在未提交修改；本轮未触碰） |

Blueprint 六份文档全部核实完整（`docs/analysis_intelligence/v1.1/` 下 6 文件）。

## 2. 冻结的 V1.0 产品路径（实测代码链）

```
API (langgraph_agent.py:860-866, semantic_context 随请求进入)
  → coerce_semantic_resolution (integration.py) → SemanticResolution | None
  → prepare_file_analysis (runtime/analysis_workflow.py:125)
      → register_file_asset → scan_schema → asset_columns
      → plan_with_intelligence (integration.py)   # 有语义时
          → build_registry_from_resolution → IntentResolver → exploration fold-back
          → IntentPlanner.plan_from_intent (constraints.py) → validate_general_plan
      → DeterministicAnalysisPlanner (legacy fallback, 语义缺失/链路拒绝时)
  → runtime.initialize_plan → Runtime 步骤执行 (execute_analysis_operation)
  → Evidence/Claim (analysis_intelligence/reasoning.py)
```

## 3. 57-case Benchmark 当前实测基线（本轮重跑）

执行方式：`tests/test_product_validation_benchmark.py`（5 个测试文件内测试全部通过），
另以 `_run_case` 逐 case 生成明细报告 `/tmp/p0_57case_baseline.json`（57 项逐条记录：
case_id/dataset/question/expected/actual/limitation/plan/outcome）。

| 分类 | 数量 | 与上轮记录 |
|---|---|---|
| PASS | 31 | 一致 |
| REJECTED | 14 | 一致 |
| INCORRECT | 12 | 一致 |

12 个 INCORRECT 全部为已登记的 known limitation（A11/D02/D03-zero-base/E03/E04/E06/F04/MT2/MT5/A07 等），
无未解释差异；基线可复现。

已知 INCORRECT 分类明细（与上轮一致）：
- A07/B04/C07/E03/F04：count 语义未生效（sum 执行）
- E04：ratio 语义未生效（mean 执行）
- A11/D01/D02：trend 行级执行缺陷
- E06/D05：zero-base growth 产出 inf
- MT2/MT5：scope narrowing / time-field correction 不支持

## 4. 完整 pytest 基线（本轮实测）

（见文末「实测结果」节；以上一轮记录 2056 passed / 2 failed / 13 skipped 为历史参考。）

## 5. 冻结模块清单（本轮不修改）

- Runtime Security / Identity / Authorization / Path Boundary
- Worker / Sandbox / Docker Worker / Capability Adapter / Tool Execution Budget
- B11 Multi-Agent、Dashboard 相关能力（含其 2 个冻结失败测试）
- `RUNTIME_V2_ENABLED` 默认关闭策略
- `build_data_profile`（bootstrap 仅复用）
- `coerce_semantic_resolution` 校验行为
- 57-case Benchmark 的 Ground Truth 数值与 case 定义语义

## 6. 兼容性要求（旧版行为兼容清单）

1. 旧 `MetricContract`（definition_version 1.0.0，无 count_spec/ratio_spec）读取与校验行为不变。
2. 旧 SemanticResolution 输入（execution_ref 仅 column/aggregation）桥接行为不变。
3. Legacy Planner fallback 保留；intelligence 链不可规划时降级 legacy（语义缺失且 bootstrap 未启用时行为完全不变）。
4. `validate_general_plan` 白名单只做加法扩展（group_aggregate 参数、新增 metric_compute）。
5. Evidence/Claim 既有字段与消费者不变；新增字段仅 additive。
6. API 契约不变；CLARIFY 以新增字段（PreparedFileAnalysis.clarification / reject_reasons）回传。
7. 聚合 ratio 字符串（aggregation="ratio" 且无 ratio_spec）迁移期拒绝规划（宁拒不错），不再静默映射 mean。

## 7. 计划修改文件范围（P0 全阶段）

| 文件 | 阶段 | 变更 |
|---|---|---|
| `tests/product_validation_datasets.py` | P0.0 | 追加 P0 数据集字面定义（status/ratio_demo/zero_den/alias_conflict/c_large_no_entity/c_region_code/x_anon），不动既有 case |
| `langgraph_langchain/analysis_intelligence/semantic_contracts.py` | P0.1 | CountSpec/RatioSpec/Provenance/SemanticStatus/definition_version（向后兼容） |
| `tests/test_metric_semantic_contract.py` | P0.1 | 契约单元测试 |
| `langgraph_langchain/analysis_intelligence/constraints.py` | P0.2/P0.3 | IntentPlanner 按 count_spec/ratio_spec 生成计划；clarification 通道 |
| `langgraph_langchain/runtime/analysis_operations.py` | P0.2/P0.3 | group_aggregate count 四口径；metric_compute 执行路径；Evidence attrs |
| `langgraph_langchain/runtime/general_planner.py` | P0.2/P0.3 | metric_compute 白名单；group_aggregate 参数校验扩展 |
| `langgraph_langchain/runtime/metric_engine.py` | P0.4 | 受限 AST/DAG 校验 + 确定性执行（独立领域无关模块） |
| `langgraph_langchain/analysis_intelligence/bootstrap.py` | P0.5 | 候选生成/澄清/确认/Snapshot |
| `langgraph_langchain/analysis_intelligence/integration.py` | P0.5 | bootstrap 挂接；clarify/reject outcome |
| `langgraph_langchain/runtime/analysis_workflow.py` | P0.6 | PreparedFileAnalysis 新增 clarification/reject_reasons；bootstrap 开关 |
| `langgraph_langchain/analysis_intelligence/reasoning.py` | P0.6 | EvidenceRecord additive 字段（definition_version/calculation/warnings） |
| `langgraph_langchain/langgraph_agent.py` | P0.6 | 澄清回传（additive） |
| `tests/test_p0_ground_truth.py` 等 | P0.2-P0.7 | 新增测试 |

不在范围内：docs/ 外的任何冻结模块。

## 8. P0.0 验收对照

- [x] Blueprint 六份文档确认
- [x] 57-case 重新执行，逐项记录（31/14/12，与上轮一致）
- [x] 完整 pytest 基线执行（见下）
- [x] P0 数据集字面定义与验收矩阵第 1 节逐行一致（6/2/3/2 行数据）
- [x] 冻结模块清单明确
- [x] V1.0 兼容性清单明确
- [x] 产品调用链完整追踪（见第 2 节）

## 实测结果（完整 pytest 基线，P0.0 时点）

命令：`conda activate analysis && python -m pytest tests -q`（P0 worktree，耗时 22m58s）

| 结果 | 数量 | 说明 |
|---|---|---|
| passed | 2056 | 与历史记录一致 |
| failed | 2 | 冻结 Dashboard 对（`test_dashboard.py::test_individual_metrics_endpoints`、`test_dashboard_display_format`）——与本轮无关的冻结失败，维持原分类 |
| skipped | 13 | 与历史记录一致 |

**基线结论：本轮起点与上轮记录（2056/2/13）完全一致，无未解释差异。**
