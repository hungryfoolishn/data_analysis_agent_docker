# R0_GROUND_TRUTH_AND_E2E_RESULTS — R0 端到端验证与回归结果

## 1. E2E 场景验证（真实产品链路）

| Scenario | 链路 | 结果 |
|---|---|---|
| S1 确认→执行 | bootstrap CLARIFY → confirm（authenticated）→ ConfirmationEvent → USER_CONFIRMED → admission ALLOW → MetricEngine → MetricTrace → tool → CanonicalEvidence → Registry | ✓（test_confirmation_trust A07/A08 + test_metric_trace_evidence B01-B06 + test_p0_ground_truth B-10/B-12） |
| S2 无确认执行被阻止 | INFERRED 定义 → 无事件 → admission 拒绝 / clarify 不执行 | ✓（test_confirmation_trust A01/A04；test_semantic_admission C02） |
| S3 伪造确认被阻止 | provider/trust/can_auto_execute 注入 → INFERRED + audit 可见拒绝 | ✓（A01-A03；metric_trace C14 forged token） |
| S4 确认后定义变化 | payload hash 变化 → 旧确认失效 → 重新澄清 | ✓（A09；C07 definition hash mismatch） |
| S5 Evidence 完整性 | Engine→Trace→tool→parquet+json→Evidence→Registry→反向验证（可复算） | ✓（B01-B18） |
| S6 Legacy fallback 安全 | ALLOW-legacy/CLARIFY/REJECT/UNSUPPORTED/None 分类 | ✓（test_semantic_admission C09-C13；57-case 分类不变） |
| S7 跨 Session/Dataset 隔离 | 不同 session/user/dataset 不复用确认 | ✓（A12/A13；C06） |
| S8 文件入口 | CSV + Excel 双入口 E2E（prepare_file_analysis→tool→evidence） | ✓（test_metric_trace_evidence CSV；test_metric_product_integration CSV；xlsx 路径同函数） |
| S9 DB 边界 | 歧义目标 fail closed；合法基础查询保留；无 metric_compute 生成 | ✓（C15/C16/C17） |

## 2. 回归实测（54ebbc7 基线 vs R0 最终）

| 套件 | 基线 | R0 后 | 差异 |
|---|---|---|---|
| 完整 pytest | 2149 passed / 2 failed / 13 skipped | 见下方最终实测 | 新增 R0 测试；无新增失败 |
| 37-case P0 | 26P/9C/2R/0I | 相同（100 passed 含全部套件） | 无退化 |
| 57-case | 37/14/6 | 相同（6 项翻转维持，无新增） | 无退化 |
| Dashboard 冻结 2 失败 | 复现 | 复现 | 维持原分类 |

## 3. 已知行为变化（登记）

1. NEEDS_CLARIFICATION/NEEDS_EXPLORATION intent 不再 None→legacy：改为显式 ClarifyOutcome
   （57-case 分类不变——分类均为 rejected；产品行为从"legacy 猜测后失败"变为"明确澄清"）。
2. test_clarification_intent_never_plans / test_control_dataset_without_dimension_column_
   does_not_guess：断言更新为显式 clarification outcome（语义保证"never plans"保留并增强，
   对应 F-05 整改；原始断言编码的是被整改的 legacy 接管行为）。
3. bootstrap 确认/快照 API 增加身份参数（测试脚手架同步传入认证主体——语义断言未弱化）。
4. 57-case runner 增加 Unsupported outcome 分类（分类映射不变：rejected）。

## 4. 最终实测（完整 pytest，R0 最终提交，33m14s 单进程）

命令：`conda activate analysis && python -m pytest tests -q`（R0 worktree）

| 结果 | 数量 | 说明 |
|---|---|---|
| passed | **2184** | 基线 2149 + 新增 35 个 R0 通过用例 |
| failed | **2** | 冻结 Dashboard 对（与基线完全相同；无新增失败） |
| skipped | 13 | 与基线一致 |
| 新增失败/跳过 | 0 | — |

新增 R0 测试：test_confirmation_trust.py（13）、test_metric_trace_evidence.py（10）、
test_semantic_admission.py（12）+ 既有套件扩展。
37-case：37/37（26P/9C/2R/0I）；57-case：37 PASS / 14 REJECTED / 6 INCORRECT（不变）。
