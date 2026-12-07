# P1_TEMPORAL_ANALYTICAL_CORRECTNESS_BLUEPRINT — Analysis Intelligence V1.1 P1 总体设计

> 输入：Stage A 独立审计（基线 `072d43e6`，结论 REJECTED——用户确认可信边界不成立）。
> 本蓝图以审计结论为事实依据，不以 P0 完成报告为事实依据。
> 状态：设计文档（本轮不实施生产代码）。

## 1. 产品目标

用户提出时间相关分析问题时，系统正确理解**时间字段、时间范围、时间粒度、指标口径、
缺失期间与比较基准**，由确定性引擎计算，并将真实计算过程保留在 Evidence 中，
最终报告可追溯到执行实例。

## 2. 现状与问题（来自 Stage A 审计）

| # | 问题 | 审计 ID | 对 P1 的影响 |
|---|---|---|---|
| 1 | USER_CONFIRMED 可由 provider 字符串伪造；确认无产品入口/无绑定/无审计 | F-01/F-02 | 任何依赖"已确认语义"的 P1 能力（时间字段确认、快照持久化）必须先建立 ConfirmationEvent |
| 2 | metric 计算证据止步于 frame attrs；未进 EvidenceRegistry/Report；无 execution_id/dataset 绑定 | F-03/F-06/F-12/F-13 | 趋势/增长率的中间值（桶聚合、基期值）若走同一条路将同样丢失——Evidence 统一必须先做 |
| 3 | DB 入口无语义链且存在静默猜测回退 | F-04 | 时间语义在 DB 入口完全缺失；统一入口是 P1 前置 |
| 4 | Legacy fallback 准入规则未统一；同问题跨路径口径可能分叉 | F-05 | trend 修复若只加新引擎而保留 legacy 直通，会被 legacy 绕过 |
| 5 | trend 行级执行、绕过 MetricEngine | F-10 | P1.1 的直接修复对象 |
| 6 | 契约版本无法共存、契约可变 | F-08/F-09 | Temporal Contract 的版本化设计需吸取教训 |
| 7 | 进程内快照：无 TTL/并发保护/跨进程 | F-07 | P1.3 Repository 化 |

## 3. 总体架构

```
User Question
  → Intent Resolution（P0 IntentResolver 扩展：时间表达捕获）
  → Temporal Resolution（P1.0 新增：TemporalField/Range/Grain/Resolution）
  → Semantic Metric Contract（P0 MetricContract，兼容扩展 scope/time_grain）
  → Analysis Plan（GeneralPlan 扩展 trend_bucketed / growth_rate 操作）
  → Temporal Analysis（P1.1 Trend Engine：分桶编排）
      → 每桶调用 MetricEngine（复用 Count/Ratio/Sum 全部 P0 语义）
  → Growth Rate / Derived Operations（P1.2：桶结果的受限派生，post-agg AST 扩展）
  → Predicate Engine（P1.4：Conditional Count 的受限谓词 AST，供 CountSpec 消费）
  → Execution（P0 execute_analysis_operation / metric_compute）
  → Evidence（P1 统一 MetricTrace：execution_id + dataset identity + 中间值 → CanonicalEvidence）
  → Snapshot Repository（P1.3：确认事件 + 持久化 + TTL）
  → Report（版本/口径/时间语义可见）
```

### 3.1 模块职责（防止职责膨胀）

| 模块 | 负责 | 不负责 |
|---|---|---|
| Temporal Resolution | 时间字段/范围/粒度解析与信任 | 指标计算；把时间塞进 Metric 定义 |
| Metric Engine | 桶内/整体指标确定性计算（P0 原语不变） | 时间分桶；周期比较 |
| Trend Engine | 时间桶编排、缺失期间策略、排序 | 重新实现 Count/Ratio |
| Growth Rate Engine | 周期对齐 + 受限派生运算 | 直接读原始行；绕过桶聚合 |
| Predicate Engine | 受限谓词 AST 求值与校验 | 自由表达式执行 |
| Snapshot Repository | 语义状态持久化/失效/TTL | 计算；身份认证（认证属 Identity 层） |
| Evidence | 真实执行证据唯一来源 | 解释性文字（Report 负责） |

### 3.2 关键设计决策

| 决策 | 选择 | 理由（含审计依据） |
|---|---|---|
| D1 时间语义契约独立于 Metric Contract | 新 `TemporalContract`（字段/范围/粒度/策略），Metric Contract 仅通过 `scope.time_grain` 引用 | 避免 Metric 契约膨胀；时间字段选择是数据集级事实，非指标级语义 |
| D2 Trend 不新增聚合实现 | Trend Engine 只做分桶编排，桶内调用 `MetricEngine.execute` | F-10 根因是绕过 Engine；禁止第二套聚合 |
| D3 增长率 = 桶结果的受限派生 | 扩展 post-agg AST：`add/sub`（P0 契约文档 P1 预留）+ 复用 `div`；增长率是 `div(sub(cur, prev), prev)` | 不新建表达式体系；NULL/零基策略显式化 |
| D4 确认事件为一等公民 | `ConfirmationEvent`（subject/dataset/definition_version/schema_hash/created_at）为 trust 升级唯一依据；bridge 删除 provider 字符串映射 | 修复 F-01/F-02 |
| D5 Evidence 单一可信源 | `MetricTrace` 并入 CanonicalEvidence（source_metadata.metric_trace），全程携带 execution_id/dataset identity | 修复 F-03/F-06/F-12 |
| D6 谓词 AST 与指标 AST 共享校验基座 | 共用白名单/深度/列校验框架，节点集独立（比较/逻辑节点） | P1.4 与 P0 AST 不重复造轮子 |
| D7 统一语义准入门 | admission gate：凡 intelligence 链产出结构化判定（clarify/reject/contract）即禁止 legacy 接管；legacy 仅在"零语义信号"时运行 | 修复 F-05 |
| D8 文件/DB 统一入口 | DB 物化为受治理 DataAsset（schema snapshot + content hash），此后与文件共用同一条链 | 修复 F-04 |

## 4. 模块依赖

```
R0 信任与证据整改（F-01/F-02/F-03 最小修复）
  ├──> P1.0 Temporal Contract（字段信任依赖 ConfirmationEvent）
  ├──> P1.4 Predicate AST（独立，可与 P1.0 并行）
  P1.0 ──> P1.1 Trend（分桶需时间契约）
  P1.1 ──> P1.2 Growth（周期比较基于桶结果；可先做相邻周期子集）
  R0 ──> P1.3 Snapshot Repository（确认事件模型就绪后持久化）
  F-04/F-05 整改（统一入口/准入）──> 全部 P1 E2E 验收
```

## 5. 与 P0 的兼容性承诺

1. P0 MetricContract（v1.0/v1.1）、CountSpec/RatioSpec、Provenance/Status/Trust 不变；
   P1 仅 additive（`TemporalContract`、`scope.time_grain` 引用、`missing_period_policy`）。
2. P0 Evidence 字段全部保留；P1 只增 `metric_trace`。
3. 37-case P0 与 57-case 回归原样保留；P1 不得改变其既有判定（除 P1.1 修复 trend 后
   A11/D01/D02/E06 的**登记式合法翻转**）。
4. Legacy 兼容：基础聚合（sum/mean/count）路径保留；凡涉及新语义（时间/谓词/增长）
   legacy 一律不得参与。

## 6. 核心不变量

1. LLM/解析层不产出数值；确定性引擎产出全部数值。
2. INFERRED 时间字段/谓词/契约永不自动执行；确认必须来自 ConfirmationEvent。
3. 每个时间桶 = 一次 MetricEngine 执行（同一契约、同一口径）。
4. 缺失期间策略必须显式声明（ZERO/NULL/OMIT/ERROR，按指标类型约束）。
5. 零基/空基增长率显式策略，禁止无条件 inf/0。
6. Evidence 可从最终报告逐步回溯到 dataset → definition → temporal → bucket → 基期 → 结果。
7. 同一语义输入在文件与 DB 后端产生一致业务结果。
