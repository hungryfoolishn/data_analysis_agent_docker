# SEMANTIC_BOOTSTRAP_DESIGN — F-15 语义初始化设计（Gate 3 产物）

> 状态：设计文档，本轮不引入生产代码。
> 目标：从未知数据集到可信、可追溯、可验证的语义模型；禁止把 Semantic Bootstrap 理解为"让 LLM 多读几遍 CSV"。

## 1. 现状定位（依据 CURRENT_IMPLEMENTATION_AUDIT.md 第 5 节）

- 已有：Dataset Profiling（build_data_profile，analysis_operations.py:276-408）、Schema Facts（scan_schema）、探索用 SchemaProfile（exploration.py:41-47）、维度候选（derive_dimension_candidates，semantic_contracts.py:481）、探索折回循环（integration.py:262-275）。
- 缺失：指标候选生成、候选到澄清到确认到固化的流程、来源分级、Semantic Snapshot。
- 产品路径现状：无 SemanticResolution 即 legacy 猜列（B06/F06 直接 rejected）。

## 2. Bootstrap 流水线（P0 设计）

```
Dataset 注册
  [S1] Profiling       build_data_profile（复用，有界扫描）
  [S2] Schema Facts    scan_schema（复用）
  [S3] Field Candidates  类型/分布规则 -> 候选维度 + 候选指标（仅候选，trust=INFERRED）
  [S4] Candidate Resolution  与用户问题/Domain Pack 匹配 -> resolved/conflict
  [S5] CLARIFY/CONFIRM  歧义与低信任 -> 向用户提问；用户确认 -> trust 升级
  [S6] Semantic Snapshot  按 (data_asset_id, content_hash) 固化语义，版本化持久
  后续请求             快照命中 + schema hash 校验 -> 复用；schema 变更 -> 重新 bootstrap
```

关键纪律：字段发现与语义确认分离。S1-S3 只产出事实与候选；S5 之前不存在任何 Resolved Semantic。

## 3. 数据集分析（S1/S2 能力范围）

P0 必备（多数已有，补齐缺口）：

| 分析项 | 现状 | P0 动作 |
|---|---|---|
| 字段名/类型 | 已有 | 复用 |
| NULL 比例 | 已有（profile missing_rate） | 复用 |
| 唯一值数量/基数 | 已有（unique_count, cardinalities） | 复用 |
| 数值分布 | 已有（min/max/mean + top-K） | 复用 |
| 时间格式 | 部分（data_quality 的 datetime 解析，analysis_operations.py:191） | P0 不扩展（时间语义属 P1；仅把时间候选标记为低信任维度） |
| 典型样本值 | 已有（top-K value_counts） | 复用 |
| 候选主键/实体标识 | 已有（candidate keys in profile） | 复用；作为 distinct count 的 entity_key 候选 |
| 候选维度 | 已有（derive_dimension_candidates） | 复用 |
| 候选指标字段 | 缺失 | 新增规则：数值型 且 非候选主键 且 高基数/连续 -> metric candidate（trust=INFERRED, confidence=0） |
| 字段间关系 | 无 | P0 不做（Relationship Discovery 属后续阶段） |

## 4. 事实 / 候选 / 已决语义的分离（任务书 6.2 节）

| 层级 | 定义 | 信任 | 可否进 Plan |
|---|---|---|---|
| Schema Fact | scan_schema 输出的列与类型 | 事实 | 不适用 |
| Statistical Fact | profile 输出的分布/基数/缺失 | 事实 | 不适用 |
| Semantic Candidate | 名称/样本/分布推测的语义 | INFERRED，confidence=0 | 否 |
| Resolved Semantic | 用户确认 / 元数据声明 / Domain Pack 提供 | trusted | 是 |
| Rejected Candidate | 已确认不适用（记录原因，防重复提问） | — | 否 |

## 5. 信任等级与来源（来源与等级分离）

来源（provenance_kind）与可信等级（trust_level）分开建模：

| provenance_kind | 初始 trust_level | 可自动执行 |
|---|---|---|
| user_explicit（用户明确指定字段/口径） | TRUSTED (user_definition) | 是 |
| dataset_metadata（数据源元数据声明） | TRUSTED (dataset_metadata) | 是 |
| user_confirmed（候选经澄清后用户确认） | TRUSTED (user_confirmed，新增) | 是 |
| domain_pack（领域包定义） | TRUSTED (trusted_definition) | 是 |
| rule_inferred（规则推断，如低基数到维度候选） | INFERRED | 否，走 CLARIFY |
| llm_inferred（LLM 建议语义，必须携带提示与模型证据） | INFERRED | 否，走 CLARIFY |
| statistical_inferred（统计特征推断） | INFERRED | 否，走 CLARIFY |
| unknown | — | 拒绝规划 |

冲突解决（同一字段多个候选）：优先级 user_explicit 高于 user_confirmed 高于 dataset_metadata 高于 domain_pack 高于其他；同级冲突时全部降为候选并 CLARIFY 列出选项，禁止按列名相似度静默挑选。

## 6. 动态字段绑定完整过程（以"按区域统计订单数"且 region_code 未声明为例）

1. 发现字段：S3 候选维度生成器输出 region_code（低基数字符串）。
2. 生成候选语义：候选绑定到用户问题的"区域"（若 Domain Pack 提供区域别名规则则匹配；否则候选名即列名，trust=INFERRED）。
3. 分析样本/分布：region_code 取值 {E, W} 编码值，候选仍成立，但问题文本中必须标注"取值为编码 E/W"。
4. 信任判定：INFERRED。
5. 绑定用户问题：维度 term="区域" 对应候选 region_code。
6. 字段存在性校验：scan_schema 确认。
7. 生成 CLARIFY 提问而非 Plan："数据集中 region_code 列取值为 E/W，是否将其作为区域维度？（取值：E, W）"。
8. 用户确认后 trust 升级为 user_confirmed，生成 Plan（group_aggregate region_code）。
9. 执行。
10. Evidence 记录绑定依据：dimension=region_code、provenance=user_confirmed、question_ref、snapshot_version。

边界行为：

- 字段名 x_17：无名称线索时只有统计事实；候选仍生成但问题中必须展示样本与基数；用户不确认则拒绝。
- 多个候选区域字段（region 与 region_code 并存）：同级冲突，CLARIFY 列出全部候选。
- 用户明确指定字段：直接 user_explicit，跳过候选匹配（仍做存在性校验）。
- 字段存在但语义不可靠（如唯一值数等于行数的"区域"列）：候选标记 low-signal，不主动提问，除非用户点名。

禁止事项：无静默字段绑定（对应 F-4 修复原则）；无静默丢弃 Filter（F-5 修复原则）。

## 7. Semantic Snapshot

- 内容：Resolved Semantic 全量（metric/dimension/relationship 契约）+ rejected candidates + provenance + snapshot_version + schema_hash + created_at。
- 键：(data_asset_id, source_content_hash)；schema_hash 变更即失效重 bootstrap。
- 一致性：同一资产的多次请求共享同一快照（回答任务书"每次动态推断 vs 快照"之争——选择快照，保证可追溯与多轮一致）。
- 存储：P0 落在 AnalysisRuntime 会话内（进程内 cache，随 runtime 生命周期）；文件持久化接口留待平台 DataAsset 层，不新建平行存储。

## 8. 错误处理

| 情形 | 行为 |
|---|---|
| profiling 失败/超预算 | 降级 sampled profile（沿用 sampled 标记），候选生成照常但问题中标注 |
| 无任何候选 | 返回明确 NEEDS_CLARIFICATION：列出列清单请用户指认，不拒绝到底 |
| 候选列在 Plan 生成前被删（schema 变更） | 快照失效重 bootstrap；进行中的 Plan 经 validate_general_plan 拒绝 |
| 用户拒绝候选 | 记入 rejected candidates，同会话不重复提问 |

## 9. 性能与缓存

- Profiling 沿用有界扫描（build_data_profile 的 max_scan_rows/duplicate_row_budget），bootstrap 不做全表扫描。
- Snapshot 进程内缓存 O(1) 命中；bootstrap 仅在未命中或 schema_hash 变化时执行。
