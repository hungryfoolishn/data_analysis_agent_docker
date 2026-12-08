# P1_IMPLEMENTATION_ROADMAP_STATUS — P1.0+P1.4 实施状态与后续

## 已完成（本轮）

| 阶段 | 状态 | 提交 |
|---|---|---|
| Stage 0 审计与基线 | 完成 | docs P1_IMPLEMENTATION_BASELINE / CURRENT_CODE_PATH_AUDIT |
| Stage 1 共享契约 | 完成（已冻结） | feat(p1): add shared field and expression contracts |
| Stage 2A Temporal | 完成 | feat(p1.0): implement temporal contract and validator |
| Stage 2B Predicate | 完成 | feat(p1.4): implement predicate ast and validator / evaluator+compiler |
| Stage 3 统一验证+Admission | 完成 | feat(p1): unify temporal predicate admission |
| Stage 4 产品入口集成 | 完成 | feat(p1): integrate contracts into product entrypoints |
| Stage 5 测试 | 完成 | test(p1): add temporal predicate ground truth and parity |
| 文档 | 完成 | docs(p1): finalize implementation and audit report |

## 未实施（明确边界）

- P1.1 Trend Engine（消费本轮 TemporalContract.grain/range/missing_period_policy）
- P1.2 Growth Rate（消费桶序列）
- P1.3 Snapshot Platformization（ConfirmationEvent 模型已就位）
- DB Semantic Resolution 完整接入（UNIFY）

## 后续接口承诺

1. P1.1 消费 `TemporalContract`（grain/range/missing_period_policy）与
   `MetricEngine._execute_count/_execute_ratio`（逐桶复用）。
2. P1.2 消费桶序列与 `semantic_shared` 派生（不做新的 AST）。
3. P1.3 将 ConfirmationEvent/Ledger 持久化（模型兼容本轮）。
4. UNIFY 将 File/SQLite 共用 `FieldResolver` + `PredicateEvaluator/Compiler`。
