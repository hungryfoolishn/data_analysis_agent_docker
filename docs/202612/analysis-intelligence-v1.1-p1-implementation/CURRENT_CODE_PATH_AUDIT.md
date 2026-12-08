# CURRENT_CODE_PATH_AUDIT — P1 实施前代码路径审计（以 cadf74d 代码为准）

## 1. 文件入口真实调用链

```
API semantic_context → coerce_semantic_resolution → prepare_file_analysis
  → plan_with_intelligence（R0: principal/confirmation_events → outcome 分类）
  → admit_intelligence_plan（ALLOW 才产出计划 + token 绑定）
  → runtime.initialize_plan → tool run_analysis_operation
  → execute_analysis_operation → MetricEngine（count/ratio/predicate）
  → MetricTrace → CanonicalEvidence → EvidenceRegistry → 反向验证
```

## 2. SQLite 入口真实调用链

```
prepare_sqlite_analysis → build_sqlite_plan（R0: 无 sorted() 猜测，歧义 fail closed）
  → run_sqlite_query / SQLiteQueryTool（只读边界）→ collect_sqlite_query_evidence
```

## 3. P1 相关现状核对

| 能力 | cadf74d 现状 |
|---|---|
| Schema/字段类型 | ColumnProfile.dtype（pandas/SQL dtype 字符串）；无统一 FieldRef |
| NULL 处理 | DataFrame 路径 isna/fillna(False)；SQL 路径各自隐式语义 — 未统一 |
| 过滤执行 | CountSpec.condition 单谓词（COUNT_OPS 白名单）；无 AND/OR |
| 日期/时区 | 仅 exploration 的 time_column 识别；无时区/粒度/范围模型 |
| 类型体系 | semantic_shared 尚不存在；MetricContract 不表达字段类型 |
| Admission | 只校验指标契约与 USER_CONFIRMED 事件；无 Temporal/Predicate 契约验证 |

## 4. 与蓝图的差异与修订

1. 蓝图 B2 将 `TemporalField.timezone` 定义为 IANA；实现按 B2 执行（DATE 无时区、
   DATETIME/TIMESTAMP 需要 IANA zoneinfo 校验）。
2. 蓝图 B6 的 `NOT` 明确不在 P1.4 范围 — 实现遵守（白名单无 NOT）。
3. R0 的 `SemanticAdmissionDecision` 已存在 → 统一验证结果通过
   `semantic_contracts` 参数接入 admission（不另建第二套准入）。
4. 蓝图 B7 要求的双后端一致性以 row-id 集合比较实现（强于"行数"比较）。
