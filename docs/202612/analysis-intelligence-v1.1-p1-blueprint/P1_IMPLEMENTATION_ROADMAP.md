# P1_IMPLEMENTATION_ROADMAP — P1 实施顺序、依赖与阶段门禁

## 1. 依赖图

```
R0 信任与证据整改（审计 F-01/F-02/F-03 最小闭环）
 │
 ├──────────> P1.0 Temporal Contract
 │               │
 │               ├──> P1.1 Trend Engine ──> P1.2 Growth Rate
 │               │
 └──────────> P1.3 Snapshot Repository（确认事件模型就绪后持久化）
 │
 └──（并行）P1.4 Predicate AST（仅依赖共享校验基座）
 │
 F-04 统一入口 + F-05 准入门 ──> 全部 P1 E2E 验收（文件+DB 双入口）
```

依赖理由：
1. P1.0 是 P1.1/P1.2 的基础（分桶与周期比较都需要 TemporalContract）。
2. P1.2 依赖 P1.1 的桶序列；相邻周期子集可在 P1.1 验收后立即开始。
3. P1.3 必须等 ConfirmationEvent 模型（R0）就绪，否则持久化会把伪造信任固化。
4. P1.4 与时间无关，仅依赖表达式校验基座，可并行。
5. F-04（DB 统一入口）与 F-05（准入门）是所有 P1 E2E 验收的前置，但不阻塞模块级开发。

## 2. 阶段划分（建议 7 个实施阶段）

| 阶段 | 范围 | 进入条件 | 退出条件（门禁） |
|---|---|---|---|
| R0 | ConfirmationEvent 模型+Session 澄清往返 API；bridge 删除 provider 信任映射（伪造回归测试）；MetricTrace 接入 CanonicalEvidence（execution_id/dataset 绑定） | Stage A REJECTED 结论确认 | F-01/F-02 回归测试通过；产品 CLARIFY→CONFIRM→执行 E2E 可用；57-case/37-case 无变化 |
| P1.0 | TemporalContract/Resolution/CLARIFY | R0 完成 | T-01..T-14 全过；37-case 不变 |
| P1.4（并行） | Predicate AST + Conditional Count 扩展（双后端） | 无前置（共享校验基座就位） | P-01..P-14 全过；C-06/C-07/C-13 不变 |
| P1.1 | TrendEngine + trend_bucketed 操作 + legacy 门禁 | P1.0 完成 | TR-01..TR-16 全过；A11/D01/D02 登记翻转 |
| P1.2 | GrowthRateSpec + 序列派生 | P1.1 完成 | G-01..G-12 全过；E06/D05 登记翻转 |
| P1.3 | SnapshotRepository（SQLite 默认）+ TTL/CAS | R0 完成（可与 P1.1/P1.2 并行） | S-01..S-12 全过 |
| UNIFY | DB 统一入口 + 准入门收尾 | P1.0-P1.4 完成 | 双入口 E2E 全过；F-04/F-05 回归测试存在 |

## 3. 各阶段关键交付

- R0：`semantic/confirmation.py`（事件模型）、`analysis_intelligence/integration.py`
  （删 provider 映射）、`evidence/`（metric_trace 适配）、`langgraph_agent.py`+API
  （澄清往返）、回归测试 `tests/test_confirmation_boundary.py`。
- P1.0：`analysis_intelligence/temporal.py`（契约+解析）、Planner 集成、
  `tests/test_temporal_contract.py` + `tests/test_p1_ground_truth.py`（T 段）。
- P1.1：`runtime/trend_engine.py`、`trend_bucketed` 白名单、
  `tests/test_trend_engine.py`（TR 段）。
- P1.2：`runtime/growth_engine.py`、AST `sub` 扩展、`tests/test_growth_engine.py`（G 段）。
- P1.3：`semantic/snapshot_repository.py`（3 实现）、TTL/CAS、`tests/test_snapshot_repository.py`（S 段）。
- P1.4：`runtime/predicate.py`（AST+评估器+SQL 编译器）、CountSpec 扩展、
  `tests/test_predicate.py`（P 段）。
- UNIFY：`sqlite_workflow.py` 重构为资产物化 + 共用链、admission gate、
  双入口 E2E（`tests/test_p1_dual_entry_e2e.py`）。

## 4. 风险与回滚

| 风险 | 缓解 | 回滚 |
|---|---|---|
| R0 改动 langgraph_agent/API 破坏既有会话契约 | 全部 additive；默认行为不变（无澄清时不产生往返） | revert R0 commit |
| trend 翻转引起 57-case 连锁 | 仅登记 A11/D01/D02；其余断言不动 | 保留旧 trend 操作开关 |
| Snapshot 持久化引入并发缺陷 | L1 默认 SQLite 单写者；CAS 测试先行 | 回退 InMemory 实现（接口一致） |
| DB 统一入口破坏 sqlite 既有测试 | 先并行新增路径，切换由开关控制 | 开关回退 |
| 谓词 OR/NULL 语义不一致 | 跨后端参考对齐测试先行（P-02） | 限缩 OR 支持（仅 P1 交付 AND+比较+IS_NULL） |

## 5. 明确不做（P1 范围外）

- NOT 逻辑取反、累计/移动窗口增长率、开放边界时间范围、多时区换算代数。
- PostgreSQL Repository 实际部署（接口就位即可）。
- 任何 P2 遗留（scope narrowing、多轮指代）。
