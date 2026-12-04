# P0.5 — Semantic Bootstrap 实施报告

状态：**已完成**。12 个 Ground Truth Bootstrap 案例通过（B-01/B-02 走既有声明式桥接，其余见下）。

## 实现内容

### 新模块 `analysis_intelligence/bootstrap.py`

流水线 S1-S6：

| 阶段 | 实现 |
|---|---|
| S1 Profiling | 复用 `build_data_profile`（有界扫描；未修改该函数） |
| S2 Schema Facts | profile 列名/类型/缺失率/基数/候选键 |
| S3 Field Candidates | `derive_bootstrap_dimension_candidates`（文本/低基数→维度；unique≈行数→identifier；时间→temporal 低信任）；`derive_metric_candidates`（数值列→指标候选，count/num/amount 词根排名优先） |
| S4 Candidate Resolution | 问题词与候选列名 ASCII 匹配仅用于排序/展示；**INFERRED 优先级排序但不绑定** |
| S5 CLARIFY/CONFIRM | `render_clarification_questions` 列出候选+基数+取值样本+缺失率；`confirm_bootstrap` 用户确认 → user_confirmed 信任升级 |
| S6 Semantic Snapshot | `SemanticSnapshotStore`：键 (data_asset_id, content_hash)，命中时校验 schema_hash + bootstrap_version，跨数据集隔离 |

### 信任/来源分离

- 新增 `TrustLevel.USER_CONFIRMED`（is_trusted=True），映射 `ProvenanceKind.USER_CONFIRMED`。
- bootstrap 产出的 resolution（provider=semantic_bootstrap）桥接为 USER_CONFIRMED 契约；
  声明式 provider 保持 TRUSTED_DEFINITION。
- INFERRED 候选（trust=inferred, confidence 0）永不进入 Plan；唯一执行入口是用户显式绑定
  （user_bindings / "用 X 列" 句式）或确认后的快照语义。
- 用户显式绑定仍做存在性校验：绑定的列不存在 → CLARIFY（不猜测替代列）。

### 动态字段绑定（§6 完整过程）

- region_code 编码值：候选展示含编码样本（E/W）。
- 无意义字段名（x_17/x_18）：仅统计事实 + 样本/基数展示，等待用户指认。
- 多候选维度/指标：完整列出（不静默挑选）；别名冲突：bridge 层捕获 → CLARIFY 列出冲突双方。
- 用户不响应（B-09）：INFERRED 候选不执行，保持 CLARIFY 等待，不产出数值 plan。

### 与产品路径挂接

- `plan_with_intelligence(resolution=None, bootstrap=True)` → bootstrap 流水线；
  bootstrap=False 保持 legacy（默认关闭，产品会话层通过 `ANALYSIS_BOOTSTRAP_ENABLED` 显式开启）。
- 57-case runner 中 B06/F06（无语义上下文）从 legacy 拒绝升级为显式澄清
  （候选+样本列出）；由于无确认不执行，case 分类保持 rejected（57-case 允许的
  合法翻转登记于 P0_7 报告）。F02 因无确认同样保持 rejected 分类，细节升级为 clarify。

## 修改文件

- 新增 `analysis_intelligence/bootstrap.py`
- 修改 `analysis_intelligence/semantic_contracts.py`（TrustLevel.USER_CONFIRMED）
- 修改 `analysis_intelligence/integration.py`（bootstrap 挂接；ambiguity 优先于 legacy；
  bootstrap provider 信任映射）
- 修改 `tests/test_product_validation_benchmark.py`（无语义上下文 case 走 bootstrap 澄清）

## 新增测试

`tests/test_semantic_bootstrap.py`（14 测试）：B-03/B-04/B-05/B-06/B-07/B-09/B-10/B-11/B-08/
B-12 快照复用/快照 schema 失效/跨数据集隔离/USER_CONFIRMED 溯源/bootstrap 关闭时 legacy 不变。

## 测试结果

- test_semantic_bootstrap.py：14 passed
- 57-case：5 passed（B06/F06 细节升级，分类不变，无新回归）

## 验收对照

- [x] 候选生成/来源识别/Trust 赋值/状态转换
- [x] 冲突处理（别名冲突 CLARIFY，不静默挑选）
- [x] 用户确认 → 信任升级 → 可执行
- [x] Snapshot 复用/失效/数据集隔离
- [x] 动态字段绑定（编码值/无意义名/多候选/缺失字段）
- [x] 低可信候选拒绝执行（INFERRED 永不自动执行）
