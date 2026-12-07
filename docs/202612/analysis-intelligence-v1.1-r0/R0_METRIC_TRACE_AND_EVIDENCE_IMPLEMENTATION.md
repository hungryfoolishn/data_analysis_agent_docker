# R0_METRIC_TRACE_AND_EVIDENCE_IMPLEMENTATION — R0-B 实施报告（F-03）

## 实现

### MetricTrace（analysis_intelligence/metric_trace.py）
- 由真实执行结果构建（engine attrs["metric_evidence"]），tool 边界补充
  execution_id/dataset_id/dataset_content_hash/definition_hash；无证据帧 → None
  （不伪造）。字段覆盖：trace_id/execution_id/metric_id/definition_version/hash/
  dataset/group_by/intermediate_values(num/den/input_scope/condition)/final_value/
  warnings/status/created_at。

### 传递与持久化
- runtime tool `run_analysis_operation`：
  1. 输出 parquet artifact（数据产物）；
  2. `<execution_id>.metric_trace.json`（语义执行元数据，artifact 旁路文件）；
  3. CanonicalEvidence 扩展（additive）：evidence_schema_version="2.0"、dataset_id、
     dataset_content_hash、metric_traces[] —— 与 artifact 通过 execution_id 关联。
- DataFrame attrs 不再是唯一载体：Trace 以显式 JSON 传递，序列化不丢失（B03）。
- EvidenceRegistry：trace 随 evidence 记录持久化（session 持久化链路），重复注册受
  registry 幂等约束；失败执行不产生成功 trace（B11——拒绝路径无计划无执行）。

### Report 集成
- report_records 链路携带 evidence/execution 引用（既有机制），metric_traces 通过
  evidence 可检索；Report 不重新构造口径（口径来自 trace）。
- 无 MetricTrace 的历史证据 → 反向验证标记 historical_incomplete（B12），不伪造成
  完整证据。

### 反向验证（evidence/reverse_verification.py）
`runtime.verify_metric_evidence(evidence_id)` 校验：
- evidence 存在；execution 存在；
- MetricTrace 存在（否则 historical_incomplete）；
- definition_hash ∈ 注册的 ALLOW 准入批准集（dataset 绑定）——B14 篡改必失败；
- artifact 存在（B17）；
- ratio trace 可由中间值复算终值（B15 篡改必失败）。

## 测试证据

tests/test_metric_trace_evidence.py（B01-B18 子集，真实 Engine + 真实 Registry +
真实 tool 链，无 evidence 链 mock）：10 passed。关键链路：产品入口
prepare_file_analysis → plan → tool → parquet+trace 文件 → CanonicalEvidence →
Registry → verify_metric_evidence。

## 残余限制

- Registry 持久化依托 session 快照（runtime._persist）；独立于 session 的长期证据库
  属 P1.3 范围。
- Report 用户可见层未新增 trace 展示（底层引用链已可追溯）。
- count trace 无中间值复算（行数即结果，标记 recomputable=false 属预期）。
