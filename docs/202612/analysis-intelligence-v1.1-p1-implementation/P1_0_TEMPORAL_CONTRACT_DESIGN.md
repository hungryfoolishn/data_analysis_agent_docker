# P1_0_TEMPORAL_CONTRACT_DESIGN — Stage 2A 实施报告

> 文件：`langgraph_langchain/analysis_intelligence/temporal.py`
> 测试：test_temporal_contract.py（19 用例，固定测试时钟 2026-03-15T12:00）。

## 模型

- TemporalField：field_ref（共享 FieldRef）+ temporal_type（DATE/DATETIME/TIMESTAMP）
  + timezone（IANA；DATE 禁止时区）+ format_metadata + resolution_source。
- TemporalRange：start/end（ISO）+ include_start/end + timezone + anchor_time
  （相对范围必须绑定显式锚点；解析结果固化在契约中，执行不漂移）+ resolution_source。
- TemporalGrain：HOUR/DAY/WEEK/MONTH/QUARTER/YEAR（周一起始固定）。
- MissingPeriodPolicy：OMIT/ZERO/NULL/ERROR；ZERO 仅允许加性指标
  （metric_additivity ∈ {sum, row, non_null}），非加性 → ValueError（T-16）。
- TemporalContract：dataset 绑定 + selected_field 校验 + 策略校验。

## 解析

resolve_temporal_field：显式字段 → 语义角色匹配（创建/关闭/完成/更新/支付等
deterministic 词根→role 列表）→ 类型候选；多候选 → CLARIFY（列出全部）；
零候选 → REJECT；非时间列声明 → REJECT（T-01..T-05, T-07）。
resolve_temporal_range：显式 ISO 区间 + 相对表达（最近N天/月、本月、上个月、今年、去年）
→ 绑定 anchor；start>end → CLARIFY；不可解析 → CLARIFY（T-06..T-13）。

## 验证

TemporalValidator.validate(contract, dataset_id, schema_columns)：
selected_field 存在性、dataset 绑定、schema 列存在、类型漂移检测（schema dtype 与
契约不一致 → REJECT）、时区 IANA 校验（DATE 无时区 / DATETIME 必须 IANA）。
ALLOW 产出 normalized contract + semantic_hash（dataset 绑定）。

## 不实施（本轮边界）

分桶执行、Trend Engine、Growth、缺失期填充执行器、Snapshot 持久化 — 仅契约与验证。
