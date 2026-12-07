# R0_ARCHITECTURE_AND_DATA_FLOW — R0 架构与数据流（实施后实际状态）

## 1. 信任数据流（R0-A 后）

```
Bootstrap 候选
  → CLARIFY（PreparedFileAnalysis.clarification + runtime 持久化 .semantic_clarification.json）
  → 用户通过 Session 确认入口（langgraph_agent.confirm_pending_semantics / API
     POST /sessions/{id}/semantic-confirmation，bearer 认证 + session-owner 一致性校验）
  → require_authenticated_actor（server 派生 owner_id，security.validate_owner_id 校验；
     无身份 fail closed）
  → ConfirmationEvent（不可变；绑定 actor/session/dataset(schema+content hash)/
     payload hash；append-only Ledger + workspace ledger 文件）
  → Trust Resolution（build_registry_from_resolution：semantic_bootstrap 来源仅在
     事件绑定+payload hash 验证通过时 → USER_CONFIRMED；否则 INFERRED）
  → Semantic Admission（ALLOW 需 trusted+can_auto_execute(+有效事件)）
```

已删除：`provider == "semantic_bootstrap" → USER_CONFIRMED` 映射（伪造路径封闭）。

## 2. 证据数据流（R0-B 后）

```
MetricEngine.execute（attrs["metric_evidence"]：口径/中间值/版本，真实执行产出）
  → runtime tool run_analysis_operation
      → admission 复验（token↔注册的 ALLOW decision↔dataset/definition hash）
      → 输出 parquet artifact + <execution_id>.metric_trace.json（结构化元数据旁路文件）
      → MetricTrace（execution_id/dataset_id/content_hash/definition_hash/中间值/终值）
      → CanonicalEvidence（additive: evidence_schema_version="2.0", dataset_id,
         dataset_content_hash, metric_traces[]）
  → EvidenceRegistry（引用校验 → reference_validated；随 runtime session 持久化）
  → Report（report_records 携带 evidence/execution 引用；无 trace 的历史证据标记
     historical_incomplete，不伪造成完整证据）
  → verify_metric_evidence（反向验证：存在性/执行/trace/definition hash↔准入批准集/
     artifact 存在/中间值可复算终值）
```

## 3. 准入数据流（R0-C 后）

```
plan_with_intelligence
  → outcome 分类：
      IntelligencePlanOutcome（含 SemanticAdmissionDecision）
      IntelligenceClarifyOutcome（不执行、不 legacy）
      IntelligenceRejectOutcome（不执行、不 legacy）
      IntelligenceUnsupportedOutcome（唯一允许 legacy fallback 的类别）
      None（仅"零语义信号"：无 resolution 且 bootstrap 关闭）
  → admit_intelligence_plan（metric 步骤逐个校验 → ALLOW/REJECT；token+definition_hash
     绑定写入计划步骤参数）
  → prepare_file_analysis：ALLOW → runtime.register_semantic_approval（task.constraints
     持久化）→ runtime plan 初始化
  → tool 执行时复验 token/definition_hash/dataset → 不匹配即 SemanticAdmissionError
```

## 4. 职责边界（实际落点）

| 职责 | 落点 |
|---|---|
| Bootstrap 候选/澄清 | analysis_intelligence/bootstrap.py |
| 确认事件模型/账本 | analysis_intelligence/confirmation.py |
| Trust 解析 | analysis_intelligence/integration.py（build_registry_from_resolution） |
| Semantic Admission | runtime/semantic_admission.py |
| 指标计算 | runtime/metric_engine.py（未改语义） |
| MetricTrace | analysis_intelligence/metric_trace.py（engine attrs → 结构化） |
| Runtime Tool/证据传递 | tools/tool_analysis_operation.py |
| CanonicalEvidence | evidence/models.py（additive 字段） |
| Evidence Registry | evidence/registry.py（未改存储结构；trace 随 evidence 序列化） |
| Report | evidence/registry.report_records + 既有 report 链（additive） |
| 反向验证 | evidence/reverse_verification.py |

## 5. 与 P1 蓝图的关系

R0 实现了 P1 蓝图的 R0 阶段（B8 路线图）；未实现 Snapshot Repository 持久化（P1.3）、
Temporal（P1.0）、Trend（P1.1）、Growth（P1.2）、Predicate（P1.4）。ConfirmationEvent
模型与 P1.3 领域模型对齐（字段为 P1.3 的子集），后续仅做持久化扩展。
