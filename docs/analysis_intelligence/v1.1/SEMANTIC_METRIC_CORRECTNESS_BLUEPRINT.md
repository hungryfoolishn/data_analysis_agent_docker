# SEMANTIC_METRIC_CORRECTNESS_BLUEPRINT — Analysis Intelligence V1.1 主蓝图

> 项目：data_analysis_agent（DeepAnalyze）。基线：codex/analysis-intelligence-product-validation @ 0032208c。
> 定位：设计与实施指导文档，本轮不引入生产代码。配套文档：CURRENT_IMPLEMENTATION_AUDIT.md、METRIC_SEMANTIC_CONTRACT.md、SEMANTIC_BOOTSTRAP_DESIGN.md、P0_GROUND_TRUTH_AND_ACCEPTANCE.md、V1.1_P0_IMPLEMENTATION_ROADMAP.md。

## 1. 执行摘要

Product Validation（ACCEPTED_WITH_LIMITATIONS）暴露的三个 P0 问题同根同源：

- F-8：MetricContract 只有一个 aggregation 槽位，无法表达计数对象/方式/去重键/条件；distinct 被静默降级（constraints.py:56）。
- F-9：ratio 被映射为 mean（constraints.py:54），分子/分母声明无执行路径；注释声称的重算逻辑不存在。
- F-15：语义初始化只有外部输入（SemanticResolution）与探索折回，没有候选生成、澄清确认、信任分级与快照；无语义上下文时直接 legacy 猜列。

V1.1 的解法是同一件事：**建立 Metric Definition（结构化契约）→ Metric Execution Model（受限 AST/DAG）→ Metric Engine（确定性执行）→ Semantic Bootstrap（可信语义供给）** 的闭环。LLM 只负责理解目标与解释结果；语义、公式、数值全部由确定性契约与代码承载。

核心决策摘要：

1. Metric Definition：以 count_spec/ratio_spec 扩展现有 MetricContract（discriminated union），废弃字符串公式。
2. Count：row/non_null/distinct/conditional_row 四种口径，无实体键不退化、不猜测。
3. Ratio：ratio_of_sums 与 average_of_ratios 显式声明、无默认；父级比率由聚合重算。
4. Metric Engine：独立模块（方案 B），runtime 调用，领域无关。
5. Semantic Bootstrap：profiling 复用 + 候选生成 + CLARIFY/CONFIRM + 信任分级 + 进程内快照。
6. Ground Truth：37 个 P0 案例独立人工计算，产品入口端到端验收。

## 2. 当前代码架构与真实调用链

见 CURRENT_IMPLEMENTATION_AUDIT.md 第 1 节（含逐层代码位置）。要点：API 到 Session 到 SemanticResolution 到 IntentPlanner 到 GeneralPlan 到 Runtime 的链路已在 V1.0 接通（F-1 修复成立）；但语义契约在 Planner/Runtime 交界处断裂——planner 只传一个 (value_column, agg) 二元组，契约的其余语义（denominator、validation_rules、count 类型）全部丢失。

## 3. F-8 / F-9 / F-15 根因分析

代码级根因链见 CURRENT_IMPLEMENTATION_AUDIT.md 第 3-5 节。一句话概括：

- F-8/F-9 的根因不是"解析错了"，而是**契约表达能力缺失 + 契约到执行链断裂**。
- F-15 的根因不是"没让 LLM 读数据"，而是**缺少候选→澄清→确认→固化的信任流水线**，导致系统要么全信外部输入、要么完全拒绝。

## 4. Metric 当前能力盘点

见 CURRENT_IMPLEMENTATION_AUDIT.md 第 2 节逐项表。结论：现有 MetricContract 是"声明性目录"，不是"可执行定义"；V1.1 将其升级为可执行定义，同时保持旧输入兼容。

## 5. Count Semantic Contract（F-8）

完整契约与 pandas 语义映射见 METRIC_SEMANTIC_CONTRACT.md 第 3 节；13 个 Ground Truth 案例见 P0_GROUND_TRUTH_AND_ACCEPTANCE.md 3.1 节。

设计要点（回答任务书 3.1 十问）：

1. count(*)（row）与 count(column)（non_null）必须是不同语义定义，因为数值不同（A 数据集：row=6，non_null(workload) 按 dept 为 3/1）。
2. Distinct Count 必须显式声明去重对象（distinct_key），不得从别名猜。
3. "人数"这类自然语言歧义不由通用层解决——由 Domain Pack aliases 或 Bootstrap CLARIFY 解决；无键时拒绝退化（C-10）。
4. "订单数"在订单表（一行一单）与明细表（一单多行）中分别是 row 与 distinct(order_id)：由数据集 grain 决定，契约必须显式声明 count_type，不允许系统按表名推断。
5. Conditional Count = row + 复用 filter 谓词语义（P0 单谓词）。
6. 一实体多行由 distinct_key 处理；Entity Count 是 distinct 的别名场景。
7. 无实体标识：CLARIFY（C-10），绝不退化为 row count。
8. Filter/时间窗口/Group By 由 Plan 的 scope 表达，Engine 在过滤后的 frame 上执行——计数范围天然受 Plan 约束。
9. NULL 策略按 count_type 固化（row 计入、non_null/distinct 排除、维度 NULL 显式成组，C-12）。
10. 自动推断仅限：问题词与 trusted alias 精确匹配且契约已声明口径；其余 CLARIFY。

## 6. Ratio Semantic Contract（F-9）

完整契约见 METRIC_SEMANTIC_CONTRACT.md 第 5 节；12 个 Ground Truth 案例见验收矩阵 3.2 节。经典数值反例（ratio_demo 数据集）：A=10/100=10%，B=10/10=100%；平均个体比率 (10%+100%)/2 = 55%，整体加权比率 20/110 = 18.18%——两者必须显式区分，禁止默认等价。

关键回答：

- Ratio 是派生 Metric，numerator/denominator 必须引用受契约约束的叶子聚合（P0：column + sum/mean）。
- ratio_of_sums 与 average_of_ratios 是 V1.1 唯二政策，均须显式声明；sum_of_ratios 不支持（比率不可加，语义不稳）。
- 用户说"平均缺陷密度"：若契约已声明 average_of_ratios（如个人绩效语境）则直接执行；未声明则 CLARIFY（R-10）。
- 分组后 Ratio 在组内先聚合再相除；父级不能由子级比率平均得到（R-09：0.30 vs 0.3333）。
- 零分母/NULL/缺失按声明的 policy 执行并记录警告，绝不静默（R-07/R-08/R-11/R-12）。
- 精度在展示层处理；Engine/Evidence 保留完整精度与中间值。

## 7. Metric Execution Model（统一计算模型）

见 METRIC_SEMANTIC_CONTRACT.md 第 6 节：受限 AST（agg/div/row_div 白名单）+ 执行阶段（source → row_expr → agg → post_expr）+ 构图期校验（无环/列存在/类型/单位占位/禁注入）。3 个执行 DAG 示例齐备。明确不引入复杂公式语言，不采用字符串公式（现状 formula 字段无消费方，semantic_contracts.py:79，即为反例教训）。

## 8. Semantic Bootstrap（F-15）

完整设计见 SEMANTIC_BOOTSTRAP_DESIGN.md。P0 流水线 S1-S6：Profiling（复用）→ Schema Facts（复用）→ 候选生成（补指标候选缺口）→ 候选解析 → CLARIFY/CONFIRM → 快照。12 个 Ground Truth 案例见验收矩阵 3.3 节。

核心不变量：字段发现与语义确认分离；INFERRED 候选永不自动执行；来源与信任等级分离；无静默绑定；快照按 schema_hash 失效。

## 9. Semantic Model 与 Metric Engine 职责边界

职责矩阵：

| 模块 | 负责什么 | 不负责什么 |
|---|---|---|
| Semantic Model（Metric/Dimension/Relationship 契约） | 指标和维度定义、关系、口径、策略、版本 | 执行计算；猜测含义 |
| Semantic Resolution（含 Bootstrap） | 从请求与数据解析、绑定语义，产出候选与澄清 | 自行编造公式 |
| Planner（IntentPlanner 扩展） | 将用户目标转成引用契约的可执行 Plan | 数学计算；口径发明 |
| Metric Engine（新模块） | 按契约确定性执行聚合与派生计算、执行 policy、产出中间值 | 推测业务含义；领域规则 |
| Runtime | 调度步骤、执行约束、状态管理、Evidence 落库 | 内置领域语义；替代 Engine 计算 |
| Evidence | 记录定义版本、输入聚合值、口径、警告与结果 | 计算 |
| Domain Pack | 提供领域指标定义、别名、关系 | 修改 Common Runtime 规则 |

### 方案比较与最终决策（任务书第 7/12 节）

Metric Engine 归属：

- 方案 A：Engine 作为 runtime 内部能力（扩展现有 _EXECUTORS）。优点：改动小；缺点：runtime 聚合工具直接吸收 ratio/派生语义，`group_aggregate` 膨胀，且 validate_general_plan 只能靠参数校验，测试与复用（评测、批量验证）都绑在 runtime 上。
- 方案 B（选定）：Engine 为独立领域无关模块 `runtime/metric_engine.py`，由 Runtime 调用。优点：纯函数、易测、可被评测 harness 与未来 Worker 复用；职责矩阵成立；runtime 保持调度角色。缺点：多一层调用间接，可接受。
- 否决方案 C（analysis_intelligence 内置 Engine）：执行属于 runtime 层职责，intelligence 层应保持纯规划，避免产品路径与评测路径出现两个引擎。

契约归属：Metric Definition 定义在 intelligence 契约层（现 MetricContract 位置），Engine 只消费。Domain Pack 通过 SemanticResolution/provider 注册定义（现协议，semantic/providers.py），不新增注册机制。

同一契约跨后端一致性的保证：Engine 只依赖 pandas 语义的明确定义（size/nunique/count/sum/mean/div），契约测试对每个原语固定参考实现；未来后端必须通过同一原语契约测试。

## 10. Common Runtime 与 Domain Pack 边界

禁止：中文关键词规则、按字段名分支、领域公式进 group_aggregate（F-9 的 ratio→mean 正是违反此边界的产物）。

通用机制验证示例：

- 研发域：Domain Pack 注册 defect_density = ratio_of_sums(defect_count, workload)，alias "缺陷密度"；runtime 执行组内 SUM/SUM。
- 销售域：Domain Pack 注册 conversion_rate = ratio_of_sums(orders, visits)，alias "转化率"；同一 Engine、同一执行代码、不同契约数据。
- 用户自定义：用户说"用 visits 除以 orders 作为转化率"，Bootstrap 将其固化为 USER_CONFIRMED 契约——同一机制第三种来源。

## 11. 目标架构图

```
用户问题
  |  LLM 辅助理解（不产出公式/数值）
  v
[Semantic Resolution + Bootstrap]  --(候选/澄清/确认/快照)-->  SemanticRegistry(MetricContract v1.1)
  |                                                                 |
  v                                                                 v
IntentResolver -> IntentPlanner --按契约生成--> GeneralPlan(metric_compute/扩展 group_aggregate 参数)
                                                                  |
                                                                  v
                                       validate_general_plan（白名单+契约匹配校验）
                                                                  |
                                                                  v
                                        MetricEngine（受限 AST/DAG，确定性执行，policy 生效）
                                                                  |
                                                                  v
                              Evidence（metric_id/definition_version/口径/中间值/警告/结果）
                                                                  |
                                                                  v
                                          ClaimVerifier -> 报告（展示层处理精度/单位）
```

## 12. Ground Truth 设计

设计原则与 37 个案例（Count 13 / Ratio 12 / Bootstrap 12）见 P0_GROUND_TRUTH_AND_ACCEPTANCE.md。全部数值独立人工计算；PASS 案例必须产品入口端到端执行；CLARIFY/REJECT 案例断言不产出数值。

## 13. P0 验收矩阵

同上文档第 3 节。验收矩阵同时约束语义解析（预期语义列）、Plan 结构（预期计算列）、数值（Ground Truth 列）与行为（PASS/CLARIFY/REJECT 列），四列齐全才算通过——防止"只断言对象存在"式测试。

## 14. 与现有 57-case Benchmark 的关系

见验收矩阵第 4 节。原则：57-case 原样保留；Count/Ratio 失败案例（A07/B04/C07/E03/F04）与语义缺失拒绝案例（B06/F06）在 V1.1 能力落地后属合法翻转，逐项映射追溯；其余案例结果不得变化；冻结 Dashboard 2 失败与本轮无关且不动。

## 15. 对 V1.1 P1-P3 的影响

- P1 Temporal Correctness：Metric Contract 的 scope/time_grain 字段为趋势预聚合预留；trend 的行级缺陷（F-10）修复时应复用 MetricEngine 的 agg 原语而非另写时间聚合。
- 同比/环比：growth_rate 本质是 post_expr（本值-基值)/基值，可用受限 AST 扩展运算符表达；YoY 需要 bootstrap 的时间语义信任（P1 范围）。
- P2 Conversational：Semantic Snapshot 是多轮会话语义一致性的基础；user_confirmed 契约使"上一轮确认的口径"可跨轮复用。
- P3 Evidence Productization：Evidence 已按本设计记录中间聚合值与口径，Claim 可直接引用。
- 依赖图：P0 Semantic & Metric Correctness 先行，P1 Temporal 依赖 P0 的 scope/时间粒度预留，P2 依赖 P0 的 Snapshot，P3 依赖 P0 的 Evidence 结构。非线性例外：P1 的时间列探索（exploration 现有能力）可与 P0.5 并行。

## 16. 风险与兼容性分析

| 风险 | 缓解 |
|---|---|
| 旧 SemanticResolution 输入行为破坏 | 桥接层兼容分支；契约校验只加不减；57-case 全量回归门禁 |
| ratio→mean 移除导致既有依赖方变化 | 迁移期对 aggregation="ratio" 拒绝规划（宁拒不错）；A07 类合法翻转在验收中显式登记 |
| CLARIFY 能力引入会话层改动过大 | P0.6 只加澄清消息通道，不改既有 API 契约；bootstrap 缺省可关闭（无语义上下文时保持 legacy，开关显式） |
| MetricEngine 与 group_aggregate 双路径漂移 | P0.4 将 P0.2/P0.3 实现收拢到 Engine；Engine 原语以参考测试固定 |
| Bootstrap 过度提问伤害体验 | 候选仅在"问题词命中候选且 INFERRED"时提问；rejected 记忆防重复；用户显式映射直通 |

## 17. 推荐实施顺序

见 V1.1_P0_IMPLEMENTATION_ROADMAP.md：P0.0 契约冻结 → P0.1 Metric Contract → P0.2 Count → P0.3 Ratio → P0.4 Engine → P0.5 Bootstrap → P0.6 Integration → P0.7 验收。每阶段独立 Commit 与验收，失败即停。

## 18. 最终架构决策（汇总）

1. Metric Definition 以结构化 count_spec/ratio_spec 表达，置于现有 MetricContract，废弃字符串公式。
2. Count 四口径（row/non_null/distinct/conditional_row），无键不退化，NULL 策略固化。
3. Ratio 双政策（ratio_of_sums/average_of_ratios）显式声明无默认；父级由聚合重算；零/空分母按 policy 并记录警告。
4. 聚合前后计算用受限 AST（agg/div/row_div）+ 阶段 DAG 表达，Engine 构图期校验。
5. Metric Engine 为独立领域无关模块（方案 B），Runtime 调用；Common Runtime 无领域分支。
6. Domain Pack 经 SemanticResolution/provider 注册定义；用户自定义与 Bootstrap 确认共用同一契约。
7. Semantic Bootstrap = 复用 profiling + 候选生成 + CLARIFY/CONFIRM + 信任分级 + schema_hash 快照；INFERRED 永不自动执行。
8. 57-case 基线保留，合法翻转显式登记；37 个 P0 案例独立人工 Ground Truth 验收。
