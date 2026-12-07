# SEMANTIC_SNAPSHOT_PLATFORMIZATION — P1.3 设计

> 前置：F-01/F-02 整改（ConfirmationEvent）——在本设计中确认事件为一级数据模型。

## 1. 目标与边界

将 P0 进程内快照升级为可部署的持久化语义状态存储；**只管理状态，不做计算**。
明确能力分级：

| 级别 | 能力 | P1 目标 |
|---|---|---|
| L0 | 进程内（P0 现状） | 已有 |
| L1 | 服务重启可恢复（持久化） | ✓ |
| L2 | 多 Worker 读共享 + 写冲突控制 | ✓ |
| L3 | 多实例部署一致性 | 设计预留（乐观并发 + 版本比较），不承诺 |

## 2. 领域模型

```python
class ConfirmationEvent(BaseModel):
    """信任升级的唯一依据（修复 F-01/F-02）。"""
    event_id: str
    subject: str                  # 用户身份（来自 Identity 层；匿名会话用 session 身份并标记 principal_type）
    principal_type: Literal["user", "session"]
    session_id: str
    data_asset_id: str
    dataset_content_hash: str
    schema_hash: str
    definition_type: Literal["metric", "dimension", "temporal", "predicate"]
    definition_id: str
    definition_version: str
    decision: Literal["confirmed", "rejected"]
    question_ref: str             # 关联的 CLARIFY 问题 id
    created_at: datetime

class SemanticSnapshot(BaseModel):
    snapshot_id: str
    data_asset_id: str
    dataset_content_hash: str
    schema_hash: str
    snapshot_version: str
    bootstrap_version: str
    definition_version: str
    payload: dict                 # resolved contracts（metric/dimension/temporal/predicate）
    confirmation_event_ids: list[str]
    provenance: list[dict]
    created_at: datetime
    updated_at: datetime
    expires_at: Optional[datetime]
    invalidation_reason: Optional[str]   # schema_changed / content_changed / expired / revoked / superseded
    status: Literal["active", "invalid", "expired", "superseded"]
```

不变量：
1. 快照的 payload 只能由 ConfirmationEvent（或 dataset_metadata/domain_pack 声明，
   其 provenance 一并入 payload）支撑的语义组成；INFERRED 内容禁止进入 payload。
2. 确认事件不可变（append-only）；撤销 = 新事件 decision=rejected + 快照 invalidation。
3. 信任永不静默升级：active 快照的每个 trusted 定义必须能追溯到事件或声明来源。

## 3. Repository Interface

```python
class SemanticSnapshotRepository(Protocol):
    def get_active(self, *, data_asset_id: str, content_hash: str,
                   schema_hash: str, principal: str) -> SemanticSnapshot | None: ...
    def save(self, snapshot: SemanticSnapshot) -> SemanticSnapshot: ...
    def invalidate(self, snapshot_id: str, reason: str) -> None: ...
    def list_events(self, *, data_asset_id: str, principal: str | None = None) -> list[ConfirmationEvent]: ...
    def record_event(self, event: ConfirmationEvent) -> None: ...
    def purge_expired(self, now: datetime) -> int: ...
```

隔离规则：
- 读取键含 principal：**用户级确认的快照不跨用户复用**；
  dataset_metadata/domain_pack 声明的快照可全局共享（只读、无确认内容）。
- content_hash/schema_hash 不匹配 → 视为不存在（重新 bootstrap），绝不恢复旧快照。

## 4. 持久化方案比较

| 方案 | 一致性 | 并发 | 运维 | 结论 |
|---|---|---|---|---|
| SQLite（单文件） | 单写者 | 低（文件锁） | 极低 | **P1 默认**（与现有 session_persistence 同栈；单实例/单 Worker 部署） |
| PostgreSQL | 强（事务/行锁） | 高（乐观并发 version 列） | 中 | 多实例目标方案；接口兼容 |
| 进程内存 | 仅进程 | — | — | 保留为测试/降级实现 |

统一实现：`InMemorySnapshotRepository`（测试）、`SqliteSnapshotRepository`（P1 默认）、
`PostgresSnapshotRepository`（接口就位，P1 后按需启用）。乐观并发：snapshot_version
单调递增，save 时 compare-and-swap，冲突 → 重读合并或拒绝并要求重新确认。

## 5. 失效与生命周期

```
created(active) ──schema/content 变化──> invalid(schema_changed/content_changed)
       │ ──expires_at 到期──> expired
       │ ──用户撤销──> invalid(revoked)
       │ ──新确认产生新版本──> superseded
invalid/expired ──> 下次请求重新 bootstrap（旧确认不复活）
```

TTL：确认语义默认 30 天（可配置）；dataset_metadata 声明类 TTL 跟随数据源版本。
清理：`purge_expired` 由调度调用；删除前快照与事件保留审计期（事件永不清除）。

## 6. 安全与隔离测试矩阵

| # | 场景 | 断言 |
|---|---|---|
| S-01 | 用户 A 确认后，用户 B 同数据集同问题 | B 不命中 A 的确认快照（重新 CLARIFY） |
| S-02 | schema 变更后旧快照 | 不命中；invalidation_reason=schema_changed |
| S-03 | 内容变化（同 schema） | 不命中（content_hash 键） |
| S-04 | 服务重启 | Sqlite 仓库命中（L1 达成） |
| S-05 | 双 Worker 并发写 | CAS 冲突可见，无静默覆盖 |
| S-06 | 撤销确认 | 快照失效，后续请求重新澄清 |
| S-07 | TTL 到期 | expired；重新 bootstrap |
| S-08 | 跨数据集同 asset_id | 不串用 |
| S-09 | 无事件支撑的 trusted 定义写入 payload | Repository 拒绝（校验器） |
| S-10 | 快照版本迁移 | 旧 bootstrap_version 快照不命中（重新 bootstrap） |

## 7. 与既有模块边界

- Bootstrap：候选生成/澄清问题构造；**不再持有全局 dict**（删除 DEFAULT_SNAPSHOT_STORE，
  F-07）；确认落地调用 Repository.record_event + save。
- Semantic Resolution：从 Repository 读 active 快照 → 命中则跳过 bootstrap。
- API/Session：新增澄清往返（GET pending clarification / POST confirmation）→
  生成 ConfirmationEvent；不直接写快照。
- Metric Contract：契约本身不变；快照 payload 存契约序列化版本。
