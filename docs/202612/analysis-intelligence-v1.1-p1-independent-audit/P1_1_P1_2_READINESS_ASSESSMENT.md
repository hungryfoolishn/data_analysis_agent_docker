# P1_1_P1_2_READINESS_ASSESSMENT — Stage 8 前置能力审计

## P1.1 Trend Engine 前置条件

| # | 前置条件 | 状态 | 证据 |
|---|---|---|---|
| 1 | TemporalRange 可稳定表达 | **READY** | TemporalContract.range 字段 + ISO 解析 + hash |
| 2 | TemporalGrain 语义明确 | **READY** | 枚举 + week_start=monday 固定 |
| 3 | TemporalField 唯一可靠 | **READY** | resolve_temporal_field + 多字段 CLARIFY |
| 4 | Predicate 可与时间范围组合 | **READY_WITH_LIMITATIONS** | 两者通过独立契约组合；但无合并时间范围与 Predicate 内时间条件的语义（P1-11） |
| 5 | MetricEngine 可按桶重复执行 | **READY** | MetricEngine.execute 是纯函数（frame 进/出） |
| 6 | 缺失周期策略可正确区分 | **READY_WITH_LIMITATIONS** | 契约层策略定义明确（T-16 ZERO 非加性拒绝）；但执行器未实现（P1-01） |
| 7 | 非加性指标不会错误补零 | **READY** | TemporalContract model_validator 校验 metric_additivity |
| 8 | 每个桶有独立 Evidence | **READY_WITH_LIMITATIONS** | MetricEngine 逐桶调用可产出独立 evidence；但无 Trend Evidence 模型 |
| 9 | 趋势结果可反向验证 | **READY_WITH_LIMITATIONS** | MetricTrace 按桶记录；但无 Trend 级聚合 Trace |
| 10 | 文件和 SQLite 具备相同趋势输入语义 | **READY_WITH_LIMITATIONS** | 谓词双后端 parity 15 组（11 pass/4 fail——见 PREDICATE_AUDIT） |

**P1.1 结论：CONDITIONAL GO**

前置修复（进入 P1.1 前必须完成）：
- P1-01：实现 MissingPeriodPolicy 执行器（ZERO/NULL/OMIT/ERROR 的分桶语义）
- P1-02：DST/时区边界处理（TemporalRange 解析时区转换）
- P1-06：空集合 IN 统一行为（SQLite 编译 `IN ()` → `1=0`）
- P1-07：File Evaluator 增加类型校验（与 SQLite 共享 PredicateValidator）

## P1.2 Growth Rate 前置条件

| # | 前置条件 | 状态 | 证据 |
|---|---|---|---|
| 1 | 当前/对比周期严格对齐 | **BLOCKED** | TemporalContract 无对比周期表达（P1-03） |
| 2 | 时间边界不漂移 | **READY** | anchor_time 固化在 TemporalRange 中 |
| 3 | 闰日处理 | **READY_WITH_LIMITATIONS** | ISO 解析支持闰年（audit 验证），但周期对齐算法属 P1.2 |
| 4 | 月末处理 | **BLOCKED** | 同 #1 |
| 5 | 不同 Grain 对齐 | **READY** | TemporalGrain 枚举完整 |
| 6 | 零基策略契约 | **READY** | MissingPeriodPolicy.ZERO + metric_additivity 校验 |
| 7 | NULL/ZERO 不混淆 | **READY** | MissingPeriodPolicy.NULL 与 ZERO 是不同枚举值 |
| 8 | 基准值独立 Evidence | **READY_WITH_LIMITATIONS** | MetricTrace 按执行实例独立（execution_id）；但 count 不可复算（P1-04） |
| 9 | 增长率可复算 | **BLOCKED** | 增长率本身未实现（P1.2 范围） |
| 10 | 父级增长率重算 | **BLOCKED** | 依赖 P1.1 Trend 桶执行 |

**P1.2 结论：CONDITIONAL GO**

前置修复（进入 P1.2 前必须完成）：
- P1-03：TemporalRange 增加对比周期表达
- P1-04：count trace 增加可复算中间值（或确认 count 不需要复算）
- P1.1 Trend Engine 完成（增长率基于桶序列）
