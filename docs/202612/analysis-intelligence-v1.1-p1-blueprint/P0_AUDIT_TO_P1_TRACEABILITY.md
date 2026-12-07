# P0_AUDIT_TO_P1_TRACEABILITY — 审计发现 → P1 设计决策 → 实施阶段 → 验收追溯

| Finding（审计） | 级别 | P1 设计决策 | 实施阶段 | 验收案例/回归 |
|---|---|---|---|---|
| F-01 provider 字符串伪造 USER_CONFIRMED | P0 | D4：信任升级唯一依据 = ConfirmationEvent；bridge 删除 provider 映射；伪造 provider → INFERRED | R0 | 新增回归测试（伪造 provider → INFERRED）；S-12 |
| F-02 确认无产品入口/无绑定/无审计 | P0 | ConfirmationEvent（subject/session/dataset/version/schema_hash/时间）+ Session 澄清往返 API | R0 | S-11；T-11；R0 E2E（CLARIFY→CONFIRM→执行） |
| F-03 metric 证据未进 Registry/Report | P1 | D5：MetricTrace 并入 CanonicalEvidence（execution_id/dataset identity/中间值） | R0 | Evidence 追溯测试；P1 验收门槛 4 |
| F-04 DB 入口无语义链+静默猜测 | P1 | D8：DB 物化为受治理资产 → 共用语义链；删除 sorted() 回退 | UNIFY | 双入口 E2E；DB 段 PASS 案例 |
| F-05 Legacy 准入未统一 | P1 | D7：统一准入门——结构化判定即禁止 legacy；口径统一由契约决定 | UNIFY（trend 门禁在 P1.1） | TR-14；新增准入门回归测试 |
| F-06 证据缺 dataset/execution 绑定 | P2 | D5（同 F-03） | R0 | Evidence 追溯测试 |
| F-07 全局快照无界/无锁/无 TTL | P2 | P1.3 Repository 化（TTL/CAS/清理） | P1.3 | S-04..S-07 |
| F-08 版本无法共存 | P2 | 契约版本策略 ((id,version) 键+裁决) 进入 P1.3 payload 模型；P1 先保证版本随快照固化 | P1.3 | S-10 |
| F-09 契约可变 | P2 | P1 新模型 frozen；P0 契约注册时快照（随 P1.3 payload 序列化实现） | P1.3 | S-09 |
| F-10 trend 行级缺陷 | P1 | P1.1 TrendEngine 分桶 + 每桶 MetricEngine 执行 | P1.1 | TR-01..TR-16；A11/D01/D02 登记翻转 |
| F-11 incompatible_dimensions 被忽略 | P3 | P1.4 阶段顺带修复桥接消费（列为 P1.4 验收附加项） | P1.4 | 新增桥接回归测试 |
| F-12 版本信息面不一致 | P3 | D5：definition_version 进 CanonicalEvidence 与 Report 引用链 | R0 | Evidence 追溯测试 |
| F-13 benchmark 未穿 tool 层 | P2 | P1 验收矩阵要求经 runtime tool 层的 E2E | R0/UNIFY | P1 验收门槛 3、4 |

## 阻断问题前置声明

- **F-01/F-02（信任边界）为 P1.3 的硬前置**：在 ConfirmationEvent 落地前，禁止实现
  Snapshot 持久化（否则伪造信任被持久化放大）。
- **F-03 为 P1 全部 Evidence 验收的硬前置**：趋势/增长率中间值若不先接入统一证据链，
  将复制 P0 的持久化缺口。
- **F-04/F-05 为 P1 E2E 验收的硬前置**：双入口与准入门未统一前，P1 案例只可按模块级
  验收，不得宣布产品级 ACCEPTED。

## 反向追溯（P1 能力 → 审计输入）

| P1 能力 | 依赖的审计输入 |
|---|---|
| Temporal Contract | 无直接缺陷依赖；字段信任复用 R0 确认机制（T-11） |
| Trend Engine | F-10 根因定位（行级执行路径与证据缺失） |
| Growth Rate | D05/E06 known limitation（zero-base inf）+ AST 预留设计（P0 契约 §15） |
| Snapshot Platformization | F-01/F-02/F-07 + P0 §9.5 快照生命周期承诺 |
| Predicate AST | P0 CountCondition 单谓词限制 + AST 校验基座复用经验 |
| 统一入口/准入门 | F-04/F-05 实测复现 |
