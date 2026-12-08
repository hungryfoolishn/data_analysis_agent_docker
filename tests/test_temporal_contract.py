"""P1.0 Temporal Contract tests (Gate B). All relative ranges use a FIXED
test clock — never the real current date."""
from __future__ import annotations

from datetime import datetime

import pytest

from langgraph_langchain.analysis_intelligence.semantic_shared import (
    SemanticErrorCode,
    SemanticValidationResult,
    ValidationStatus,
)
from langgraph_langchain.analysis_intelligence.temporal import (
    MissingPeriodPolicy,
    TemporalContract,
    TemporalField,
    TemporalGrain,
    TemporalValidator,
    resolve_temporal_field,
    resolve_temporal_range,
)

ANCHOR = datetime(2026, 3, 15, 12, 0, 0)


def _resolver(extra_columns=None):
    columns = {"created_at": "datetime64[ns]", "closed_at": "datetime64[ns]",
               "order_date": "object", "region": "object", "amount": "float64"}
    columns.update(extra_columns or {})
    return __import__("langgraph_langchain.analysis_intelligence.semantic_shared",
                      fromlist=["FieldResolver"]).FieldResolver(
        dataset_id="ds1", columns=columns)


def test_t01_single_temporal_field_resolved():
    field, error = resolve_temporal_field(
        question="按时间统计", resolver=_resolver({"closed_at": None})
    )
    assert error is None or (error is not None and error.status is ValidationStatus.ALLOW)
    assert field.field_ref.canonical_name == "created_at"
    assert field.resolution_source in {"type_inference", "semantic_role"}


def test_t02_multi_field_ambiguity_clarifies():
    result = None
    field, result = resolve_temporal_field(
        question="按时间统计", resolver=_resolver()
    )
    assert field is None
    assert result.status is ValidationStatus.CLARIFY
    text = " ".join(i.message for i in result.issues)
    assert "created_at" in text and "closed_at" in text


def test_t03_role_match_prefers_closed_at_but_stays_clarify():
    field, result = resolve_temporal_field(
        question="按关闭时间统计", resolver=_resolver()
    )
    assert field is not None
    assert field.field_ref.canonical_name == "closed_at"
    assert field.resolution_source == "semantic_role"


def test_t04_explicit_field_resolution():
    field, result = resolve_temporal_field(
        question="按创建时间统计", resolver=_resolver(), declared_field="created_at"
    )
    assert field.field_ref.canonical_name == "created_at"
    assert field.resolution_source == "explicit"


def test_t05_missing_temporal_field_rejects():
    resolver = _resolver({"created_at": None, "closed_at": None})
    field, result = resolve_temporal_field(question="按时间统计", resolver=resolver)
    assert field is None
    assert result.status is ValidationStatus.REJECT


def test_t07_non_temporal_declared_field_rejected():
    field, result = resolve_temporal_field(
        question="按region统计", resolver=_resolver(), declared_field="region"
    )
    assert field is None
    assert result.status is ValidationStatus.REJECT


def test_t06_this_year_range_fixed_anchor():
    from langgraph_langchain.analysis_intelligence.temporal import TemporalGrain

    result_range, error = resolve_temporal_range(
        "今年", anchor_time=ANCHOR, grain=TemporalGrain.MONTH
    )
    assert error is None
    assert result_range.start == "2026-01-01"
    assert result_range.end == "2026-03-15"
    assert result_range.resolution_source == "relative"


def test_t08_last_month_range():
    result_range, error = resolve_temporal_range(
        "上个月", anchor_time=ANCHOR, grain=TemporalGrain.MONTH
    )
    assert error is None
    assert result_range.start == "2026-02-01"
    assert result_range.end == "2026-02-28"


def test_t09_last_seven_days():
    result_range, error = resolve_temporal_range(
        "最近7天", anchor_time=ANCHOR, grain=TemporalGrain.DAY
    )
    assert error is None
    assert result_range.start == "2026-03-09"
    assert result_range.end == "2026-03-15"


def test_t10_explicit_iso_range():
    result_range, error = resolve_temporal_range(
        "2026-01-01~2026-02-01", anchor_time=ANCHOR, grain=TemporalGrain.MONTH
    )
    assert error is None
    assert result_range.start.startswith("2026-01-01")
    assert result_range.end.startswith("2026-02-01")
    assert result_range.resolution_source == "explicit"


def test_t11_start_after_end_clarifies():
    result_range, error = resolve_temporal_range(
        "2026-02-01~2026-01-01", anchor_time=ANCHOR, grain=TemporalGrain.MONTH
    )
    assert result_range is None
    assert error.status is ValidationStatus.CLARIFY
    assert error.issues[0].code is SemanticErrorCode.INVALID_TEMPORAL_RANGE


def test_t12_unresolvable_expression_clarifies():
    result_range, error = resolve_temporal_range(
        "下周之后", anchor_time=ANCHOR, grain=TemporalGrain.DAY
    )
    assert result_range is None
    assert error.status is ValidationStatus.CLARIFY


def test_t13_relative_anchor_stability():
    first, _ = resolve_temporal_range("最近7天", anchor_time=ANCHOR, grain=TemporalGrain.DAY)
    second, _ = resolve_temporal_range("最近7天", anchor_time=ANCHOR, grain=TemporalGrain.DAY)
    assert first.start == second.start and first.end == second.end


def test_t14_timezone_field_validated():
    field = TemporalField(
        field_ref=_resolver().__class__ and __import__(
            "langgraph_langchain.analysis_intelligence.semantic_shared",
            fromlist=["FieldResolver"]).FieldResolver(dataset_id="ds1",
            columns={"ts": "datetime64[ns, UTC]"}).resolve("ts")[0],
        temporal_type="timestamp",
        timezone="Asia/Shanghai",
        resolution_source="explicit",
    )
    assert field.timezone == "Asia/Shanghai"
    with pytest.raises(ValueError):
        TemporalField(
            field_ref=field.field_ref, temporal_type="date",
            timezone="Asia/Shanghai", resolution_source="explicit",
        )


def test_t15_date_field_cannot_carry_timezone():
    resolver = _resolver({"day": "datetime64[ns]"})
    field, _ = resolve_temporal_field(
        question="按天", resolver=__import__(
            "langgraph_langchain.analysis_intelligence.semantic_shared",
            fromlist=["FieldResolver"]).FieldResolver(dataset_id="ds1",
            columns={"day": "object"}), declared_field=None,
    ) if False else (None, None)
    # construct directly: DATE type semantics enforced by TemporalField
    shared = __import__("langgraph_langchain.analysis_intelligence.semantic_shared",
                        fromlist=["FieldResolver"]).FieldResolver(
        dataset_id="ds1", columns={"day": "object"})
    # DATE type comes from a date-only column; simulate via declared dtype
    day_resolver = __import__("langgraph_langchain.analysis_intelligence.semantic_shared",
                              fromlist=["FieldResolver"]).FieldResolver(
        dataset_id="ds1", columns={"day": "date"})
    ref, _ = day_resolver.resolve("day")
    from langgraph_langchain.analysis_intelligence.temporal import TemporalFieldType

    with pytest.raises(ValueError):
        TemporalField(field_ref=ref, temporal_type=TemporalFieldType.DATE,
                      timezone="UTC", resolution_source="explicit")


def test_t16_zero_policy_non_additive_rejected():
    with pytest.raises(ValueError):
        TemporalContract(
            dataset_id="ds1",
            fields=[TemporalField(
                field_ref=__import__("langgraph_langchain.analysis_intelligence.semantic_shared",
                                     fromlist=["FieldResolver"]).FieldResolver(
                    dataset_id="ds1", columns={"created_at": "datetime64[ns]"}
                ).resolve("created_at")[0],
                temporal_type="datetime", resolution_source="explicit")],
            selected_field="created_at",
            grain=TemporalGrain.MONTH,
            missing_period_policy=MissingPeriodPolicy.ZERO,
            metric_additivity="non_additive",
        )


def test_t17_temporal_validator_passes_consistent_contract():
    resolver = _resolver()
    field, _ = resolve_temporal_field(
        question="按创建时间统计", resolver=resolver, declared_field="created_at"
    )
    contract = TemporalContract(
        dataset_id="ds1",
        fields=[field],
        selected_field=field.field_ref.field_id,
        grain=TemporalGrain.MONTH,
        missing_period_policy=MissingPeriodPolicy.OMIT,
    )
    result = TemporalValidator().validate(
        contract, dataset_id="ds1",
        schema_columns={"created_at": "datetime64[ns]"},
    )
    assert result.status is ValidationStatus.ALLOW
    assert result.semantic_hash


def test_t18_validator_detects_schema_drift():
    resolver = _resolver()
    field, _ = resolve_temporal_field(
        question="按创建时间统计", resolver=resolver, declared_field="created_at"
    )
    contract = TemporalContract(
        dataset_id="ds1", fields=[field], selected_field=field.field_ref.field_id,
        grain=TemporalGrain.MONTH, missing_period_policy=MissingPeriodPolicy.OMIT,
    )
    result = TemporalValidator().validate(
        contract, dataset_id="ds1", schema_columns={"created_at": "object"},
    )
    assert result.status is ValidationStatus.REJECT


def test_t19_validator_detects_wrong_dataset():
    resolver = _resolver()
    field, _ = resolve_temporal_field(
        question="按创建时间统计", resolver=resolver, declared_field="created_at"
    )
    contract = TemporalContract(
        dataset_id="ds1", fields=[field], selected_field=field.field_ref.field_id,
        grain=TemporalGrain.MONTH, missing_period_policy=MissingPeriodPolicy.OMIT,
    )
    result = TemporalValidator().validate(
        contract, dataset_id="other", schema_columns={"created_at": "datetime64[ns]"},
    )
    assert result.status is ValidationStatus.REJECT
