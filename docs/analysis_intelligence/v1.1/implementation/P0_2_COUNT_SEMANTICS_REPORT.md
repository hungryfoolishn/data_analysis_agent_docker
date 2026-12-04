# P0.2 — Count Semantics 实施报告（Analysis Intelligence V1.1）

状态：**已完成**。全部 13 个 Ground Truth Count 案例通过（见 P0.7 benchmark）。

## 实现内容

### 四种确定性 Count 语义（无静默降级）

`runtime/analysis_operations.py::_group_aggregate` 新增 `count_kind` 参数：

| count_kind | 语义 | pandas 对应 | Ground Truth 案例验证 |
|---|---|---|---|
| `row` | 当前过滤范围记录数 | `len(frame)` / `groupby.size()` | C-01(6)、C-02(3/3)、C-08、C-11、C-12 |
| `non_null` | 指定列非空行数 | `frame[col].count()` | C-03（dept_a=3, dept_b=1） |
| `distinct` | 指定实体键唯一数 | `frame[key].nunique()` | C-04(5)、C-05(3/3)、C-09(240) |
| `conditional_row` | 满足受限条件的记录数 | filter + size（复用 `_filter` 语义） | C-06(3)、C-07(1/2)、C-13(4) |

关键纪律（代码强制）：
- `distinct` 无实体键 → 契约层拒绝（`CountSpec` 校验）+ bridge 层 CLARIFY，**绝不退化为 row count**。
- `conditional_row` 条件必须是受限结构（`CountCondition`：eq/ne/gt/gte/lt/lte/in），无任意 Python/SQL。
- 条件分组计数对零匹配组输出 0（`reindex(base_keys, fill_value=0)`），不静默丢弃组。
- NULL 维度组保留（`dropna=False`），显式呈现（C-12）。

### Planner 集成（constraints.py / intent.py）

- `IntentResolver` 识别显式计数表述（计数/多少条/记录数/行数/有多少条/有多少个）→ `count_request=row`；
  **中文关键词永不自动映射 distinct**（distinct 必须来自契约声明的实体键）。
- 契约 `count_spec` 优先于 question 关键词；无契约 spec 时显式计数表述 → row count（用户明确语义）。
- `IntentPlanner._build_plan` 按结构化 spec 生成 `group_aggregate(count_kind=...)` 计划；
  多维度聚合（C-11 双键）支持 `group_by` 列表。
- `_AGG_BY_CONTRACT` 移除 `distinct_count → count` 降级与 `ratio → mean` 错误映射；
  legacy ratio 无 ratio_spec 一律拒绝规划（宁拒不错，P0.3 落地）。

### 兼容性

- legacy `aggregation: count` 桥接为 `CountSpec(non_null)` —— 与旧 `frame[col].count()` 逐位一致（57-case 全量回归通过）。
- 旧 MetricContract（V1.0，无 count_spec）继续合法；只有 `definition_version>=1.1` 才强制 count_spec。

## 修改文件

- `langgraph_langchain/analysis_intelligence/semantic_contracts.py`（CountSpec/CountKind/CountCondition）
- `langgraph_langchain/analysis_intelligence/integration.py`（count_spec 桥接）
- `langgraph_langchain/analysis_intelligence/constraints.py`（计划生成 + distinct 无键拒绝）
- `langgraph_langchain/analysis_intelligence/intent.py`（count_request）
- `langgraph_langchain/runtime/analysis_operations.py`（执行 + Evidence attrs）
- `langgraph_langchain/runtime/general_planner.py`（参数白名单扩展）

## 新增测试

`tests/test_count_semantics.py`（17 测试）：四种口径 scalar/grouped Ground Truth、零匹配组、
NULL 维度、distinct 无字段拒绝、未知口径拒绝、planner 计划生成、显式计数覆盖 sum 契约、
sum 问题不受影响。

## 测试结果

- `tests/test_count_semantics.py` + `tests/test_ratio_semantics.py`：31 passed
- `tests/test_product_validation_benchmark.py`（57-case）：5 passed；
  A07/B04/C07/E03/F04 按 Blueprint §14 合法翻转 incorrect→pass（逐条登记）
- `tests/test_analysis_intelligence_*` + `test_metric_semantic_contract.py`：168 passed（无回归）

## 验收对照

- [x] 数值正确（独立 Ground Truth）
- [x] 统计口径正确（四口径显式、不降级）
- [x] Evidence 可追溯（count_kind/source_field/entity_key/condition/input_rows/result 随执行写入 attrs）
- [x] 产品入口实际执行（plan_with_intelligence → GeneralPlan → execute_analysis_operation）
