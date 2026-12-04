# P0.6 — Product Integration 实施报告

状态：**已完成**。Metric Contract / Metric Engine / Semantic Bootstrap 均从真实产品入口接入。

## 实现内容

### 产品调用链（真实路径，端到端测试验证）

```
prepare_file_analysis (runtime/analysis_workflow.py)   ← 产品规划入口
  → register_file_asset → scan_schema → asset_columns
  → plan_with_intelligence                              ← 语义解析/Bootstrap/契约解析
      → MetricContract (count_spec/ratio_spec) 解析
      → IntentPlanner → GeneralPlan(metric_compute / group_aggregate count)
  → runtime.initialize_plan                             ← Runtime 计划
  → execute_analysis_operation → MetricEngine           ← 真实执行
  → Evidence（frame attrs → EvidenceRecord）            ← 证据
```

### CLARIFY / REJECT 产品化（不把失败包装成 PASS）

- `PreparedFileAnalysis` 新增 additive 字段：`clarification`、`reject_reasons`；
  `general_plan/runtime_plan` 在这两种结果下为 None（**不产出计划、不执行任何计算**），
  其余场景形状完全不变。
- CLARIFY：语义歧义（ratio 无 policy / distinct 无实体键 / 别名冲突 / bootstrap 候选未确认）。
- REJECT：指标引用缺失列等（机器可读原因，含缺失列名）。
- Legacy fallback 仅在"链路无法决策（None）"时触发，行为与历史一致；
  显式 CLARIFY/REJECT 不再静默降级到 legacy 猜列。
- `langgraph_agent.py` 会话层 additive 接入：`pending_clarification` /
  `semantic_reject_reasons` 字段 + 日志；`ANALYSIS_BOOTSTRAP_ENABLED` 环境开关
  （会话层默认关闭以保持 legacy fallback 契约与 2056 基线完全一致；置 1/true 开启
  bootstrap 澄清流）。bootstrap 能力本身已由 prepare_file_analysis(enable_bootstrap) /
  plan_with_intelligence(bootstrap=True) 在产品入口与验收路径中真实接入。

### Evidence 来自真实执行

- `analysis_intelligence/metric_evidence.py::evidence_from_metric_result`：只读
  Metric Engine 写入结果 frame 的 `attrs["metric_evidence"]`（真实执行轨迹），
  不可事后伪造。
- `EvidenceRecord` additive 字段：`definition_version` / `calculation`（完整计算轨迹：
  口径、分子/分母聚合中间值、条件、警告）/ `warnings` / `status`。
- 既有 Evidence 消费者（ClaimVerifier 等）行为不变（仅新增字段）。

## 修改文件

- `runtime/analysis_workflow.py`（clarify/reject outcome 通道 + enable_bootstrap 参数）
- `analysis_intelligence/reasoning.py`（EvidenceRecord additive 字段）
- 新增 `analysis_intelligence/metric_evidence.py`
- `langgraph_agent.py`（会话层 additive 接入 + bootstrap 开关）

## 新增测试

`tests/test_metric_product_integration.py`（6 测试）：
1. 产品入口执行 ratio 指标 → 真实执行 → Ground Truth（0.30/0.40）+ Evidence 完整性
   （metric_id/definition_version/ratio_policy/分子分母中间值）
2. 产品入口执行 count 指标 → distinct Ground Truth（3/3）+ Evidence（count_kind/entity_key）
3. 产品入口 CLARIFY（bootstrap 候选未确认）→ 无 plan、无执行、问题文本含候选列
4. 产品入口 REJECT（缺失列）→ 无 plan、原因含缺失列名
5. 无语义上下文且 bootstrap 关闭 → legacy 计划不变
6. Evidence 无执行轨迹时不可伪造（空 calculation）

## 测试结果

- test_metric_product_integration.py：6 passed
- 产品集成/语义/bootstrap/benchmark 相关全量：无回归

## 验收对照

- [x] 用户输入 → 数据集识别 → Metric Definition 解析 → Planner 引用契约 →
      Runtime 调用 Metric Engine → 正确数值 → Evidence → 真实入口消费
- [x] 非 Metric Engine 直调测试可替代（全部经 prepare_file_analysis）
- [x] 失败行为明确（语义不明确/定义缺失/字段缺失/不支持表达式/快照失效/执行失败均不产出数值）
- [x] 旧路径兼容（legacy fallback 保留；API 契约 additive）
