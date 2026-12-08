# SHARED_SEMANTIC_CONTRACT_AUDIT — Stage 1 审计

## 1. FieldRef / FieldResolver

| 审计项 | 结论 | 证据 |
|---|---|---|
| dataset_id 绑定 | PASS | FieldRef.dataset_id 不可变；identity 元组含 dataset_id；跨 dataset 测试 |
| table_id 参与唯一性 | PASS | identity = (dataset_id, table_id, canonical_name)；同名不同表测试 |
| canonical_name 稳定 | PASS | normalize 后使用 canonical_name |
| 别名冲突 → AMBIGUOUS_FIELD | PASS | test_ambiguous_alias_never_picks_first |
| 跨 Dataset 复用 | PASS | test_fieldref.dataset-distinct（identity 不同） |
| Schema 变化失效 | PARTIAL | Validator 检查 schema_columns 但 FieldRef 本身不携带 schema_hash |
| MISSING_FIELD | PASS | resolve 返回 (None, MISSING_FIELD) |
| UNKNOWN 不放行 | PASS | types_compatible(UNKNOWN, ...) = False |
| 裸字符串残留 | PARTIAL | MetricContract.required_columns 仍使用字符串列名；predicate AST 内部通过 FieldResolver 解析 |

## 2. SemanticDataType

| 审计项 | 结论 | 证据 |
|---|---|---|
| INTEGER↔FLOAT | PASS | types_compatible 返回 True |
| DECIMAL 精度 | NOT VERIFIED | Decimal 类型在 Python 端由 pandas 隐式处理，未显式测试 |
| NaN | PASS | literal_semantic_type(NaN) = FLOAT（正确——NaN 是浮点值） |
| Infinity | PASS | literal_semantic_type(inf) = FLOAT |
| 字符串数字隐式转换 | PASS | types_compatible(STRING, INTEGER) = False（不兼容） |
| 日期字符串隐式转换 | PARTIAL | types_compatible(STRING, DATE) = False；但 DataFrame evaluator 的 `_typed` 函数对字符串列做 `pd.to_datetime` 隐式转换（见 PREDICATE_AUDIT） |
| UNKNOWN 放行 | PASS | types_compatible(UNKNOWN, ...) = False |

## 3. TriBool

| 审计项 | 结论 | 证据 |
|---|---|---|
| AND 真值表 | PASS | tri_and 全组合 |
| OR 真值表 | PASS | tri_or 全组合 |
| UNKNOWN 边界转换 | PASS | evaluator 的 `mask.fillna(False)` 只在最终输出阶段（UNKNOWN→不选中，对齐 SQL） |

## 4. AST 预算

| 审计项 | 结论 | 证据 |
|---|---|---|
| 深度 ≤8 | PASS | test_ast_budget_depth_and_nodes |
| 节点 ≤32 | PASS | 同上 |
| 循环引用 | PASS | audit_dynamic.py ast.circular-caught（LimitExceededError） |
| 非法运算符 | PASS | PredicateNode model_validator |
| 未知节点 | PASS | Pydantic extra="forbid" |
| 递归栈溢出 | PASS | check_ast_budget 使用迭代遍历（非递归） |

## 5. semantic_hash

| 审计项 | 结论 | 证据 |
|---|---|---|
| 稳定序列化 | PASS | audit hash.key-order-stable |
| dataset_id 绑定 | PASS | hash.unbound-rejected（ValueError） |
| timezone 覆盖 | PASS | hash.timezone-covered |
| range 边界覆盖 | PASS | hash.range-end-covered |
| boundary flags 覆盖 | PASS | hash.boundary-flags-covered |
| literal 覆盖 | PASS | hash.literal-covered |
| contract_version 覆盖 | PASS | semantic_payload 包含 contract_version |
| schema hash 覆盖 | PARTIAL | 依赖调用方在 payload 中嵌入 schema 列信息 |
