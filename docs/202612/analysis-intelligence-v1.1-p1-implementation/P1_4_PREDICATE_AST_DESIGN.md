# P1_4_PREDICATE_AST_DESIGN — Stage 2B 实施报告

> 文件：`langgraph_langchain/analysis_intelligence/predicate.py`
> 测试：test_predicate_ast.py（21 用例，含双后端 row-id parity 与 SQL 注入）。

## AST（PredicateNode）

AND / OR（2..8 子节点）；EQ / NE / GT / GTE / LT / LTE；IS_NULL / IS_NOT_NULL；IN。
结构校验（model_validator）：逻辑节点禁止 column/value；比较节点必须有 column+value；
IN 必须列表。无 NOT。check_ast_budget 深度≤8 / 节点≤32。

## 验证（PredicateValidator）

字段解析（missing→REJECT、ambiguous→CLARIFY）；类型兼容（数值族/时间族/布尔/字符串，
不兼容→REJECT；IN 列表类型一致）；三值逻辑由 evaluator 共享实现。

## 规范化（PredicateNormalizer）

别名→canonical 名称、字面量类型标准化、op 标准化；AND/OR 子节点保持声明顺序
（三值逻辑下重排不可证明语义等价，禁止重排）。产出 canonical dict +
field_refs（含 data_type）。

## 双后端

- DataFramePredicateEvaluator：显式运算符分派；NE 对 NULL 显式排除
  （`notna() & ne(value)`）对齐 SQL UNKNOWN-does-not-satisfy；
  比较前数值/日期类型转换（NULL 保留为 NaN）。
- SqlPredicateCompiler：AST → 参数化 WHERE（全部字面量绑定参数、标识符来自
  verified schema、白名单运算符）；NE 编译为 `(col != ? AND col IS NOT NULL)`。
- execute_predicate_sqlite：read-only URI（mode=ro）+ 参数化执行，返回 rowid 集合
  供 parity 比较；只读边界不变。

## 契约（PredicateContractBuilder）

ALLOW → PredicateContract（dataset 绑定 + normalized AST + field_refs +
predicate_hash(dataset 绑定) + root_hash）；非 ALLOW → 契约不产出。

## CountSpec 集成

`CountSpec.predicate`（P1.4 扩展，与 condition 互斥，仅 conditional_row）；
general_planner 白名单校验 predicate op；constraints.py 透传到计划参数；
MetricEngine.validate_definition/`_execute_count` 支持谓词执行（DataFrame 后端），
Evidence 记录 predicate AST。

## SQLite 接入边界

本轮：显式谓词 AST 的参数化执行 + 双后端一致性（parity 测试）。
不实施：完整 DB Semantic Resolution、跨表 JOIN、任意 SQL 函数（P1 后续）。
