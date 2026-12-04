# METRIC_SEMANTIC_CONTRACT — Analysis Intelligence V1.1 指标语义契约设计（Gate 2 产物）

> 状态：设计契约。本轮不引入生产代码。落地目标模块与兼容策略见第 9 节。
> 所有示例均为可被 pydantic v2 直接落地的结构化 JSON（与现有 MetricContract（semantic_contracts.py:73）同栈），非字符串公式。

## 1. 设计原则

1. 结构化优先：公式不用字符串，用受限声明式结构（受限运算符集合 + 引用），见第 6 节 Expression Model。
2. 无安全默认口径：Ratio 的 ratio_policy 必填；缺失即 CLARIFY，不猜测（V1.0 ratio→mean 的教训，constraints.py:54）。
3. 契约即唯一权威：Metric Definition 是指标语义的唯一权威来源；Plan 只引用 metric_id，不复制语义。
4. 版本化：每个契约带 definition_version；契约变更即新版本，历史 Evidence 按版本追溯。

## 2. Metric Definition（统一契约）

```json
{
  "metric_id": "defect_density",
  "name": "缺陷密度",
  "aliases": ["缺陷密度", "defect density"],
  "metric_kind": "ratio",
  "definition_version": "1.0.0",
  "source": "user_definition",
  "confidence": 1.0,

  "count_spec": null,
  "ratio_spec": {
    "numerator":   {"metric_ref": "defect_sum", "aggregation": "sum"},
    "denominator": {"metric_ref": "workload_sum", "aggregation": "sum"},
    "ratio_policy": "ratio_of_sums",
    "zero_denominator_policy": "undefined",
    "null_policy": "skip_rows_with_null_denominator_for_row_level_only"
  },
  "unit": {"kind": "ratio", "display": "percent", "precision": 4},
  "required_columns": ["defect_count", "workload"],
  "compatible_dimensions": ["department", "region"],
  "scope": {"default_filters": [], "time_grain": null}
}
```

字段说明（必填/默认/消费层）：

| 字段 | 必填 | 默认值 | 缺失处理 | 消费层 |
|---|---|---|---|---|
| metric_id/name/aliases | 是 | — | 拒绝注册 | Resolution/Planner |
| metric_kind | 是 | 无默认 | 拒绝注册 | Planner/Engine |
| count_spec | COUNT 时必填 | null | COUNT 无此字段 → 拒绝注册 | Engine |
| ratio_spec | RATIO 时必填 | null | RATIO 无此字段 → 拒绝注册（继承现 validator 语义，semantic_contracts.py:96-111） | Engine |
| ratio_spec.ratio_policy | RATIO 必填 | 无默认 | CLARIFY（统计口径歧义，不许自动选择） | Planner/Engine |
| ratio_spec.zero_denominator_policy | RATIO 必填 | 无默认（推荐值 undefined） | CLARIFY | Engine |
| unit | 是 | {"kind":"number"} | 允许，但 ratio 必须显式 | Engine/展示层 |
| required_columns | 是 | — | 拒绝并给出缺失列 | Planner |
| compatible_dimensions | 否 | [] | 空列表=仅支持无分组整体计算 | Planner |
| scope | 否 | 全量 | — | Planner |

## 3. Count Definition（F-8）

```json
{
  "metric_id": "closed_defect_count",
  "metric_kind": "count",
  "count_spec": {
    "count_type": "conditional_row",
    "count_column": null,
    "distinct_key": "defect_id",
    "condition": {"column": "status", "op": "eq", "value": "closed"},
    "null_policy": "null_rows_never_count"
  }
}
```

四种 count_type 与 pandas 语义的精确对应（P0 实现目标）：

| count_type | 语义 | pandas 等价 |
|---|---|---|
| row | 行数（记录数） | len(frame) / groupby.size() |
| non_null | 指定列非空行数 | frame[col].count()（即现状唯一行为，analysis_operations.py:101-102） |
| distinct | 指定去重键的唯一值数 | frame[distinct_key].nunique() |
| conditional_row | 满足条件的行数 | len(frame[mask])；条件复用现有 filter 语义（eq/ne/gt/gte/lt/lte/in，analysis_operations.py:66-90） |

规则：
- count_type=row 时 count_column 必须为 null；其余必须非空且存在于 asset。
- distinct 语义要求明确去重对象；无实体键字段时不得自动退化为 row count——返回 CLARIFY。
- Conditional = row count + 条件谓词；P0 仅支持单谓词（与 filter 操作符集合一致），多谓词 AND 列表为 P1。
- 中文关键词（计数/人数/订单数）不属于契约；它们只出现在 Domain Pack 的 aliases 中，由用户提供或 Bootstrap 澄清确认。

## 4. NULL 语义（Count 与维度）

- 计数对象为 NULL：row 计 NULL 行；non_null/distinct 排除 NULL；conditional_row 只在条件列参与比较时按 filter 语义处理（现状 _filter 对 NaN 统一排除，analysis_operations.py:90）。
- 维度为 NULL：沿用现有 dropna=False 行为并显式标注 "(null)" 分组（现状行为，analysis_operations.py:102/106），Ground Truth Case C-12 固化该口径。

## 5. Ratio Definition（F-9）

### 5.1 两种口径的数学定义（V1.1 唯二支持的 ratio_policy）

- ratio_of_sums（整体加权比率）：SUM(num_i) / SUM(den_i)。分组时在组内先聚合分子分母再相除；父级比率不能由子级比率平均得到（Ground Truth R-7 证明）。
- average_of_ratios（平均个体比率）：mean_i(num_i/den_i)（对分母非空的个体逐行求比率再平均）。需要声明 entity_grain（个体键）；分母为 0/NULL 的个体按 zero_denominator_policy 处理。

不支持 sum_of_ratios：业务上无稳定语义（比率不可加），引入只会制造新歧义。

### 5.2 字段

| 字段 | 必填 | 说明 | 消费层 |
|---|---|---|---|
| numerator / denominator | 是 | {metric_ref, aggregation}；P0 仅允许 column + sum/mean 的叶子引用 | Engine |
| ratio_policy | 是 | ratio_of_sums 或 average_of_ratios，无默认 | Planner→Engine |
| entity_grain | average_of_ratios 时必填 | 个体键列 | Engine |
| zero_denominator_policy | 是 | undefined（结果显式 null，不静默）/ exclude_group（分组结果中排除该组并记录警告）/ error（终止） | Engine |
| null_policy | 是 | ratio_of_sums 默认语义 = NULL 分母行的分子仍计入 SUM(num)，除非声明 exclude_rows_with_null_denominator | Engine |
| unit.kind | 是 | ratio/percent/per_thousand 等；仅展示换算，不改数值存储 | 展示层 |

精度与舍入：存储保留完整 float 精度；unit.precision 只在展示层生效（Engine 永不四舍五入，Evidence 保留原始值）。

### 5.3 Ratio 计算责任链（回答任务书 4.4 节）

| 责任 | 层 | 落点 |
|---|---|---|
| 解析计算语义（用户要哪种口径） | Semantic Model + Planner | 契约声明 ratio_policy；IntentResolver 只引用，不发明 |
| 构建计算表达式（DAG） | Planner（经 MetricPlanner 扩展） | 由契约确定性生成，不接受 LLM 公式 |
| 执行除法与聚合 | Metric Engine（新模块，runtime 调用） | 第 6 节执行模型 |
| 验证结果（数值类型/范围/策略执行） | Metric Engine 内建 validator + 既有 ClaimVerifier（reasoning.py:74） | — |
| 记录 Evidence | Runtime Evidence 记录器 | 记录 metric_id、definition_version、num/den 聚合值、策略、警告 |

## 6. Metric Execution Model（统一计算模型）

### 6.1 受限 AST（Expression Model）

```json
{"op": "div", "args": [
  {"op": "agg", "func": "sum", "column": "defect_count"},
  {"op": "agg", "func": "sum", "column": "workload"}
]}
```

- 运算符白名单（P0）：agg（sum/mean/count/nunique）、div、row_div（行级比率，仅 average_of_ratios 内部使用）。P1 可加 add/sub/mul。
- 节点类型（执行阶段）：source（过滤后 frame）→ row_expr（行级，P0 仅 row_div）→ agg（分组聚合）→ post_expr（组级 div）。
- 校验（Engine 构图时强制）：
  1. DAG 无环、无未引用节点；
  2. 引用列存在于 required_columns 且存在于 asset（Planner 已保证，Engine 二次确认）；
  3. 类型检查：agg 操作数数值型（沿用 _numeric coerce 语义，analysis_operations.py:29）；div 分母节点类型数值；
  4. 单位兼容：div 结果 unit = num_unit/den_unit（P0 仅 ratio 类占位，不做量纲代数）；
  5. 禁止：任意 Python/SQL 字符串、LLM 生成表达式、未注册列。
- 复用说明：不引入新公式语言；该 AST 与现有 GeneralPlanStep.parameters（dict 参数）同构，validate_general_plan 可白名单扩展。

### 6.2 执行 DAG 示例

示例 1（行级派生指标，个体缺陷密度）：

```
source(filter: none)
  -> row_expr{row_div(defect_count, workload)}   # workload=0/NULL 行按 zero_denominator_policy
  -> agg{mean, over: row_expr}                   # average_of_ratios 的后半段
```

验证点：row_expr 产生警告列表（哪些个体被排除）；agg 结果 = mean。

示例 2（聚合后派生指标，总体缺陷密度）：

```
source -> agg{sum, defect_count} -> agg{sum, workload} -> post_expr{div}
```

验证点：两个 agg 均为标量；div 检查分母非零。

示例 3（分组 Ratio，每部门缺陷密度 ratio_of_sums）：

```
source -> group{department} -> per-group[agg{sum,defect_count} + agg{sum,workload} + post_expr{div}]
```

验证点：每组独立 DAG；分母为 0 的组按 policy 输出 null/排除+警告。

## 7. Aggregation Policy

| 场景 | 政策 |
|---|---|
| BASIC metric | aggregation 属于 {sum, mean, count, nunique(distinct_count)}；必填，继承现契约字段 |
| COUNT metric | count_spec 取代 aggregation；_AGG_BY_CONTRACT 的 distinct→count 降级（constraints.py:56）被契约校验禁止 |
| RATIO metric | ratio_policy 取代聚合槽位；禁止再出现 aggregation="ratio" |
| AVERAGE | aggregation="mean"，保持现状语义 |

向后兼容：旧 MetricContract.aggregation 字符串在 P0.1 迁移期保留解析（sum/mean/count 原样），ratio 值遇到时拒绝规划（宁可拒绝不可错算），直到语义层迁移到 ratio_spec。

## 8. Provenance / Trust / Versioning

| 字段 | 规则 |
|---|---|
| source | 枚举沿用 TrustLevel（semantic_contracts.py:18-24），新增 USER_CONFIRMED（Bootstrap 澄清后用户确认） |
| confidence | 仅 INFERRED_CANDIDATE 强制 0（现状 semantic_contracts.py:108-110 保持）；USER_CONFIRMED/TRUSTED_DEFINITION/USER_DEFINITION = 1.0 |
| 自动执行门槛 | 只有 is_trusted 的契约可进入 plan（现 gate，constraints.py:91-93）；INFERRED 一律 CLARIFY |
| definition_version | 语义变更（口径/策略/列）必须 bump；SemanticRegistry 按 (metric_id, version) 注册，同 id 双版本共存时注册拒绝并要求裁决 |

## 9. JSON Schema 兼容与落地方式

- 上述 JSON 与 pydantic v2 现栈兼容：CountSpec/RatioSpec/UnitSpec 作为 MetricContract 的 discriminated union 子模型（metric_kind 为判别键），model_config = ConfigDict(extra="forbid") 与现契约一致（semantic_contracts.py:73-74）。
- SemanticMetric.execution_ref（semantic/models.py:24）保持兼容：P0.1 桥接层新增 execution_ref.metric_kind 为 count/ratio 的分支读取 count_spec/ratio_spec；无新字段的旧语义层输入行为不变。
- 校验器：新 validator 只做加法（COUNT 无 count_spec 拒绝、RATIO 无 ratio_policy 拒绝），不放宽现有校验（semantic_contracts.py:96-111 保留）。
