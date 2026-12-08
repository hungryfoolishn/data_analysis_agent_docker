# P1_GROUND_TRUTH_AND_ACCEPTANCE — P1.0+P1.4 Ground Truth

所有预期值为独立人工计算；相对时间使用固定测试时钟 2026-03-15T12:00；禁止真实日期。

## Temporal（19 案例，test_temporal_contract.py）

T-01 单时间字段解析（type_inference）；T-02 双字段歧义 CLARIFY（列出候选）；
T-03 关闭时间 role 匹配 → closed_at（semantic_role 来源）；T-04 显式字段 → explicit；
T-05 零时间字段 REJECT；T-06 今年 → [2026-01-01, 2026-03-15]（固定锚点）；
T-07 非时间列声明 REJECT；T-08 上个月 → [2026-02-01, 2026-02-28]；
T-09 最近7天 → [2026-03-09, 2026-03-15]；T-10 显式 ISO 区间；
T-11 start>end CLARIFY；T-12 不可解析表达 CLARIFY；T-13 相对锚点稳定（两次解析一致）；
T-14 时区字段（TIMESTAMP + Asia/Shanghai；DATE 禁时区）；T-15 DATE 禁时区 ValueError；
T-16 ZERO 对非加性指标 ValueError；T-17 Validator ALLOW + hash；T-18 schema 漂移 REJECT；
T-19 dataset 不匹配 REJECT。

## Predicate（21 案例，test_predicate_ast.py）

EQ（华东 → rows 1,2）；NE（NULL 排除）；GT/GTE/LT/LTE（NULL 排除）；
IS_NULL/IS_NOT_NULL；IN（华东,华北 → rows 1,2,3）；AND（华东∧已完成 → row 1）；
OR（华东∨已完成 → rows 1,2,3,4）；NULL∨FALSE 组合（华南∧NULL status → row 5）；
缺列 REJECT；类型不兼容 REJECT；IN 类型不一致 REJECT；字符串数值隐式转换拒绝；
歧义列 CLARIFY；结构违规（AND 单子节点、缺 value、is_null 带 value）REJECT；
深度/节点超限 REJECT；规范化别名→canonical 稳定；SQL 编译参数化（注入字面量不拼接）；
双后端 parity（9 组 × row-id 集合一致）；read-only 边界；Contract builder + dataset 绑定 hash。

## 共享契约（14 案例，test_semantic_shared_contract.py）

FieldRef identity/别名/歧义/缺失；同名不同表区分；UNKNOWN dtype 不可信；
类型族兼容性；字面量类型；三值逻辑真值表；错误分类→结果映射；
INTERNAL_ERROR 不降级；AST 深度/节点预算；Hash 稳定性 + dataset 绑定。

## E2E（3 案例，test_p1_product_e2e.py）

E2E-1 谓词计数产品入口全链路（prepare_file_analysis → admission token → tool →
MetricTrace(predicate) → CanonicalEvidence → verify_metric_evidence）；
E2E-2 schema 漂移 fail closed；E2E-3 非法谓词 REJECT 不执行。

## 统计

| 指标 | 值 |
|---|---|
| Temporal Accuracy | 19/19 |
| Predicate Accuracy | 21/21 |
| Shared Contract Accuracy | 14/14 |
| 双后端一致性 | 9/9 组 row-id 集合一致 |
| Clarification Accuracy | 5/5（歧义字段/歧义时间/不可解析范围/类型漂移/零时间字段） |
| Rejection Precision | 7/7（缺列/类型/结构/超限/漂移/非法谓词/非时间列） |
