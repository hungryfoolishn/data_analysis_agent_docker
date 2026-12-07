# R0_CONFIRMATION_TRUST_IMPLEMENTATION — R0-A 实施报告（F-01/F-02）

## 实现

### ConfirmationEvent（analysis_intelligence/confirmation.py）
- 不可变事件模型：confirmation_id/version、actor_id（server 派生 + security.validate_owner_id
  校验）、session_id、dataset_id、dataset_schema_hash、dataset_content_hash、
  definition_type/id/version/hash、confirmed_payload_hash、action（confirmed/rejected/revoked）、
  source、created_at。
- ConfirmationLedger：append-only；重复事件幂等；find_valid 全字段匹配（fail closed）；
  revoke 以新事件覆盖原确认；export/restore 序列化。

### 真实确认入口
1. Session 层：`DeepAnalyzeAgent.confirm_pending_semantics(action, metric_column,
   dimension_columns)` —— 从 runtime identity 取 owner（server 派生，非客户端输入）；
   无身份 → fail closed 返回 unauthenticated_confirmation_fail_closed。
2. API 层：`POST /sessions/{session_id}/semantic-confirmation` —— bearer 中间件 +
   `_ensure_session_consistency(session_id, owner_id)` 既有信任边界；加载持久化的
   `.semantic_clarification.json`；确认事件写入 workspace ledger
   （`.confirmation_ledger.json`）+ runtime ledger；confirmed 后清除 pending 文件。
3. Bootstrap：`confirm_bootstrap`/`confirm_from_payload` 要求 actor（无身份 →
   ConfirmationError）；confirmed 语义固化为 session+owner 隔离快照，事件一并存档。

### 伪造路径封闭（F-01）
- `build_registry_from_resolution`：删除 provider→USER_CONFIRMED 映射；
  semantic_bootstrap 来源仅在 `_payload_confirmation_valid`（事件∈runtime/调用方提供
  的可信事件集 + actor/session/dataset/payload hash 全匹配）时升级 USER_CONFIRMED；
  否则 INFERRED_CANDIDATE（confidence=0，can_auto_execute=False）。
- 恢复路径 fail closed：pre-R0 快照（无 session/owner/事件绑定）不可恢复确认语义；
  快照事件必须存在于调用方可信事件集。

### 用户/会话/数据集隔离（F-02）
- 快照键 = (asset_id, session_id, owner_id) + content_hash；跨 session/user/dataset
  复用被隔离（A12/A13 实测）。
- 定义/数据变化 → payload hash / schema hash / content hash 不匹配 → 确认失效（A09-A11）。

## 测试证据

tests/test_confirmation_trust.py（A01-A16 + F-01 原始复现回归）：13 passed；
tests/test_semantic_bootstrap.py 更新为身份化确认流并新增 A01/A05 回归：16 passed。

## 残余限制

- Ledger 为进程内 + workspace 文件；跨服务实例共享/集中审计属 P1.3。
- owner_id 为部署级身份（现有系统的信任边界）；细粒度用户体系仍属 P1.3/P2。
