# P1_IMPLEMENTATION_BASELINE — P1.0 + P1.4 基线冻结

> 基线：R0 提交 `cadf74d448b62637ad4dd3db4afe93c89910a310`（分支 `codex/analysis-intelligence-v1.1-r0-hardening`，与远端一致）。
> Worktree：`/python/pragrams/data_analysis_agent_v11_p1_0_p1_4`，分支 `codex/analysis-intelligence-v1.1-p1.0-p1.4`（自 cadf74d 新建，工作区干净）。

## 基线测试实测（cadf74d，本轮运行）

| 套件 | 结果 |
|---|---|
| 聚焦套件（37-case/57-case/R0 专项/P0 专项，133 用例） | 133 passed |
| 完整 pytest | 后台运行 `/tmp/p1_baseline_pytest.log`（R0 最终值参考：2184 passed / 2 frozen Dashboard failed / 13 skipped） |

与历史参考一致；本轮实施后再复跑并记录差异。

## F-01～F-05 → R0 状态（已整改，本轮不得破坏）

| Finding | R0 状态 | P1 联动约束 |
|---|---|---|
| F-01 provider 伪造 | 已封堵（ConfirmationEvent 唯一信任来源） | P1 契约 Hash 不替代信任验证 |
| F-02 确认入口 | Agent 方法 + API 端点（session-owner 边界） | 时间字段确认复用同一机制 |
| F-03 MetricTrace/证据 | Engine→tool→CanonicalEvidence→Registry→反向验证 | P1.4 谓词证据沿用同一链路 |
| F-04 DB 静默猜测 | 已删除 sorted() 回退；SqliteGoalUnsupportedError | SQLite 入口保留 fail closed 边界 |
| F-05 Legacy fallback | 显式 outcome 分类；CLARIFY/REJECT 不 fallback | P1 验证失败不得触发不受控 legacy |

## 实施范围

| 阶段 | 内容 | 主要文件 |
|---|---|---|
| Stage 1 | 共享语义契约（FieldRef/类型系统/AST 预算/三值逻辑/Validation Result/Hash） | analysis_intelligence/semantic_shared.py（新） |
| Stage 2A | Temporal Contract | analysis_intelligence/temporal.py（新） |
| Stage 2B | Predicate AST + 双后端 | analysis_intelligence/predicate.py（新） |
| Stage 3 | 统一验证入口 + Admission 接入 | analysis_intelligence/semantic_validation.py（新）、runtime/semantic_admission.py |
| Stage 4 | 产品入口集成 | semantic_contracts.py（CountSpec.predicate）、constraints.py、metric_engine.py、analysis_operations.py、general_planner.py、evaluation/golden_phase1.py |
| Stage 5 | 测试与 Ground Truth | tests/test_semantic_shared_contract.py 等新测试文件 |
