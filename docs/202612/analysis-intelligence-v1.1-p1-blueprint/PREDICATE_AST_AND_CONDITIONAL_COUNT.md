# PREDICATE_AST_AND_CONDITIONAL_COUNT — P1.4 设计

> 前置：与 P0 Metric AST 共享校验基座（深度/白名单框架），节点集独立。

## 1. 谓词 AST

```python
PREDICATE_OPS = {
    "EQ", "NE", "GT", "GTE", "LT", "LTE",
    "IS_NULL", "IS_NOT_NULL", "IN", "AND", "OR",
}
# NOT：P1 不支持（避免三值逻辑取反歧义进入生产）；P2 再评估。

class PredicateNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str                      # ∈ PREDICATE_OPS
    column: Optional[str]        # 叶子比较必填
    args: Optional[list["PredicateNode"]]   # AND/OR 必填（2..N）
    value: Optional[Any]         # 比较右值（标量/列表）
```

### 1.1 校验规则（执行前强制）

1. 运算符白名单；未知 op 拒绝。
2. 列引用必须存在于 asset 列集（字段白名单 = CountSpec 声明的列 ∪ asset 列）。
3. 类型兼容：数值列仅允许与数值字面量比较；日期列与 ISO 字符串/日期比较；
   字符串列与字符串比较（禁止隐式数值↔字符串比较，违者 REJECT）。
4. NULL 三值逻辑：与 SQL 对齐 —— 比较遇 NULL → unknown（不计入满足）；
   IS_NULL/IS_NOT_NULL 显式判定 NULL。
5. 深度 ≤ 8；节点数 ≤ 32；AND/OR 子节点数 ≤ 8。
6. 值类型：标量或 list（仅 IN）；禁 callable/表达式字符串。
7. 禁止：eval、SQL 拼接、函数调用、未校验列、LLM 直接输出执行 —— 结构校验天然排除。

### 1.2 DataFrame 与 SQL 双后端语义一致表

| 语义 | DataFrame 实现 | SQL 实现 | 一致性要点 |
|---|---|---|---|
| EQ | `series.eq(v)`（NaN→False） | `col = ?`（NULL→UNKNOWN→False） | NaN/NULL 均不满足 ✓ |
| GT/GTE/LT/LTE | 数值化比较（NaN→False） | 同 | ✓ |
| IS_NULL | `series.isna()` | `col IS NULL` | ✓ |
| IS_NOT_NULL | `~isna()` | `IS NOT NULL` | ✓ |
| IN | `series.isin(list)`（NaN→False） | `IN (?, ...)` | ✓ |
| AND | `m1 & m2`（NaN 视为 False 前提下等价三值） | `AND` | **以"unknown 不满足"归一**：DataFrame 侧先 `fillna(False)` 于布尔化，SQL 侧 UNKNOWN 不满足 —— 行级一致性由跨后端一致性测试矩阵固化 |
| OR | `m1 \| m2` | `OR` | OR 的 NULL 语义：SQL `NULL OR TRUE=TRUE`；DataFrame 归一规则：任一子条件明确为 True 即 True，两侧均 unknown/False → False；一致性测试覆盖 `NULL OR FALSE` 用例 |

跨后端一致性由"参考实现对齐测试"保证：对每个算子构造含 NULL/边界值的 8 行迷你集，
DataFrame 与 SQL（SQLite）结果必须逐行一致。

## 2. Conditional Count 契约扩展

```python
class CountSpec(BaseModel):   # P0 向后兼容扩展
    count_kind: CountKind
    source_field: Optional[str] = None
    distinct_key: Optional[str] = None
    condition: Optional[CountCondition] = None          # P0 单谓词（保留）
    predicate: Optional[PredicateNode] = None           # P1 组合谓词（与 condition 互斥）
    null_policy: str = "exclude_null"
    # validator：condition 与 predicate 互斥；conditional_row 二者必居其一
```

- SQL 后端：谓词 AST → 参数化 SQL WHERE（仅白名单算子，值走绑定参数，无拼接）。
- DataFrame 后端：谓词 AST → 布尔掩码。
- distinct 无键仍 CLARIFY（不变）；谓词不改变 count_kind 语义。
- Evidence：记录谓词 AST、后端、满足/排除行数、NULL 处理计数。

## 3. 执行后端适配

```python
class PredicateEvaluator(Protocol):
    def to_mask(self, frame: pd.DataFrame, node: PredicateNode) -> pd.Series: ...
class DataFramePredicateEvaluator: ...
class SqlPredicateCompiler:        # → WHERE 子句 + 绑定参数
    def compile(self, node: PredicateNode, columns: set[str]) -> tuple[str, list[Any]]: ...
```

Conditional Count 在 DB 入口由编译后的 WHERE 直接下推（统一入口 D8 后，
DB 物化资产与文件资产共用同一 PredicateEvaluator 语义定义）。

## 4. 安全与一致性测试矩阵（摘要）

| # | 场景 | 断言 |
|---|---|---|
| P-01 | AND 组合（closed AND P1） | 双后端行级一致；Ground Truth 手算 |
| P-02 | OR 组合含 NULL 值 | `NULL OR FALSE` 不满足；双后端一致 |
| P-03 | IS_NULL / IS_NOT_NULL | 与 SQL NULL 对齐 |
| P-04 | 类型不兼容比较（字符串列 vs 数值） | REJECT |
| P-05 | 未知列引用 | REJECT |
| P-06 | 深度/节点数超限 | REJECT |
| P-07 | eval/SQL 注入字符串作为值 | 作为绑定参数处理，不执行；AST 校验拒绝非标量 op 注入 |
| P-08 | distinct + 组合谓词 + 无键 | 仍 CLARIFY |
| P-09 | 谓词证据 | 满足行数/排除行数/后端记录 |
| P-10 | 同一定义双后端一致性 | 8 类算子 × NULL 边界逐行一致 |
