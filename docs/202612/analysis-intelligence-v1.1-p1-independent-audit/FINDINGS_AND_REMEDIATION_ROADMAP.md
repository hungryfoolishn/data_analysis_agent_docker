# FINDINGS_AND_REMEDIATION_ROADMAP — P1 审计完整发现清单

## Findings 汇总

| ID | Severity | 模块 | 摘要 | 影响 P1.1/P1.2 | 修复优先级 |
|---|---|---|---|---|---|
| P1-01 | P1 | temporal.py | MissingPeriodPolicy 执行器未实现（仅契约定义） | 阻塞 P1.1 分桶 | P1.1 前置 |
| P1-02 | P2 | temporal.py | DST/时区边界处理未显式测试 | 可能影响跨时区 Trend | P1.1 前测试 |
| P1-03 | P2 | temporal.py | TemporalRange 无对比周期表达 | 阻塞 P1.2 | P1.2 前置 |
| P1-04 | P2 | metric_trace.py | count trace 不可复算（无行集中间值） | 影响 P1.2 增长率 Evidence | P1.2 前评估 |
| P1-05 | P1 | predicate.py | File IN 含 NULL 字面量匹配 NULL 行；SQLite 拒绝 | 破坏双后端一致性 | P1.1 前必须修复 |
| P1-06 | P2 | predicate.py | 空集合 IN：File 空集 / SQLite 编译错误 | 双后端不一致 | P1.1 前修复 |
| P1-07 | P1 | predicate.py | File Evaluator 不做类型校验（SQLite 端做） | 破坏双后端一致性 | P1.1 前必须修复 |
| P1-08 | P3 | predicate.py | 含双引号字段名 SQL 编译失败 | 极端场景 | P2 酌情 |
| P1-09 | P2 | reverse_verification.py | evidence predicate 篡改不被检测 | 影响 Evidence 完整性 | P1.3 前评估 |
| P1-10 | P2 | temporal.py | 本周/上周/过去N完整自然日 UNSUPPORTED | 语义限制（非缺陷） | P2 酌情 |
| P1-11 | P2 | semantic_validation.py | Temporal/Predicate 时间条件冲突无合并语义 | 可能导致 P1.1 趋势语义歧义 | P1.1 设计解决 |
| P1-12 | P2 | analysis_operations.py | `_typed` 函数对字符串列做 to_datetime 隐式转换 | 潜在日期语义偏差 | P2 酌情 |

## 修复顺序（依赖图）

```
P1-05/P1-07 (双后端一致性) ──> P1.1 Trend Engine
P1-01 (MissingPeriodPolicy 执行器) ──> P1.1 Trend Engine
P1-02 (DST 测试) ──> P1.1 Trend Engine（验收）
P1-11 (时间冲突合并语义) ──> P1.1 设计输入
P1-06 (空 IN) ──> P1-05 一起修复
P1-03 (对比周期表达) ──> P1.2 Growth Rate
P1-04 (count 可复算) ──> P1.2 Evidence 验收
P1-09 (predicate 篡改检测) ──> P1.3 Snapshot（非阻断）
P1-08/P1-10/P1-12 ──> 非阻断
```

## 修复建议

### P1-05: File IN NULL 匹配（P1, 阻断 P1.1）
**根因**：`series.isin([value, None])` 在 pandas 中将 None 视为 NaN 并匹配 NaN 行。
**修复**：在 DataFramePredicateEvaluator._eval 的 IN 分支中过滤掉 value 中的 None：
```python
values = [v for v in node.value if v is not None]
mask = series.isin(values)
```
**影响**：File 后端与 SQL 对齐（IN NULL → UNKNOWN → 不选中）。

### P1-07: File Evaluator 类型校验（P1, 阻断 P1.1）
**根因**：DataFrame Evaluator 直接执行比较，不经 PredicateValidator 类型校验。
**修复**：`evaluate()` 在执行前调用 `PredicateValidator(resolver).validate(node)`，
非 ALLOW → raise。
**影响**：File 与 SQLite 共享校验；boolean 比较 object 列将被拒绝。

### P1-06: 空集合 IN（P2）
**根因**：SQLite 编译器生成 `IN ()`（非法 SQL）。
**修复**：`compile` 的 IN 分支当 values 为空时返回 `"1 = 0"`（永假）。
**影响**：File 后端 isin([]) 也是全 False——语义一致。

### P1-01: MissingPeriodPolicy 执行器（P1, P1.1 前置）
**修复方向**：新增 `TemporalBucketEngine.execute_buckets(frame, contract, metric_spec)`
— 按桶分组 + 缺失桶按策略填充。属 P1.1 实施范围。

### P1-03: 对比周期表达（P2, P1.2 前置）
**修复方向**：TemporalContract 增加 `comparison_period` 字段（previous/same_period_last_year/custom）。
属 P1.2 实施范围。

### P1-09: predicate 篡改检测（P2）
**修复方向**：verify_metric_evidence 增加 predicate_hash 检查——对比 trace 中的
predicate AST hash 与准入决策中的 hash。属 P1.3 范围。
