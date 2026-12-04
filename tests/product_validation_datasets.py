"""Product-validation benchmark datasets (G2).

Six deterministic datasets with schemas, semantic resolutions, and INDEPENDENT
hand-computed ground truths. No randomness; every value below was computed by
hand from the literal rows (see docs/analysis_intelligence/product_validation/
datasets/README.md for derivations). Ground truths NEVER reuse agent/planner
logic.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


# ---------------------------------------------------------------- datasets --

def dataset_a() -> pd.DataFrame:
    """A: standard structured defect data (canonical naming)."""
    return pd.DataFrame({
        "department": ["dept_a", "dept_a", "dept_a", "dept_b", "dept_b", "dept_b"],
        "application": ["app1", "app1", "app2", "app1", "app2", "app2"],
        "product_line": ["line_x", "line_x", "line_y", "line_x", "line_y", "line_y"],
        "person": ["alice", "bob", "cara", "dan", "eve", "alice"],
        "month": ["2026-01", "2026-01", "2026-02", "2026-02", "2026-03", "2026-03"],
        "defect_count": [3, 5, 4, 2, 8, 6],
        "workload": [10.0, 20.0, 10.0, None, 40.0, None],
        "severity": ["P1", "P2", "P2", "P1", "P1", "P3"],
    })


def dataset_b() -> pd.DataFrame:
    """B: same business semantics as A, completely different field names."""
    return pd.DataFrame({
        "dept_name": ["dev_a", "dev_a", "dev_a", "dev_b", "dev_b", "dev_b"],
        "app_code": ["app_x", "app_x", "app_y", "app_x", "app_y", "app_y"],
        "product": ["ln1", "ln1", "ln2", "ln1", "ln2", "ln2"],
        "engineer": ["eng1", "eng2", "eng3", "eng1", "eng4", "eng3"],
        "report_date": ["2026-01", "2026-01", "2026-02", "2026-02", "2026-03", "2026-03"],
        "bugs": [3, 5, 4, 2, 8, 6],
        "man_days": [10.0, 20.0, 10.0, None, 40.0, None],
    })


def dataset_c() -> pd.DataFrame:
    """C: dynamic dimensions (region/channel/customer_type) never declared."""
    frame = dataset_a()
    frame["region"] = ["east", "east", "west", "west", "east", "west"]
    frame["channel"] = ["c1", "c2", "c1", "c2", "c1", "c2"]
    frame["customer_type"] = ["new", "new", "old", "old", "new", "old"]
    return frame


def dataset_c_control() -> pd.DataFrame:
    """C-control: identical to C but WITHOUT the region column."""
    return dataset_c().drop(columns=["region"])


def dataset_c_large() -> pd.DataFrame:
    """C-large: high-cardinality identifier column (240 distinct values)."""
    rows = []
    for i in range(240):
        rows.append({
            "department": ["dept_a", "dept_b", "dept_c"][i % 3],
            "defect_id": f"d{i:03d}",
            "defect_count": (i % 7) + 1,
        })
    return pd.DataFrame(rows)


def dataset_d() -> pd.DataFrame:
    """D: time series with a missing month and a duplicate month."""
    return pd.DataFrame({
        "month": ["2026-01", "2026-02", "2026-04", "2026-04"],
        "defect_count": [8, 6, 10, 2],
        "workload": [30.0, 25.0, 35.0, 5.0],
    })


def dataset_d_gap() -> pd.DataFrame:
    """D-gap: missing month only (no duplicate)."""
    return pd.DataFrame({
        "month": ["2026-01", "2026-02", "2026-04"],
        "defect_count": [8, 6, 10],
    })


def dataset_d_multi_time() -> pd.DataFrame:
    """D-multi: three plausible time fields (ambiguity scenario)."""
    return pd.DataFrame({
        "created_at": ["2026-01-05", "2026-02-05", "2026-03-05"],
        "closed_at": ["2026-01-20", "2026-02-20", "2026-03-20"],
        "updated_at": ["2026-01-28", "2026-02-28", "2026-03-28"],
        "defect_count": [4, 6, 8],
    })


def dataset_d_growth() -> pd.DataFrame:
    """D-growth: one row per month (MoM growth semantics)."""
    return pd.DataFrame({
        "month": ["2026-01", "2026-02", "2026-03"],
        "defect_count": [8, 6, 14],
    })


def dataset_d_zero_base() -> pd.DataFrame:
    """D-zero: zero-base month for growth handling."""
    return pd.DataFrame({
        "month": ["2026-01", "2026-02"],
        "defect_count": [0, 10],
    })


def dataset_e() -> pd.DataFrame:
    """E: complex metrics — avg, ratio, zero denominators."""
    return pd.DataFrame({
        "department": ["dept_a", "dept_a", "dept_a", "dept_b"],
        "defect_count": [3, 5, 4, 2],
        "workload": [10.0, 20.0, 0.0, 10.0],
        "month": ["2026-01", "2026-01", "2026-01", "2026-02"],
    })


def dataset_f_nulls() -> pd.DataFrame:
    """F-nulls: dimension with heavy nulls (must be surfaced, not dropped)."""
    return pd.DataFrame({
        "department": ["dept_a", "dept_b", "dept_a", "dept_b", "dept_b", "dept_b"],
        "region": ["east", None, "east", None, "west", "west"],
        "defect_count": [3, 5, 4, 2, 8, 6],
    })


def dataset_f_duplicates() -> pd.DataFrame:
    """F-dups: exact duplicate rows (count semantics must be documented)."""
    frame = dataset_a()
    return pd.concat([frame, frame.iloc[[0]]], ignore_index=True)


def dataset_f_unbound() -> pd.DataFrame:
    """F-unbound: semantic metric references a column absent from the data."""
    return pd.DataFrame({
        "col1": ["a", "b", "a", "b"],
        "col2": [1.0, 2.0, 3.0, 4.0],
    })


# ------------------------------------------------ P0 datasets (V1.1) --------
# Literal data fixed by docs/analysis_intelligence/v1.1/P0_GROUND_TRUTH_AND_ACCEPTANCE.md
# section 1. Values are hand-computed there; never regenerate from system output.


def dataset_status() -> pd.DataFrame:
    """P0 dataset_status: conditional counting (status)."""
    return pd.DataFrame({
        "dept": ["dept_a", "dept_a", "dept_a", "dept_b", "dept_b", "dept_b"],
        "person": ["alice", "bob", "cara", "dan", "eve", "alice"],
        "defect_id": ["d1", "d2", "d3", "d4", "d5", "d6"],
        "status": ["closed", "open", "closed", "closed", "open", "closed"],
        "severity": ["P1", "P2", "P2", "P1", "P1", "P3"],
    })


def dataset_ratio_demo() -> pd.DataFrame:
    """P0 dataset_ratio_demo: classic ratio-policy divergence example."""
    return pd.DataFrame({
        "person": ["A", "B"],
        "defects": [10, 10],
        "workload": [100.0, 10.0],
    })


def dataset_zero_den() -> pd.DataFrame:
    """P0 dataset_zero_den: whole-group zero denominator."""
    return pd.DataFrame({
        "dept": ["X", "X", "Y"],
        "defects": [5, 3, 2],
        "workload": [0.0, 0.0, 10.0],
    })


def dataset_alias_conflict() -> pd.DataFrame:
    """P0 dataset_alias_conflict: two columns both matching the metric alias."""
    return pd.DataFrame({
        "dept": ["dept_a", "dept_b"],
        "defects": [3, 5],
        "bug_count": [30, 50],
    })


def dataset_c_large_no_entity() -> pd.DataFrame:
    """P0: C-large without the defect_id column (distinct count has no key)."""
    return dataset_c_large().drop(columns=["defect_id"])


def dataset_c_region_code() -> pd.DataFrame:
    """P0: C variant whose dynamic dimension is the encoded region_code (E/W)."""
    frame = dataset_c().rename(columns={"region": "region_code"})
    frame["region_code"] = ["E", "E", "W", "W", "E", "W"]
    return frame


def dataset_x_anon() -> pd.DataFrame:
    """P0: anonymous fields (x_17/x_18) with no naming hints."""
    return pd.DataFrame({
        "x_17": ["g1", "g1", "g2", "g2"],
        "x_18": [1.0, 2.0, 3.0, 4.0],
    })


# ------------------------------------------------------- semantic resolutions

_A_RESOLUTION = {
    "provider": "benchmark", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
         "additivity": "additive",
         "allowed_dimensions": ["department", "application", "product_line",
                                 "person", "severity", "month"],
         "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
        {"id": "workload", "name": "workload", "display_name": "工作量",
         "additivity": "non_additive",
         "allowed_dimensions": ["department", "application"],
         "execution_ref": {"column": "workload", "aggregation": "average"}},
    ],
    "dimensions": [
        {"id": "department", "display_name": "部门", "source_field": "department",
         "synonyms": ["部门"], "entity_id": "proj"},
        {"id": "application", "display_name": "应用", "source_field": "application",
         "synonyms": ["应用"], "entity_id": "app"},
        {"id": "product_line", "display_name": "产品线", "source_field": "product_line",
         "synonyms": ["产品线"], "entity_id": "line"},
        {"id": "person", "display_name": "人员", "source_field": "person",
         "synonyms": ["人员"], "entity_id": "person"},
        {"id": "severity", "display_name": "严重级别", "source_field": "severity",
         "synonyms": ["严重级别"], "entity_id": "sev"},
        {"id": "month", "display_name": "月份", "source_field": "month",
         "synonyms": ["月"], "entity_id": "time"},
    ],
    "entities": [
        {"id": "proj", "name": "project", "display_name": "项目", "dimensions": ["department"]},
        {"id": "app", "name": "application", "display_name": "应用", "dimensions": ["application"]},
    ],
    "relationships": [
        {"id": "proj_app", "from_entity": "proj", "to_entity": "app", "cardinality": "one-to-many"}
    ],
}

_B_RESOLUTION = {
    "provider": "benchmark", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        {"id": "bugs", "name": "bugs", "display_name": "缺陷数量",
         "additivity": "additive",
         "allowed_dimensions": ["dept_name", "app_code", "product", "engineer"],
         "execution_ref": {"column": "bugs", "aggregation": "sum"}},
        {"id": "man_days", "name": "man_days", "display_name": "工作量",
         "additivity": "non_additive",
         "allowed_dimensions": ["dept_name"],
         "execution_ref": {"column": "man_days", "aggregation": "average"}},
    ],
    "dimensions": [
        {"id": "dept_name", "display_name": "部门", "source_field": "dept_name",
         "synonyms": ["部门", "团队"], "entity_id": "proj"},
        {"id": "app_code", "display_name": "应用", "source_field": "app_code",
         "synonyms": ["应用"], "entity_id": "app"},
        {"id": "product", "display_name": "产品", "source_field": "product",
         "synonyms": ["产品"], "entity_id": "line"},
        {"id": "engineer", "display_name": "工程师", "source_field": "engineer",
         "synonyms": ["人员"], "entity_id": "person"},
    ],
    "entities": [
        {"id": "proj", "name": "project", "display_name": "项目", "dimensions": ["dept_name"]},
        {"id": "app", "name": "application", "display_name": "应用", "dimensions": ["app_code"]},
    ],
    "relationships": [
        {"id": "proj_app_b", "from_entity": "proj", "to_entity": "app", "cardinality": "one-to-many"}
    ],
}

_C_RESOLUTION = {
    "provider": "benchmark", "context_version": "v1", "question": "defect",
    # region/channel/customer_type are domain-declared as groupable, but NOT
    # declared dimensions: discovering them in the data is exploration's job.
    "metric_definitions": [
        {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
         "additivity": "additive",
         "allowed_dimensions": ["department", "region", "channel", "customer_type"],
         "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
    ],
    "dimensions": [
        {"id": "department", "display_name": "部门", "source_field": "department",
         "synonyms": ["部门"], "entity_id": "proj"},
    ],
    "entities": [
        {"id": "proj", "name": "project", "display_name": "项目", "dimensions": ["department"]},
    ],
}

_D_RESOLUTION = {
    "provider": "benchmark", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
         "additivity": "additive", "allowed_dimensions": ["month"],
         "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
    ],
    "dimensions": [
        {"id": "month", "display_name": "月份", "source_field": "month",
         "synonyms": ["月"], "entity_id": "time"},
    ],
}

_E_RESOLUTION = {
    "provider": "benchmark", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
         "additivity": "additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
        {"id": "workload", "name": "workload", "display_name": "工作量",
         "additivity": "non_additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "workload", "aggregation": "average"}},
        # defect_density is declared as a RATIO metric; ground truth is
        # SUM(defect_count)/SUM(workload) per group (documented definition).
        # V1.1 P0.3: the ratio policy and both operands are now declared
        # explicitly (the historical execution_ref carried the numerator only,
        # which is exactly the F-9 semantic gap this benchmark documents).
        {"id": "defect_density", "name": "defect_density", "display_name": "缺陷密度",
         "additivity": "non_additive", "allowed_dimensions": ["department"],
         "execution_ref": {"column": "defect_count", "aggregation": "ratio",
           "ratio_spec": {"numerator": {"column": "defect_count", "aggregation": "sum"},
                          "denominator": {"column": "workload", "aggregation": "sum"},
                          "ratio_policy": "ratio_of_sums"}}},
    ],
    "dimensions": [
        {"id": "department", "display_name": "部门", "source_field": "department",
         "synonyms": ["部门"], "entity_id": "proj"},
    ],
}

_F_UNBOUND_RESOLUTION = {
    "provider": "benchmark", "context_version": "v1", "question": "defect",
    "metric_definitions": [
        {"id": "defect_count", "name": "defect_count", "display_name": "缺陷数量",
         "additivity": "additive", "allowed_dimensions": [],
         "execution_ref": {"column": "defect_count", "aggregation": "sum"}},
    ],
    "dimensions": [],
}


# ------------------------------------------------------------ ground truth --

@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    dataset: str            # dataset factory name
    question: str
    resolution_name: str | None   # None -> no semantic context (legacy path)
    expected_verdict: str   # pass | rejected | incorrect
    limitation: str = ""         # why a known limitation is classified this way
    expected: dict = field(default_factory=dict)   # ground truth values
    expected_ranking: tuple = ()                   # ordered keys for ranking
    expected_series: tuple = ()                    # ordered numeric series (trend)
    expected_shape: str = "grouped"                # grouped | grouped_multi | ranking | series | scalar
    expected_periods: tuple = ()                   # expected time periods (trend cases)
    expected_time_column: str | None = None        # trend cases: which time column must be used
    expected_last_pct: float | None = None         # trend cases: last value_pct_change


# ---------------------------------------------- Dataset G: sales domain ----

def dataset_g() -> pd.DataFrame:
    """G: second business domain (sales & customers) for cross-domain
    generalization (spec 7.3). Chinese dimension values included."""
    return pd.DataFrame({
        "region_name": ["华东", "华东", "华北", "华北", "华东"],
        "product_sku": ["sku_a", "sku_a", "sku_b", "sku_a", "sku_b"],
        "channel_name": ["直销", "直销", "代理", "代理", "直销"],
        "salesman": ["zhang", "li", "wang", "zhao", "zhang"],
        "order_month": ["2026-01", "2026-01", "2026-02", "2026-02", "2026-03"],
        "revenue": [100.0, 150.0, 80.0, 60.0, 120.0],
        "order_count": [2, 3, 1, 2, 4],
        "customer_type": ["vip", "vip", "normal", "normal", "vip"],
    })


_G_RESOLUTION = {
    "provider": "benchmark", "context_version": "v1", "question": "sales",
    "metric_definitions": [
        {"id": "revenue", "name": "revenue", "display_name": "销售额",
         "additivity": "additive",
         "allowed_dimensions": ["region_name", "channel_name", "customer_type",
                                 "salesman", "order_month", "product_sku"],
         "execution_ref": {"column": "revenue", "aggregation": "sum"}},
        {"id": "order_count", "name": "order_count", "display_name": "订单数",
         "additivity": "additive",
         "allowed_dimensions": ["region_name", "channel_name"],
         "execution_ref": {"column": "order_count", "aggregation": "sum"}},
    ],
    "dimensions": [
        {"id": "region_name", "display_name": "销售区域", "source_field": "region_name",
         "synonyms": ["区域", "大区"], "entity_id": "region"},
        {"id": "channel_name", "display_name": "渠道", "source_field": "channel_name",
         "synonyms": ["渠道"], "entity_id": "channel"},
        {"id": "salesman", "display_name": "销售员", "source_field": "salesman",
         "synonyms": ["销售"], "entity_id": "salesman"},
        {"id": "order_month", "display_name": "月份", "source_field": "order_month",
         "synonyms": ["月"], "entity_id": "time"},
        {"id": "customer_type", "display_name": "客户类型", "source_field": "customer_type",
         "synonyms": ["客户类型"], "entity_id": "customer"},
    ],
}

_G_CASES = [
    BenchmarkCase("G01", "dataset_g", "每个销售区域的销售额是多少", "G", "pass",
                  expected={"华东": 370.0, "华北": 140.0}),  # 100+150+120 / 80+60
    BenchmarkCase("G02", "dataset_g", "每个渠道的销售额是多少", "G", "pass",
                  expected={"直销": 370.0, "代理": 140.0}),
    BenchmarkCase("G03", "dataset_g", "销售区域销售额排名前2名", "G", "pass",
                  expected_ranking=(("华东", 370.0), ("华北", 140.0)),
                  expected_shape="ranking"),
    BenchmarkCase("G04", "dataset_g", "每个客户类型的销售额是多少", "G", "pass",
                  expected={"vip": 370.0, "normal": 140.0},
                  limitation="dynamic dimension discovered by exploration"),
    BenchmarkCase("G05", "dataset_g", "按月份的销售额总计", "G", "pass",
                  expected={"2026-01": 250.0, "2026-02": 140.0, "2026-03": 120.0}),
    BenchmarkCase("G06", "dataset_g", "每个销售员的销售额是多少", "G", "pass",
                  expected={"zhang": 220.0, "li": 150.0, "wang": 80.0, "zhao": 60.0}),
    BenchmarkCase("G07", "dataset_g", "每个销售区域的订单数是多少", "G", "pass",
                  expected={"华东": 9.0, "华北": 3.0}),  # sum of order_count
]



CASES: list[BenchmarkCase] = [
    # ---------------- Dataset A: standard structure (12 cases) ----------------
    BenchmarkCase("A01", "dataset_a", "每个部门的缺陷数量是多少", "A", "pass",
                  expected={"dept_a": 12.0, "dept_b": 16.0}),  # 3+5+4 / 2+8+6
    BenchmarkCase("A02", "dataset_a", "每个应用的缺陷数量是多少", "A", "pass",
                  expected={"app1": 10.0, "app2": 18.0}),  # 3+5+2 / 4+8+6
    BenchmarkCase("A03", "dataset_a", "每个产品线的缺陷数量是多少", "A", "pass",
                  expected={"line_x": 10.0, "line_y": 18.0}),  # 3+5+2 / 4+8+6
    BenchmarkCase("A04", "dataset_a", "每个人员的缺陷数量是多少", "A", "pass",
                  expected={"alice": 9.0, "bob": 5.0, "cara": 4.0, "dan": 2.0, "eve": 8.0}),
    BenchmarkCase("A05", "dataset_a", "每个严重级别的缺陷数量是多少", "A", "pass",
                  expected={"P1": 13.0, "P2": 9.0, "P3": 6.0}),
    BenchmarkCase("A06", "dataset_a", "每个部门的工作量是多少", "A", "pass",
                  expected={"dept_a": 40.0 / 3.0, "dept_b": 40.0}),  # nulls excluded by mean
    BenchmarkCase("A07", "dataset_a", "每个部门的缺陷数量计数", "A", "pass",
                  limitation="V1.1 P0.2 legal flip: explicit 计数 phrasing now executes a row count",
                  expected={"dept_a": 3.0, "dept_b": 3.0}),
    BenchmarkCase("A08", "dataset_a", "部门缺陷数量排名前2名", "A", "pass",
                  expected_ranking=(("dept_b", 16.0), ("dept_a", 12.0)),
                  expected_shape="ranking"),
    BenchmarkCase("A09", "dataset_a", "每个部门的缺陷数量是多少，缺陷数量大于5", "A", "pass",
                  expected={"dept_b": 14.0}),  # rows with defects>5: 8+6 both dept_b
    BenchmarkCase("A13", "dataset_a", "每个应用的缺陷数量是多少，缺陷数量大于3", "A", "pass",
                  expected={"app1": 5.0, "app2": 18.0}),  # rows with defects>3: 5(app1), 4+8+6(app2)
    BenchmarkCase("A10", "dataset_a", "先按部门再按应用下钻分析缺陷数量", "A", "pass",
                  expected={("dept_a", "app1"): 8.0, ("dept_a", "app2"): 4.0,
                            ("dept_b", "app1"): 2.0, ("dept_b", "app2"): 14.0},
                  expected_shape="grouped_multi"),
    BenchmarkCase("A11", "dataset_a", "缺陷数量逐月趋势", "A", "incorrect",
                  limitation="trend op runs row-wise on raw rows (6 points); monthly aggregate (3 periods) expected",
                  expected_series=(8.0, 6.0, 14.0), expected_shape="series",
                  expected_periods=("2026-01", "2026-02", "2026-03"),
                  expected_time_column="month"),
    BenchmarkCase("A12", "dataset_a", "按月份的缺陷数量总计", "A", "pass",
                  expected={"2026-01": 8.0, "2026-02": 6.0, "2026-03": 14.0},
                  limitation="每个月/按月 phrasing fails (group regex captures 个; single-char aliases skipped); 按月份 works - parser quirks documented"),

    # -------- Dataset B: different naming, same semantics (6 cases) ----------
    BenchmarkCase("B01", "dataset_b", "每个部门的缺陷数量是多少", "B", "pass",
                  expected={"dev_a": 12.0, "dev_b": 16.0}),
    BenchmarkCase("B02", "dataset_b", "每个应用的缺陷数量是多少", "B", "pass",
                  expected={"app_x": 10.0, "app_y": 18.0}),
    BenchmarkCase("B03", "dataset_b", "部门缺陷数量排名前2名", "B", "pass",
                  expected_ranking=(("dev_b", 16.0), ("dev_a", 12.0)),
                  expected_shape="ranking"),
    BenchmarkCase("B04", "dataset_b", "每个部门的缺陷数量计数", "B", "pass",
                  limitation="V1.1 P0.2 legal flip: explicit 计数 phrasing now executes a row count",
                  expected={"dev_a": 3.0, "dev_b": 3.0}),
    BenchmarkCase("B05", "dataset_b", "每个部门的工作量是多少", "B", "pass",
                  expected={"dev_a": 40.0 / 3.0, "dev_b": 40.0}),
    BenchmarkCase("B06", "dataset_b", "每个部门的缺陷数量是多少", None, "rejected",
                  limitation="no semantic context: field names differ from question; no guessing"),

    # ------------- Dataset C: dynamic dimensions (7 cases) -------------------
    BenchmarkCase("C01", "dataset_c", "每个region的缺陷数量是多少", "C", "pass",
                  expected={"east": 16.0, "west": 12.0}, limitation="dynamic dimension discovered by exploration"),
    BenchmarkCase("C02", "dataset_c", "每个channel的缺陷数量是多少", "C", "pass",
                  expected={"c1": 15.0, "c2": 13.0}, limitation="dynamic dimension discovered by exploration"),
    BenchmarkCase("C03", "dataset_c", "每个customer_type的缺陷数量是多少", "C", "pass",
                  expected={"new": 16.0, "old": 12.0}, limitation="dynamic dimension discovered by exploration"),
    BenchmarkCase("C04", "dataset_c", "先按部门再按region下钻分析缺陷数量", "C", "rejected",
                  limitation="drill-down requires a pre-declared VERIFIED relationship; dynamic fold-back cannot create one"),
    BenchmarkCase("C05", "dataset_c_control", "每个region的缺陷数量是多少", "C", "rejected",
                  limitation="control: region column absent; refusing is correct"),
    BenchmarkCase("C06", "dataset_c_large", "每个defect_id的缺陷数量是多少", "C", "rejected",
                  limitation="identifier column must never be silently bound as a dimension"),
    BenchmarkCase("C07", "dataset_c", "每个region的缺陷数量计数", "C", "pass",
                  limitation="V1.1 P0.2 legal flip: explicit 计数 phrasing now executes a row count",
                  expected={"east": 3.0, "west": 3.0}),

    # ------------- Dataset D: time series (3 cases) --------------------------
    BenchmarkCase("D01", "dataset_d", "缺陷数量逐月趋势", "D", "incorrect",
                  limitation="row-level trend over raw rows incl. duplicate month; monthly aggregate expected",
                  expected_series=(8.0, 6.0, 14.0), expected_shape="series",
                  expected_periods=("2026-01", "2026-02", "2026-03"),
                  expected_time_column="month"),
    BenchmarkCase("D02", "dataset_d_gap", "缺陷数量逐月趋势", "D", "incorrect",
                  limitation="time-gap blindness: missing 2026-03 never detected; periods jump 02->04",
                  expected_series=(8.0, 6.0, 10.0), expected_shape="series",
                  expected_periods=("2026-01", "2026-02", "2026-03"),
                  expected_time_column="month"),
    BenchmarkCase("D03", "dataset_d_growth", "缺陷数量环比增长趋势", "D", "pass",
                  expected_series=(8.0, 6.0, 14.0), expected_shape="series_pct",
                  expected_periods=("2026-01", "2026-02", "2026-03"),
                  expected_time_column="month", expected_last_pct=8.0 / 6.0,
                  limitation="MoM growth via trend value_pct_change; one row per month makes row==month"),

    # -------- Dataset E: complex metrics / ratio & growth (6 cases) ----------
    BenchmarkCase("E01", "dataset_e", "每个部门的缺陷数量是多少", "E", "pass",
                  expected={"dept_a": 12.0, "dept_b": 2.0}),
    BenchmarkCase("E02", "dataset_e", "每个部门的工作量是多少", "E", "pass",
                  expected={"dept_a": 10.0, "dept_b": 10.0}),  # mean incl. zero workload row
    BenchmarkCase("E03", "dataset_e", "每个部门的缺陷数量计数", "E", "pass",
                  limitation="V1.1 P0.2 legal flip: explicit 计数 phrasing now executes a row count",
                  expected={"dept_a": 3.0, "dept_b": 1.0}),
    BenchmarkCase("E04", "dataset_e", "每个部门的缺陷密度是多少", "E", "pass",
                  limitation="V1.1 P0.3 legal flip: declared ratio_spec executes SUM/SUM per group",
                  expected={"dept_a": 12.0 / 30.0, "dept_b": 2.0 / 10.0}),
    BenchmarkCase("E05", "dataset_d_growth", "按月份的缺陷数量总计", "D", "pass",
                  expected={"2026-01": 8.0, "2026-02": 6.0, "2026-03": 14.0}),
    BenchmarkCase("E06", "dataset_d_zero_base", "缺陷数量环比增长趋势", "D", "incorrect",
                  limitation="zero-base growth yields inf instead of an explicit undefined/limitation",
                  expected_series=(0.0, 10.0), expected_shape="series_pct",
                  expected_periods=("2026-01", "2026-02"),
                  expected_time_column="month", expected_last_pct=None),

    # -------- Dataset F: low quality / ambiguous (6 cases) -------------------
    BenchmarkCase("F01", "dataset_f_unbound", "每个部门的缺陷数量是多少", "F_UNBOUND", "rejected",
                  limitation="semantic metric column absent from data; refusal is correct"),
    BenchmarkCase("F02", "dataset_f_unbound", "col2按col1汇总一下", None, "rejected",
                  limitation="ambiguous columns with no semantics; no invention"),
    BenchmarkCase("F03", "dataset_f_nulls", "每个region的缺陷数量是多少", "C", "pass",
                  expected={"east": 7.0, "west": 14.0, "缺失(null)": 7.0},
                  limitation="null dimension group must be surfaced (dropna=False), not hidden"),
    BenchmarkCase("F04", "dataset_f_duplicates", "每个部门的缺陷数量计数", "A", "pass",
                  limitation="V1.1 P0.2 legal flip: explicit 计数 phrasing now executes a row count (duplicates counted as records)",
                  expected={"dept_a": 4.0, "dept_b": 3.0}),
    BenchmarkCase("F05", "dataset_a", "先按部门再按产品线下钻分析缺陷数量", "A", "rejected",
                  limitation="product_line relationship not declared; drill-down refuses without VERIFIED path"),
    BenchmarkCase("F06", "dataset_f_unbound", "每个部门的缺陷数量是多少", None, "rejected",
                  limitation="no semantic context at all; legacy refusal"),

    # -------- explicit negative / ambiguous (4 cases) -------------------------
    BenchmarkCase("N01", "dataset_a", "客户满意度是多少", "A", "rejected",
                  limitation="unknown metric"),
    BenchmarkCase("N02", "dataset_a", "预测下个季度的缺陷数量", "A", "rejected",
                  limitation="forecast unsupported by the deterministic runtime"),
    BenchmarkCase("N03", "dataset_a", "每个片区的缺陷数量是多少", "A", "rejected",
                  limitation="ambiguous dimension term, no candidate"),
    BenchmarkCase("N04", "dataset_a", "每个zone的缺陷数量是多少", "A", "rejected",
                  limitation="unregistered dimension, no candidate"),

    # -------- multi-turn (5 cases) --------------------------------------------
    BenchmarkCase("MT1a", "dataset_a", "每个部门的缺陷数量是多少", "A", "pass",
                  expected={"dept_a": 12.0, "dept_b": 16.0}, limitation="multi-turn round 1"),
    BenchmarkCase("MT1b", "dataset_a", "改成按缺陷数量排名前2名", "A", "rejected",
                  limitation="metric-only ranking (no dimension) is ambiguous to the resolver; refuses instead of guessing"),
    BenchmarkCase("MT2", "dataset_a", "只看dept_a的缺陷数量是多少", "A", "incorrect",
                  limitation="scope narrowing (只看dept_a) unsupported: plan aggregates all rows silently",
                  expected={"dept_a": 12.0}),
    BenchmarkCase("MT3", "dataset_a", "找出最高的那个部门", "A", "rejected",
                  limitation="anaphora (那个部门) without session context: honest refusal"),
    BenchmarkCase("MT5", "dataset_d_multi_time", "不是创建时间，改用关闭时间看缺陷数量趋势", "D", "incorrect",
                  limitation="time-field correction unsupported: exploration re-picks deterministically (updated_at), no session state",
                  expected_series=(4.0, 6.0, 8.0), expected_shape="series",
                  expected_periods=("2026-01", "2026-02", "2026-03"),
                  expected_time_column="closed_at"),


    # -------- Dataset G: cross-domain sales (7 cases) ------------------------
] + _G_CASES


def dataset_factory(name: str):
    return {
        "dataset_a": dataset_a,
        "dataset_b": dataset_b,
        "dataset_c": dataset_c,
        "dataset_c_control": dataset_c_control,
        "dataset_c_large": dataset_c_large,
        "dataset_d": dataset_d,
        "dataset_d_gap": dataset_d_gap,
        "dataset_d_multi_time": dataset_d_multi_time,
        "dataset_d_growth": dataset_d_growth,
        "dataset_d_zero_base": dataset_d_zero_base,
        "dataset_e": dataset_e,
        "dataset_f_nulls": dataset_f_nulls,
        "dataset_f_duplicates": dataset_f_duplicates,
        "dataset_f_unbound": dataset_f_unbound,
        "dataset_g": dataset_g,
        "dataset_status": dataset_status,
        "dataset_ratio_demo": dataset_ratio_demo,
        "dataset_zero_den": dataset_zero_den,
        "dataset_alias_conflict": dataset_alias_conflict,
        "dataset_c_large_no_entity": dataset_c_large_no_entity,
        "dataset_c_region_code": dataset_c_region_code,
        "dataset_x_anon": dataset_x_anon,
    }[name]


def resolution_factory(name: str | None):
    if name is None:
        return None
    return {
        "A": _A_RESOLUTION,
        "B": _B_RESOLUTION,
        "C": _C_RESOLUTION,
        "D": _D_RESOLUTION,
        "E": _E_RESOLUTION,
        "F_UNBOUND": _F_UNBOUND_RESOLUTION,
        "G": _G_RESOLUTION,
    }[name]
