# TEMPORAL_SEMANTIC_CONTRACT — P1.0 时间语义契约设计

> 状态：设计文档。依赖：R0 整改（ConfirmationEvent，见 B8 路线图）。

## 1. 定位与边界

TemporalContract 是**数据集级**时间语义事实（哪个字段是时间、粒度、时区），独立于
MetricContract；MetricContract 通过 `scope.time_grain` / `scope.temporal_ref` 引用，
不复制时间语义。Trust/Provenance/Status 三维分离沿用 P0 模型。

## 2. 核心数据结构（pydantic v2，与 P0 同栈）

```python
class TemporalFieldType(str, Enum):
    DATE = "date"            # 纯日期（无时刻）
    DATETIME = "datetime"    # 时间戳
    PERIOD_TEXT = "period_text"  # "2026-01" 等周期文本

class TemporalField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field_id: str                    # 规范化标识（= 列名规范化）
    field_name: str                  # 物理列名
    data_type: TemporalFieldType
    semantic_role: Optional[str]     # created_at / completed_at / reported_at（可由 DomainPack 提供）
    timezone: Optional[str]          # IANA 名称；DATE 型无时区语义
    default_grain: Optional[TemporalGrain]
    source: TrustLevel
    confidence: float
    validation_status: ValidationStatus
    provenance: ProvenanceKind       # 与 P0 同枚举
    semantic_status: SemanticStatus

class TemporalGrain(str, Enum):
    DAY = "day"; WEEK = "week"; MONTH = "month"; QUARTER = "quarter"; YEAR = "year"

class TemporalRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: Optional[str]             # ISO；None = 数据集自然边界
    end: Optional[str]
    boundary: Literal["inclusive_inclusive"] = "inclusive_inclusive"  # P0 仅支持闭区间；开放边界 P2
    timezone: Optional[str]
    resolved_from: Literal["explicit", "relative", "dataset_default"]
    relative_expression: Optional[str]   # "最近三个月" 原文
    confidence: float
    status: Literal["resolved", "needs_confirmation"]

class MissingPeriodPolicy(str, Enum):
    ZERO = "zero"        # 仅允许加性指标（sum/row/non_null count）
    NULL = "null"        # 未知；用于 average/ratio 缺采样
    OMIT = "omit"        # 输出中省略该桶（默认 for average/ratio）
    ERROR = "error"

class TemporalContract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: str = "1.1.0"
    data_asset_id: str
    schema_hash: str
    fields: list[TemporalField]                 # 至少 1
    selected_field: str                          # field_id
    range: Optional[TemporalRange]
    grain: TemporalGrain
    week_start: Literal["monday"] = "monday"     # 显式声明，无默认歧义
    missing_period_policy: MissingPeriodPolicy   # 必填，无安全默认
    provenance: ProvenanceKind
    trust: TrustLevel
    status: SemanticStatus
    definition_version: str
```

**约束校验**（model_validator）：
1. `missing_period_policy=ZERO` 仅当被引用指标为加性（sum / row / non_null count）；
   average/ratio 组合 ZERO → ValueError（必须 NULL/OMIT）。
2. `selected_field` 必须在 fields 中且 status ∈ {CONFIRMED, RESOLVED}。
3. DATE 型字段 timezone 必须为 None；DATETIME 型缺失 timezone → CLARIFY。
4. range 显式给出时必须可解析为日期。

## 3. Temporal Resolution 流程

```
问题 → 时间表达抽取（"逐月/按月/最近N个月/今年以来/2026Q1/2026-01~03"）
     → 候选时间字段（类型事实：datetime dtype / period 文本 / 时间词根）
     → 多字段消歧（semantic_role 匹配 + Domain Pack 规则 + 用户确认）
     → 范围解析（相对表达 → 基于数据集 max(time) 或显式 anchor，二选一必须显式）
     → 粒度解析（表达推导 or 契约 default_grain）
     → 信任判定（dataset_metadata 声明 = trusted；类型事实推断 = INFERRED → CLARIFY）
     → TemporalContract（status=RESOLVED 仅当字段信任 + 粒度/范围明确）
```

### 3.1 字段选择策略（确定性，无静默绑定）

| 场景 | 行为 |
|---|---|
| 恰好一个时间型字段 | RESOLVED（dataset_metadata 级信任仍按来源；纯类型推断 = INFERRED → 需确认后方可进 Trend） |
| 多个时间型字段 | 列出全部候选（含 semantic_role / 样本区间）→ CLARIFY；禁止按名称相似度静默挑选 |
| created_at vs completed_at 同时存在且问题含"关闭/完成"词根 | Domain Pack role 规则命中 → 候选排序优先，仍需确认（INFERRED 不自动执行） |
| 零个时间字段 | trend/growth 意图 → REJECT（明确"数据集无时间字段"） |
| 字段类型不合法（如 object 且 90% 不可解析） | 候选标记 low-signal，不主动提问；用户点名才进入确认 |
| 日期字符串格式不一致 | 解析层 `pd.to_datetime(errors="coerce")` + 无法解析比例入 Evidence 警告；比例 > 阈值 → CLARIFY |
| 用户未明确时间字段但请求趋势 | 走上述候选流程；无法解析 → CLARIFY |

### 3.2 范围解析规则

| 表达 | 解析 | 边界 |
|---|---|---|
| "最近三个月" | 相对数据集锚点（数据集 max 时间 or 显式 now，**必须显式选择锚点并在 Evidence 记录**） | [anchor-2月首, anchor月末]（按 grain 对齐） |
| "今年以来" | anchor 所在年 1 月 1 日 → anchor | 闭区间 |
| "2026-01~2026-03" | 字面区间 | 闭区间 |
| 未给出范围 | 数据集自然边界；TemporalRange=None | 不猜测 |

相对表达的锚点歧义（"今天"是否含时区）→ CLARIFY。

## 4. 与 Metric Contract / Planner / Engine 的衔接

- `MetricContract.scope.time_grain`（P0 预留字段）引用 TemporalContract.grain；
  `GeneralPlanStep` 新操作 `trend_bucketed` 参数：`{metric_id, temporal_ref, grain,
  range, missing_period_policy}` —— 引用而非复制语义。
- Trend Engine（B3）按桶调用 MetricEngine；Evidence 引用 temporal_contract_version。
- `TemporalContract` 注册进 Snapshot（P1.3），
  快照键 = (asset, content_hash, schema_hash, temporal_contract_version)。

## 5. 时间语义 Ground Truth（摘要，完整矩阵见 B7）

| Case | 输入 | 预期 |
|---|---|---|
| T-01 单一时间字段 + 显式"逐月" | dataset_d | RESOLVED(grain=month, field=month) |
| T-02 created_at/closed_at 双字段 + "按创建时间" | dataset_d_multi_time | CLARIFY（列出双候选与角色） |
| T-03 双字段 + Domain role 命中"关闭时间" | dataset_d_multi_time | 候选 closed_at 优先，仍 CLARIFY（INFERRED） |
| T-04 "最近三个月" | dataset_d | 锚点歧义 → CLARIFY（数据集锚 vs 当前日期） |
| T-05 零时间字段 + 趋势问题 | dataset_a（无时间列变体） | REJECT |
| T-06 "今年以来" | dataset_d | RESOLVED（范围=[2026-01-01, max]） |
| T-07 粒度缺失 + 契约无 default | dataset_d | CLARIFY |
| T-08 日期格式混杂（2 种格式） | 变体数据 | RESOLVED + 警告（不可解析比例入证据） |
| T-09 timezone 未声明的时间戳列 + 跨日聚合 | ts 变体 | CLARIFY（timezone 必需） |
| T-10 确认后的时间字段复用（快照） | dataset_d 两次提问 | 第二次命中快照，不重复提问 |
