# ADMISSION_AND_EVIDENCE_AUDIT — Stage 5 审计

## 1. Admission 真实性

| 审计项 | 结论 | 证据 |
|---|---|---|
| validate_semantic_contracts 被使用 | PARTIAL | admit_intelligence_plan 接受 semantic_contracts 参数；但当前产品入口调用路径未显式传入 temporal/predicate 契约（仅 metric contract admission） |
| 无 bypass | PASS | 6 项绕过测试全部 fail closed |
| Token 绑定 | PASS | admission_token ↔ decision_id；definition_hash↔decision |
| Dataset 绑定 | PASS | decision.dataset_id vs asset.asset_id |
| Session 隔离 | PASS | decision 在 runtime 实例内（跨 session 不可见） |
| None→legacy | PARTIAL | None 仅在"无 resolution 且 bootstrap 关闭"时发生 |

## 2. Executor 再验证

| 审计项 | 结论 |
|---|---|
| tool 层 admission 复验 | PASS（_validate_semantic_admission） |
| 伪造 token 拒绝 | PASS |
| definition hash 篡改拒绝 | PASS |
| dataset 不匹配拒绝 | PASS |
| metric id 不匹配拒绝 | PASS |
| 跨 session 复用拒绝 | PASS |

## 3. Legacy 路径清单

| 路径 | Temporal/Predicate | 准入 | 说明 |
|---|---|---|---|
| 文件（有 resolution） | 不直接使用 | R0 admission gate | semantic resolution 路径 |
| 文件（无 resolution） | ✗ | legacy planner（无语义准入） | 历史兼容 |
| SQLite declared SQL | ✗ | R0 准入（plan→tool） | golden SQL 场景 |
| SQLite 其他 | ✗ | R0 fail closed | 歧义 fail closed |

**结论**：Temporal/Predicate 契约未接入 legacy 路径（by design）；legacy 路径
不存在 Temporal/Predicate 绕过（因为 legacy 不使用这些契约）；但不能通过
legacy 路径获取 Temporal/Predicate 的语义保证。

## 4. Evidence / MetricTrace

| 审计项 | 结论 |
|---|---|
| Evidence 记录 predicate AST | PASS（CanonicalEvidence.metric_traces[].predicate） |
| Evidence 记录 execution_id | PASS |
| Evidence 记录 dataset_id/content_hash | PASS |
| Evidence 记录 definition_version | PASS |
| Evidence 记录 definition_hash | PASS（R0 引入） |
| Evidence 可反向验证 | PASS（verify_metric_evidence） |
| Evidence 反向验证可检测 predicate 篡改 | **FAIL**——predicate 篡改后 verify 仍 ok=True（recompute 只检查 ratio 数值，不检查 predicate 语义一致性） |
| Evidence 反向验证可检测 count final 值篡改 | **FAIL**——count 无中间值可复算，recomputable=False |
| 失败执行产生成功 Evidence | PASS（tool 返回 error，不注册 metric trace） |
