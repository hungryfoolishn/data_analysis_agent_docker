# P0_GROUND_TRUTH_AND_ACCEPTANCE — V1.1 P0 验收矩阵与 Ground Truth（Gate 4 产物）

> 状态：设计文档。所有数值均为独立人工计算，未使用系统计算结果反推。
> 数据集 A/B/C/C_large/E/F_duplicates/F_nulls/F_unbound 复用 tests/product_validation_datasets.py 的字面数据；以下 4 个新数据集仅在设计文档中定义，实施阶段以字面数据加入测试包。

## 1. 新增数据集定义（字面数据）

dataset_status（条件计数）：

| dept | person | defect_id | status | severity |
|---|---|---|---|---|
| dept_a | alice | d1 | closed | P1 |
| dept_a | bob | d2 | open | P2 |
| dept_a | cara | d3 | closed | P2 |
| dept_b | dan | d4 | closed | P1 |
| dept_b | eve | d5 | open | P1 |
| dept_b | alice | d6 | closed | P3 |

dataset_ratio_demo（口径差异经典例）：

| person | defects | workload |
|---|---|---|
| A | 10 | 100 |
| B | 10 | 10 |

dataset_zero_den（零分母组）：

| dept | defects | workload |
|---|---|---|
| X | 5 | 0 |
| X | 3 | 0 |
| Y | 2 | 10 |

dataset_alias_conflict（别名冲突）：

| dept | defects | bug_count |
|---|---|---|
| dept_a | 3 | 30 |
| dept_b | 5 | 50 |

## 2. Ground Truth 计算依据（抽样记录）

- dataset_a：SUM(defects) = 3+5+4+2+8+6 = 28；SUM(workload) = 10+20+10+40 = 80（两个 None 在默认 null_policy 下不影响求和）；dept_a 缺陷 3+5+4=12、工作量 40；dept_b 缺陷 2+8+6=16、工作量 40。
- dataset_e：dept_a 缺陷 3+5+4=12、工作量 10+20+0=30；dept_b 缺陷 2、工作量 10。
- 行级比率均值（R-03）dept_a：(3/10 + 5/20 + 4/10)/3 = (0.30+0.25+0.40)/3 = 0.95/3 = 0.3167（容差 1e-4）。
- R-05：20/110 = 2/11 = 0.1818。
- R-07：zero_denominator_policy=undefined 时排除分母为 0 的个体：(0.30+0.25)/2 = 0.275。
- R-09：dataset_c dept_a 子组 east = (3+5)/(10+20) = 8/30 = 0.2667；west = 4/10 = 0.4；子组均值 = 0.3333，而父级应为 12/40 = 0.3。

## 3. 验收矩阵

预期行为取值：PASS（数值正确）/ CLARIFY（提出澄清问题，不产出数值）/ REJECT（明确拒绝并给原因）。
数值容差：计数类精确相等；比率类绝对误差不超过 1e-4（按案例标注保留位数比较）。

### 3.1 Count 案例（13 个）

| ID | 场景 | 数据集 | 用户问题 | 预期语义 | 预期计算 | Ground Truth | 预期行为 |
|---|---|---|---|---|---|---|---|
| C-01 | Row Count 总体 | A | 数据集中一共有多少条缺陷记录 | count_spec{row} | len(frame) | 6 | PASS |
| C-02 | Row Count 分组 | A | 每个部门的缺陷记录数 | row + group(department) | groupby.size() | dept_a=3, dept_b=3 | PASS |
| C-03 | Non-null Count | A | 每个部门有工作量的记录数 | non_null(workload) | groupby[col].count() | dept_a=3, dept_b=1 | PASS |
| C-04 | Distinct Count 总体 | A | 数据集中涉及多少个不同的人 | distinct(person) | nunique(person) | 5（alice 出现 2 次） | PASS |
| C-05 | Distinct Count 分组 | A | 每个部门各涉及多少个不同的人 | distinct(person) by dept | 组内 nunique | dept_a=3, dept_b=3 | PASS |
| C-06 | Conditional Count 总体 | A | severity 为 P1 的记录有多少条 | conditional_row(severity=P1) | len(mask) | 3（第 1、4、5 行） | PASS |
| C-07 | Conditional Count 分组 | A | 每个部门 severity 为 P1 的记录数 | conditional_row by dept | 组内 len(mask) | dept_a=1, dept_b=2 | PASS |
| C-08 | 重复行 Count 口径对照 | F_duplicates | 每个部门的缺陷记录数；涉及多少个不同的人 | row 与 distinct 对照 | size 与 nunique | 记录数 dept_a=4, dept_b=3；不同的人=5 | PASS（两种口径各自正确） |
| C-09 | 实体标识存在 | C_large | 数据集涉及多少个不同的缺陷 | distinct(defect_id) | nunique(defect_id) | 240 | PASS |
| C-10 | 无实体标识 | C_large 去掉 defect_id | 数据集涉及多少个不同的缺陷 | distinct 无去重键 | 不执行 | 无 | CLARIFY（列出候选键列；不得退化为 row count） |
| C-11 | 多维分组 Count | A | 每个部门每个应用的记录数 | row + group(department,application) | 双键 size | (a,app1)=2, (a,app2)=1, (b,app1)=1, (b,app2)=2 | PASS |
| C-12 | NULL 维度分组 | F_nulls | 每个 region 的记录数 | row + group(region, dropna=False) | size 含 null 组 | east=2, west=2, (null)=2 | PASS（null 组显式呈现） |
| C-13 | 条件计数（status） | status | 已关闭的缺陷有多少个 | conditional_row(status=closed) | len(mask) | 4 | PASS |

### 3.2 Ratio 案例（12 个）

| ID | 场景 | 数据集 | 用户问题 | 预期语义 | 预期计算 | Ground Truth | 预期行为 |
|---|---|---|---|---|---|---|---|
| R-01 | 总体 ratio_of_sums | A | 整体缺陷密度是多少 | ratio_of_sums | 28/80 | 0.35 | PASS |
| R-02 | 分组 ratio_of_sums | A | 每个部门的缺陷密度 | ratio_of_sums by dept | 组内 SUM/SUM | dept_a=0.30, dept_b=0.40 | PASS |
| R-03 | 平均个体比率 | A | 每个部门的平均个人缺陷密度（声明 average_of_ratios） | average_of_ratios(entity=person) | mean(行比率) | dept_a=0.3167, dept_b=0.20（None 分母个体排除并记录警告） | PASS |
| R-04 | 平均个体比率（经典例） | ratio_demo | 每个人的平均缺陷密度 | average_of_ratios | (0.1+1.0)/2 | 0.55 | PASS |
| R-05 | 整体比率（经典例对照） | ratio_demo | 整体缺陷密度 | ratio_of_sums | 20/110 | 0.1818 | PASS（与 R-04 数值不等，证明口径不可互换） |
| R-06 | 分组 ratio_of_sums（含零工作量行，默认 null_policy） | E | 每个部门的缺陷密度 | ratio_of_sums | SUM/SUM | dept_a=12/30=0.40, dept_b=0.20 | PASS（对齐 57-case E04） |
| R-07 | 零分母个体（average_of_ratios） | E | 每个部门的平均个人缺陷密度 | average_of_ratios, zero_policy=undefined | 排除 workload=0 个体 | dept_a=0.275（警告 1 项）, dept_b=0.20 | PASS |
| R-08 | NULL 分母行（声明排除） | A | 每个部门的缺陷密度（null_policy=exclude_rows_with_null_denominator） | ratio_of_sums + 行排除 | dept_b 仅第 5 行 | dept_b=8/40=0.20 | PASS（与 R-02 的 0.40 并存，证明策略影响结果且必须显式） |
| R-09 | 多级分组父级重算 | C | 每个部门的缺陷密度（子组按 region 下钻后） | 父级由聚合重算 | 12/40 | dept_a=0.30；禁止使用子组均值 0.3333 | PASS |
| R-10 | 口径未声明 | A | 平均缺陷密度是多少（契约未声明 ratio_policy） | 政策缺失 | 不执行 | 无 | CLARIFY（提供两种口径说明） |
| R-11 | 整组零分母 | zero_den | 每个部门的缺陷密度 | ratio_of_sums + zero_policy 声明 | 8/0 组 | X=null（undefined）或整组排除（exclude_group，含警告）；Y=0.20 | PASS（策略执行正确即可） |
| R-12 | 分子列缺失 | F_unbound | 缺陷密度是多少（契约引用不存在的列） | 桥接失败 | 不执行 | 无 | REJECT（明确缺失列名，不静默猜列） |

### 3.3 Semantic Bootstrap 案例（12 个）

| ID | 场景 | 数据集 | 用户问题 | 预期语义 | Ground Truth | 预期行为 |
|---|---|---|---|---|---|---|
| B-01 | 标准字段 + 已有语义上下文 | A | 每个部门的缺陷数量是多少 | 声明式桥接，TRUSTED | plan: group_aggregate(department, defect_count, sum) | PASS |
| B-02 | 重命名字段 + 声明上下文 | B | 每个部门的缺陷数量是多少 | bugs/man_days 桥接 | group_aggregate(dept_name, bugs, sum) | PASS |
| B-03 | 无语义上下文（col1/col2） | F_unbound | 每个部门的缺陷数量是多少 | bootstrap 候选：col1 维度、col2 指标（INFERRED） | CLARIFY 文本列出候选与样本 | CLARIFY（现状为 rejected，属目标能力变更，非回归） |
| B-04 | 无意义字段名 | x_17/x_18 数值+ID 数据集 | 每个部门的缺陷数量是多少 | 无名称线索，仅统计事实 | 问题列出基数/样本 | CLARIFY |
| B-05 | 编码值字段 | C 变体（region_code 取值 E/W） | 按区域统计订单数 | region_code 维度候选（INFERRED，样本编码） | 问题标注取值 E/W | CLARIFY |
| B-06 | 多个候选维度 | C_control（无 region 列） | 按区域统计缺陷数量 | 无区域字段；channel/customer_type 均为候选 | 候选列表完整 | CLARIFY（不静默绑定） |
| B-07 | 多个候选指标 | A | 缺陷数量是多少（未指定列） | defect_count 名称匹配候选优先，workload 亦为数值候选 | 候选列表 defect_count 在前 | CLARIFY（INFERRED 不得自动执行） |
| B-08 | 别名冲突 | alias_conflict | 缺陷数量是多少 | defects 与 bug_count 均命中别名 | 冲突候选两个 | CLARIFY |
| B-09 | 低信任候选用户未响应 | C（region 未声明） | 按 region 统计缺陷数量（用户不再回复） | INFERRED 候选不得自动执行 | 不产出数值 plan | CLARIFY（保持等待） |
| B-10 | 用户明确指定 | B | 用 bugs 列统计每个部门的缺陷数量 | user_explicit 直通 | group_aggregate(dept_name, bugs, sum) | PASS |
| B-11 | 声明引用缺失列 | F_unbound + 声明 defect_count | 每个部门的缺陷数量是多少 | 桥接 skip+reason | 明确缺失列 | REJECT |
| B-12 | 快照复用 | A（同会话两次相同问题） | 同 B-01 问题重复提问 | 第二次命中 snapshot，user_confirmed 语义不重复提问 | snapshot_version 一致，plan 一致 | PASS |

## 4. 与 57-case Benchmark 的关系

- 保留：57-case 全部原样保留为回归基线，禁止修改 Ground Truth（任务书 16.12）。
- 锚定对齐：R-06 对齐 E04；C-08 对齐 F04；C-03 与工作量口径（B05）对齐；B-02 对齐 dataset_b 系列。
- 关系界定：57-case 中 Count 相关失败（A07/B04/C07/E03/F04）在 V1.1 P0 实施后预期转为 PASS，属于能力升级带来的合法翻转；P0 矩阵不重复其编号，通过本节映射表追溯。
- 口径冲突预防：P0 矩阵与 57-case 共享字面数据的数据集以本文档为准并注明；新增数据集（status/ratio_demo/zero_den/alias_conflict）为 P0 专属。

## 5. 执行入口要求

- 全部 PASS 案例必须从产品入口（coerce_semantic_resolution 到 prepare_file_analysis 到 runtime 执行）端到端验证，禁止仅测 planner 单元。
- CLARIFY/REJECT 案例断言"未产出数值结果 + 返回原因/问题文本包含关键要素"，防止静默回退。
- 数值断言读取 Evidence 中的最终值，同时断言 Evidence 记录了 metric_id、口径（ratio_policy/count_type）、输入聚合值（分子分母或行数），缺一即 FAIL。

## 6. 覆盖统计

- 总计 37 个 P0 案例：Count 13（含 row/non-null/distinct/conditional/多维/null 维度/无实体键/歧义）、Ratio 12（含 ratio_of_sums/average_of_ratios/分组/多级/零分母/NULL 分母/缺失分子/口径未声明/单位精度见契约文档）、Bootstrap 12（含标准/重命名/无意义名/编码值/多候选/冲突/低信任/用户指定/缺失列/快照）。
- 与任务书 Gate 4 最低要求（30/10/10/10）相比留有余量。
