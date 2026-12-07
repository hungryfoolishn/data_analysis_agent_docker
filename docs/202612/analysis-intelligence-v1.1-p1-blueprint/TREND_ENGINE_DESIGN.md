# TREND_ENGINE_DESIGN — P1.1 趋势正确性设计

> 依赖：P1.0 TemporalContract；MetricEngine（P0，不修改语义）。
> 修复对象：审计 F-10（trend 行级执行，57-case A11/D01/D02）。

## 1. 根因定位（P0 实况）

- 旧 `_trend`（runtime/analysis_operations.py）对**原始行**排序并输出，
  6 行数据产出 6 个点（57-case A11 期望月度 3 点）。
- 根因：trend 是"行级转换操作"，无分桶概念，也不感知 MetricContract。
- 修复原则：趋势 = **分桶后的指标聚合序列**，桶内计算必须复用 MetricEngine。

## 2. Trend Engine 设计

```python
class TrendEngine:
    """时间桶编排器。只分桶，不算指标。"""

    def execute_trend(
        self,
        frame: pd.DataFrame,
        *,
        temporal: TemporalContract,          # P1.0 已解析契约
        metric_plan: MetricExecutionPlan,    # 由 MetricContract 确定性派生
        bucket_grain: TemporalGrain,
        missing_period_policy: MissingPeriodPolicy,
        metric_id: str,
        definition_version: str,
    ) -> pd.DataFrame:
```

执行阶段：

```
SOURCE（P0 filter 后 frame）
  → TEMPORAL_BUCKETING（确定性分桶：生成 period 键列，不丢行）
  → PER-BUCKET METRIC EXECUTION（每个桶一次 MetricEngine.execute，同一契约）
  → MISSING PERIOD FILL（按 policy 补 ZERO/NULL/OMIT/ERROR；范围外桶不产生）
  → ORDERING（按 period 升序，确定性）
  → TREND EVIDENCE（P1 统一 MetricTrace：桶级中间值 + temporal 元数据）
```

### 2.1 时间分桶算法（确定性）

1. 解析时间列 → `pd.to_datetime(errors="coerce")`；不可解析行计数入 Evidence 警告；
   占比超阈值（默认 5%）→ 抛 AnalysisOperationError（REJECT 语义）。
2. 桶键生成：
   - day: `dt.normalize()`
   - week: `dt.to_period("W-SUN")`（week_start=monday → "W-MON"？—— 固化：ISO 周，
     周一起始，使用 `dt.isocalendar()`（year, week）双键）
   - month: `dt.to_period("M")`
   - quarter: `dt.to_period("Q")`
   - year: `dt.to_period("Y")`
3. DATE vs DATETIME：DATE 直接分桶；DATETIME 先按 TemporalContract.timezone 本地化
   再分桶（无 timezone → 前置 CLARIFY，见 B2）。
4. 桶边界由 period 表示（"2026-01"），桶内行集合 = period 匹配行。

### 2.2 桶内指标执行（复用 MetricEngine）

- count（row/non_null/distinct/conditional）与 basic（sum/mean）：
  对每桶子帧调用 `MetricEngine.execute(count_spec=...)` / 基础聚合。
- ratio：**每桶独立执行完整 ratio_spec**（ratio_of_sums 在桶内 SUM/SUM；
  average_of_ratios 在桶内按 entity_grain）——父桶与子桶均重算，
  禁止平均子级比率（P0 不变量延续）。
- 桶内分母全空/零 → 按 ratio_spec 的 zero_denominator_policy + missing_period_policy
  联合裁决（先桶内 policy，后桶间 missing policy），全部警告入 Evidence。

### 2.3 Missing Period Policy

| policy | 语义 | 允许的指标类型 |
|---|---|---|
| ZERO | 无记录桶补 0 | 仅加性（sum、row/non_null count）——契约校验强制 |
| NULL | 桶存在但值未知（None） | 全部 |
| OMIT | 输出省略该桶（连续性警告） | 全部 |
| ERROR | 发现缺失桶即终止 | 全部 |

- 默认（契约必填，无安全默认）：加性指标推荐 ZERO，average/ratio 推荐 NULL。
- "无记录桶"判定：完整 period 轴（range × grain）减去数据中出现的桶。
- 范围外桶（数据超出声明 range）→ ERROR（数据与契约不一致，REJECT 语义）。

### 2.4 Trend Evidence Contract

```json
{
  "operation": "trend",
  "metric_id": "defect_density",
  "definition_version": "1.1.0",
  "temporal": {
    "field": "month", "grain": "month", "timezone": null,
    "range": {"start": "2026-01", "end": "2026-03"},
    "temporal_contract_version": "1.1.0"
  },
  "missing_period_policy": "zero",
  "buckets": [
    {"period": "2026-01", "rows": 2,
     "metric_trace": { /* P0 metric_evidence 原样：num/den/中间值 */ }},
    {"period": "2026-03", "rows": 2, "metric_trace": {...}},
    {"period": "2026-02", "rows": 0, "value": 0, "filled_by": "zero_policy"}
  ],
  "unparseable_rows": 0,
  "warnings": []
}
```

## 3. Planner 集成

- `IntentResolver`：趋势问题 + TemporalContract RESOLVED → intent READY（时间 unknowns
  由 Temporal Resolution 取代旧 exploration 时间列猜测）。
- `IntentPlanner._build_plan` TREND 分支：生成 `trend_bucketed` 计划
  （参数引用 temporal_ref/metric_id/policy，不复制语义）。
- 旧 `trend` 操作：P1 期间保留于白名单（兼容既有计划），但 intelligence 链不再生成；
  legacy 在统一准入门（D7）下不得处理时间问题。

## 4. 与 Legacy 的边界

- `trend_bucketed` 仅可由 TemporalContract RESOLVED 后的计划生成；
  缺失/歧义时间语义 → CLARIFY/REJECT，legacy 不得介入（D7 准入门）。
- 旧 `trend` 在 57-case 中的 A11/D01/D02 预期按"登记式合法翻转"更新为 PASS
  （翻转依据：趋势语义由分桶聚合实现，Ground Truth 数值不变）。

## 5. 趋势 Ground Truth（摘要）

| Case | 输入 | 预期 |
|---|---|---|
| TR-01 月度 sum（含缺失月） | dataset_d（2026-01,02,04） | policy=ZERO → 4 桶 [8,6,0,10]；OMIT → 3 桶；两 policy 数值均正确 |
| TR-02 月度 row count | dataset_a | [2,1,3]（按 month） |
| TR-03 月度 ratio_of_sums | dataset_a + 密度契约 | 每桶 SUM/SUM 重算；桶间不得平均 |
| TR-04 average_of_ratios 趋势 | dataset_e | 桶内按行比率平均；零分母个体按 policy |
| TR-05 缺失期间 NULL（ratio） | 变体 | 缺桶 → None + 警告 |
| TR-06 数据超出声明范围 | 变体 | ERROR |
| TR-07 时间列含不可解析值 | 变体 | 警告 + 排除行计数入证据 |
| TR-08 跨年分桶 | 2025-12~2026-02 数据 | year/month 桶边界正确 |
| TR-09 周粒度（跨周行） | 日期变体 | ISO 周键（周一起始）正确 |
| TR-10 Evidence 完整性 | 全部 PASS 案例 | 桶级中间值 + temporal 元数据 + execution_id |
