# OUT_OF_SCOPE_FINDINGS — V1.1 P0 实施中发现的范围外问题

按任务纪律（§15.1 / §16），以下问题登记后不顺手修复。

## 1. Trend 行级执行缺陷（F-10，基线 incorrect A11/D01/D02）

`trend` 操作对原始行逐行执行（6 个点），期望按月预聚合（3 个期）。
Blueprint 明确 P1 Temporal Correctness 处理，且应复用 MetricEngine 的 agg 原语
（Blueprint §15）。本轮未触碰 trend。

## 2. Zero-base growth 产出 inf（E06/D05）

环比增长基期为 0 时 `value_pct_change` 产出 inf 而非显式 undefined/limitation。
属 P1 时间语义范围。

## 3. Scope narrowing 不支持（MT2）

「只看dept_a的缺陷数量是多少」未把 scope 过滤加入计划（静默聚合全部行）。
已由 G3 filter 纪律部分覆盖（显式「X大于N」类过滤器），但自然语言 scope 收窄
（只看X）仍属会话语义（P2 Conversational）。

## 4. Time-field correction 不支持（MT5）

多轮会话中「不是创建时间，改用关闭时间」无法修正 exploration 的确定性时间列选择；
需要会话状态（P2）。

## 5. Snapshot 持久化边界

P0 的 SemanticSnapshot 为进程内缓存（AnalysisRuntime 会话级）；文件持久化接口
按设计留待平台 DataAsset 层（SEMANTIC_BOOTSTRAP_DESIGN.md §7）。若产品进程重启，
快照失效并重新 bootstrap（安全但非最优）。

## 6. Metric Engine 与 explore 折回的维度候选

`derive_dimension_candidates`（V1.0 exploration）产出的维度候选与 V1.1 bootstrap
维度候选是两条独立候选通道（分别服务"已有声明语义"与"无语义"入口）。P1 可考虑
统一候选通道，本轮保持两者独立以避免触碰 exploration 冻结行为。

## 7. entity_grain="__row__" 哨兵

average_of_ratios 的行粒度个体通过显式哨兵值 `__row__` 声明（数据集无个体键列时）。
已写入契约与测试；若 P1 引入稳定的行标识约定，应替换为显式列引用。
