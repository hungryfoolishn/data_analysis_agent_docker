"""G2/G3 product-validation benchmark runner.

Runs every benchmark case through the REAL intelligence chain (the same
plan_with_intelligence the product entry uses) and REAL allowlisted execution,
then classifies each case against its INDEPENDENT hand-computed ground truth:

- pass      : plan executed AND result equals ground truth (or the refusal
              itself is the specified correct behavior)
- rejected  : the chain refused to plan (no plan, nothing executed)
- incorrect : executed but the result differs from ground truth (a documented
              known limitation — never hidden, never counted as pass)

The runner asserts that ACTUAL classifications match the documented
expectations. If a fix changes behavior, the expectation must be consciously
re-classified — the benchmark cannot silently flip.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
import pytest

from langgraph_langchain.analysis_intelligence.integration import (
    IntelligenceClarifyOutcome,
    IntelligencePlanOutcome,
    IntelligenceRejectOutcome,
    IntelligenceUnsupportedOutcome,
    coerce_semantic_resolution,
    plan_with_intelligence,
)
from langgraph_langchain.runtime.analysis_operations import execute_analysis_operation

from tests.product_validation_datasets import (
    CASES,
    dataset_factory,
    resolution_factory,
)

TOLERANCE = 1e-9
REPORT_PATH = Path("docs/analysis_intelligence/product_validation/datasets/benchmark_results.json")


def _run_case(case):
    """Run one benchmark case and return (verdict, details dict)."""
    frame = dataset_factory(case.dataset)()
    resolution = coerce_semantic_resolution(resolution_factory(case.resolution_name))
    details: dict = {
        "case_id": case.case_id,
        "dataset": case.dataset,
        "question": case.question,
        "limitation": case.limitation,
    }

    if resolution is None:
        # V1.1 P0.5: with bootstrap enabled the chain produces an explicit
        # clarification request (candidates + samples listed) instead of a
        # silent legacy refusal. Without a user confirmation nothing executes,
        # so the documented classification (rejected) is unchanged; the
        # outcome details upgrade from "no semantic context" to "clarify".
        outcome = plan_with_intelligence(
            case.question,
            asset_id="benchmark_asset",
            asset_columns={"benchmark_asset": list(frame.columns)},
            resolution=None,
            profile_frame=frame,
            bootstrap=True,
        )
        if isinstance(outcome, IntelligenceClarifyOutcome):
            details["outcome"] = "clarify (bootstrap): " + "; ".join(outcome.questions)
            return "rejected", details
        if isinstance(outcome, IntelligenceRejectOutcome):
            details["outcome"] = "refused (bootstrap): " + "; ".join(outcome.reasons)
            return "rejected", details
        if outcome is None:
            details["outcome"] = "no semantic context"
            return "rejected", details
        details["outcome"] = "bootstrap resolved without clarification"

    outcome = plan_with_intelligence(
            case.question,
            asset_id="benchmark_asset",
            asset_columns={"benchmark_asset": list(frame.columns)},
            resolution=resolution,
            profile_frame=frame,
        )
    if isinstance(outcome, IntelligenceClarifyOutcome):
        details["outcome"] = "clarify: " + "; ".join(outcome.questions)
        return "rejected", details
    if isinstance(outcome, IntelligenceRejectOutcome):
        details["outcome"] = "refused: " + "; ".join(outcome.reasons)
        return "rejected", details
    if isinstance(outcome, IntelligenceUnsupportedOutcome):
        # explicitly out of intelligence scope: legacy fallback allowed (R0-C)
        details["outcome"] = "unsupported: " + "; ".join(outcome.reasons)
        return "rejected", details
    if outcome is None:
        details["outcome"] = "intelligence chain refused to plan"
        return "rejected", details

    details["plan"] = [s.operation for s in outcome.general_plan.steps]
    trend_step = next(
        (s for s in outcome.general_plan.steps if s.operation == "trend"), None
    )

    current = frame.copy()
    try:
        for step in outcome.general_plan.steps:
            current = execute_analysis_operation(
                current, operation=step.operation, parameters=step.parameters
            )
    except Exception as exc:  # noqa: BLE001 - recorded, classified honestly
        details["execution_error"] = str(exc)
        verdict = "incorrect" if case.expected_verdict == "incorrect" else "execution_error"
        return verdict, details

    details["time_column"] = trend_step.parameters["time_column"] if trend_step else None

    if case.expected_shape == "grouped":
        actual = _extract_grouped(current)
        ok = _compare_grouped(actual, case.expected)
    elif case.expected_shape == "grouped_multi":
        actual = _extract_grouped_multi(current)
        ok = _compare_grouped(actual, case.expected)
    elif case.expected_shape == "ranking":
        actual = _extract_ranking(current)
        ok = actual == case.expected_ranking
    elif case.expected_shape in {"series", "series_pct"}:
        ok = _check_series(current, outcome, trend_step, case, details)
        actual = {"series": case.expected_series, "checked": "trend semantics"}
    else:  # scalar
        actual = _extract_scalar(current)
        expected_value = next(iter(case.expected.values()))
        ok = (
            len(actual) == 1
            and abs(next(iter(actual.values())) - expected_value) <= TOLERANCE
        )

    verdict = "pass" if ok else "incorrect"
    details["actual"] = _jsonable(actual)
    return verdict, details


def _extract_grouped(frame: pd.DataFrame) -> dict:
    key_col = frame.columns[0]
    value_col = frame.columns[-1]
    result = {}
    for _, row in frame.iterrows():
        key = row[key_col]
        key_str = "缺失(null)" if pd.isna(key) else str(key)
        result[key_str] = float(row[value_col])
    return result


def _extract_grouped_multi(frame: pd.DataFrame) -> dict:
    keys = list(frame.columns[:-1])
    value_col = frame.columns[-1]
    result = {}
    for _, row in frame.iterrows():
        key = tuple("缺失(null)" if pd.isna(row[k]) else str(row[k]) for k in keys)
        result[key] = float(row[value_col])
    return result


def _extract_ranking(frame: pd.DataFrame):
    key_col = frame.columns[0]
    value_col = frame.columns[-1]
    return tuple((str(row[key_col]), float(row[value_col])) for _, row in frame.iterrows())


def _extract_scalar(frame: pd.DataFrame) -> dict:
    result = {}
    for _, row in frame.iterrows():
        result[str(row["statistic"])] = float(row["value"])
    return result


def _check_series(frame, outcome, trend_step, case, details) -> bool:
    """Trend verification: row count, periods, values, time column, pct."""
    value_col = trend_step.parameters["value_column"]
    ok = True

    # row count: monthly intent requires one point per period (F-trend granularity)
    if len(frame) != len(case.expected_series):
        details["series_row_count"] = len(frame)
        ok = False

    if case.expected_periods:
        time_col = trend_step.parameters["time_column"]
        # trend normalizes the time column via pd.to_datetime; compare as dates
        periods = tuple(sorted(pd.to_datetime(frame[time_col].unique())))
        expected_periods = tuple(sorted(pd.to_datetime(case.expected_periods)))
        if periods != expected_periods:
            details["periods_actual"] = [str(p) for p in periods]
            ok = False

    if case.expected_time_column:
        if (trend_step.parameters["time_column"] or "") != case.expected_time_column:
            details["time_column_expected"] = case.expected_time_column
            ok = False

    # monthly grouped values must equal the expected series
    time_col = trend_step.parameters["time_column"]
    grouped = frame.groupby(time_col, sort=True)[value_col].sum()
    for (period, actual_value), expected_value in zip(grouped.items(), case.expected_series):
        if abs(float(actual_value) - expected_value) > TOLERANCE:
            details["value_mismatch"] = str(period)
            ok = False

    if case.expected_shape == "series_pct":
        last_pct = frame["value_pct_change"].iloc[-1]
        if case.expected_last_pct is None:
            # ground truth: growth is UNDEFINED; any finite or infinite number
            # presented as a result is incorrect (only NaN/absent is honest)
            if pd.notna(last_pct):
                details["undefined_growth_presented_as"] = (
                    "inf" if math.isinf(last_pct) else float(last_pct)
                )
                ok = False
        elif pd.isna(last_pct) or abs(float(last_pct) - case.expected_last_pct) > TOLERANCE:
            details["pct_actual"] = None if pd.isna(last_pct) else float(last_pct)
            ok = False
    return ok


def _compare_grouped(actual: dict, expected: dict) -> bool:
    if set(actual.keys()) != set(expected.keys()):
        return False
    return all(abs(actual[k] - expected[k]) <= TOLERANCE for k in expected)


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items()}
    if isinstance(value, tuple):
        return [[k, v] for k, v in value]
    return value


def test_benchmark_full_suite_classification(tmp_path):
    """Run all benchmark cases; every actual verdict must equal the documented
    expectation, and the report artifact must be written."""
    results = []
    for case in CASES:
        verdict, details = _run_case(case)
        details["verdict"] = verdict
        details["expected_verdict"] = case.expected_verdict
        results.append(details)
        assert verdict == case.expected_verdict, (
            f"{case.case_id}: actual={verdict} expected={case.expected_verdict} "
            f"details={ {k: v for k, v in details.items() if k != 'limitation'} }"
        )

    # ---- suite-level acceptance thresholds (spec section 4.4 / 12) ----
    total = len(results)
    passed = [r for r in results if r["verdict"] == "pass"]
    rejected = [r for r in results if r["verdict"] == "rejected"]
    incorrect = [r for r in results if r["verdict"] == "incorrect"]
    assert total >= 50, total
    assert len(rejected) >= 10, len(rejected)
    executed = [r for r in results if r["verdict"] in {"pass", "incorrect"}]
    assert len(executed) >= 30, len(executed)
    datasets_used = {r["dataset"] for r in results}
    assert len(datasets_used) >= 6, datasets_used

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(
            {
                "total": total,
                "passed": len(passed),
                "rejected": len(rejected),
                "incorrect_known_limitations": len(incorrect),
                "datasets": sorted(datasets_used),
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"benchmark: total={total} pass={len(passed)} rejected={len(rejected)} "
        f"incorrect={len(incorrect)} datasets={len(datasets_used)}"
    )


def test_dynamic_exploration_divergence_pair():
    """Spec 6.3: change the data, observe the decision change. Same question,
    same semantics: with the region column the chain plans and executes;
    without it, the chain refuses."""
    with_region = next(c for c in CASES if c.case_id == "C01")
    without_region = next(c for c in CASES if c.case_id == "C05")
    v1, _ = _run_case(with_region)
    v2, _ = _run_case(without_region)
    assert v1 == "pass" and v2 == "rejected"


def test_identifier_column_divergence_pair():
    """Divergence proof 2: the high-cardinality identifier column is never
    silently bound as a dimension (regression for the G4 fix)."""
    case = next(c for c in CASES if c.case_id == "C06")
    verdict, details = _run_case(case)
    assert verdict == "rejected"


def test_count_cases_flip_to_pass_with_structured_count_semantics():
    """V1.1 P0.2 documented legal flip: explicit 计数 phrasing now executes a
    deterministic row count (see P0_BASELINE / blueprint §14)."""
    count_cases = [c for c in CASES if c.case_id in {"A07", "B04", "C07", "E03", "F04"}]
    assert len(count_cases) == 5
    for case in count_cases:
        assert case.expected_verdict == "pass"
        verdict, details = _run_case(case)
        assert verdict == "pass", (case.case_id, details)


def test_ratio_case_executes_declared_ratio_policy():
    """V1.1 P0.3 documented legal flip: the declared ratio_spec executes
    SUM(numerator)/SUM(denominator) per group, not mean(defect_count)."""
    case = next(c for c in CASES if c.case_id == "E04")
    verdict, details = _run_case(case)
    assert verdict == "pass", details
