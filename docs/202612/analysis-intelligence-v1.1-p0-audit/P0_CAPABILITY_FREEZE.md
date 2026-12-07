# P0_CAPABILITY_FREEZE — Analysis Intelligence V1.1 P0 真实能力边界冻结

> 依据：Stage A 独立代码审计（基线 `072d43e6`）。本清单区分"已验证能力"与"设计目标"，
> 不把设计目标描述为已实现功能。

## 1. 已验证能力（代码 + 单元/集成测试 + 产品入口 + 实测）

| 能力 | 验证边界 | 证据 |
|---|---|---|
| Metric Semantic Contract v1.1（结构化 CountSpec/RatioSpec、Provenance/Status/Trust 分离、definition_version） | 单元 + 兼容回归；真实解析/执行消费 | test_metric_semantic_contract.py（22）；engine 执行读取 spec |
| Count 四口径确定性执行（row/non_null/distinct/conditional_row） | 引擎执行 + 产品入口 E2E + 37-case C-01..C-13 | test_count_semantics.py；test_p0_ground_truth.py |
| distinct 无实体键拒绝（不退化为 row count） | 契约层 ValueError + 桥接层 CLARIFY（C-10 实测） | 同上 |
| Ratio 双口径（ratio_of_sums/average_of_ratios）、zero/NULL policy、父级重算 | 引擎执行 + 产品入口 E2E + 37-case R-01..R-11 | test_ratio_semantics.py |
| 缺失 ratio_policy → CLARIFY；缺列 → REJECT | 37-case R-10/R-12 实测 | 同上 |
| 受限 AST/DAG 校验（白名单、列、深度≤16、注入拒绝） | test_metric_engine.py（17） | 同上 |
| Legacy ratio→mean / distinct→count 降级已移除 | 迁移期拒绝路径实测（v1.0 ratio 契约 → PlanningBlockedError） | audit 复现 |
| Semantic Bootstrap 候选生成与 CLARIFY（INFERRED 永不自动执行） | 37-case B-03..B-09 + 单元测试 | test_semantic_bootstrap.py |
| Snapshot schema_hash 失效 + content_hash 数据集隔离（进程内） | test_semantic_bootstrap.py（失效/隔离两测） | 同上 |
| 产品入口 CLARIFY/REJECT 显式回传（PreparedFileAnalysis.clarification/reject_reasons），不产出计划 | test_metric_product_integration.py | 同上 |
| Legacy ratio→mean / distinct_count→count 映射移除；57-case 6 项预期翻转 | 57-case 复跑 37/14/6 | audit 实测 |
| 跨域同一 Engine（销售/R&D 同一 metric_compute 路径） | test_ratio_semantics.py::test_sales_domain_uses_same_engine | 同上 |

## 2. 部分成立能力（能力存在但产品链路不完整）

| 能力 | 成立部分 | 缺失部分 |
|---|---|---|
| Metric 计算证据（metric_evidence attrs） | 引擎执行时真实产出，含口径/中间值/definition_version | 未进入 runtime CanonicalEvidence/EvidenceRegistry/Report（F-03）；无 execution_id/dataset 绑定（F-06） |
| CLARIFY 会话回传 | PreparedFileAnalysis.clarification 已回传至 agent 会话对象 | 无确认出口/无 API 往返，澄清在产品中无处落地（F-02） |
| 用户确认信任升级（user_confirmed） | 程序内 confirm_bootstrap 函数 + 快照固化 | 无真实用户确认事件入口；provider 字符串可伪造 trust（F-01/F-02） |
| EvidenceRecord additive 字段 | definition_version/calculation/warnings/status | 该记录仅被 analysis_intelligence 层测试消费，与 runtime Evidence Registry 是两套体系 |

## 3. 未验证 / 未接入能力

| 能力 | 状态 |
|---|---|
| 数据库（SQLite/PostgreSQL/MySQL）入口语义链 | **未接入**（F-04；DB 走正则 SQL + 静默猜测回退） |
| 语义快照持久化 / 多进程 / 服务重启恢复 / 多实例 | **未实现**（进程内缓存，P0 文档已声明） |
| 真实用户确认事件链路（API→Session→Bootstrap） | **未实现**（F-02） |
| definition_version 进入最终 Report | **未实现**（F-12） |
| 多谓词 AND/OR 条件计数 | 未实现（P1.4 范围） |
| 时间桶聚合趋势 / 增长率 | 未实现（P1.1/P1.2 范围）；trend 仍行级（F-10） |

## 4. 明确不支持的能力（P0 边界）

- 时间语义（时区、粒度、缺失期间策略）——trend 保持已知不正确（A11/D01/D02 incorrect）。
- 自然语言 scope 收窄（"只看X"）与多轮指代消解。
- 零基期环比（产出 inf，已知 limitation）。
- forecast / 非确定性分析。

## 5. 仍需整改的问题（进入 P1 前置）

F-01、F-02（信任边界）→ P1.3 前置整改；
F-03、F-13（证据持久化与 tool 层 E2E）→ P1 Evidence 统一设计；
F-04（DB 入口）→ P1 统一入口设计；
F-05（准入统一）→ P1 Legacy 兼容设计；
F-10（trend）→ P1.1。

## 6. 与 P0 完成报告的差异声明

P0 完成报告中的以下表述在审计后需要收窄：
1. "用户确认 → 信任升级 → 可执行" —— 仅为程序内能力，真实用户确认链路未建立。
2. "Evidence 完整性：全部 V1.1 指标计算含 metric_id/definition_version/口径/中间值"
   —— 在引擎/基准边界成立；在 runtime tool→EvidenceRegistry→Report 边界不成立。
3. "快照复用" —— 进程内缓存，非持久化语义记忆（P0 报告已声明，本冻结再次明确）。
其余结论（Metric Contract/Count/Ratio/Engine/37-case/57-case/回归数据）经独立复核成立。
