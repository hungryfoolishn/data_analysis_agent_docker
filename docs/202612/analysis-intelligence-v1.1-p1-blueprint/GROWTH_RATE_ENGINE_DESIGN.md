# GROWTH_RATE_ENGINE_DESIGN — P1.2 增长率设计

> 依赖：P1.1（桶结果序列）；MetricEngine post-agg AST 扩展（add/sub）。
> 修复对象：57-case D05/E06（zero-base inf）。

## 1. 定位

增长率是**桶结果序列上的确定性派生运算**，不是对原始行的新计算。它由两层协作：
1. Trend Engine 产出对齐的桶序列（值 + 桶键）；
2. Growth Rate Engine 在序列上做受限的周期比较与派生（AST: `div(sub(cur, prev), prev)`）。

禁止：直接读原始行计算；LLM 生成公式执行；绕过桶聚合。

## 2. 计算契约

```python
class GrowthRateSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric_id: str                       # 被比较的指标（必须已定义契约）
    comparison: Literal["mom", "qoq", "yoy", "wow"]
    zero_base_policy: Literal["null", "undefined", "clarify", "error"]   # 必填
    null_base_policy: Literal["null", "omit", "error"]                   # 必填
    require_complete_periods: bool = False   # True 时窗口不完整 → CLARIFY/REJECT
    unit: Literal["ratio", "percent"] = "ratio"   # 展示层换算，不改存储
    definition_version: str
```

公式：`growth = (current - previous) / previous`（AST：`div(sub(cur, prev), prev)`）。

## 3. 周期对齐算法

| comparison | previous 定义 | 对齐失败行为 |
|---|---|---|
| mom | 相邻上一月桶 | 上一桶缺失 → null_base_policy（允许跨缺失比较 = False 时不跨） |
| wow | 相邻上一周桶 | 同上 |
| qoq | 相邻上一季度桶 | 同上 |
| yoy | 同自然周期上一周期（同年同月偏移 -4 桶 at quarter grain；-12 at month grain） | 基期桶缺失 → null_base_policy |

规则：
1. 桶序列必须来自**同一 Trend 执行**（同一契约/范围/口径），Evidence 引用同一 execution 链。
2. 跨缺失周期比较默认禁止（`previous` 缺失即按 null_base_policy）；显式声明
   `allow_skip_missing: true` 才可跨缺（并记录警告）。
3. 累计值增长率 / 移动窗口增长率：P1 仅预留接口（`base: "previous"|"fixed"|"rolling"`），
   本期不实现（避免范围膨胀）。

## 4. Zero-base / NULL / 异常策略（无安全默认）

| 场景 | 策略 | 结果 |
|---|---|---|
| previous == 0 | zero_base_policy | null→None（+警告）；undefined→NaN；clarify→CLARIFY 中断；error→REJECT |
| previous 为 NULL | null_base_policy | null/omit/error（不进入计算） |
| current 为 NULL | 结果 None（+警告） | — |
| 比较期间缺失 | null_base_policy | 同上 |
| 时间窗口不完整（首尾期） | require_complete_periods=True → CLARIFY；False → 首期输出 None（按策略） |
| 周期不对齐 | REJECT（对齐算法保证；无法对齐即拒绝） |
| 数据不足（<2 桶） | REJECT |
| 正负跨越 0（previous<0） | 计算照常，结果**附加警告**"基期为负，增长率方向不可直观解释"（不静默） |

**禁止**：无条件 inf（D05/E06 的缺陷）；静默替换 0。

## 5. AST 扩展

- P0 白名单 {agg, div, row_div, count} → 扩展 `sub`（post-agg 层）。
- `div(sub(a,b), b)` 的校验复用 P0 validate_expression 框架（深度/列/类型）；
  操作数为**桶结果序列**（对齐键 = period），非列引用 → 新节点 `series_ref`
  （仅允许引用同执行链的桶序列，不接受任意输入）。
- 类型/单位：指标 unit_kind ∈ {number, ratio} 可比；percent 展示换算在 Report 层。

## 6. Evidence Contract

```json
{
  "operation": "growth_rate",
  "metric_id": "defect_count",
  "comparison": "mom",
  "zero_base_policy": "null",
  "periods": [
    {"period": "2026-02", "current": 6.0, "previous": 8.0, "growth": -0.25},
    {"period": "2026-03", "current": 14.0, "previous": 6.0, "growth": 1.3333},
    {"period": "2026-04", "current": 0.0, "previous": 14.0, "growth": -1.0}
  ],
  "skipped_periods": [{"period": "2026-01", "reason": "no previous"}],
  "formula": {"ast": "div(sub(cur,prev),prev)", "version": "1.1.0"},
  "warnings": [], "execution_id": "...", "dataset": {"asset_id": "...", "content_hash": "..."}
}
```

## 7. Ground Truth（摘要）

| Case | 输入 | 预期 |
|---|---|---|
| G-01 MoM 正常序列 | dataset_d_growth [8,6,14] | [-0.25, 1.3333]；首期 None |
| G-02 zero-base | dataset_d_zero_base [0,10] | policy=null → [None, None]（首期无 previous + 基期 0）；不得 inf |
| G-03 previous NULL | 变体 | null_base_policy 生效 + 警告 |
| G-04 YoY（季度粒度） | 8 季度数据 | 同季对齐 [-4 桶] 正确 |
| G-05 比较期缺失 | 缺 2026-03 的序列 | 默认不跨缺 → null + skipped 记录 |
| G-06 require_complete_periods | 首尾不完整 | CLARIFY |
| G-07 数据不足 | 1 个桶 | REJECT |
| G-08 ratio 序列增长率 | 月度密度序列 | 对比率序列做 MoM（非重算原始行） |
| G-09 负基期 | 变体 | 数值照常 + 方向警告 |
| G-10 Evidence 完整性 | 全部 PASS | 基期值/公式版本/策略齐全 |
