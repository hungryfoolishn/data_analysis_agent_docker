# P0.4 — Metric Execution Model 与 Metric Engine 实施报告

状态：**已完成**。独立领域无关 Metric Engine 落地，P0.2/P0.3 实现已收拢到 Engine 单一执行路径。

## 实现内容

### 新模块 `langgraph_langchain/runtime/metric_engine.py`

按 Blueprint 方案 B（Engine 为独立领域无关模块，Runtime 调用）：

- **受限 AST（Expression Model）**：运算符白名单 `agg`（sum/mean/count/nunique）、`div`、
  `row_div`、`count`（四种 count_kind）。禁止任意 Python/SQL、eval、动态导入、
  未注册列、未知键、超深嵌套（>16 层防环/爆炸）。
- **确定性表达式推导**：`build_expression(ratio_spec)` 从契约结构确定性生成 AST
  （ratio_of_sums → `div(agg(sum,num), agg(sum,den))`；average_of_ratios →
  `agg(mean, row_div(col_num, col_den))`）。Engine 执行前对派生 AST 二次校验
  （构图期 defense in depth）——Plan 层无法替换声明之外的计算。
- **DAG 校验**（`validate_expression` / `validate_definition`）：运算符白名单、节点结构、
  聚合函数白名单、列存在性、row-level vs scalar 阶段合法性（div 只接受聚合后标量、
  agg over input 只接受行级表达式）、未知键、嵌套深度。
- **执行阶段标记**：SOURCE（过滤后 frame）→ ROW_EXPRESSION（row_div）→ AGGREGATION →
  POST_AGGREGATION_EXPRESSION（div）→ RESULT，Engine 文档与 Evidence expression 字段固化。
- **复用而非复制基础引擎**：Engine 通过 `analysis_operations` 的 `_filter`/`_numeric`/
  groupby 原语执行（测试断言 Engine 不含 `_filter` 副本定义），不重新实现过滤/分组/排序。
- **Evidence**：输出 frame `attrs["metric_evidence"]` 新增 `expression` 字段（实际执行的 AST）、
  `definition_version`、分子/分母聚合中间值、warnings、status。
- **确定性**：相同输入+相同定义 → 相同结果（浮点直等断言）；NaN/Infinity 归一为 undefined。

### 单一执行路径（收拢）

- `analysis_operations.metric_compute` 与 `_group_aggregate(count_kind=...)` 全部委托
  `MetricEngine.execute`；操作层仅做签名适配并把 `MetricEngineError` 转换为操作层
  `AnalysisOperationError`（保持 allowlisted 操作错误契约）。
- count 语义（P0.2）与 ratio 语义（P0.3）现在共享同一 Engine 校验与 Evidence 结构。

## 修改文件

- 新增 `runtime/metric_engine.py`
- 修改 `runtime/analysis_operations.py`（委托 Engine；删除Engine 内重复逻辑）

## 新增测试

`tests/test_metric_engine.py`（17 测试）：
- 合法 AST（ratio_of_sums/average_of_ratios 结构断言）
- 非法 AST：未知运算符、Python 注入、SQL 字符串列、非白名单聚合、缺列、
  row-level 参数进 div、超深嵌套、未知键
- validate_definition：无 policy 拒绝、双 spec 拒绝、Engine 拒绝未验证定义
- 确定性：同输入同定义同结果；Engine 与操作层输出逐位一致
- Evidence：definition_version、中间值、expression、status
- 无重复基础引擎断言

## 测试结果

- test_metric_engine.py：17 passed
- count/ratio/contract/benchmark 全量：58+17 passed（无回归）

## 验收对照（契约文档 §6.2 三个 DAG 示例）

- [x] 示例 1（行级派生 → agg mean）：average_of_ratios AST 即该结构，R-03/R-04/R-07 验证
- [x] 示例 2（聚合后派生 div）：ratio_of_sums AST 即该结构，R-01/R-05 验证
- [x] 示例 3（分组 Ratio，每组独立 num/den + policy）：R-02/R-06/R-09/R-11 验证
- [x] 禁止代码注入（eval/python/sql 字符串拒绝测试）
- [x] DAG 确定性（同输入同输出测试）
