# CURRENT_IMPLEMENTATION_AUDIT — Analysis Intelligence V1.1 现状审计（Gate 1 产物）

> 基线：`codex/analysis-intelligence-product-validation` @ `0032208c`（远端已验证一致）。
> 本文全部结论来自对基线代码的逐行静态审查；行号以该 HEAD 为准。
> 本轮未修改生产代码。基线全量回归（2056 passed / 2 failed / 13 skipped，其中 2 个失败为冻结 Dashboard 对）为上一轮实测记录，本轮未重复全量回归，仅复用其结论。

## 1. 模块清单与真实调用链

### 1.1 产品调用链（实际代码路径）

```
API 请求 (semantic_context 随请求进入)
  └─ langgraph_agent.py:860-866
       coerce_semantic_resolution(semantic_context)        # dict/对象 → SemanticResolution，失败→None
       prepare_file_analysis(runtime, path, goal,
                             semantic_resolution=...)      # runtime/analysis_workflow.py:125
           ├─ register_file_asset(...)                     # 资产注册（既有 Platform 路径）
           ├─ scan_schema() → asset_columns                # 真实列名
           ├─ materialize(preview≤10_000 rows) → profile_frame
           └─ plan_with_intelligence(...)                  # analysis_intelligence/integration.py:229
                ├─ build_registry_from_resolution(...)     # integration.py:77（SemanticResolution→SemanticRegistry）
                ├─ IntentResolver.resolve(goal)            # intent.py
                ├─ ExplorationDecider + SchemaExplorationEngine（needs_exploration 循环）
                └─ IntentPlanner.plan_from_intent(...)     # constraints.py:73 → GeneralAnalysisPlan
           └─ fallback: DeterministicAnalysisPlanner().plan(...)   # integration 返回 None 时（analysis_workflow.py:163-168）
           └─ general_plan_to_runtime_plan → runtime.initialize_plan
  └─ runtime 逐步执行 plan steps（analysis_operations.py:_EXECUTORS:247）
```

无任何路径绕过该链：`used_intelligence_plan` 标记真实使用的路径（analysis_workflow.py:171-178）。F-1 修复（intelligence 链接入产品入口）在当前 HEAD 仍然成立。

### 1.2 语义层两套模型的关系

| 模型 | 位置 | 角色 |
|---|---|---|
| `SemanticMetric/Dimension/Entity/Relationship/Resolution` | `langgraph_langchain/semantic/models.py:12-98` | 产品输入契约（外部语义层输出），`execution_ref` 是唯一执行绑定字段（models.py:24） |
| `MetricContract/DimensionContract/DimensionRelationship/SemanticRegistry` | `langgraph_langchain/analysis_intelligence/semantic_contracts.py:73-272` | Intelligence 内部机器可校验契约，由 `build_registry_from_resolution`（integration.py:77-222）单向桥接生成 |

## 2. Metric 能力盘点（逐项，含代码位置）

| 能力 | 当前数据结构 | 代码位置 | 当前行为 | 缺口 |
|---|---|---|---|---|
| 基本字段 | `metric_id/name/aliases/unit/required_columns` | semantic_contracts.py:74-84 | 存在 | — |
| 公式表达 | `formula: str = ""` | semantic_contracts.py:79 | **纯描述性字符串，全仓库无运行时消费方** | 无法执行、无法校验；V1.1 需结构化表达式替代 |
| 原始 vs 派生 | `metric_kind` 10 个枚举值 | semantic_contracts.py:32-43 | 桥接层只产出 BASIC/COUNT/AVERAGE（integration.py:60 `_KIND_BY_AGGREGATION`；`distinct_count` 落入默认 BASIC） | KIND 与执行语义脱节 |
| numerator/denominator | `numerator/denominator: Optional[str]` | semantic_contracts.py:80-81 | RATIO/RATE 强制二者（validator 96-111）；但**只有 `_value_column()`（constraints.py:197-203）读取 numerator**，denominator 无任何消费方 | 有声明、无执行 |
| aggregation | `aggregation: str` 自由字符串 | semantic_contracts.py:82 | `_AGG_BY_CONTRACT`（constraints.py:51-57）映射 sum/count/average/distinct_count/**ratio→mean** | 单一聚合槽位；ratio→mean 即 F-9 直接根因 |
| 聚合前/聚合后 | 无字段 | — | 不存在 | 完全缺失（见 Blueprint §5 统一计算模型） |
| Count 对象/条件/去重键 | 无字段（仅 `aggregation="count"`） | — | `group_aggregate` 的 count = `df[metric].count()`（analysis_operations.py:101-102）= **non-null count**，非 row_count、非 distinct | F-8 直接根因 |
| 单位/精度/空值/零值 | 仅 `unit: str` 描述性 | semantic_contracts.py:83 | 除法、精度、分母为零均无策略字段 | 缺失 |
| 统计范围/适用条件 | `compatible_dimensions/validation_rules` 等 | semantic_contracts.py:85-89 | compatible_dimensions 被 CompatibilityValidator（273-410）消费；`validation_rules` 对 RATIO 强制非空（106-111）但**全仓库无消费方** | 规则只是声明性 |
| Trust/Provenance | `TrustLevel` + `confidence` | semantic_contracts.py:18-30 | `plan_from_intent` 拒绝非 trusted metric（constraints.py:91-93）；drill-down 需要 VERIFIED/DECLARED（semantic_contracts.py:61-64） | **真正影响规划**；但桥接层把一切声明统一标 `TRUSTED_DEFINITION/confidence=1.0`（integration.py:116-118、200-204），信任等级不反映真实来源 |

## 3. F-8 Count 根因链（代码证据）

1. **解析层**：用户问题中的「计数」不是任何 metric alias；`IntentResolver` 只做 registry 别名匹配（intent.py:216、411-425，含 `len>=2` 短别名防护 402/418），命中「缺陷数量」后沿用其契约 aggregation（sum）。「计数」关键词不产生任何语义改写——也不应由通用解析层硬编码中文关键词。
2. **桥接层**：`build_registry_from_resolution` 仅复制 `execution_ref.aggregation`（integration.py:175-180）；语义层无法表达 row/non-null/distinct/conditional 之分。
3. **规划层**：`_AGG_BY_CONTRACT`（constraints.py:51-57）`"distinct_count"→"count"`——**distinct_count 被静默降级为普通 count**。
4. **执行层**：`_group_aggregate`（analysis_operations.py:92-110）`agg=="count"` 执行 `frame[metric].count()`（non-null count）；无 distinct/conditional 路径；`distinct_count` 会进入 pandas `.agg("distinct_count")` 抛错。
5. **基准印证**：A07/B04/C07/E03/F04 五个 incorrect case 的 limitation 均为 "count semantics not honored (sum executes)"（tests/product_validation_datasets.py，case 定义区段）。

结论：Count 需要**独立语义契约**（计数对象、方式、去重键、条件），而非新增中文关键词或换一个 agg 字符串。

## 4. F-9 Ratio 根因链（代码证据）

1. `MetricContract` 有 numerator/denominator，但 `_value_column`（constraints.py:197-203）只取 `numerator` 作为聚合列。
2. `_AGG_BY_CONTRACT["ratio"]="mean"`（constraints.py:54-55），注释声称 "the deterministic operation layer recomputes from numerator/denominator columns"——**与事实不符**：`analysis_operations.py` 全文件无 numerator/denominator 消费逻辑、无 ratio executor。
3. 实际执行 = `mean(defect_count)`：dataset_e（tests/product_validation_datasets.py:114-122，dept_a defects 3/5/4 → mean 4.0）与 E04 expected `{dept_a: 12/30=0.4, dept_b: 2/10=0.2}` 的差异完全吻合。
4. `validation_rules` 强制声明（semantic_contracts.py:106-111）但无消费方，形同虚设。
5. 运行时无「先聚合分子分母再相除」能力：`_group_aggregate` 单列单 agg；无 post-aggregation 表达式机制。

结论：Ratio 需要 `ratio_policy`（ratio_of_sums / average_of_ratios 显式声明，无安全默认值）+ 可执行的分子/分母聚合 DAG。

## 5. F-15 Semantic Bootstrap 现状分解

| 子能力 | 状态 | 代码位置 |
|---|---|---|
| Dataset Profiling | **已实现**（有界扫描、null 率、top-K、唯一值、候选键、采样降级） | analysis_operations.py:276-408（`build_data_profile`）；产品链以 preview frame 间接使用（analysis_workflow.py:147-149） |
| Schema Facts | **已实现** | `scan_schema()`（Platform 层）→ `asset_columns`（analysis_workflow.py:138-140） |
| Schema Profile 快照（探索用） | **已实现** | `SchemaProfile`（exploration.py:41-47：columns/cardinalities/null_ratios/row_estimate） |
| Field Candidate（维度候选） | **部分实现** | `derive_dimension_candidates`（semantic_contracts.py:481+）仅维度；候选经探索折回 intent（integration.py:262-275） |
| Field Candidate（指标候选） | **缺失** | 无模块从 profile 生成 metric 候选 |
| Semantic Candidate Resolution | **缺失** | 无「候选→澄清→确认→固化」流程；semantic-less 数据集直接 rejected（B06/F06，limitation "no semantic context at all; legacy refusal"） |
| Metric Definition Resolution | **缺失** | metric 必须由外部 SemanticResolution 提供，否则 legacy planner 猜列 |
| Trust Assignment | **部分实现** | TrustLevel 与 trusted gate 存在（semantic_contracts.py:18-30、constraints.py:91-93），但桥接层对声明内容一律 `TRUSTED_DEFINITION/confidence=1.0`（integration.py:116-118、200-204） |
| Ambiguity Detection | **部分实现** | 桥接层以 skip+reason 处理歧义（integration.py:83-222），但静默跳过 ≠ 用户澄清 |
| Semantic Snapshot | **缺失** | SemanticResolution 仅随请求存活，无持久化/复用/失效机制 |
| Resolution Validation | **已实现** | `coerce_semantic_resolution`（integration.py:330-344）严格校验，失败降级 legacy |

## 6. Runtime 执行能力盘点

| 操作 | 实现 | 位置 | 与指标契约关系 |
|---|---|---|---|
| summarize | 数值列 sum/mean/min/max | analysis_operations.py:37-55 | 不消费契约 |
| filter | eq/ne/gt/gte/lt/lte/in | analysis_operations.py:66-90 | 由 planner 生成，契约不可见 |
| group_aggregate | 单指标单 agg（count 特判） | analysis_operations.py:92-110 | 唯一聚合出口；无 distinct/条件/多指标/post-agg |
| sort/trend/anomalies/correlation/data_quality | 现状保留 | analysis_operations.py:113-205 | trend 为行级、无预聚合（F-10，超出本轮范围） |
| Evidence/Claim | EvidenceRecord/Claim/ClaimVerifier | reasoning.py:22-162 | 有数值证据框架；intelligence trace 传回（integration.py:326-330）；**指标计算过程（分子分母值）无记录** |

Runtime 不能校验 Planner 提交的计算语义：`validate_general_plan`（general_planner.py:15 `PLAN_OPERATIONS`）只做 operation 白名单/结构校验，不理解 agg 与 metric 契约的匹配。

## 7. 与 F-8/F-9/F-15 的对应汇总

| 发现 | 直接根因位置 | 根因性质 |
|---|---|---|
| F-8 | semantic_contracts.py:82（单聚合槽位）+ constraints.py:51-57 + analysis_operations.py:101-102 | 契约表达能力缺失，非解析 bug |
| F-9 | constraints.py:54（ratio→mean）+ constraints.py:197-203（只取分子）+ analysis_operations.py（无 ratio executor） | 契约→执行链断裂；注释与实现不符 |
| F-15 | 全仓库无 bootstrap 流水线；trust 硬编码 1.0（integration.py:116-118）；无 snapshot | 能力缺失，非单点 bug |
