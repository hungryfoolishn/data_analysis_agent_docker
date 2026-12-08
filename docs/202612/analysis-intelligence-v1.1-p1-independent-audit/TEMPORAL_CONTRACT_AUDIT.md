# TEMPORAL_CONTRACT_AUDIT — Stage 2 审计

## 1. TemporalField

| 审计项 | 结论 | 证据 |
|---|---|---|
| DATE 禁时区 | PASS | TemporalField model_validator |
| DATETIME/TIMESTAMP 区分 | PASS | 枚举值不同；但类型转换规则未显式实现（DATE→午夜不适用——DATE 不做时间比较） |
| IANA timezone 校验 | PASS | ZoneInfo 校验（model_validator） |
| 仅凭名称猜时间字段 | PASS | resolve_temporal_field 基于 verified schema 类型（非名称） |
| 多字段 CLARIFY | PASS | test_temporal.multi-field-clarify |
| 显式字段优先 | PASS | declared_field 参数直通 |
| Dataset 绑定 | PASS | TemporalField.field_ref.dataset_id |

## 2. TemporalRange

| 审计项 | 结论 | 证据 |
|---|---|---|
| start ≤ end | PASS | model_validator |
| ISO 日期精度 | PASS | datetime.fromisoformat |
| 闰年 | PASS | audit temporal.leap-year-parsed（2024-02-01~2024-03-31） |
| 夏令时 | NOT VERIFIED | 无 DST 显式测试；IANA timezone 在 range 中通过 ZoneInfo 支持，但 DST 转换边界未覆盖 |
| 时区 | PASS | TemporalRange.timezone 字段 + TemporalValidator 校验 |
| UTC 与本地 | PARTIAL | 无显式 UTC 转换实现；依赖 IANA zoneinfo 语义 |
| anchor_time | PASS | 必填字段；由调用方提供 |

## 3. 相对时间语义

| 表达 | 支持 | 结果范围（锚点 2026-03-15T12:00） |
|---|---|---|
| 最近 7 天 | ✓ | 2026-03-09 ~ 2026-03-15 |
| 过去 7 天（完整自然日） | ✗ UNSUPPORTED | CLARIFY |
| 本周 | ✗ UNSUPPORTED | CLARIFY |
| 上周 | ✗ UNSUPPORTED | CLARIFY |
| 本月 | ✓ | 2026-03-01 ~ 2026-03-15 |
| 上个月 | ✓ | 2026-02-01 ~ 2026-02-28 |
| 今年 | ✓ | 2026-01-01 ~ 2026-03-15 |
| 去年 | ✓ | 2025-01-01 ~ 2025-12-31 |
| 最近 N 月 | ✓ | N 个月前月初 ~ 当前 |

UNSUPPORTED 的表达不静默猜测——正确返回 CLARIFY（这是设计行为，不是缺陷）。
本周/上周/完整自然日 属后续范围扩展（P2）。

## 4. TemporalGrain

| 粒度 | 枚举存在 | 分桶语义 | 供 P1.1 |
|---|---|---|---|
| HOUR | ✓ | 未实现分桶 | 就绪 |
| DAY | ✓ | 未实现分桶 | 就绪 |
| WEEK | ✓ | week_start=monday 固定 | 就绪 |
| MONTH | ✓ | 未实现分桶 | 就绪 |
| QUARTER | ✓ | 未实现分桶 | 就绪 |
| YEAR | ✓ | 未实现分桶 | 就绪 |

分桶语义（年末跨周、月份长度、时区下的自然日边界）是 P1.1 Trend Engine 的
实施内容，不在本轮范围。枚举和 week_start 规范足以支撑 P1.1 设计。

## 5. MissingPeriodPolicy

| 审计项 | 结论 |
|---|---|
| OMIT/ZERO/NULL/ERROR 枚举 | PASS |
| ZERO 仅限加性 | PASS（model_validator + metric_additivity） |
| ZERO/Ratio | PASS（Ratio 非加性 → ValueError） |
| ZERO 混淆 0 与无数据 | PARTIAL——执行器未实现（P1.1 范围），契约层语义已区分 |
| NULL/OMIT 可区分 | PASS（枚举不同） |
| ERROR 中止 | PARTIAL——执行器未实现（P1.1） |
| 策略入 Hash | PASS（audit temporal.policy-in-hash） |
