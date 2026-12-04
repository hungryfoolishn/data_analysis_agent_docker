"""Deterministic dataframe analysis operations for structured plans."""

from __future__ import annotations

from typing import Any, Mapping

import json

import numpy as np
import pandas as pd

from langgraph_langchain.runtime.macro.models import MacroTimeSemantics
from langgraph_langchain.runtime.macro.transforms import MacroTransformError, apply_macro_transform

from .general_planner import PLAN_OPERATIONS
from .planner_models import GENERATOR_VERSION, PROFILE_VERSION


class AnalysisOperationError(ValueError):
    """Raised when an allowlisted analysis operation cannot be executed."""


def _require_columns(frame: pd.DataFrame, *names: str | None) -> None:
    for name in names:
        if name and name not in frame.columns:
            raise AnalysisOperationError(f"Unknown column: {name}")


def _numeric(frame: pd.DataFrame, column: str) -> pd.Series:
    return pd.to_numeric(frame[column], errors="coerce")


def _inspect(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    return frame.head(int(parameters.get("rows", 20))).copy()


def _summarize(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    numeric = frame.select_dtypes(include=["number"])
    records: list[dict[str, Any]] = [
        {"statistic": "row_count", "value": float(len(frame))},
        {"statistic": "column_count", "value": float(len(frame.columns))},
    ]
    for column in numeric.columns:
        series = pd.to_numeric(frame[column], errors="coerce").dropna()
        if series.empty:
            continue
        records.extend(
            [
                {"statistic": f"{column}_sum", "value": float(series.sum())},
                {"statistic": f"{column}_mean", "value": float(series.mean())},
                {"statistic": f"{column}_min", "value": float(series.min())},
                {"statistic": f"{column}_max", "value": float(series.max())},
            ]
        )
    return pd.DataFrame(records)


def _select_columns(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    columns = parameters.get("columns")
    if not isinstance(columns, list) or not columns:
        raise AnalysisOperationError("columns must be a non-empty list")
    _require_columns(frame, *columns)
    return frame.loc[:, columns].copy()


def _filter(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    _require_columns(frame, parameters.get("column"))
    column = parameters["column"]
    operator = parameters.get("operator", "eq")
    value = parameters.get("value")
    series = frame[column]
    if operator == "eq":
        mask = series.isna() if value is None else series.eq(value)
    elif operator == "ne":
        mask = series.ne(value)
    elif operator == "gt":
        mask = _numeric(frame, column) > pd.to_numeric(value, errors="coerce")
    elif operator == "gte":
        mask = _numeric(frame, column) >= pd.to_numeric(value, errors="coerce")
    elif operator == "lt":
        mask = _numeric(frame, column) < pd.to_numeric(value, errors="coerce")
    elif operator == "lte":
        mask = _numeric(frame, column) <= pd.to_numeric(value, errors="coerce")
    elif operator == "in":
        values = value if isinstance(value, list) else [value]
        mask = series.isin(values)
    else:
        raise AnalysisOperationError(f"Unsupported filter operator: {operator}")
    return frame.loc[mask.fillna(False)].copy()


_COUNT_KINDS = ("row", "non_null", "distinct", "conditional_row")


def _conditional_subset(frame: pd.DataFrame, condition: Mapping[str, Any]) -> pd.DataFrame:
    """Apply the restricted conditional-count predicate via the filter semantics."""
    return _filter(
        frame,
        {
            "column": condition["column"],
            "operator": condition["op"],
            "value": condition.get("value"),
        },
    )


def _count_value(
    frame: pd.DataFrame,
    metric: str | None,
    count_kind: str,
    condition: Mapping[str, Any] | None,
) -> float:
    """Deterministic count semantics (V1.1 P0.2). No silent degradation."""
    if count_kind == "row":
        return float(len(frame))
    if count_kind == "non_null":
        return float(frame[metric].count())
    if count_kind == "distinct":
        return float(frame[metric].nunique(dropna=True))
    if count_kind == "conditional_row":
        return float(len(_conditional_subset(frame, condition or {})))
    raise AnalysisOperationError(f"Unsupported count kind: {count_kind}")


def _count_evidence(
    *,
    metric_id: str | None,
    count_kind: str,
    metric: str | None,
    condition: Mapping[str, Any] | None,
    group_by: list[str] | None,
    input_rows: int,
    result: Any,
    warnings: list[str],
) -> dict[str, Any]:
    return {
        "operation": "count",
        "metric_id": metric_id,
        "count_kind": count_kind,
        "source_field": metric if count_kind in ("non_null", "distinct") else None,
        "entity_key": metric if count_kind == "distinct" else None,
        "condition": dict(condition) if condition else None,
        "group_by": list(group_by) if group_by else None,
        "input_scope": {"rows": int(input_rows)},
        "result": result,
        "warnings": warnings,
        "status": "computed",
    }


def _jsonable_groups(series: "pd.Series") -> dict[str, Any]:
    return {
        ("(null)" if pd.isna(key) else str(key)): (
            None if pd.isna(value) else float(value)
        )
        for key, value in series.items()
    }


def _group_aggregate(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    group_by = parameters.get("group_by")
    if isinstance(group_by, str):
        group_by = [group_by]
    metric_id = parameters.get("metric_id")
    count_kind = parameters.get("count_kind")
    warnings: list[str] = []

    if count_kind is not None:
        # --- V1.1 P0.2: four explicit count semantics -------------------------
        if count_kind not in _COUNT_KINDS:
            raise AnalysisOperationError(f"Unsupported count kind: {count_kind}")
        condition = parameters.get("condition")
        metric = parameters.get("metric")
        if count_kind in ("non_null", "distinct") and (not metric or metric not in frame.columns):
            raise AnalysisOperationError(
                f"count_kind {count_kind} requires a source field present in the data"
            )
        if count_kind == "conditional_row" and not isinstance(condition, Mapping):
            raise AnalysisOperationError("conditional_row count requires a condition")
        if group_by:
            _require_columns(frame, *group_by)
            base_keys = frame.groupby(group_by, dropna=False).size().index
            if count_kind == "row":
                grouped = frame.groupby(group_by, dropna=False).size().reindex(base_keys, fill_value=0)
            elif count_kind == "non_null":
                grouped = (
                    frame.groupby(group_by, dropna=False)[metric]
                    .count()
                    .reindex(base_keys, fill_value=0)
                )
            elif count_kind == "distinct":
                grouped = (
                    frame.groupby(group_by, dropna=False)[metric]
                    .nunique(dropna=True)
                    .reindex(base_keys, fill_value=0)
                )
            else:  # conditional_row
                subset = _conditional_subset(frame, condition or {})
                grouped = (
                    subset.groupby(group_by, dropna=False)
                    .size()
                    .reindex(base_keys, fill_value=0)
                )
            value_name = f"{metric_id or metric or 'records'}_{count_kind}_count"
            output = grouped.reset_index(name=value_name)
            evidence_result = _jsonable_groups(grouped)
        else:
            value = _count_value(frame, metric, count_kind, condition)
            value_name = f"{metric_id or metric or 'records'}_{count_kind}_count"
            output = pd.DataFrame({value_name: [value]})
            evidence_result = None if pd.isna(value) else float(value)
        output.attrs["metric_evidence"] = _count_evidence(
            metric_id=metric_id,
            count_kind=count_kind,
            metric=metric,
            condition=condition if isinstance(condition, Mapping) else None,
            group_by=group_by or None,
            input_rows=len(frame),
            result=evidence_result,
            warnings=warnings,
        )
        if group_by:
            output = output.sort_values(value_name, ascending=False).reset_index(drop=True)
        return output

    # --- legacy aggregation path (unchanged semantics) -----------------------
    if not isinstance(group_by, list) or not group_by:
        raise AnalysisOperationError("group_aggregate requires group_by")
    _require_columns(frame, *group_by, parameters.get("metric"))
    metric = parameters["metric"]
    agg = parameters.get("agg", "sum")
    if agg == "count":
        grouped = frame.groupby(group_by, dropna=False)[metric].count()
    else:
        grouped = (
            _numeric(frame, metric)
            .groupby([frame[column] for column in group_by], dropna=False)
            .agg(agg)
        )
    output = grouped.reset_index(name=f"{metric}_{agg}")
    return output.sort_values(f"{metric}_{agg}", ascending=False).reset_index(drop=True)


def _sort(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    _require_columns(frame, parameters.get("by"))
    ascending = bool(parameters.get("ascending", True))
    return frame.sort_values(parameters["by"], ascending=ascending).reset_index(drop=True)


def _trend(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    _require_columns(frame, parameters.get("time_column"), parameters.get("value_column"))
    time_column = parameters["time_column"]
    value_column = parameters["value_column"]
    output = frame.copy()
    output[time_column] = pd.to_datetime(output[time_column], errors="coerce")
    output[value_column] = _numeric(output, value_column)
    output = output.dropna(subset=[time_column, value_column]).sort_values(time_column)
    output["value_change"] = output[value_column].diff()
    output["value_pct_change"] = output[value_column].pct_change(fill_method=None)
    window = parameters.get("window")
    if window is not None:
        try:
            output["value_moving_average"] = output[value_column].rolling(int(window)).mean()
        except (TypeError, ValueError):
            pass
    return output.reset_index(drop=True)


def _detect_anomalies(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    _require_columns(frame, parameters.get("value_column"))
    value_column = parameters["value_column"]
    values = _numeric(frame, value_column).dropna()
    if values.empty:
        raise AnalysisOperationError("No numeric values for anomaly detection")
    q1 = values.quantile(0.25)
    q3 = values.quantile(0.75)
    iqr = q3 - q1
    lower = q1 - 1.5 * iqr
    upper = q3 + 1.5 * iqr
    numeric_values = _numeric(frame, value_column)
    mask = (numeric_values < lower) | (numeric_values > upper)
    output = frame.loc[mask.fillna(False)].copy()
    output["anomaly_lower_bound"] = lower
    output["anomaly_upper_bound"] = upper
    return output.reset_index(drop=True)


def _correlation(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    columns = parameters.get("columns")
    if not isinstance(columns, list) or len(columns) < 2:
        raise AnalysisOperationError("correlation requires at least two columns")
    _require_columns(frame, *columns)
    matrix = frame.loc[:, columns].apply(pd.to_numeric, errors="coerce").corr()
    records = []
    for left_index, left in enumerate(columns):
        for right in columns[left_index + 1 :]:
            records.append(
                {
                    "column_a": left,
                    "column_b": right,
                    "correlation": matrix.loc[left, right],
                }
            )
    return pd.DataFrame(records)


def _data_quality(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    time_column = parameters.get("time_column")
    records: list[dict[str, Any]] = []
    for column in frame.columns:
        series = frame[column]
        missing = int(series.isna().sum())
        record = {
            "column": str(column),
            "dtype": str(series.dtype),
            "missing_count": missing,
            "missing_ratio": float(missing / len(frame)) if len(frame) else 0.0,
            "unique_count": int(series.nunique(dropna=True)),
        }
        if column == time_column:
            parsed = pd.to_datetime(series, errors="coerce")
            record["invalid_datetime_count"] = int((series.notna() & parsed.isna()).sum())
        records.append(record)
    duplicated = frame.duplicated().sum()
    records.append(
        {
            "column": "__frame__",
            "dtype": "frame",
            "missing_count": int(frame.isna().sum().sum()),
            "missing_ratio": float(frame.isna().sum().sum() / frame.size) if frame.size else 0.0,
            "unique_count": int(len(frame.drop_duplicates())),
            "duplicate_row_count": int(duplicated),
        }
    )
    return pd.DataFrame(records)


def _macro_transform_executor(
    frame: "pd.DataFrame", parameters: Mapping[str, Any]
) -> "pd.DataFrame":
    """Runtime operation wrapper for the macro transform engine (B9.2).

    The pure transform functions stay free of Runtime state; this wrapper only
    adapts parameters and converts transform errors into the operation error
    contract.
    """
    parameters = dict(parameters)
    transform = parameters.pop("transform", None)
    if not isinstance(transform, str):
        raise AnalysisOperationError("macro_transform requires transform")
    time_column = parameters.pop("time_column", "period")
    value_column = parameters.pop("column", "value")
    frequency = parameters.pop("frequency", "monthly")
    semantics_payload = parameters.pop("semantics", None)
    semantics = None
    if isinstance(semantics_payload, dict):
        try:
            semantics = MacroTimeSemantics.model_validate(semantics_payload)
        except Exception as exc:
            raise AnalysisOperationError(f"invalid macro semantics: {exc}") from exc
    try:
        result, _warnings = apply_macro_transform(
            frame,
            transform=transform,
            time_column=time_column,
            value_column=value_column,
            frequency=frequency,
            semantics=semantics,
            **parameters,
        )
    except MacroTransformError as exc:
        raise AnalysisOperationError(str(exc)) from exc
    result = result.copy()
    if "role" in result.columns:
        result = result.rename(columns={"role": "transform_role"})
    return result

_RATIO_SPEC_KEYS = {
    "numerator", "denominator", "ratio_policy", "entity_grain",
    "zero_denominator_policy", "null_policy", "unit",
}


def _grouped_sums(
    frame: pd.DataFrame,
    series: pd.Series,
    group_by: list[str],
) -> "pd.Series":
    return series.groupby([frame[column] for column in group_by], dropna=False).sum(min_count=1)


def _execute_ratio(
    frame: pd.DataFrame,
    ratio_spec: Mapping[str, Any],
    *,
    group_by: list[str] | None,
    metric_id: str,
    definition_version: str = "1.1.0",
) -> pd.DataFrame:
    """Deterministic ratio execution (V1.1 P0.3).

    ratio_of_sums      : SUM(num_i) / SUM(den_i) per scope; the parent ratio is
                         always recomputed from aggregated numerator/denominator
                         values, never averaged from child ratios.
    average_of_ratios  : mean of per-entity ratios (entity_grain mandatory);
                         NULL/zero-denominator entities follow the declared
                         zero_denominator_policy and are recorded as warnings.
    """
    unexpected = set(ratio_spec) - _RATIO_SPEC_KEYS
    if unexpected:
        raise AnalysisOperationError(
            f"ratio_spec has unknown keys: {sorted(unexpected)}"
        )
    numerator = ratio_spec.get("numerator") or {}
    denominator = ratio_spec.get("denominator") or {}
    num_column = numerator.get("column")
    den_column = denominator.get("column")
    _require_columns(frame, num_column, den_column)
    if group_by:
        _require_columns(frame, *group_by)
    policy = ratio_spec.get("ratio_policy")
    zero_policy = ratio_spec.get("zero_denominator_policy", "undefined")
    null_policy = ratio_spec.get("null_policy", "include_null_denominator_rows")
    warnings: list[str] = []

    num = _numeric(frame, num_column)
    den = _numeric(frame, den_column)

    if policy == "ratio_of_sums":
        work_num, work_den, work_frame = num, den, frame
        if null_policy == "exclude_rows_with_null_denominator":
            mask = den.notna()
            if int((~mask).sum()):
                warnings.append(
                    f"excluded {int((~mask).sum())} rows with null denominator "
                    f"({null_policy})"
                )
            work_num, work_den, work_frame = num[mask], den[mask], frame.loc[mask]
        if group_by:
            num_agg = _grouped_sums(work_frame, work_num, group_by)
            den_agg = _grouped_sums(work_frame, work_den, group_by)
        else:
            num_agg = pd.Series({"__overall__": work_num.sum(min_count=1)})
            den_agg = pd.Series({"__overall__": work_den.sum(min_count=1)})
        ratio = num_agg / den_agg
        num_intermediate = num_agg
        den_intermediate = den_agg
        if group_by:
            for key, den_value in den_agg.items():
                label = "(null)" if pd.isna(key) else str(key)
                if pd.isna(den_value):
                    warnings.append(f"denominator undefined for group {label}")
                elif den_value == 0:
                    if zero_policy == "error":
                        raise AnalysisOperationError(
                            f"zero denominator for group {label} (policy=error)"
                        )
                    if zero_policy == "undefined":
                        warnings.append(f"zero denominator for group {label}; ratio undefined")
                    elif zero_policy == "exclude_group":
                        warnings.append(f"group {label} excluded (zero denominator)")
        if zero_policy == "exclude_group" and group_by:
            valid = den_agg.notna() & (den_agg != 0)
            ratio = ratio[valid.reindex(ratio.index, fill_value=False)]
        ratio = ratio.replace([float("inf"), float("-inf")], float("nan"))
    elif policy == "average_of_ratios":
        entity = ratio_spec.get("entity_grain")
        if not entity:
            raise AnalysisOperationError(
                "average_of_ratios requires an explicit entity_grain"
            )
        if entity == "__row__":
            # Declared row-grain individuals: each row is one individual ratio.
            row_ratio = num / den
            num_intermediate = num
            den_intermediate = den
            valid = den.notna() & (den != 0)
            excluded = int((~valid).sum())
            if excluded:
                if zero_policy == "error":
                    raise AnalysisOperationError(
                        f"{excluded} individuals have zero/undefined denominators "
                        "(policy=error)"
                    )
                warnings.append(
                    f"excluded {excluded} individuals with zero/undefined denominator "
                    f"(policy={zero_policy})"
                )
            series = row_ratio[valid]
            if group_by:
                ratio = series.groupby(
                    [frame.loc[series.index, column] for column in group_by],
                    dropna=False,
                ).mean()
            else:
                ratio = pd.Series({"__overall__": series.mean()})
        else:
            if entity not in frame.columns:
                raise AnalysisOperationError(
                    f"entity_grain column {entity!r} is not present in the data"
                )
            entity_key = frame[entity]
            ent_keys = [frame[column] for column in group_by] + [entity_key] if group_by else [entity_key]
            ent_num = num.groupby(ent_keys, dropna=False).sum(min_count=1)
            ent_den = den.groupby(ent_keys, dropna=False).sum(min_count=1)
            ent_ratio = ent_num / ent_den
            num_intermediate = ent_num
            den_intermediate = ent_den
            valid_entity = ent_den.notna() & (ent_den != 0)
            excluded = int((~valid_entity).sum())
            if excluded:
                if zero_policy == "error":
                    raise AnalysisOperationError(
                        f"{excluded} entities have zero/undefined denominators (policy=error)"
                    )
                warnings.append(
                    f"excluded {excluded} entities with zero/undefined denominator "
                    f"(policy={zero_policy})"
                )
            ent_ratio = ent_ratio[valid_entity]
            if group_by:
                ratio = ent_ratio.groupby(level=list(range(len(group_by))), dropna=False).mean()
            else:
                ratio = pd.Series({"__overall__": ent_ratio.mean()})
        ratio = ratio.replace([float("inf"), float("-inf")], float("nan"))
    else:
        raise AnalysisOperationError(f"Unsupported ratio policy: {policy!r}")

    value_name = str(metric_id)
    if group_by:
        output = ratio.reset_index(name=value_name)
        output.columns = [*group_by, value_name]
    else:
        value = float(ratio.iloc[0])
        output = pd.DataFrame({value_name: [value]})
    evidence_result = (
        _jsonable_groups(ratio) if group_by else (None if pd.isna(ratio.iloc[0]) else float(ratio.iloc[0]))
    )
    if group_by:
        num_values = _jsonable_groups(num_intermediate)
        den_values = _jsonable_groups(den_intermediate)
    else:
        num_value = num_intermediate.iloc[0]
        den_value = den_intermediate.iloc[0]
        num_values = None if pd.isna(num_value) else float(num_value)
        den_values = None if pd.isna(den_value) else float(den_value)
    output.attrs["metric_evidence"] = {
        "operation": "ratio",
        "metric_id": metric_id,
        "definition_version": definition_version,
        "ratio_policy": policy,
        "numerator": {
            "column": num_column,
            "aggregation": numerator.get("aggregation", "sum"),
            "values": num_values,
        },
        "denominator": {
            "column": den_column,
            "aggregation": denominator.get("aggregation", "sum"),
            "values": den_values,
        },
        "calculation": {"operator": "divide", "policy": policy},
        "zero_denominator_policy": zero_policy,
        "null_policy": null_policy,
        "group_by": list(group_by) if group_by else None,
        "input_scope": {"rows": int(len(frame))},
        "result": evidence_result,
        "warnings": warnings,
        "status": "computed",
    }
    return output


def _execute_metric_compute(frame: pd.DataFrame, parameters: Mapping[str, Any]) -> pd.DataFrame:
    metric_id = parameters.get("metric_id")
    if not isinstance(metric_id, str) or not metric_id:
        raise AnalysisOperationError("metric_compute requires metric_id")
    ratio_spec = parameters.get("ratio_spec")
    if not isinstance(ratio_spec, Mapping):
        raise AnalysisOperationError("metric_compute requires a structured ratio_spec")
    group_by = parameters.get("group_by")
    if isinstance(group_by, str):
        group_by = [group_by]
    if group_by is not None and not isinstance(group_by, list):
        raise AnalysisOperationError("metric_compute group_by must be a column or list")
    return _execute_ratio(
        frame,
        ratio_spec,
        group_by=group_by or None,
        metric_id=metric_id,
        definition_version=str(parameters.get("definition_version", "1.1.0")),
    )


def metric_evidence_from_frame(frame: pd.DataFrame) -> dict[str, Any] | None:
    """Return the metric calculation evidence attached by the last executed step.

    Evidence is produced by the real executor (never reconstructed afterwards):
    the planner/runtime only reads it.
    """
    if isinstance(frame, pd.DataFrame):
        evidence = frame.attrs.get("metric_evidence")
        if isinstance(evidence, dict):
            return evidence
    return None


_EXECUTORS = {
    "inspect": _inspect,
    "summarize": _summarize,
    "select_columns": _select_columns,
    "filter": _filter,
    "group_aggregate": _group_aggregate,
    "sort": _sort,
    "trend": _trend,
    "detect_anomalies": _detect_anomalies,
    "correlation": _correlation,
    "data_quality": _data_quality,
    "macro_transform": _macro_transform_executor,
    "metric_compute": _execute_metric_compute,
}


def execute_analysis_operation(
    frame: pd.DataFrame,
    *,
    operation: str,
    parameters: Mapping[str, Any] | None = None,
) -> pd.DataFrame:
    """Execute one allowlisted analysis operation."""
    if operation not in PLAN_OPERATIONS or operation not in _EXECUTORS:
        raise AnalysisOperationError(f"Unsupported analysis operation: {operation}")
    if not isinstance(frame, pd.DataFrame):
        raise AnalysisOperationError("Input must be a pandas DataFrame")
    return _EXECUTORS[operation](frame, parameters or {})


def build_data_profile(
    frame: "pd.DataFrame",
    *,
    asset_id: str,
    max_scan_rows: int = 100_000,
    max_numeric_columns: int = 20,
    top_k: int = 10,
    max_profile_bytes: int = 64 * 1024,
    duplicate_row_budget: int = 200_000,
) -> "DataProfile":
    """Build a bounded, deterministic DataProfile for planning (B4.2.1 §4).

    B4.2.1.1 fix 2 - unified scan budget: every statistic (missing rate,
    numeric summary, category top-K, unique counts, candidate keys) is
    computed on a bounded scan.  Small datasets get exact statistics; frames
    exceeding ``max_scan_rows`` use a reproducible bounded sample
    (``random_state=0``) and the profile is explicitly marked ``sampled``.
    No full-frame copy is ever made and raw rows are never stored.
    """
    from langgraph_langchain.runtime.planner_models import (
        GENERATOR_VERSION,
        PROFILE_VERSION,
        ColumnProfile,
        DataProfile,
        DataProfileMeta,
    )

    row_count = int(len(frame))
    scan_rows = row_count
    statistics_scope = "exact"
    work = frame  # statistics read columns in place; never copies the frame
    incomplete_reasons: list[str] = []

    if row_count > max_scan_rows:
        work = frame.sample(n=max_scan_rows, random_state=0)  # reproducible
        scan_rows = int(len(work))
        statistics_scope = "sampled"
        incomplete_reasons.append(
            f"statistics sampled: row_count {row_count} exceeds scan budget {max_scan_rows}"
        )

    truncated = statistics_scope == "sampled"

    duplicate_rows: int | None = None
    if statistics_scope == "exact" and row_count <= duplicate_row_budget:
        duplicate_rows = int(work.duplicated().sum())
    else:
        incomplete_reasons.append(
            "duplicate_rows skipped: exceeds duplicate_row_budget or sampled scope"
        )

    numeric_candidates = [
        name for name in frame.columns if pd.api.types.is_numeric_dtype(frame[name])
    ]
    if len(numeric_candidates) > max_numeric_columns:
        truncated = True
        incomplete_reasons.append(
            f"numeric columns truncated to {max_numeric_columns} of {len(numeric_candidates)}"
        )
        numeric_candidates = numeric_candidates[:max_numeric_columns]

    column_profiles: list[ColumnProfile] = []
    for name in frame.columns:
        series = work[name]
        null_count = int(series.isna().sum())
        missing_rate = null_count / scan_rows if scan_rows else 0.0
        profile = ColumnProfile(
            name=str(name),
            dtype=str(series.dtype),
            missing_rate=round(missing_rate, 6),
        )
        is_numeric = pd.api.types.is_numeric_dtype(series)
        is_time = pd.api.types.is_datetime64_any_dtype(series)
        if is_numeric and name in numeric_candidates:
            description = series.describe()
            summary_map = {
                "count": "count",
                "mean": "mean",
                "std": "std",
                "min": "min",
                "p25": "25%",
                "median": "50%",
                "p75": "75%",
                "max": "max",
            }
            profile.numeric_summary = {
                key: float(description[index_key])
                for key, index_key in summary_map.items()
                if index_key in description.index
            }
            profile.unique_count = int(series.nunique(dropna=True))
        elif is_time:
            valid = series.dropna()
            if len(valid):
                profile.time_range = [str(valid.min()), str(valid.max())]
        else:
            unique_count = int(series.nunique(dropna=True))
            profile.unique_count = unique_count
            if 0 < unique_count <= top_k * 100:
                counts = series.value_counts(dropna=True).head(top_k)
                profile.top_categories = [
                    (str(key), int(value)) for key, value in counts.items()
                ]
        column_profiles.append(profile)

    candidate_keys = [
        str(name)
        for name in frame.columns
        if scan_rows > 0
        and int(work[name].isna().sum()) == 0
        and int(work[name].nunique(dropna=True)) == scan_rows
    ]

    profile = DataProfile(
        meta=DataProfileMeta(
            asset_id=asset_id,
            data_version="",
            profile_version=PROFILE_VERSION,
            generator_version=GENERATOR_VERSION,
            generated_at=_profile_generated_at(),
            row_count=row_count,
            column_count=int(len(frame.columns)),
            duplicate_rows=duplicate_rows,
            statistics_scope=statistics_scope,
            sample_rows=scan_rows if statistics_scope == "sampled" else None,
        ),
        columns=column_profiles,
        candidate_keys=candidate_keys,
        truncated=truncated,
        incomplete_reasons=list(incomplete_reasons),
    )
    return _degrade_to_size_limit(profile, max_profile_bytes)


def _serialized_profile_size(profile: "DataProfile") -> int:
    import json as _json

    return len(
        _json.dumps(profile.model_dump(mode="json"), ensure_ascii=False, default=str).encode(
            "utf-8"
        )
    )


def _degrade_to_size_limit(profile: "DataProfile", max_profile_bytes: int) -> "DataProfile":
    """Progressively degrade a profile until it fits ``max_profile_bytes``.

    B4.2.1.1 fix 5: the final serialized byte size is a hard constraint.  Each
    degradation pass is deterministic and recorded in ``incomplete_reasons``;
    the last resort drops column entries entirely - the meta block always
    survives.
    """
    from langgraph_langchain.runtime.planner_models import ColumnProfile

    reasons: list[str] = []

    def _without_field(field: str, current: "DataProfile") -> "DataProfile":
        columns = []
        for column in current.columns:
            data = column.model_dump()
            data[field] = None
            columns.append(ColumnProfile.model_validate(data))
        return current.model_copy(update={"columns": columns})

    passes = [
        ("top_categories dropped to fit size limit", lambda p: _without_field("top_categories", p)),
        ("numeric_summary dropped to fit size limit", lambda p: _without_field("numeric_summary", p)),
        ("time_range dropped to fit size limit", lambda p: _without_field("time_range", p)),
        ("candidate_keys dropped to fit size limit", lambda p: p.model_copy(update={"candidate_keys": []})),
        ("unique_count dropped to fit size limit", lambda p: _without_field("unique_count", p)),
        ("column details reduced to names/types/missing rates to fit size limit",
         lambda p: p.model_copy(update={"columns": [
             ColumnProfile(name=column.name, dtype=column.dtype, missing_rate=column.missing_rate)
             for column in p.columns
         ]})),
    ]

    for reason, transform in passes:
        if _serialized_profile_size(profile) <= max_profile_bytes:
            break
        profile = transform(profile)
        reasons.append(reason)
        profile = profile.model_copy(update={"truncated": True, "incomplete_reasons": reasons})

    # Last resort: drop column entries in halves until the profile fits
    # (bounded loop; the meta block alone is small enough to always fit).
    while _serialized_profile_size(profile) > max_profile_bytes and profile.columns:
        keep = len(profile.columns) // 2
        profile = profile.model_copy(
            update={"columns": profile.columns[:keep], "truncated": True}
        )
        reasons.append(
            f"column entries dropped to fit size limit ({len(profile.columns)} remaining)"
        )
        profile = profile.model_copy(update={"incomplete_reasons": reasons})

    if _serialized_profile_size(profile) > max_profile_bytes:
        profile = profile.model_copy(update={"columns": [], "truncated": True})
        reasons.append("all column details dropped to fit size limit")

    # Final clamp: reasons themselves may be unbounded (B4.2.1.1 extreme case).
    while _serialized_profile_size(profile) > max_profile_bytes and reasons:
        reasons = reasons[: len(reasons) // 2]
        reasons.append("incomplete_reasons truncated to fit size limit")
        profile = profile.model_copy(update={"incomplete_reasons": reasons})
    if _serialized_profile_size(profile) > max_profile_bytes:
        profile = profile.model_copy(update={"incomplete_reasons": ["profile truncated to size limit"]})
    return profile

def _profile_generated_at() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def attach_profile(asset: "DataAsset", frame: "pd.DataFrame") -> str | None:
    """Compute and persist the DataProfile for a registered asset.

    Returns ``None`` on success, or an ``unavailable reason`` on failure.
    Failure never invalidates the Asset (frozen contract §6.4): the asset and
    its schema stay usable and planning degrades to schema-only context.
    """
    from langgraph_langchain.runtime.planner_models import DataProfile

    try:
        profile = build_data_profile(frame, asset_id=asset.asset_id)
        profile.meta.data_version = asset.content_hash or ""
        asset.source_metadata["profile"] = profile.model_dump(mode="json")
        return None
    except Exception as exc:  # noqa: BLE001 - profile must never break registration
        asset.source_metadata["profile_unavailable"] = {
            "reason": f"{type(exc).__name__}: {exc}"
        }
        return f"{type(exc).__name__}: {exc}"


def resolve_asset_profile(asset: "DataAsset") -> tuple["DataProfile | None", str | None]:
    """Resolve the persisted profile of an asset with version validation.

    Returns ``(profile, None)`` when a current profile exists, otherwise
    ``(None, reason_code)``.  Stale/incompatible/corrupted profiles are never
    silently reused (frozen contract §6.4).
    """
    from langgraph_langchain.runtime.planner_models import DataProfile

    metadata = asset.source_metadata or {}
    if metadata.get("profile_unavailable"):
        return None, "profile_unavailable"
    payload = metadata.get("profile")
    if not isinstance(payload, dict):
        return None, "profile_missing"
    try:
        profile = DataProfile.model_validate(payload)
    except Exception:
        return None, "profile_corrupted"
    if profile.meta.asset_id != asset.asset_id:
        return None, "profile_asset_mismatch"
    if profile.meta.profile_version != PROFILE_VERSION:
        return None, "profile_version_incompatible"
    if profile.meta.generator_version != GENERATOR_VERSION:
        return None, "generator_changed"
    if profile.meta.data_version != (asset.content_hash or ""):
        return None, "profile_stale"
    return profile, None
