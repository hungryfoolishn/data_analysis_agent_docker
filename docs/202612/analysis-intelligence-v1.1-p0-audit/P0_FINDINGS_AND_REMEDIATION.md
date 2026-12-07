# P0_FINDINGS_AND_REMEDIATION — Analysis Intelligence V1.1 P0 独立审计问题清单

> 审计基线：`072d43e6bcfb657334d12b0d8a5143fbc9092359`（codex/analysis-intelligence-v1.1-p0）。
> 每项 finding 均有代码位置与复现方法；本轮未修改任何生产代码。

## 风险分级定义

- **P0**：可能导致错误结果、信任伪造、跨数据集/会话污染或 Evidence 失真。
- **P1**：关键能力不完整，影响产品正确性。
- **P2**：可维护性、可扩展性和性能问题。
- **P3**：文档和非关键改进。

---

## F-01【P0】Trust 伪造路径：provider 字符串即可获得 USER_CONFIRMED

- **风险等级**：P0（信任伪造）。
- **代码位置**：`langgraph_langchain/analysis_intelligence/integration.py:157-160`
  （`trust_level = TrustLevel.USER_CONFIRMED if resolution.provider == "semantic_bootstrap" ...`）；
  `langgraph_langchain/analysis_intelligence/semantic_contracts.py:25`（`USER_CONFIRMED`）。
- **复现方法**：构造 `semantic_context` dict，`provider="semantic_bootstrap"`，携带任意
  metric_definitions，经 `coerce_semantic_resolution` → `build_registry_from_resolution`。
  实测（audit 复现脚本）：产出契约 `source=TrustLevel.USER_CONFIRMED`、
  `provenance=USER_CONFIRMED`、`can_auto_execute=True` —— 无任何确认事件。
- **影响**：任何能够提供 semantic_context 的调用方（外部语义 provider / API 客户端）可以
  自我声明为"用户已确认"，绕过整个信任模型；Bootstrap 的 INFERRED 纪律可被一行字符串击穿。
- **根因**：信任升级以可伪造的 provider 字符串为依据，而不是以可验证的确认事件为依据。
- **推荐整改**：信任升级只接受 `ConfirmationEvent`（绑定 user/session/dataset/definition
  version/schema hash/时间戳，由产品确认入口产生）；bridge 不再依据 provider 字符串映射
  trust；`semantic_bootstrap` provider 输出一律降级为 INFERRED。
- **是否阻塞 P1**：**是**。P1.3（Snapshot Platformization）必须先落实真实确认事件模型。

## F-02【P0】用户确认无真实产品入口（User confirmation authenticity not established）

- **风险等级**：P0。
- **代码位置**：`langgraph_langchain/analysis_intelligence/bootstrap.py:469`
  （`confirm_bootstrap` 仅有测试调用方：tests/test_p0_ground_truth.py:332,354、
  tests/test_semantic_bootstrap.py:195,229,248,264）；
  `langgraph_langchain/langgraph_agent.py:846-847,892-893`
  （`pending_clarification` 仅赋值，无任何消费方）；API 层（api_server_langgraph.py）无
  bootstrap 确认端点。
- **复现方法**：`grep -rn confirm_bootstrap langgraph_langchain` → 生产代码零调用；
  `grep -n pending_clarification langgraph_langchain/langgraph_agent.py` → 仅有赋值。
  产品会话发生 CLARIFY 后仅 logger.warning，确认信息无出口、无回复通道。
- **影响**：`USER_CONFIRMED` 在产品路径上不可能由真实用户产生；确认未绑定用户/会话/
  definition version；无确认时间、主体、对象的审计记录。审计判定：
  **FAIL — User confirmation authenticity not established**。
- **根因**：P0 交付的确认流是程序内函数（benchmark 以测试替身模拟用户），未设计
  请求-响应式确认交互入口。
- **推荐整改**：见 P1.3 设计（ConfirmationEvent + Session 澄清状态机 + API 往返）。
- **是否阻塞 P1**：**是**（P1.3 前置；P1.0 时间语义澄清需复用同一确认机制）。

## F-03【P1】Metric 计算证据未进入运行时 Evidence Registry 与 Report

- **风险等级**：P1（Evidence 与报告脱节）。
- **代码位置**：`langgraph_langchain/tools/tool_analysis_operation.py:98-103`
  （CanonicalEvidence 的 numeric_values 仅 row_count/column_count）；
  `langgraph_langchain/evidence/adapters.py:25-43`（canonical_from_operation_evidence 不含
  metric 语义）；`langgraph_langchain/analysis_intelligence/metric_evidence.py` 的消费方
  仅有测试与 benchmark。产品 runtime 输出经 `output.to_parquet`（tool_analysis_operation.py
  :96）落盘后 DataFrame.attrs 丢失。
- **复现方法**：产品 runtime 执行 metric_compute 步骤 → EvidenceRegistry 中的
  CanonicalEvidence 无 ratio_policy/definition_version/中间值；Report 亦无。
- **影响**：metric 证据仅存在于执行帧内存（benchmark 直接读取 attrs）；真实产品链路上
  "Evidence→Report 可追溯 metric 计算过程" 不成立。P0 报告中 Evidence 完整性结论仅在
  引擎边界成立，未覆盖 tool/registry/report 边界。
- **根因**：P0 的 Evidence 扩展停留在 `EvidenceRecord`（analysis_intelligence 层）与
  frame attrs，未接入既有 CanonicalEvidence/EvidenceRegistry/Report 流。
- **推荐整改**：见 P1 蓝图 §Evidence 统一 Schema（metric_trace 字段 + execution_id +
  dataset identity 绑定）。
- **是否阻塞 P1**：是（P1 Evidence 统一设计的前置输入；不阻塞 P1.0 时间契约设计）。

## F-04【P1】数据库入口完全未接入语义链（且存在静默猜测回退）

- **风险等级**：P1。
- **代码位置**：`langgraph_langchain/runtime/sqlite_workflow.py:140-215`
  （`build_sqlite_plan` 纯正则生成 SQL；`table = sorted(schema.tables)[0]` 与
  `metric = metric or sorted(columns)[-1]` 为静默猜测回退）；
  `prepare_sqlite_analysis` 无 plan_with_intelligence / coerce_semantic_resolution /
  Bootstrap / MetricEngine 调用。
- **复现方法**：代码审读 + grep（sqlite_workflow 中无任何 intelligence 引用）。
- **影响**：同一业务问题在文件入口走 MetricContract+Engine，在 DB 入口走正则 SQL，
  两入口语义准入、计算与证据完全不一致；DB 入口可静默绑定任意表/列。
- **根因**：P0 范围只覆盖文件入口（P0 报告如实声明，未夸大）。
- **推荐整改**：P1 统一入口（见 P1 蓝图 §11.4）：DB 物化为受治理 DataAsset 后复用同一
  Semantic Resolution → Planner → MetricEngine 路径；禁止 sorted() 猜测回退。
- **是否阻塞 P1**：是（P1 统一入口设计输入）。

## F-05【P1】语义准入规则未统一：Legacy fallback 是独立准入体系

- **风险等级**：P1（结构性风险；本轮未复现出 CLARIFY/REJECT 被绕过的实际案例）。
- **代码位置**：`langgraph_langchain/runtime/analysis_workflow.py:196-204`
  （`plan_with_intelligence` 返回 None 时直接 `DeterministicAnalysisPlanner().plan(...)`）；
  `langgraph_langchain/runtime/general_planner.py:_operation_for_goal`
  （纯正则意图猜测）。
- **复现方法**：审计复现（本轮实测）：intelligence 链对 N01 类未知指标返回 None →
  legacy 抛 PlannerClarificationError（该例安全）；"每个X…"中文问题因 legacy 正则
  `[\w\u4e00-\u9fff]+` 捕获整段 → PlanValidationError（偶然被拒）。但两套 planner 的
  准入规则彼此独立：intelligence 拒绝的理由（缺列、组合未验证、distinct 无键）对
  legacy 完全不可见；legacy 对"计数"问题的口径（non_null count）与 intelligence 的
  count_request（row count）不一致 —— 同一问题在不同路径可产生不同数值。
- **影响**：显式 CLARIFY/REJECT 不会被 legacy 绕过（outcome 对象直接返回，代码保证）；
  但 None-outcome 的 legacy 执行不受语义准入约束，路径间结果可能分叉。
- **推荐整改**：P1 建立统一语义准入边界（admission gate）：legacy 仅允许在"无任何语义
  信号"时运行；凡 intelligence 链已产出结构化判定（clarify/reject/contract）即禁止
  legacy 介入；口径统一由 Contract 决定。
- **是否阻塞 P1**：是（P1 Legacy 兼容设计输入）。

## F-06【P2】Metric 证据缺少数据集身份与执行实例绑定

- **代码位置**：`langgraph_langchain/runtime/metric_engine.py:_execute_ratio/_execute_count`
  （attrs["metric_evidence"] 的 input_scope 仅含 rows；无 dataset_id/content_hash/
  execution_id）。
- **影响**：同一指标多次执行无法从证据区分执行实例；证据与数据集版本无显式关联。
- **推荐整改**：P1 Evidence Schema 增加 execution_id / dataset identity / content hash。

## F-07【P2】全局 Snapshot 缓存无界、无并发保护、无 TTL

- **代码位置**：`langgraph_langchain/analysis_intelligence/bootstrap.py:137`
  （`DEFAULT_SNAPSHOT_STORE` 模块级单例；`SemanticSnapshotStore` 为普通 dict）。
- **影响**：长驻进程内存无界增长；并发写非原子（读-改-写）；无失效清理。
- **推荐整改**：P1.3 Repository 化（持久化 + TTL + 并发控制）。

## F-08【P2】Metric 定义版本无法共存；版本升级策略未定义

- **代码位置**：`langgraph_langchain/analysis_intelligence/semantic_contracts.py`
  （`SemanticRegistry.register_metric`：同 metric_id 重复注册抛错）。
- **影响**：同指标双版本无法并存（无法做灰度/对照）；契约文档中"同 id 双版本共存时
  注册拒绝并要求裁决"已实现，但缺少裁决机制与迁移策略。
- **推荐整改**：P1 Contract 版本策略（(metric_id, version) 键 + 显式裁决/迁移）。

## F-09【P2】MetricContract 为可变对象，注册表存在漂移风险

- **代码位置**：semantic_contracts.py（pydantic 默认可变；registry 保存同一引用）。
- **影响**：注册后外部修改契约字段会导致执行与已发 Evidence 不一致。
- **推荐整改**：契约模型 `frozen=True` 或注册时 model_copy 快照。

## F-10【P1】trend 操作仍为行级执行（绕过 Metric Engine）

- **代码位置**：`langgraph_langchain/runtime/analysis_operations.py:_trend`。
- **证据**：57-case A11/D01/D02 保持 incorrect（本轮审计复跑确认仍存在）。
- **推荐整改**：P1.1 Trend Engine 按时间桶调用 MetricEngine 聚合。

## F-11【P3】桥接层忽略语义上下文中的 `incompatible_dimensions` 声明

- **代码位置**：`langgraph_langchain/analysis_intelligence/integration.py:_bridge_metric`
  （仅消费 allowed_dimensions；SemanticMetric 为 extra="allow"，incompatible_dimensions
  被静默丢弃）。
- **复现**：声明 `incompatible_dimensions:["department"]` + 英文问题 → intent READY →
  计划照常生成（audit 复现实测）。
- **推荐整改**：桥接消费不兼容声明 → CompatibilityStatus.INVALID。

## F-12【P3】definition_version 未出现在日志与最终报告（版本信息面不一致）

- **代码位置**：EvidenceRecord 有 definition_version 字段；report_claims.py /
  report_rebuild.py 无该字段；agent 日志无。
- **推荐整改**：P1 Evidence/Report 统一版本面。

## F-13【P2】P0 benchmark 的 E2E 未穿过 runtime tool 层

- **代码位置**：`tests/test_p0_ground_truth.py:_execute_prepared`（直接调用
  execute_analysis_operation，而产品 runtime 走 run_analysis_operation tool）。
- **影响**：Evidence 断言覆盖引擎边界，未覆盖 tool→CanonicalEvidence→Registry→Report
  边界（与 F-03 同根）。
- **推荐整改**：P1 验收矩阵增加"经 runtime tool 层"的 E2E 案例。

---

## 汇总

| ID | 级别 | 一句话 | 阻塞 P1 |
|---|---|---|---|
| F-01 | P0 | provider 字符串可伪造 USER_CONFIRMED | 是 |
| F-02 | P0 | 用户确认无真实产品入口/无绑定/无审计 | 是 |
| F-03 | P1 | metric 证据未进 EvidenceRegistry/Report | 是 |
| F-04 | P1 | DB 入口无语义链 + 静默猜测回退 | 是 |
| F-05 | P1 | Legacy fallback 准入规则未统一 | 是 |
| F-06 | P2 | 证据缺数据集/执行实例绑定 | 否（P1 输入） |
| F-07 | P2 | 全局快照缓存无界/无锁/无 TTL | 否（P1.3） |
| F-08 | P2 | 定义版本无法共存 | 否（P1 输入） |
| F-09 | P2 | 契约对象可变 | 否 |
| F-10 | P1 | trend 行级缺陷仍在 | 是（P1.1） |
| F-11 | P3 | incompatible_dimensions 被忽略 | 否 |
| F-12 | P3 | 版本信息面不一致 | 否 |
| F-13 | P2 | benchmark E2E 未穿 tool 层 | 否（P1 验收） |
