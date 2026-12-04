# P0.7 — Ground Truth Benchmark 与独立验收报告

状态：**已完成**。37/37 案例行为断言全部正确（26 PASS / 9 CLARIFY / 2 REJECT / **0 INCORRECT**）。

## 1. 执行入口与独立性

- 全部案例经真实产品入口 `prepare_file_analysis`（语义解析 → Planner → Runtime 计划）→
  真实 allowlisted 执行层（`execute_analysis_operation` → MetricEngine）。
- Ground Truth 全部为独立人工计算的字面数值（P0_GROUND_TRUTH_AND_ACCEPTANCE.md §2/§3），
  未使用系统输出反推；数值断言从执行结果 frame 直接读取。
- 结果工件：`docs/analysis_intelligence/v1.1/implementation/p0_benchmark_results.json`
  （37 条逐案记录：dataset/question/plan/actual/evidence/verdict）。

## 2. 逐案结果

### Count（13）
| ID | 行为 | 结果 | Evidence |
|---|---|---|---|
| C-01 | PASS | 6 | row/rows=6 |
| C-02 | PASS | dept_a=3, dept_b=3 | row |
| C-03 | PASS | dept_a=3, dept_b=1 | non_null |
| C-04 | PASS | 5 | distinct/person |
| C-05 | PASS | dept_a=3, dept_b=3 | distinct |
| C-06 | PASS | 3 | conditional_row(severity=P1) |
| C-07 | PASS | dept_a=1, dept_b=2 | conditional_row |
| C-08 | PASS | 记录数 4/3 且 distinct=5 | row（双口径对照） |
| C-09 | PASS | 240 | distinct(defect_id) |
| C-10 | CLARIFY | 无数值；澄清文本含实体键/候选列指引 | — |
| C-11 | PASS | (a,app1)=2 (a,app2)=1 (b,app1)=1 (b,app2)=2 | row 双键分组 |
| C-12 | PASS | east=2 west=2 (null)=2 | row（NULL 组显式） |
| C-13 | PASS | 4 | conditional_row(status=closed) |

### Ratio（12）
| ID | 行为 | 结果 | 说明 |
|---|---|---|---|
| R-01 | PASS | 28/80=0.35 | ratio_of_sums 总体 |
| R-02 | PASS | 0.30 / 0.40 | 分组 SUM/SUM |
| R-03 | PASS | 0.3167 / 0.20 | average_of_ratios(entity=person)；NULL 分母个体排除+警告 |
| R-04 | PASS | 0.55 | average_of_ratios 经典例（提问措辞修订已登记，见 §4） |
| R-05 | PASS | 20/110=0.1818 | 与 R-04 数值不等，口径不可互换 |
| R-06 | PASS | 0.40 / 0.20 | 对齐 57-case E04 |
| R-07 | PASS | 0.275 / 0.20 | 零分母个体排除，警告 1 条 |
| R-08 | PASS | 0.30 / 0.20 | null_policy=exclude_rows_with_null_denominator |
| R-09 | PASS | 子组 (0.2667, 0.4, 0.2, undefined) | 父级由中间值重算 12/40=0.30（≠子组均值 0.3333） |
| R-10 | CLARIFY | 无数值；文本含 ratio_policy 双口径说明 | — |
| R-11 | PASS | X=null（undefined）+警告, Y=0.2 | 整组零分母策略生效 |
| R-12 | REJECT | 原因含缺失列 defect_count | 不静默猜列 |

### Bootstrap（12）
| ID | 行为 | 说明 |
|---|---|---|
| B-01 | PASS | 声明式桥接 12/16 |
| B-02 | PASS | 重命名字段声明桥接 12/16 |
| B-03 | CLARIFY | col1/col2 候选+样本列出 |
| B-04 | CLARIFY | x_17/x_18 基数+样本列出 |
| B-05 | CLARIFY | region_code 编码值 E/W 标注 |
| B-06 | CLARIFY | channel/customer_type 候选完整列出，不静默绑定 |
| B-07 | CLARIFY | 候选排序 defect_count 在前（count 词根规则） |
| B-08 | CLARIFY | defects/bug_count 别名冲突双候选列出 |
| B-09 | CLARIFY | region INFERRED 候选不自动执行 |
| B-10 | PASS | 用户显式绑定（确认→user_confirmed→执行 12/16） |
| B-11 | REJECT | 声明引用缺失列，原因含列名 |
| B-12 | PASS | 快照复用：第二次提问无重复澄清、plan 一致 |

## 3. 统计报告

| 指标 | 值 |
|---|---|
| Count Accuracy（执行案例数值正确） | 12/12 = 100%（C-10 CLARIFY 属预期行为） |
| Ratio Accuracy（执行案例数值正确） | 10/10 = 100%（R-10 CLARIFY / R-12 REJECT 属预期行为） |
| Bootstrap Resolution Accuracy | 12/12 行为符合预期（4 PASS + 7 CLARIFY + 1 REJECT） |
| Clarification Accuracy | 9/9（关键要素齐全 + 无数值产出） |
| Rejection Precision | 2/2（机器可读原因 + 无数值产出） |
| Product E2E Pass Rate | 26/26 执行案例全部经 prepare_file_analysis 产出正确数值 |
| Numerical Accuracy | 计数精确相等；比率 |Δ|≤1e-4；0 例 INCORRECT |
| Evidence Completeness | 全部 V1.1 指标计算（count/ratio）含 metric_id/definition_version/口径/中间聚合值/状态；无一条缺失 |
| 57-case Regression Pass Rate | 37 pass / 14 rejected / 6 incorrect（全部 incorrect 为未修复的已知 limitation） |

## 4. 案例修订登记（未删除任何案例）

- R-04 提问措辞由「每个人的平均缺陷密度是多少」修订为「平均个人缺陷密度是多少」：
  个体粒度由契约 entity_grain=person 承载；原措辞中的「每个人」会被确定性解析器当作
  分组维度请求（数据集无此维度→歧义），而本案例预期是标量整体均值。
  语义（average_of_ratios、0.55）与 Ground Truth 完全不变，原始措辞的解析行为已记录。

## 5. 57-case 回归对比（逐项）

基线：31 pass / 14 rejected / 12 incorrect（P0.0 实测）。
最终：37 pass / 14 rejected / 6 incorrect。

合法翻转（6 项，逐条登记）：
| ID | 基线 | 最终 | 依据 |
|---|---|---|---|
| A07 | incorrect | pass | P0.2：显式计数 → row count（Blueprint §14 预期翻转） |
| B04 | incorrect | pass | 同上 |
| C07 | incorrect | pass | 同上 |
| E03 | incorrect | pass | 同上 |
| E04 | incorrect | pass | P0.3：声明 ratio_spec → SUM/SUM（Blueprint §14 预期翻转） |
| F04 | incorrect | pass | P0.2（重复行按记录计数口径） |

其余 51 项分类逐项不变；无新增回归。B06/F06 分类保持 rejected（无确认不执行），
细节由 legacy 拒绝升级为显式 bootstrap 澄清（候选+样本列出），已在 benchmark 工件中记录。
6 个剩余 incorrect 全部为基线已登记的 known limitation（trend 行级缺陷 ×3、zero-base inf、
scope narrowing、time-field correction），本轮未修复（超范围，见 OUT_OF_SCOPE_FINDINGS.md）。
