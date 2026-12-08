"""P1 Preflight Stage 3: MissingPeriodPolicy execution (P1-01)."""
from __future__ import annotations
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Callable, Mapping, Optional
import pandas as pd
from langgraph_langchain.analysis_intelligence.temporal import (
    MissingPeriodPolicy, TemporalContract, TemporalGrain, TemporalRange,
)
from langgraph_langchain.analysis_intelligence.semantic_shared import semantic_hash


class BucketStatus(str, Enum):
    COMPUTED = "computed"
    MISSING = "missing"
    FILLED_ZERO = "filled_zero"
    NULL_RESULT = "null_result"
    OMITTED = "omitted"
    ERROR = "error"


def _advance(start, grain):
    if grain is TemporalGrain.DAY: return start + timedelta(days=1)
    if grain is TemporalGrain.WEEK: return start + timedelta(weeks=1)
    if grain is TemporalGrain.MONTH:
        m = start.month + 1; y = start.year + (1 if m > 12 else 0)
        return date(y, m if m <= 12 else 1, 1)
    if grain is TemporalGrain.QUARTER:
        m = start.month + 3; y = start.year + (1 if m > 12 else 0)
        return date(y, m if m <= 12 else 1, 1)
    return date(start.year + 1, 1, 1)


def generate_buckets(rng, grain):
    start = datetime.fromisoformat(rng.start).date()
    end = datetime.fromisoformat(rng.end).date()
    if grain is TemporalGrain.MONTH: start = start.replace(day=1)
    if grain is TemporalGrain.QUARTER:
        start = start.replace(month=((start.month - 1) // 3) * 3 + 1, day=1)
    if grain is TemporalGrain.YEAR: start = start.replace(month=1, day=1)
    buckets = []; cur = start
    while cur <= end:
        nxt = _advance(cur, grain)
        if nxt > end and grain is not TemporalGrain.DAY: nxt = end + timedelta(days=1)
        buckets.append((cur, min(nxt - timedelta(days=1), end)))
        cur = nxt
    return buckets


class TemporalBucketEngine:
    def __init__(self, contract):
        if contract.missing_period_policy is MissingPeriodPolicy.ZERO:
            if contract.metric_additivity not in ("additive", "sum", "row", "non_null"):
                raise ValueError("missing_period_policy=zero only valid for additive metrics")
        self._contract = contract

    def execute(self, frame, *, time_column, metric_fn, group_by=None):
        contract = self._contract
        policy = contract.missing_period_policy
        grain = contract.grain
        field_name = contract.selected_field
        if field_name not in frame.columns:
            raise ValueError(f"temporal field {field_name!r} not in frame columns")
        time_series = pd.to_datetime(frame[time_column], errors="coerce")
        valid_mask = time_series.notna()
        work = frame.loc[valid_mask].copy()
        work["_temporal_dt"] = time_series[valid_mask]
        rng = contract.range
        if rng is not None:
            bucket_bounds = generate_buckets(rng, grain)
        else:
            dmin = work["_temporal_dt"].min().date()
            dmax = work["_temporal_dt"].max().date()
            from langgraph_langchain.analysis_intelligence.temporal import TemporalRange as TR
            fake_rng = TR(start=dmin.isoformat(), end=dmax.isoformat(),
                          anchor_time=dmin.isoformat(), resolution_source="dataset_default")
            bucket_bounds = generate_buckets(fake_rng, grain)

        def _bucket_key(dt):
            d = dt.date()
            if grain is TemporalGrain.MONTH: return d.replace(day=1)
            if grain is TemporalGrain.QUARTER: return d.replace(month=((d.month-1)//3)*3+1, day=1)
            if grain is TemporalGrain.YEAR: return d.replace(month=1, day=1)
            if grain is TemporalGrain.WEEK: return d - timedelta(days=d.weekday())
            return d

        work["_bucket_key"] = work["_temporal_dt"].apply(_bucket_key)
        evidence_list = []; records = []
        for bucket_start, bucket_end in bucket_bounds:
            bucket_mask = work["_bucket_key"] == bucket_start
            bucket_data = work.loc[bucket_mask]
            input_rows = len(bucket_data)
            if input_rows == 0:
                if policy is MissingPeriodPolicy.ZERO:
                    value = 0.0; status = BucketStatus.FILLED_ZERO; fill_reason = "missing_period_policy=zero"
                elif policy is MissingPeriodPolicy.NULL:
                    value = None; status = BucketStatus.NULL_RESULT; fill_reason = "missing_period_policy=null"
                elif policy is MissingPeriodPolicy.OMIT:
                    evidence_list.append({"bucket_start": bucket_start.isoformat(), "bucket_status": BucketStatus.OMITTED.value, "missing_period_policy": policy.value})
                    continue
                elif policy is MissingPeriodPolicy.ERROR:
                    raise ValueError(f"missing period {bucket_start} with policy=error")
                else:
                    value = None; status = BucketStatus.MISSING; fill_reason = "unknown"
            else:
                value = metric_fn(bucket_data)
                status = BucketStatus.COMPUTED; fill_reason = None
            evidence_list.append({
                "bucket_start": bucket_start.isoformat(), "bucket_end": bucket_end.isoformat(),
                "bucket_grain": grain.value, "bucket_status": status.value,
                "input_row_count": input_rows, "metric_value": value,
                "missing_period_policy": policy.value, "fill_reason": fill_reason,
            })
            records.append({"bucket_start": bucket_start.isoformat(),
                            "bucket_end": bucket_end.isoformat(),
                            "metric_value": value, "bucket_status": status.value})
        return pd.DataFrame(records), evidence_list
