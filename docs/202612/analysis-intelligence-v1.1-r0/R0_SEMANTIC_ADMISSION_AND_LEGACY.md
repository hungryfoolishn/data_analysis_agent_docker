# R0_SEMANTIC_ADMISSION_AND_LEGACY — R0-C 实施报告（F-04/F-05）

## 统一准入（runtime/semantic_admission.py）

- `admit_intelligence_plan`：对 metric 步骤（metric_compute / 契约驱动 count）逐个校验
  契约 trusted+can_auto_execute；USER_CONFIRMED 需有效 ConfirmationEvent（actor/session/
  dataset/definition hash 绑定）；产出 ALLOW（含 per-definition content hash）或 REJECT
  （机器可读原因）。CLARIFY 由上游 outcome 承载。
- `embed_admission`：ALLOW 后把 admission_token + definition_hash 写入计划步骤参数
  （计划与批准绑定）。
- `runtime.register_semantic_approval`：决策持久化进 task.constraints（随会话持久化）。
- tool 执行时 `_validate_semantic_admission` 复验：token 存在且 allow、dataset 一致、
  metric 已批准、definition_hash 一致 —— Executor 无法绕过（C14/C06/C07）。
- 准入失败 → SemanticAdmissionError（fail closed），绝不包装成 ALLOW（C12）。

## 显式 Outcome 分类（F-05）

| Outcome | 语义 | Legacy fallback |
|---|---|---|
| IntelligencePlanOutcome | 可执行计划（已准入） | — |
| IntelligenceClarifyOutcome | 需澄清 | **禁止** |
| IntelligenceRejectOutcome | 语义拒绝 | **禁止** |
| IntelligenceUnsupportedOutcome | 明确超出智能链范围（如 forecast） | 允许（历史兼容） |
| None | 零语义信号（无 resolution 且 bootstrap 关闭） | 允许 |

- `PlanningUnsupportedError`（constraints.py）：仅 unsupported 分析类型触发；
  其余 PlanningBlockedError（缺列/不可信契约/无效组合/distinct 无键）在 intelligence
  链内转为 RejectOutcome，不再 None→legacy。
- intent NEEDS_CLARIFICATION/NEEDS_EXPLORATION → ClarifyOutcome（不再 legacy 猜测）。
- `PlanningClarificationError` 改为 `PlanningBlockedError` 子类（既有 catch 链兼容）。

## DB 边界（F-04）

- `build_sqlite_plan`：删除 `sorted(schema.tables)[0]`、`sorted(columns)[-1]`、
  trend 列猜测三类静默回退；歧义/不可判定 → `SqliteGoalUnsupportedError`
  （受控 unsupported，列出可用表）。
- DB planner 不生成 metric_compute（无从绕过准入）；只读单查询边界不变。
- DB 语义指标请求的完整接入属 P1（UNIFY 阶段），本轮如实标记为不支持。

## 测试证据

tests/test_semantic_admission.py：C01/C02/C03/C09/C10/C11/C12/C13/C14/C15/C16/C17/C06/C07 —
passed；57-case 与 37-case 回归不变（详见 R0_GROUND_TRUTH_AND_E2E_RESULTS.md）。

## 残余限制

- Tool 层准入覆盖 runtime tool 路径；纯函数 execute_analysis_operation 仍被
  评测/基准直接调用（非产品执行边界，已在文档声明）。
- legacy 基础聚合路径无契约（设计如此）；其结果证据不含 metric trace。
