# P0.3 — Ratio Semantics 实施报告（Analysis Intelligence V1.1）

状态：**已完成**。12 个 Ground Truth Ratio 案例通过（见 P0.7 benchmark）。

## 实现内容

### 双口径显式区分（无安全默认）

`runtime/analysis_operations.py::_execute_ratio` + 新白名单操作 `metric_compute`：

| ratio_policy | 数学定义 | 实现要点 |
|---|---|---|
| `ratio_of_sums` | SUM(num_i)/SUM(den_i) | 组内先聚合分子分母再相除；**父级比率永远由父级聚合值重算**，绝不平均子组比率 |
| `average_of_ratios` | mean_i(num_i/den_i) | `entity_grain` 必填（契约校验）；个体比率先算后平均；`entity_grain="__row__"` 表示行粒度个体（数据集无个体键时逐行求比率，已在契约文档登记） |

Ground Truth 对照（全部独立人工计算）：
- R-01 总体 28/80=0.35；R-02 分组 0.30/0.40
- R-04 vs R-05（经典口径对照）：ratio_demo 上 average_of_ratios=0.55，ratio_of_sums=20/110=0.1818 —— 两口径数值不等且各自正确
- R-03：dept_a=(0.30+0.25+0.40)/3=0.3167（NULL 分母个体排除并记录警告）
- R-07：dept_a=(0.30+0.25)/2=0.275，恰好 1 条零分母警告
- R-09：父级由 12/40=0.30 重算；子组均值 0.3333 ≠ 0.30（测试断言父级 ≠ 子组均值）
- R-11：整组零分母 → undefined 组结果 null + 警告 / exclude_group 整组剔除 + 警告 / error 抛错
- R-08：null_policy=exclude_rows_with_null_denominator → dept_b 仅第 5 行 8/40=0.20（与 R-02 的 0.40 并存，策略影响结果且必须显式）

### Zero / NULL Policy

- `zero_denominator_policy`: undefined（结果显式 null，不静默转 0）/ exclude_group（剔除组 + 警告）/ error（终止）
- `null_policy`: include_null_denominator_rows（默认：NULL 分母行分子仍计入 SUM）/ exclude_rows_with_null_denominator（行排除 + 警告）
- 分母 NaN（整组无分母数据）→ 结果 undefined（null），不静默转 0
- Infinity 统一归一为 NaN（undefined），不输出 inf

### 单位与精度

- Engine 全程 float 全精度，永不提前舍入；`unit_spec`（kind/display/precision）仅在展示层生效
- Evidence 保留原始值（R-05 断言 20/110 全精度）

### Planner 集成

- 契约 `ratio_spec` → `metric_compute` 计划（metric_id + 结构化 spec + group_by），不接受 LLM 公式
- ratio 契约缺 `ratio_policy` → `IntelligenceClarifyOutcome`（列出两种口径说明，不产出数值）→ R-10 CLARIFY
- ratio 引用缺失列 → `IntelligenceRejectOutcome`（明确缺失列名，不静默猜列）→ R-12 REJECT
- legacy `aggregation="ratio"` 无 spec：迁移期拒绝规划（宁拒不错），`_AGG_BY_CONTRACT` 不再映射 mean

### Evidence（真实执行产出）

`_execute_ratio` 在结果 frame `attrs["metric_evidence"]` 写入：
metric_id / definition_version / ratio_policy / numerator{column,aggregation,values} /
denominator{column,aggregation,values} / calculation{operator:divide} /
zero_denominator_policy / null_policy / group_by / input_scope{rows} / result / warnings / status。
Evidence 由真实 executor 产出，事后不可伪造（`metric_evidence_from_frame` 只读）。

## 修改文件

- `runtime/analysis_operations.py`（_execute_ratio / _execute_metric_compute / metric_compute 注册）
- `runtime/general_planner.py`（metric_compute 白名单 + ratio_spec 结构校验）
- `analysis_intelligence/integration.py`（ratio_spec 桥接；ratio 无 policy → clarify；缺列 → reject）
- `analysis_intelligence/constraints.py`（metric_compute 计划生成；legacy ratio 拒绝）
- `tests/product_validation_datasets.py`（E04 resolution 显式声明 numerator/denominator/ratio_policy —— 输入语义修正，Ground Truth 数值未动）

## 新增测试

`tests/test_ratio_semantics.py`（14 测试）：R-01/R-02/R-04/R-05/R-07/R-08/R-11 三策略/
R-09 父级重算 vs 子组均值/缺失列拒绝/planner 集成/R-10 clarify/R-12 reject/精度断言。

## 测试结果

- count+ratio 新测试：31 passed
- 57-case：E04 合法翻转 incorrect→pass（SUM/SUM per group），全量 5 passed
- analysis-intelligence 相关回归：168 passed

## 验收对照

- [x] 两种口径在 ratio_demo 上数值不同且各自正确（0.55 vs 0.1818）
- [x] 父级重算正确（0.30 ≠ 0.3333）
- [x] Zero/NULL 策略显式且生效
- [x] 口径歧义 → CLARIFY；缺列 → REJECT
- [x] Evidence 含分子/分母聚合中间值
