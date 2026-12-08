# P1_INTEGRATION_AND_ACCEPTANCE — Stage 3/4 集成与验收报告

## 统一验证入口

`analysis_intelligence/semantic_validation.py::validate_semantic_contracts(
temporal_contract, predicate_contract, dataset_id, schema_columns)`：
- 任一 CLARIFY → 组合 CLARIFY；任一 REJECT → 组合 REJECT；INTERNAL_ERROR 不降级；
- 全 ALLOW → 组合 ALLOW + combined semantic hash（temporal_hash + predicate_hash + dataset）。

## Admission 接入

`admit_intelligence_plan(..., semantic_contracts=...)`：
- reject → 整体 REJECT（机器可读原因）；
- clarify → 整体 CLARIFY（不执行）；
- 通过后 metric 步骤照常准入（token 绑定）。
执行器再验证：tool 层 admission token + definition hash 校验不变；
Engine 在执行前对 PredicateNode 做 PredicateValidator 校验（fail closed）。

## 产品入口集成（文件入口）

- `CountSpec.predicate`（P1.4）：semantic resolution 声明 → 桥接 → 契约 →
  planner 生成 `group_aggregate(count_kind=conditional_row, predicate=AST,
  admission_token, definition_hash)` → Engine 执行（DataFrame 后端）→
  MetricTrace（含 predicate AST）→ CanonicalEvidence。
- Schema drift fail closed：谓词列不在当前 schema → 计划拒绝/执行失败
  （test_predicate_schema_drift_fails_closed）。
- 非法谓词 op → validate_general_plan 拒绝 → RejectOutcome → 不执行
  （test_invalid_predicate_rejected_not_executed）。

## 产品入口集成（SQLite 入口）

- `execute_predicate_sqlite`：read-only URI + 参数化 WHERE（declared predicate）；
  只读边界不变；歧义字段 CLARIFY；不支持语义 UNSUPPORTED（fail closed）。
- 完整 DB Semantic Resolution 属后续 UNIFY 阶段（R0 已声明的边界保持）。

## 验收结果

| 验收项 | 结果 |
|---|---|
| 共享契约测试（14） | passed |
| Temporal 测试（19） | passed |
| Predicate 测试（21，含 9 组双后端 parity） | passed |
| 产品 E2E（3） | passed |
| 既有回归（P0/R0 全套） | 211 passed（本轮聚焦运行） |
| 完整 pytest | 见最终数字 |
