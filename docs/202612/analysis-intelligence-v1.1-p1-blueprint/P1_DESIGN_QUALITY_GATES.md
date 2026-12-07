# P1_DESIGN_QUALITY_GATES — 设计一致性复核记录（任务书 §15）

> 复核方式：交叉审读 9 份设计文档 + 对照 P0 代码现状与 Stage A 审计结论。
> 结论：**5/5 Gate 通过**（发现 2 处初稿不一致并已修订，见文末）。

## Gate 1 架构边界 — PASS

- Metric Engine 保持领域无关：P1 未向 Engine 添加任何领域规则；
  Trend/Growth 均在其外层编排（TREND_ENGINE_DESIGN §2；GROWTH_RATE_ENGINE_DESIGN §1）。
- Trend 复用 MetricEngine：每桶一次 `MetricEngine.execute`，禁止第二套聚合（D2）。
- Growth 复用桶结果：`series_ref` 仅允许引用同执行链桶序列（GROWTH §5）。
- Predicate 与 Metric AST 共享校验基座但节点集独立（D6/PREDICATE §1）。
- Snapshot Repository 只管理状态（SEMANTIC_SNAPSHOT §1），无计算职责。
- Evidence 保持唯一可信事实来源（D5）；Report 只消费。

## Gate 2 语义正确性 — PASS

- P0 Count/Ratio 语义不变：CountSpec/Predicate 互斥校验（P-14 兼容断言）；
  37-case C-06/C-07/C-13 保留。
- 多级分组 Ratio：Trend 桶内每桶独立重算（TR-03），延续 P0 父级重算不变量。
- 趋势分桶聚合（TR-01）、缺失期间显式（TR-01 双 policy）、增长率零基显式（G-02）、
  时间范围边界显式（T-06/T-12）。
- SQL/DataFrame 一致性：算子×NULL 边界参考对齐矩阵（PREDICATE §1.2、P-02/P-10）。

## Gate 3 可信与安全 — PASS

- 确认可追溯：ConfirmationEvent 五要素（S-11/T-11）。
- Snapshot 隔离：S-01/S-02/S-03/S-08。
- AST 安全：深度/节点数/白名单/注入（P-04..P-07；metric AST 沿用 P0 测试）。
- Legacy 不绕过：D7 准入门 + TR-14 + UNIFY 回归。
- Evidence 绑定真实执行：D5 + G-12/TR-15。

## Gate 4 兼容性 — PASS

- P0 MetricContract/Evidence additive（B1 §5）；definition_version 延续。
- Legacy 兼容路径明确（B8；基础聚合保留，时间/谓词/增长禁止 legacy）。
- 文件与 DB 统一（D8）。
- 37-case P0 与 57-case 原样保留，翻转仅登记式（TR-16/G-11）。

## Gate 5 可实施性 — PASS

- 每模块具备：接口（Protocol/pydantic 结构）、确定性算法、错误策略、Ground Truth、
  验收标准、可拆分实施阶段（B8 七阶段，含进入/退出条件）。

## 复核中发现并已修订的不一致

1. 初稿将 Legacy 准入门全部放在 UNIFY 阶段，但 TR-14（trend 场景 legacy 不得介入）
   属 P1.1 验收 —— 修订为：时间语义门禁随 P1.1 落地，其余准入随 UNIFY 落地。
2. 初稿 Snapshot payload 未含 temporal contract —— 修订为
   definition_type 增列 "temporal"（SEMANTIC_SNAPSHOT §2）。
