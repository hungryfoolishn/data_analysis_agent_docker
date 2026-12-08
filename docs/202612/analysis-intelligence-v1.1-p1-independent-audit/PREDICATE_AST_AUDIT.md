# PREDICATE_AST_AUDIT — Stage 3 审计

## 1. AST 结构

| 审计项 | 结论 |
|---|---|
| AND/OR/EQ/NE/GT/GTE/LT/LTE/IS_NULL/IS_NOT_NULL/IN 全实现 | PASS |
| 未定义节点默认接受 | PASS（Pydantic extra=forbid 拒绝） |
| Validator 支持但执行器不支持 | PASS（全部运算符两个后端都实现） |
| 执行器支持但 Validator 不允许 | PASS（无此情况） |
| 字段引用绑定 | PASS（通过 FieldResolver 解析） |
| 隐式转换 | PARTIAL——`_typed` 函数对字符串列做 `pd.to_datetime` 隐式转换（date 比较） |
| 规范化改变语义 | PASS——只解析别名和标准化类型，不改逻辑结构 |
| AND/OR 重排 | PASS——保持声明顺序（不改语义） |

## 2. DataFrame Evaluator

| 审计项 | 结论 | 证据 |
|---|---|---|
| NULL 比较→UNKNOWN→不选中 | PASS | `mask.fillna(False)` 只在最终输出 |
| NE 的 NULL 排除 | PASS | `series.notna() & series.ne(value)` |
| IS_NULL/IS_NOT_NULL | PASS | isna/notna |
| IN 含 NULL | **FAIL** | `series.isin(["华东", None])` **匹配 NULL 行**（pandas isin 将 None 视为 NaN）——SQL 语义应为 UNKNOWN→不选中 |
| 空 IN | PASS | `isin([])` → 全 False |
| AND/OR 嵌套 | PASS | parity 深层测试 |
| to_numeric 隐式转换 | PARTIAL | `_typed` 只在数值比较时做 `pd.to_numeric`（NaN 保留） |
| to_datetime 隐式转换 | PARTIAL | `_typed` 对字符串列做 `pd.to_datetime`（date 比较），日期字面量类型正确 |
| Python bool() | PASS | 未使用 |

## 3. SQLite Compiler

| 审计项 | 结论 | 证据 |
|---|---|---|
| 全 Literal 参数化 | PASS | 全部使用 ? 占位符 |
| 标识符来自 Schema | PASS | 双引号引用 + resolver 验证 |
| 白名单运算符 | PASS | op 枚举约束 |
| 注入/分号/子查询 | PASS | audit sqlsafe.drop-injection/or-1-eq-1/semicolon 全通过 |
| 保留只读 | PASS | mode=ro URI |
| PRAGMA/ATTACH/DDL | PASS | 单语句 SELECT（compile 只生成 WHERE） |
| 多语句 | PASS | execute 单条 |
| 参数规模 | PASS | IN 5000 元素编译正常 |
| 含双引号字段名 | **FAIL** | `"weird"col"` 语法错误——引号未双写转义 |

## 4. 双后端一致性（独立扩展矩阵）

| 场景 | 结果 | 差异详情 |
|---|---|---|
| EQ NULL 排除 | ✓ 一致 | |
| NE NULL 排除 | ✓ 一致 | |
| GT NULL 排除 | ✓ 一致 | |
| IN NULL 排除 | ✓ 一致 | |
| 空集合 IN | **不一致** | File=空集 / SQLite=编译错误 |
| IN 含 NULL 字面量 | **不一致** | File 匹配 NULL 行 / SQLite INVALID_TYPE 拒绝 |
| AND NULL 嵌套 | ✓ 一致 | |
| OR NULL 嵌套 | ✓ 一致 | |
| 深层 AND/OR | ✓ 一致 | |
| BOOLEAN 比较 | **不一致** | File 允许（无类型校验）/ SQLite 拒绝（类型校验） |
| 负数 | ✓ 一致 | |
| 大数 | ✓ 一致 | |
| 空字符串 | ✓ 一致 | |

**Parity 结果：11 pass / 4 fail / 15 total**

不一致根因：File Evaluator 不做类型校验（直接 pandas 语义），SQLite Compiler 做
类型校验后编译。修复方向：File Evaluator 在执行前也运行 PredicateValidator
（使用相同的 FieldResolver），使两后端共享校验。空 IN 修复：SQLite 编译器将
`IN ()` 编译为 `1 = 0`（永假）。
