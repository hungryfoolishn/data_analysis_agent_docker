# P0_INDEPENDENT_CODE_AUDIT_REPORT — Analysis Intelligence V1.1 P0 独立代码审计

> 审计人：Codex（独立审计轮，非 P0 实施轮结论复述）。
> 审计基线：`072d43e6bcfb657334d12b0d8a5143fbc9092359`，分支 `codex/analysis-intelligence-v1.1-p0`。
> 审计 worktree：`/python/pragrams/data_analysis_agent_v11_p0_audit_design`
> （分支 `codex/analysis-intelligence-v1.1-p0-audit-design`，自 072d43e 新建，工作区除新增审计产物外干净）。
> 基线核验：目标 commit 存在、与远端 `origin/codex/analysis-intelligence-v1.1-p0` 一致；
> 远端无该分支的后续提交（`git ls-remote` 仅 072d43e）。

## 0. 最终审计结论

**REJECTED（限定范围）— 触发门禁条件："用户确认可信边界不成立"。**

- 触发项：审计范围 C1 —— `USER_CONFIRMED` 信任在产品路径上不可由真实用户产生
  （F-02），且存在可伪造的信任升级路径（F-01：provider 字符串映射）。
- 其余审计范围结论：范围 A/B（契约与引擎）**PASS**；范围 D（Evidence）**PARTIAL**；
  范围 E（Legacy 准入）**PARTIAL**；范围 F（DB 入口）**FAIL（未接入）**；
  范围 G（Ground Truth/回归）**PASS**（数据独立复核一致）；范围 H **PASS with notes**。
- 按 Stage A→B 门禁：REJECTED 时仍完成 P1 问题分析与概念设计；阻断问题（F-01/F-02/
  F-03/F-04/F-05/F-10）已列为 P1 设计前置依赖；P0 的有缺陷行为（bootstrap 信任来源、
  metric 证据持久化缺口）在 P1 设计中**不作为稳定接口**。
- 语义执行核心（Metric Contract/Engine/Count/Ratio）经审计**未发现静默错误计算路径**。

## 1. 实际调用链（以代码为准）

### 1.1 文件入口（P0 已接入语义链）

```
API semantic_context (langgraph_agent.py:876-897)
  → coerce_semantic_resolution (integration.py) → SemanticResolution | None
  → prepare_file_analysis (runtime/analysis_workflow.py:135-215)
      → register_file_asset → scan_schema → asset_columns
      → plan_with_intelligence (integration.py:224+)
          → [resolution None & bootstrap on] bootstrap_semantics (bootstrap.py)
              → S1-S6: build_data_profile → 候选 → ClarifyOutcome / 快照命中 / user_bindings
          → build_registry_from_resolution (integration.py:104+)
              → _count_spec_from_ref/_ratio_spec_from_ref → MetricContract v1.0/v1.1
              → 信任映射：provider=="semantic_bootstrap" → USER_CONFIRMED（F-01 缺陷点 :157-160）
          → IntentResolver (intent.py) → count_request 检测
          → IntentPlanner (constraints.py:139-160 ratio/distinct 门禁; _build_plan)
      → outcome: Plan | Clarify | Reject | None(→legacy fallback :196-204)
  → runtime.initialize_plan
  → [执行] run_analysis_operation tool (tools/tool_analysis_operation.py)
      → execute_analysis_operation (runtime/analysis_operations.py)
          → group_aggregate(count_kind) / metric_compute → MetricEngine (runtime/metric_engine.py:218,315,387)
      → 输出 parquet + CanonicalEvidence（numeric_values 仅 rows/cols —— F-03 缺陷点）
  → EvidenceRegistry → Report（metric 语义不进入 —— F-03/F-12）
```

### 1.2 数据库入口（P0 未接入语义链）

```
langgraph_agent.py:852-861 → prepare_sqlite_analysis (runtime/sqlite_workflow.py:199-221)
  → build_sqlite_plan (:140-195)：纯正则 → SQL 字符串（含 sorted() 静默猜测回退）
  → run_sqlite_query tool → CanonicalEvidence（query fingerprint）
  （无 SemanticResolution / MetricContract / Bootstrap / MetricEngine —— F-04）
```

## 2. 审计范围 A：Metric Contract 与版本兼容 — **PASS**（附 2 项 P2/P3 备注）

### 2.1 结论矩阵

| 审计问题 | 结论 | 证据 |
|---|---|---|
| v1.0→v1.1 兼容覆盖真实历史数据？ | PASS | 旧 SemanticResolution（无 count_spec/ratio_spec，execution_ref 仅 column/aggregation）经桥接产生合法契约：`aggregation:"count"`→`CountSpec(non_null)`（与旧 `frame[col].count()` 逐位一致）；sum/average 原样；57-case 51 项分类不变即回归证明 |
| 旧 MetricContract 对象进入当前入口？ | PASS | v1.0 契约（definition_version 默认 1.0.0）按旧校验规则接受；v1.0 ratio（无 spec）→ 规划期显式拒绝（audit 复现：`PlanningBlockedError: metric legacy_ratio declares a ratio without an explicit ratio_policy`），不再 mean |
| 旧字段静默忽略/默认补齐？ | PARTIAL | `aggregation:"count"`→non_null spec 是有文档的等价映射（非静默）；但语义上下文中的 `incompatible_dimensions` 被桥接忽略（F-11，实测复现）；`additivity: non_additive → average` 默认映射保留为 legacy 行为 |
| Count/Ratio 语义字段真正参与执行？ | PASS | `MetricEngine.validate_definition` 与 `_execute_count/_execute_ratio` 直接消费 count_spec/ratio_spec（metric_engine.py:218/315/387）；37-case 数值全对 |
| definition_version 进入执行结果/Evidence/报告？ | PARTIAL | 进入 metric_evidence attrs 与 EvidenceRecord（metric_engine.py evidence 块；reasoning.py EvidenceRecord）；**未进入最终 Report**（F-12） |
| 不同版本定义被错误复用？ | PASS（结构上不可能） | `SemanticRegistry.register_metric` 同 id 拒绝重复注册；但双版本无法共存亦无迁移策略（F-08，P1 输入） |
| 缺失语义 → CLARIFY/REJECT？ | PASS | ratio 无 policy → ClarifyOutcome（R-10）；distinct 无键 → CountSpec ValueError + 桥接 CLARIFY（C-10）；缺列 → RejectOutcome（R-12）；均无默认值回退 |
| `distinct_count` 退化路径？ | PASS（已消除） | `_AGG_BY_CONTRACT` 已移除 distinct 降级；`aggregation=="distinct_count"` 无 spec → 桥接 ambiguity → CLARIFY（integration.py:204-212）；全仓 grep 无其他映射 |
| `ratio → mean` 残留？ | PASS（已消除） | constraints.py `_AGG_BY_CONTRACT` 无 ratio 键；legacy ratio → 显式 blocked |
| 分子分母真正参与计算？ | PASS | engine `num_agg/den_agg` 分别聚合（R-02 evidence 中 num=12/16、den=40/40） |
| average_of_ratios 实体粒度明确？ | PASS | 契约校验强制 entity_grain（RatioSpec._policy_consistency）；支持显式 `__row__` 行粒度哨兵（已在契约/报告登记） |

### 2.2 版本兼容矩阵（实测）

| 输入形态 | 桥接结果 | 规划行为 | 执行行为 |
|---|---|---|---|
| v1.0 sum（column+aggregation） | BASIC v1.0 契约 | group_aggregate sum | 旧语义不变 |
| v1.0 count | COUNT v1.1 + CountSpec(non_null) | count 计划 | 非空计数（与旧 count 逐位一致） |
| v1.0 average | AVERAGE v1.0 | group_aggregate mean | 旧语义不变 |
| v1.0 distinct_count（无键） | ambiguity | CLARIFY | 不执行 |
| v1.0 ratio（无 spec） | RATIO v1.0 契约（需 numerator/denominator/rules） | **拒绝规划** | 不执行 |
| v1.1 count_spec / ratio_spec | 对应 v1.1 契约 | count/metric_compute 计划 | MetricEngine 确定性执行 |

## 3. 审计范围 B：Metric Engine 真实性与执行正确性 — **PASS**

1. **复用而非重复实现**：`metric_engine.py` 从 `analysis_operations` 导入 `_filter/_numeric`
   （`_execute_count`/`_execute_ratio` 内部 lazy import）；`tests/test_metric_engine.py::test_engine_does_not_reimplement_filter_or_groupby_primitives`
   断言无 `_filter` 副本。分组/排序由 pandas groupby 原语完成。
2. **单一执行路径**：`group_aggregate(count_kind=...)` 与 `metric_compute` 均
   `MetricEngine().execute(...)`（analysis_operations.py 两处委托 + MetricEngineError→
   AnalysisOperationError 适配）。intelligence 链生成的 count/ratio 计划**全部**经 Engine。
3. **Planner 绕过？** intelligence 链无绕过路径（count_spec/ratio_spec 分支生成
   count/metric_compute 计划；其余 legacy 分支仅用于 v1.0 基础聚合）。**但 legacy
   fallback 整体绕过 Engine**（见范围 E/F-05——同问题跨路径口径可能分叉）。
4. **口径区分**：ratio_of_sums 与 average_of_ratios 在 ratio_demo 上 0.1818 vs 0.55
   （37-case R-04/R-05 独立复核）。
5. **多级分组实体粒度**：`average_of_ratios` 先按 (group_by…, entity_grain) 聚合出个体
   比率再按组平均（metric_engine.py `_execute_ratio` AOR 分支）；R-03 dept_a=0.3167 复核。
6. **父级重算**：父级比率由父级 num/den 聚合值重算（R-09 parent_check：12/40=0.30 ≠
   子组均值 0.3333）；Evidence 保留组级中间值。
7. **Zero/NULL/缺失**：zero_denominator_policy 三策略 + null_policy 行排除均按定义执行
   （R-07/R-08/R-11；undefined → None 不静默转 0；inf 归一 NaN）。
8. **轨迹重现**：evidence.attrs 含 expression（实际执行 AST）+ 分子/分母聚合值 + 警告 +
   result；由数值可复算最终值（R-09 用 evidence 中间值重算父级）。
9. **AST/DAG 安全边界**：白名单 {agg(sum/mean/count/nunique), div, row_div, count}；
   列存在性校验；row-level vs scalar 阶段约束；未知键拒绝；嵌套深度 ≤16（防递归爆炸/
   隐式防环——AST 为树结构，无独立环检测器，依赖深度上限，已在测试中固化）；注入
   （python/sql 字符串列名）拒绝（test_metric_engine.py 7 项负面测试）。
10. **残留绕过**：`_trend` 操作行级执行、不经 Engine（F-10，57-case A11/D01/D02 仍
    incorrect，本轮复跑确认）。

## 4. 审计范围 C：Semantic Bootstrap 可信边界 — **C1 FAIL；C2 PASS；C3 PARTIAL**

### C1. user_confirmed 是否真实确认 — **FAIL**

| 审计问题 | 结论 | 证据 |
|---|---|---|
| 确认事件从哪里产生？ | **FAIL** | `confirm_bootstrap`（bootstrap.py:469）生产代码零调用，仅 6 处测试调用（grep 证据） |
| 真实用户交互入口？ | **FAIL** | agent 会话仅 `pending_clarification = prepared.clarification`（langgraph_agent.py:892），无消费方；API 无 bootstrap 确认端点（api_server_langgraph.py 的 confirmation 机制仅服务 plan-revision，与 bootstrap 无关） |
| 区分模型推断/系统默认/用户确认？ | PARTIAL | 契约层三维分离存在且测试覆盖；但升级依据可伪造（见下） |
| 确认绑定 user/session/dataset/definition？ | **FAIL** | SemanticSnapshot 无 user/session 字段；绑定仅 (data_asset_id, content_hash)+schema_hash；definition_version 固定 "1.1.0" 默认 |
| API 参数直接传 user_confirmed？ | **FAIL（F-01）** | `provider="semantic_bootstrap"` 字符串 → TrustLevel.USER_CONFIRMED + can_auto_execute=True（audit 实测复现） |
| 内部无条件升级 Trust？ | **FAIL（同 F-01）** | 同上——信任升级以 provider 字符串为依据 |
| 复用其他用户/Session 确认？ | **FAIL（结构上可能）** | 进程内全局 DEFAULT_SNAPSHOT_STORE 不含用户/会话身份；同进程同 asset+content 的确认被所有会话共享 |
| 定义变化后沿用旧确认？ | PASS（数据层面） | schema_hash 命中校验 + content_hash 键控；定义版本变化场景未建模（bootstrap 仅产出默认版本） |
| 审计确认时间/主体/对象？ | **FAIL** | created_at 有；主体（谁确认）与确认事件本身不存在 |

**判定：FAIL — User confirmation authenticity not established（产品路径）。**
P0 完成报告未声称存在真实 API 确认入口（其验收以 benchmark 模拟确认），但按本审计
门禁口径，可信边界仍不成立，且 F-01 的伪造路径使其从"未建立"恶化为"可绕过"。

### C2. 候选与确认流程 — **PASS**

- 候选生成确定性（profile 规则）；全部 INFERRED/confidence 不高于规则值，永不自动执行
  （B-09 实测：region 候选仅出现在澄清文本，无计划产出）。
- 无"所有候选统一 TRUSTED/1.0"路径（桥接信任映射仅两类：trusted_definition /
  user_confirmed(F-01) / inferred）。
- 别名冲突/缺列/缺 policy → CLARIFY/REJECT 分流正确（B-08/R-10/R-12 实测）。
- 用户拒绝（rejected_candidates）仅最小实现（字段存在，无交互入口——归入 F-02）。

### C3. Snapshot 隔离与失效 — **PARTIAL**

| 维度 | 结论 |
|---|---|
| schema_hash 生成/比较 | PASS（列+dtype 哈希；命中时重校验，bootstrap.py:387） |
| content_hash 隔离 | PASS（pandas row-hash SHA256 + 列名 + 行数；跨数据集隔离测试通过） |
| Dataset 身份 | PARTIAL：以 (asset_id, content_hash) 为键；asset_id 由 runtime 注册时生成，跨进程不稳定（重启后同数据集新 id → 快照不命中，安全但削弱复用） |
| Session/User 身份 | FAIL：完全未建模（F-02/F-07） |
| Metric Definition 版本 | PARTIAL：快照固化默认版本，无版本演进绑定 |
| 生命周期 | 进程内仅：创建/读取/schema 失效 ✓；无 TTL/清理/并发控制（F-07）；**跨进程/重启/多实例均不可用**（不得描述为持久化语义记忆） |

## 5. 审计范围 D：Evidence 与真实执行产物绑定 — **PARTIAL**

**已验证（真实执行侧）**：
- metric_evidence 由 MetricEngine 在执行时写入结果 frame attrs（非事后构造）；
  含 metric_id/definition_version/ratio_policy|count_kind/分子分母聚合值/expression/
  warnings/result/status；`metric_evidence_from_frame` 只读。
- benchmark E2E 断言证据完整（37-case 全部 PASS 案例校验 metric_id/definition_version/
  口径/中间值；R-09 用证据中间值重算父级成功 → 证据足以复现结果）。

**未验证 / 缺口（产品持久化侧，F-03/F-06/F-12）**：
1. runtime 执行走 `run_analysis_operation` tool → CanonicalEvidence 的 numeric_values
   仅 {row_count, column_count}（tool_analysis_operation.py:98-103）——**metric 语义
   证据在产品执行链路中丢失**；输出 parquet 落盘后 attrs 不可恢复。
2. EvidenceRegistry 的 CanonicalEvidence 无 metric_id/definition_version/口径。
3. Report（report_claims/report_rebuild）无 definition_version；报告无法追溯 metric
   计算过程（只能追溯到 operation/execution 粒度）。
4. metric 证据无 execution_id、无 dataset/content identity（F-06）；同一指标多次执行
   仅以 frame 实例区分，无持久化实例标识。
5. 执行失败 → tool 返回 error，证据链为 fail 记录（无伪造成功路径，PASS）；但 metric
   部分成功/重执行的状态机不存在。
6. E2E 追踪实测：`问题 → 指标定义 → Engine → 结果 → attrs 证据` 全链成立（benchmark）；
   `attrs 证据 → Registry → Report` **断裂**（F-03）。

**判定：PARTIAL —— 执行侧证据真实；持久化与报告绑定缺失。**（P0 报告的 Evidence 结论
需按此收窄，见 A3 冻结文档差异声明。）

## 6. 审计范围 E：Legacy Fallback 是否绕过语义准入 — **PARTIAL**

**代码保证（PASS 部分）**：
- 显式 CLARIFY/REJECT outcome 不会触发 legacy：`analysis_workflow.py:181-195` 对
  IntelligenceClarifyOutcome/IntelligenceRejectOutcome 直接返回（无计划、无 legacy）。
- distinct 无键 / ratio 无 spec 在 intelligence 层已被拦截为 Clarify/Block，不产生
  "legacy mean/count" 结果；`ratio→mean`、`distinct→count` 映射已删除。

**结构性风险（F-05，PARTIAL）**：
- None-outcome（intent 被拒/无法解析）→ legacy planner 无条件接管（analysis_workflow.py
  :196-204）。本轮实测三类 None 场景（未知指标、中文未知维度、缺列）legacy 均以自身
  校验失败/澄清告终——**未复现出绕过执行**；但这是 legacy 正则与列校验的偶然防御，
  而非设计的统一准入：两套 planner 准入规则互不可见。
- 口径分叉实例：同问题「…计数」在 intelligence 路径 = row count（count_request），
  在 legacy 路径（无语义上下文时）= non_null count —— 不同路径不同结果（设计使然，
  但准入/口径不统一的实证）。
- legacy 执行结果与 intelligence 执行结果使用同一 Evidence/Report 通道（同一 tool 层），
  证据不含语义准入来源标记 → 无法从 Evidence 区分"契约执行"与"legacy 猜测执行"。

**判定：PARTIAL —— 未发现可复现的 CLARIFY/REJECT 绕过；准入统一缺口成立。**

## 7. 审计范围 F：文件入口 vs 数据库入口 — **DB 入口 FAIL（未接入）**

| 维度 | 文件入口 | SQLite/DB 入口 |
|---|---|---|
| Semantic Resolution / Bootstrap | ✓（prepare_file_analysis → plan_with_intelligence） | ✗（无任何调用） |
| Metric Contract / Metric Engine | ✓ | ✗（正则直接生成 SQL） |
| Planner | IntentPlanner（契约约束） | build_sqlite_plan（正则 + **sorted() 静默猜测回退**） |
| Evidence | operation evidence + metric attrs（引擎边界） | query fingerprint evidence |
| 只读边界 | — | ✓（单条只读 SQL，read-only 边界保持） |
| NULL/类型/精度语义 | MetricEngine 明确策略 | SQL 引擎隐式行为 |

结论：两入口**不共享**语义契约；DB 入口存在静默猜测（`sorted(schema.tables)[0]`、
`sorted(columns)[-1]`）。P0 报告仅声明文件入口，未夸大；本审计将其列为 P1 强制统一项
（F-04）。PostgreSQL/MySQL 入口同样不在语义链内（数据连接工具直连）。

## 8. 审计范围 G：Ground Truth 与回归真实性 — **PASS**

1. **37-case 独立复核**：审计轮重跑 `tests/test_p0_ground_truth.py` → 37/37 行为断言
   通过（26 PASS / 9 CLARIFY / 2 REJECT / 0 INCORRECT）。Ground Truth 为字面常量
   （测试文件内手算数值），与系统输出无耦合；PASS 案例全部经 prepare_file_analysis
   产品入口（_run_case 流程核验）；9 个 CLARIFY 案例断言"无计划产出"（no_numeric_output）
   ——未执行错误计算；2 个 REJECT 同样断言无计划。
2. **无弱化验收证据**：37-case 对每个 PASS 案例校验 evidence completeness；clarify 文本
   逐要素断言（实体键/候选/ratio_policy 等）；未发现通过放宽断言制造 PASS。
   唯一措辞修订（R-04 提问）已在案例内注释并保留语义与数值不变。
3. **57-case 复跑**：37 PASS / 14 REJECTED / 6 INCORRECT —— 6 项翻转全部有代码级根因
   （count_request→row count；ratio_spec→SUM/SUM），非测试改动所致（runner 断言
   actual==expected，翻转源于实现修复）；其余 51 项逐项不变。
4. **剩余 6 个 INCORRECT 仍存在**（A11/D01/D02/E06/D05 类 trend/growth/MT2/MT5）——
   本轮复跑确认。
5. **产品链路差异盲区**：benchmark 执行步骤不经 `run_analysis_operation` tool 层
   （直接 execute_analysis_operation）——工具层证据管线未被 37-case 覆盖（F-13）。
   "测试环境成立、生产调用链不成立"的风险集中于 Evidence 持久化（F-03），已在范围 D 结论。
6. **测试隔离**：37-case 每案例独立 tmp_path + 独立 AnalysisRuntime；模块级
   DEFAULT_SNAPSHOT_STORE 为共享全局（B-12 依赖其持久性）——存在理论上的跨测试状态
   共享面，但 asset_id 为每次注册的 uuid，实测无顺序依赖；风险记为 F-07。

## 9. 审计范围 H：架构一致性补充 — **PASS with notes**

1. Metric Contract 领域无关：跨域测试（销售/R&D 同一 metric_compute 路径）存在；
   runtime/intelligence 无 `if domain ==` 分支（grep 证据）。
2. Domain Pack（rd_metric_library 等）为静态定义库，无计算实现；未发现绕过 Engine 的
   领域计算路径。
3. API 层无领域计算逻辑（语义上下文透传）。
4. 并发/状态污染：AnalysisRuntime 按会话实例化；全局可变状态仅 DEFAULT_SNAPSHOT_STORE
   （F-07）。
5. MetricContract 可变对象（F-09）；registry 引用共享 → 漂移风险（无实测污染案例）。
6. 错误转换：AnalysisOperationError → tool error（非成功）；planning 异常 → 会话跳过
   （logged），无"失败转成功"路径。
7. 版本信息面：definition_version 仅在 metric attrs/EvidenceRecord；日志与 Report 缺失
   （F-12）。

## 10. 审计覆盖度

| 项 | 覆盖 |
|---|---|
| 审计范围 A-H | 8/8 全覆盖 |
| 代码引用 | 30+ 处关键位置（文件:行号） |
| 动态复现 | 6 组（trust 伪造、v1.0 ratio 拒绝、legacy fallback×2、DB 入口审读、兼容矩阵） |
| 测试执行 | 98 项聚焦测试（37-case/57-case/契约/引擎/count/ratio/bootstrap/产品集成）+ 完整 pytest（见 A4） |
| 未覆盖 | PostgreSQL/MySQL 实例级验证（无可用实例；以代码审读为准）、WebUI 端到端人工验证（超出本轮环境） |

## 11. 与 P0 完成报告的差异

| P0 报告表述 | 审计后修正 |
|---|---|
| 最终状态 ACCEPTED_WITH_LIMITATIONS | 审计判定 **REJECTED**（C1 用户确认可信边界不成立 + F-01 伪造路径） |
| "用户确认 → 信任升级 → 可执行" | 仅为程序内能力；产品无确认入口、无绑定、无审计记录 |
| "Evidence 完整性全部成立" | 引擎/基准边界成立；runtime tool→Registry→Report 边界不成立（F-03） |
| 其余（Contract/Count/Ratio/Engine/37-case/57-case/回归数据） | 独立复核一致，维持成立 |
