# P1_GROUND_TRUTH_AND_ACCEPTANCE — P1 验收矩阵与 Ground Truth 设计

> 原则：全部预期由独立人工计算；禁止用系统输出反推；禁止以宽松浮点容差掩盖口径错误；
> PASS 必须经真实产品入口（文件与 DB 双入口）；CLARIFY/REJECT 断言无数值产出。

## 1. 案例总览（56 个）

| 模块 | 数量 | 编号段 |
|---|---|---|
| P1.0 Temporal | 14 | T-01..T-14 |
| P1.1 Trend | 16 | TR-01..TR-16 |
| P1.2 Growth | 12 | G-01..G-12 |
| P1.3 Snapshot | 10 | S-01..S-10 |
| P1.4 Predicate | 14 | P-01..P-14 |
| 回归锚 | — | 37-case P0 + 57-case 原样保留 |

各案例字段（每个 case 必须齐备）：Case ID / 输入数据（字面）/ 用户问题 / 预期语义解析 /
预期 MetricContract / 预期 TemporalContract / 预期计算过程 / 预期输出 / 预期
CLARIFY/REJECT 条件 / Evidence 要求。

## 2. P1.0 Temporal（14 案例）

| ID | 场景 | 预期行为 | 关键断言 |
|---|---|---|---|
| T-01 | 单一时间字段+逐月 | PASS | grain=month；field=month |
| T-02 | created_at/closed_at 歧义 | CLARIFY | 双候选+角色列出；无数值 |
| T-03 | role 规则命中（关闭时间） | CLARIFY | closed_at 候选优先，仍不自动执行 |
| T-04 | "最近三个月"锚点歧义 | CLARIFY | 锚点选项（数据集锚/当前日期） |
| T-05 | 无时间字段+趋势 | REJECT | 明确"无时间字段" |
| T-06 | "今年以来" | PASS | 范围=[年初, 锚点] |
| T-07 | 粒度缺失 | CLARIFY | — |
| T-08 | 两种日期格式混合 | PASS+警告 | 不可解析比例入证据 |
| T-09 | 时间戳无 timezone | CLARIFY | — |
| T-10 | 快照复用确认后的时间字段 | PASS | 第二次不重复提问 |
| T-11 | 时间字段确认事件审计 | PASS | 事件含主体/时间/对象/版本 |
| T-12 | 显式范围字面量 | PASS | 闭区间解析 |
| T-13 | 字段类型不合法（低信号） | CLARIFY | 用户点名后进入确认 |
| T-14 | DATE vs DATETIME 混用 | CLARIFY | timezone/粒度歧义 |

## 3. P1.1 Trend（16 案例）

核心：TR-01..TR-10（见 TREND_ENGINE_DESIGN §5）+ ：
| ID | 场景 | 预期 |
|---|---|---|
| TR-11 | conditional count 趋势 | 桶内条件计数正确 |
| TR-12 | distinct count 趋势 | 桶内去重正确 |
| TR-13 | 多维 trend（region+month） | 双键序列正确 |
| TR-14 | trend 期间 legacy 不得介入 | 统一准入门生效（构造 legacy 可执行场景 → 仍被拒） |
| TR-15 | 桶 Evidence 复算 | 由桶级中间值复算桶值成功 |
| TR-16 | 57-case A11/D01/D02 登记翻转 | PASS（Ground Truth 数值不变） |

## 4. P1.2 Growth（12 案例）

G-01..G-10（见 GROWTH_RATE_ENGINE_DESIGN §7）+：
| ID | 场景 | 预期 |
|---|---|---|
| G-11 | D05/E06 登记翻转 | zero-base 不再 inf；PASS/None 按策略 |
| G-12 | 桶序列与增长 Evidence 同链 | 同 execution 链引用 |

## 5. P1.3 Snapshot（10 案例）

S-01..S-10（见 SEMANTIC_SNAPSHOT_PLATFORMIZATION §6）+：
- S-11：ConfirmationEvent 审计字段完整性（subject/time/object/version）。
- S-12：provider 字符串伪造路径**已移除**（回归测试：伪造 provider → INFERRED）。

## 6. P1.4 Predicate（14 案例）

P-01..P-10（见 PREDICATE_AST §4）+：
| ID | 场景 | 预期 |
|---|---|---|
| P-11 | 条件计数 Evidence | 满足/排除行数 + 谓词 AST |
| P-12 | DB 入口条件计数下推 | 双后端结果一致 |
| P-13 | 条件计数趋势组合 | 谓词 × 分桶组合正确 |
| P-14 | P0 单谓词（condition）兼容 | 旧 CountSpec 不受影响（37-case C-06/C-07/C-13 不变） |

## 7. 统计指标定义

- Semantic Accuracy（时间/谓词解析正确率）
- Calculation Accuracy（数值与独立 Ground Truth 一致率）
- Temporal Accuracy（字段/范围/粒度/时区正确率）
- Evidence Completeness（execution_id/dataset/中间值/版本齐全率）
- Clarification Accuracy（澄清要素齐全 + 无数值产出）
- Rejection Precision（拒绝原因正确 + 无数值产出）
- Product E2E Accuracy（文件入口 + DB 入口分别统计）
- Cross-backend Consistency（DataFrame vs SQL 逐行一致率）
- 回归：37-case P0 全部判定不变；57-case 仅允许登记翻转（A11/D01/D02/E06/D05）。

## 8. 验收门槛（P1 全部阶段完成后）

1. 56 个 P1 案例 0 INCORRECT（PASS/CLARIFY/REJECT 判定符合预期）。
2. 37-case P0 与 57-case 回归无未登记变化。
3. 双入口 E2E：文件与 DB 各 ≥10 个 PASS 案例经真实入口执行。
4. Evidence：所有 PASS 案例可从 Report 追溯至 execution_id 与 dataset identity。
5. 完整 pytest 无新增失败（冻结 Dashboard 对维持原分类）。
6. F-01/F-02 回归测试存在并通过（伪造路径被移除；确认事件可审计）。
