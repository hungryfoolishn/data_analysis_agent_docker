# COUNT_RATIO_PREDICATE_ARCHITECTURE_AUDIT — Stage 7 审计

## 1. CountSpec.predicate 语义归属

**当前设计：Predicate 属于 Metric Definition 固有条件（选项 A）。**

证据：
- CountSpec.predicate 定义在 `analysis_intelligence/semantic_contracts.py`
  的 CountSpec 内（Metric Definition 的一部分）。
- Predicate AST 随 MetricContract 序列化（definition_hash 覆盖）。
- ConfirmationEvent 绑定 definition_hash → 确认的是含 predicate 的完整定义。
- MetricTrace.predicate 记录执行的 AST（来自计划参数，而非独立查询参数）。

**没有独立的"Query Predicate"模型**。当前不存在以下能力：
- 用户在运行时追加临时筛选条件（需要独立 Query Predicate 模型）。
- 同一 Metric Definition 在不同查询下使用不同 Predicate。

**评估**：当前设计对 P1.1 Trend Engine 是足够的（每个 Trend 桶使用相同的
Metric Definition 固有 Predicate）。P1.2 Growth Rate 也够用（增长率基于桶值）。
如果未来需要"用户临时追加筛选"能力，应引入独立的 Query Predicate 模型，
不应改变 CountSpec.predicate 的语义。

## 2. 版本影响

| 审计项 | 结论 |
|---|---|
| 修改 Predicate → definition_hash 变化 | PASS（semantic_hash 包含 predicate AST） |
| definition_hash 变化 → 旧 ConfirmationEvent 失效 | PASS（R0 机制） |
| MetricTrace 区分条件来源 | PARTIAL——MetricTrace.predicate 记录了 AST，但不区分"定义固有"vs"查询临时" |
| 临时条件错误保存为定义 | PASS——当前无临时条件模型，不存在此风险 |

## 3. Ratio 影响

当前 Predicate 仅支持 CountSpec（conditional_row count），不支持 RatioSpec。
Ratio 的分子/分母不受 Predicate 影响。如果未来扩展 Ratio + Predicate：
- 需要明确 Predicate 应用于分子、分母还是共享行集。
- 需要 MetricTrace 分别记录分子/分母过滤后的行数。
- 需要防止临时筛选只应用于一侧。

**当前无风险**（Ratio 不支持 Predicate）。
