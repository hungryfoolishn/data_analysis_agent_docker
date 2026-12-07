# R0_DATA_COMPATIBILITY_AND_MIGRATION — R0-D 数据兼容与迁移报告

## 向后兼容实测

| 旧数据 | 行为 | 结论 |
|---|---|---|
| 旧 MetricContract（v1.0，无 spec） | 契约层按旧规则校验；planner 行为不变 | ✓（37-case/57-case 回归 + P0 兼容测试） |
| 旧 SemanticResolution（无 count/ratio spec） | 桥接不变；trust=trusted_definition（external provider） | ✓ |
| 旧 CanonicalEvidence（无 metric_traces/evidence_schema_version） | additive 字段默认值读取；反向验证标记 historical_incomplete | ✓（B12 测试） |
| 旧 Evidence Registry 记录 | registry 未改存储结构；记录可读 | ✓ |
| 旧 Parquet Artifact | 与 trace 文件通过 execution_id 关联；旧 artifact 无 trace → evidence 缺 trace 标记 | ✓ |
| 旧 Report | 仍可读取；其证据引用链保持 | ✓ |
| pre-R0 语义快照（无 session/owner/事件绑定） | fail closed：不恢复确认语义，重新 bootstrap | ✓（_snapshot_events_valid） |
| 历史 USER_CONFIRMED 状态（无事件支撑） | 不自动补造事件；bridge 视为 INFERRED；需要确认语义的执行 fail closed | ✓ |

## 迁移

- 无数据库 schema 变更：ConfirmationEvent / admission decision 均为进程内+会话文件
  （workspace ledger / task.constraints），旧数据不受影响，可重复执行。
- 原始 Evidence/Report 无丢失、无改写、无默认授予信任。

## 故障处理矩阵

| 故障 | 行为 |
|---|---|
| ConfirmationEvent 写入失败 | 异常抛出（确认不生效；fail closed） |
| Evidence Registry 写入失败 | registry.register 抛 EvidenceRegistryError（tool 调用失败可见） |
| Artifact 写入失败 | 反向验证 B17 报告 artifact missing |
| 准入决策丢失 | tool 端 unknown admission decision → 拒绝执行 |
| 重复请求 | 确认幂等（A15）；evidence 注册幂等约束（B16）；重复执行产生独立 trace（B10） |
| 部分成功 | 无 metric trace 的证据标记 historical_incomplete，不作为完整成功呈现 |
| 重试 | 新 execution_id → 新 trace，不混淆 |
