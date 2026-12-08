# SHARED_SEMANTIC_CONTRACT_DESIGN — Stage 1 共享语义契约（冻结）

> 文件：`langgraph_langchain/analysis_intelligence/semantic_shared.py`
> 状态：已实现并通过 Gate A 测试（test_semantic_shared_contract.py，14 用例）。

## 1. 统一类型系统（SemanticDataType）

INTEGER / FLOAT / DECIMAL / STRING / BOOLEAN / DATE / DATETIME / TIMESTAMP / UNKNOWN。
`from_declared` 把 pandas/SQL dtype 字符串归一（int64→INTEGER、object→STRING 等），
未知一律 UNKNOWN（不可信）。`types_compatible` 定义比较兼容性：
数值族互通、时间族互通（DATE↔DATETIME 由 temporal 转换规则定义）、其余族内相等才兼容。

## 2. FieldRef 与 FieldResolver

FieldRef 不可变；identity = (dataset_id, table_id, canonical_name)。
FieldResolver：verified schema 列 + 别名映射（canonical→aliases）+ semantic_roles。
resolve(term) → (FieldRef, "") 或 (None, MISSING_FIELD/AMBIGUOUS_FIELD)；
歧义绝不静默选第一个（test_ambiguous_alias_never_picks_first）。

## 3. 统一 Validation Result

SemanticValidationResult：status(ALLOW/CLARIFY/REJECT) + issues（代码分类）+
normalized_contract + semantic_hash。错误分类→结果映射：
AMBIGUOUS_FIELD/INVALID_TEMPORAL_RANGE/INVALID_TIMEZONE → CLARIFY；
MISSING_FIELD/INVALID_TYPE/INVALID_EXPRESSION/LIMIT_EXCEEDED/UNSUPPORTED/INTERNAL_ERROR → REJECT。
INTERNAL_ERROR 永不降级为 CLARIFY/ALLOW（test_internal_error_never_degrades）。

## 4. 三值 NULL 逻辑

TriBool（TRUE/FALSE/UNKNOWN）+ tri_and/tri_or。语义表：
- NULL = value / NULL != value → UNKNOWN（不满足）。
- NULL IS NULL → TRUE；NULL IS NOT NULL → FALSE。
- AND：有 FALSE → FALSE；有 UNKNOWN → UNKNOWN；否则 TRUE。
- OR：有 TRUE → TRUE；有 UNKNOWN → UNKNOWN；否则 FALSE。
- IN 中 NULL → UNKNOWN（不满足）；比较遇 NULL → UNKNOWN。

## 5. AST 预算

MAX_AST_DEPTH=8 / MAX_AST_NODES=32（check_ast_budget 结构遍历，LimitExceededError）。
Temporal 与 Predicate 共用同一预算。

## 6. 规范化与 Hash

`semantic_hash(payload)`：SHA-256 over sorted-key JSON（无 Python repr）。
Mapping payload 必须绑定 dataset_id（require_bound_dataset，否则 ValueError）——
不同数据集绝不共享未验证契约（test_semantic_hash_stable_and_binding_aware）。
Hash 仅用于契约完整性/版本比较；信任验证仍由 R0 ConfirmationEvent 负责。
