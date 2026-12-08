# TEST_AND_REPRODUCTION_RESULTS — P1 审计测试与复现记录

## 环境

| 项 | 值 |
|---|---|
| Python | 3.10（conda env analysis） |
| 工作树 | /python/pragrams/data_analysis_agent_p1_audit（4df4a78） |
| pandas | 已安装（conda） |
| SQLite | Python 内置 sqlite3 |

## 基线复现

| 套件 | 结果 |
|---|---|
| 聚焦测试（15 文件，192 用例） | 192 passed |
| 完整 pytest（33m19s） | **2243 passed / 2 failed / 13 skipped** |
| 2 failed | 冻结 Dashboard 对（与历史基线完全一致） |
| 37-case | 37/37 |
| 57-case | 37 PASS / 14 REJECTED / 6 INCORRECT |

## 审计动态复现

### audit_dynamic.py（37 检查）

| 结果 | 数量 |
|---|---|
| PASS | 32 |
| FAIL | 5 |
| 总计 | 37 |

FAIL 详情：
1. parity.empty_in：File 空集 / SQLite 编译错误（P1-06）
2. parity.in_with_null_literal：File 匹配 NULL 行 / SQLite INVALID_TYPE 拒绝（P1-05）
3. parity.bool_true：File 允许 boolean 比较 / SQLite 类型校验拒绝（P1-07）
4. parity.bool_false：同上（P1-07）
5. sqlsafe.quoted-column：含双引号字段名编译失败（P1-08）

PASS 详情：
- semantic_hash：6/6（key-order 稳定、timezone/range-end/literal/boundary-flags 覆盖、unbound 拒绝）
- types：6/6（int-float、str-int 不兼容、date-timestamp、NaN=FLOAT、inf=FLOAT）
- AST budget：2/2（circular caught、node budget）
- parity：11/15（eq/ne/gt/in/and/or/deep/negative/large/empty-string 一致）
- SQL injection：3/3（drop/or-1-eq-1/semicolon 全部参数化、表数不变、行数不变）
- temporal：6/6（explicit/multi-clarify/leap-year/zero-non-additive/policy-in-hash/本周上周 UNSUPPORTED）
- fieldref：1/1（dataset-distinct）

### audit_dynamic2.py（10 检查）

| 结果 | 数量 |
|---|---|
| PASS | 10 |
| FAIL | 0 |
| 总计 | 10 |

PASS 详情：
- bypass.no-token / forged-token / dataset-mismatch / definition-hash-mismatch /
  metric-id-mismatch / session-reuse：全部 fail closed
- combo.temporal-allow / temporal+predicate-allow / combined-hash-present /
  temporal-drift-rejects：全部通过

### 性能基准

| 数据量 | Validator | Evaluator | 满足行数 |
|---|---|---|---|
| 1,000 | 0.2ms | 4.4ms | 317 |
| 100,000 | 0.1ms | 25.7ms | 29,685 |
| 1,000,000 | 0.2ms | 214.2ms | 299,617 |

Validator O(nodes)；Evaluator O(rows)——线性扩展，无性能瓶颈。
IN 5000 参数编译正常（where_len=15012, params=5000）。

## 与实施报告差异

| 项 | 实施报告 | 审计实测 | 差异 |
|---|---|---|---|
| 完整 pytest | 2243/2/13 | 2243/2/13 | 一致 |
| 37-case | 37/37 | 37/37 | 一致 |
| 57-case | 37/14/6 | 37/14/6 | 一致 |
| 双后端 parity | 9 组（全部通过） | 15 组扩展（11 pass/4 fail） | 审计发现 4 处不一致（见 Findings） |
| Predicate 测试 | 21 passed | 21 passed | 一致 |
| Temporal 测试 | 19 passed | 19 passed | 一致 |
