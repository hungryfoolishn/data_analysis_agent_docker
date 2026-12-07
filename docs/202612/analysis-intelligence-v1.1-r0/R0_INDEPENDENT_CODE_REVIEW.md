# R0_INDEPENDENT_CODE_REVIEW — R0 独立代码审查（实现后复核）

> 审查方式：以审计者视角重新检查全部 R0 diff（对照 F-01～F-05 原始复现），并重跑复现脚本。
> 结果：发现 2 个实现缺陷并已修复（见文末），复审通过。

## Trust（1-6）

1. provider 字符串伪造：已移除映射；`grep -n "semantic_bootstrap" integration.py` 仅剩
   判定来源（provider==...）用于 fail-closed 分支，不再授信。✓
2. 直接设置 USER_CONFIRMED：全仓 grep — 仅 integration.py 的 payload-confirmed 分支
   （事件验证后）与 bootstrap 确认流。can_auto_execute 为计算属性，不可赋值。✓
3. 未经认证的确认入口：require_authenticated_actor fail closed；API 端点经 bearer 中间件
   + session-owner 一致性校验。✓
4. 跨用户/Session/Dataset 复用：ledger.find_valid 全字段匹配 + 快照 session+owner 隔离。✓
5. Definition 变化后旧确认：payload/definition hash 不匹配 → INFERRED（A09）。✓
6. Snapshot 恢复不可信 Trust：快照事件必须在调用方可信事件集中验证（pre-R0 快照 fail
   closed）。✓

## Evidence（7-13）

7. MetricTrace 真实产生：engine attrs → tool 构建（无计划/LLM 来源路径）。✓
8. Tool 边界：trace 在 execute 后立即构建并落盘 JSON。✓
9. Parquet 后可找回：trace 为独立 JSON artifact，经 execution_id 关联。✓
10. Registry 持久化：evidence（含 metric_traces）随 runtime session 持久化。✓
11. Report 只引用已注册 evidence：registry 引用校验 + report_records。✓
12. Reverse Verification 检查真实关联：execution/definition hash（对照准入批准集）/
    artifact/可复算。✓
13. 伪造成功 Trace：definition hash 不在批准集 → 验证失败（B13/B14/B15 实测）。✓

## Admission（14-18）

14. Executor 绕过：产品执行边界（runtime tool）强制 token 校验；metric_compute 无 token
    即拒绝。✓
15. None fallback：仅"零语义信号"保留 None→legacy；clarify/reject 显式禁止。✓
16. CLARIFY/REJECT 被 legacy 绕过：outcome 分支在 prepare_file_analysis 直接返回，
    不进入 legacy 分支（代码+测试 C09/C10）。✓
17. DB 静默猜测：三类 sorted() 回退删除；歧义 → SqliteGoalUnsupportedError。✓
18. 异常误判 UNSUPPORTED：PlanningUnsupportedError 仅由 unsupported 分析类型触发；
    内部异常传播（C12 实测 RuntimeError 传播，不包装）。✓

## Compatibility（19-22）

19. 旧 Evidence 可读（additive 字段默认值）。✓
20. 旧 Snapshot fail closed 降级。✓
21. 37-case 保持（100 passed 套件含 37-case）。✓
22. 57-case 无新增退化（分类完全一致）。✓

## 复审中发现并修复的实现缺陷

1. `PlanningClarificationError` 改为 `PlanningBlockedError` 子类时，`__init__` 把字符串
   传给基类的 reasons join → 异常消息逐字符展开；修正为传 questions 列表。
2. `embed_admission` 定义后未接线 → 计划步骤缺 admission_token，tool 全部 fail closed；
   修正为 ALLOW 后立即嵌入。
