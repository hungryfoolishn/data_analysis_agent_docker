# R0_BASELINE_AND_IMPLEMENTATION_SCOPE — R0 基线复核与实施范围冻结

> 审计基线：`072d43e6bcfb657334d12b0d8a5143fbc9092359`。
> 审计与设计提交：`54ebbc7e8a400b03f5c00656768a262dd7539702`（分支 `codex/analysis-intelligence-v1.1-p0-audit-design`，与远端一致）。
> R0 Worktree：`/python/pragrams/data_analysis_agent_v11_r0`，分支 `codex/analysis-intelligence-v1.1-r0-hardening`（自 54ebbc7 新建）。

## 1. Finding 提取（以 54ebbc7 审计文档为准，逐条核对）

| Finding | Severity | 根因 | 代码位置 | 原始复现 | 整改（原文） | 验收 | 阻塞 |
|---|---|---|---|---|---|---|---|
| F-01 provider 字符串伪造 USER_CONFIRMED | P0 | 信任升级以可伪造的 provider 字符串为依据 | integration.py:157-160（54ebbc7） | audit 复现 R1：provider="semantic_bootstrap" → USER_CONFIRMED+can_auto_execute | 信任只接受 ConfirmationEvent；bridge 删除 provider 映射 | A01-A03 回归；伪造路径移除 | 是（P1.3 前置） |
| F-02 确认无真实入口/无绑定/无审计 | P0 | confirm 仅为程序内函数；pending_clarification 无消费方 | bootstrap.py:469；langgraph_agent.py:892 | grep 零调用；澄清仅 logger | ConfirmationEvent+Session 澄清往返+fail closed | A05-A16 | 是 |
| F-03 metric 证据未进 Registry/Report | P1 | 证据止步 frame attrs；CanonicalEvidence 仅 rows/cols；parquet 丢 attrs | tool_analysis_operation.py:98-103；evidence/adapters.py | audit R6 | MetricTrace 并入 CanonicalEvidence+execution_id/dataset 绑定 | B01-B18 | 是 |
| F-04 DB 入口无语义链+静默猜测 | P1 | build_sqlite_plan 正则+sorted() 回退 | sqlite_workflow.py:140-215 | 代码审读 | 删除静默猜测；受控 unsupported；保留只读能力 | C15-C17 | 是 |
| F-05 Legacy 准入未统一 | P1 | None→legacy 无条件接管；双 planner 规则互不可见 | analysis_workflow.py:196-204 | audit R3/R4 | 显式 outcome 分类；仅 unsupported 允许 legacy | C09-C13 | 是 |

## 2. 实际调用链（R0 修改前核验，与审计一致）

```
API semantic_context → coerce_semantic_resolution → prepare_file_analysis
  → plan_with_intelligence（bootstrap：bootstrap_semantics / confirm_bootstrap）
  → build_registry_from_resolution（信任映射 ← F-01 缺陷点）
  → IntentPlanner → PlanningBlockedError→None→legacy（F-05 缺陷点）
  → runtime tool run_analysis_operation → execute_analysis_operation → MetricEngine
  → CanonicalEvidence（rows/cols only ← F-03 缺陷点）→ EvidenceRegistry（内存，随 session 持久化）
  → Report（无 metric 语义）
```

关键函数清单（审计确认）：信任变更=build_registry_from_resolution；bootstrap 确认=confirm_bootstrap；
自动执行判定=MetricContract.can_auto_execute；CLARIFY/REJECT=Intelligence{Clarify,Reject}Outcome；
Engine=MetricEngine.execute；MetricTrace 产生=engine attrs["metric_evidence"]；丢失点=tool 层；
CanonicalEvidence=canonical_from_operation_evidence；Registry=EvidenceRegistry.register；
Report=EvidenceRegistry.report_records；Legacy 接管=prepare_file_analysis 的 None 分支。

## 3. 基线测试（54ebbc7 实测）

| 套件 | 结果 |
|---|---|
| 完整 pytest | 2149 passed / 2 failed（冻结 Dashboard 对）/ 13 skipped（35m04s） |
| 37-case P0 | 37/37（26P/9C/2R/0I） |
| 57-case | 37 PASS / 14 REJECTED / 6 INCORRECT |

与历史记录一致，无差异。

## 4. R0 目标与非目标

目标：F-01～F-05 整改；统一语义准入；Evidence 闭环；真实确认入口；产品 E2E。
非目标：P1.0–P1.4 全部功能；Snapshot 平台化；DB 语义 Planner；多租户身份平台；Runtime/安全/Dashboard 重构。

## 5. 文件变更范围（与 Finding 对应）

| 文件 | Finding |
|---|---|
| analysis_intelligence/confirmation.py（新） | F-01/F-02 |
| analysis_intelligence/bootstrap.py | F-01/F-02 |
| analysis_intelligence/integration.py | F-01/F-05 |
| analysis_intelligence/constraints.py | F-05（PlanningUnsupportedError/Clarification 显式化） |
| runtime/semantic_admission.py（新） | F-05 |
| runtime/analysis_workflow.py | F-05 |
| runtime/context.py | F-01/F-02/F-05 |
| runtime/sqlite_workflow.py | F-04 |
| analysis_intelligence/metric_trace.py（新）、evidence/models.py、evidence/reverse_verification.py（新）、tools/tool_analysis_operation.py、runtime/metric_engine.py、runtime/analysis_operations.py | F-03 |
| langgraph_agent.py、api_server_langgraph.py | F-02（确认入口） |
| tests/* | 回归与验收 |

## 6. 实施依赖

R0-A（确认真实性）先于依赖确认语义的路径；R0-B（证据）先于 Report 验收；
R0-C（准入）与 R0-A/B 并行实现但验收串联在 R0-D E2E。
