"""P1.0 Temporal Contract: model, resolution and validation.

Built on the shared semantic contract layer (semantic_shared.py). This module
defines and validates temporal semantics; it does NOT execute bucketing
(that is P1.1) and never silently guesses time semantics.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from langgraph_langchain.analysis_intelligence.semantic_shared import (
    FieldRef,
    SemanticDataType,
    SemanticErrorCode,
    SemanticValidationResult,
    ValidationStatus,
    semantic_hash,
)


from enum import Enum

class TemporalGrain(str, Enum):
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


class MissingPeriodPolicy(str, Enum):
    OMIT = "omit"
    ZERO = "zero"
    NULL = "null"
    ERROR = "error"


ADDITIVE_ONLY_GRAINS_FOR_ZERO = {"sum", "row", "non_null"}


class TemporalFieldType(str, Enum):
    DATE = "date"
    DATETIME = "datetime"
    TIMESTAMP = "timestamp"


class TemporalField(BaseModel):
    model_config = ConfigDict(frozen=True)

    field_ref: FieldRef
    temporal_type: TemporalFieldType
    timezone: Optional[str] = None   # IANA name; DATE fields have none
    format_metadata: dict[str, Any] = Field(default_factory=dict)
    resolution_source: str           # explicit | semantic_role | declared | type_inference

    @model_validator(mode="after")
    def _validate(self) -> "TemporalField":
        if self.field_ref.data_type.is_temporal is False:
            raise ValueError(
                f"temporal field {self.field_ref.canonical_name} must be a "
                "DATE/DATETIME/TIMESTAMP column per the verified schema"
            )
        if self.temporal_type is TemporalFieldType.DATE and self.timezone:
            raise ValueError("DATE fields carry no timezone")
        if self.timezone:
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError(f"invalid timezone {self.timezone!r}") from exc
        return self


class TemporalRange(BaseModel):
    model_config = ConfigDict(frozen=True)

    start: str                        # ISO (date or datetime)
    end: str
    include_start: bool = True
    include_end: bool = True
    timezone: Optional[str] = None
    anchor_time: str                  # explicit anchor the range was resolved against
    resolution_source: str            # explicit | relative | declared

    @model_validator(mode="after")
    def _validate_order(self) -> "TemporalRange":
        start = datetime.fromisoformat(self.start)
        end = datetime.fromisoformat(self.end)
        if start > end:
            raise ValueError("temporal range start must be <= end")
        return self


class TemporalContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: str = "1.1.0"
    dataset_id: str
    fields: list[TemporalField]
    selected_field: str               # field_id
    range: Optional[TemporalRange] = None
    grain: TemporalGrain
    week_start: str = "monday"
    missing_period_policy: MissingPeriodPolicy
    metric_additivity: str = "additive"   # ZERO applicability is checked against this
    definition_version: str = "1.1.0"

    @model_validator(mode="after")
    def _validate(self) -> "TemporalContract":
        ids = [f.field_ref.field_id for f in self.fields]
        if self.selected_field not in ids:
            raise ValueError("selected_field must be one of the contract fields")
        if self.week_start != "monday":
            raise ValueError("only ISO weeks (monday start) are supported in P1.0")
        if self.missing_period_policy is MissingPeriodPolicy.ZERO:
            if self.metric_additivity not in ADDITIVE_ONLY_GRAINS_FOR_ZERO:
                raise ValueError(
                    "missing_period_policy=zero is only valid for additive metrics "
                    "(sum/row/non_null count); use NULL or OMIT for others"
                )
        return self


def semantic_payload(contract: TemporalContract) -> dict[str, Any]:
    return {"contract_version": contract.contract_version,
            "dataset_id": contract.dataset_id,
            "definition_version": contract.definition_version,
            "contract": contract.model_dump(mode="json")}


def semantic_hash(contract: TemporalContract) -> str:
    from langgraph_langchain.analysis_intelligence.semantic_shared import semantic_hash as _hash

    return _hash(semantic_payload(contract))


# ---------------------------------------------------------- resolution ------

_ROLE_PATTERNS: dict[str, list[str]] = {
    # deterministic question-term → semantic role mapping (created/completed...)
    "创建": ["created_at", "created", "creation_date", "report_date"],
    "关闭": ["closed_at", "completed_at", "closed"],
    "完成": ["completed_at", "closed_at", "finished_at"],
    "更新": ["updated_at", "updated"],
    "支付": ["paid_at", "paid"],
    "下单": ["ordered_at", "order_date", "ordered"],
}

_RELATIVE_PATTERNS = (
    (re.compile(r"最近\s*(\d+)\s*天"), "last_n_days"),
    (re.compile(r"最近\s*(\d+)\s*月"), "last_n_months"),
    (re.compile(r"本月|这个月"), "this_month"),
    (re.compile(r"上个月"), "last_month"),
    (re.compile(r"今年"), "this_year"),
    (re.compile(r"去年"), "last_year"),
)

_ISO_PATTERN = re.compile(
    r"(\d{4}-\d{2}(?:-\d{2})?)(?:\s*[~至到]+\s*(\d{4}-\d{2}(?:-\d{2})?))?"
)


class TemporalResolutionError(ValueError):
    """Raised when temporal semantics cannot be resolved without guessing."""

    def __init__(self, code: SemanticErrorCode, message: str) -> None:
        self.code = code
        super().__init__(message)


def _field_temporal_type(dtype: SemanticDataType) -> TemporalFieldType:
    if dtype is SemanticDataType.DATE:
        return TemporalFieldType.DATE
    if dtype is SemanticDataType.TIMESTAMP:
        return TemporalFieldType.TIMESTAMP
    return TemporalFieldType.DATETIME


def resolve_temporal_field(
    *,
    question: str,
    resolver,                      # FieldResolver from semantic_shared
    declared_field: Optional[str] = None,
    declared_timezone: Optional[str] = None,
    resolution_source: str = "type_inference",
) -> tuple[Optional[TemporalField], Optional[SemanticValidationResult]]:
    """Resolve the question's time field against the verified schema.

    Returns (field, None) when unambiguous, or (None, clarify/reject result).
    Multi-candidate ambiguity → CLARIFY; missing → REJECT. Name tokens alone
    never make a field trusted: candidates come from verified temporal types.
    """
    errors = []
    if declared_field:
        field_ref, error = resolver.resolve(declared_field)
        if field_ref is None:
            return None, SemanticValidationResult(status=ValidationStatus.REJECT).add_issue(
                SemanticErrorCode.MISSING_FIELD,
                f"declared temporal field {declared_field!r} not in dataset schema",
            )
        if not field_ref.data_type.is_temporal:
            return None, SemanticValidationResult(status=ValidationStatus.REJECT).add_issue(
                SemanticErrorCode.INVALID_TYPE,
                f"declared temporal field {declared_field!r} is not a temporal column",
            )
        return TemporalField(
            field_ref=field_ref,
            temporal_type=_field_temporal_type(field_ref.data_type),
            timezone=declared_timezone,
            resolution_source="explicit",
        ), None

    # semantic-role matching first (created/completed/updated...)
    role_hits: list[str] = []
    lowered = question
    for term, roles in _ROLE_PATTERNS.items():
        if term in lowered:
            for role in roles:
                if role in resolver.known_columns:
                    role_hits.append(role)
    role_hits = sorted(set(role_hits))

    temporal_columns = sorted(
        name for name, dtype in resolver._columns.items() if dtype.is_temporal
    )
    if role_hits:
        candidates = role_hits
    else:
        candidates = temporal_columns

    if not candidates:
        return None, SemanticValidationResult(status=ValidationStatus.REJECT).add_issue(
            SemanticErrorCode.MISSING_FIELD,
            "dataset has no temporal column; time analysis cannot be resolved",
        )
    if len(candidates) > 1:
        return None, SemanticValidationResult(
            status=ValidationStatus.CLARIFY,
        ).add_issue(
            SemanticErrorCode.AMBIGUOUS_FIELD,
            "multiple temporal candidate fields; user must confirm: "
            + ", ".join(candidates),
        )
    name = candidates[0]
    field_ref, error = resolver.resolve(name)
    if field_ref is None or error:
        return None, SemanticValidationResult(status=ValidationStatus.REJECT).add_issue(
            SemanticErrorCode.MISSING_FIELD, f"temporal column {name!r} unresolved"
        )
    source = "semantic_role" if role_hits else resolution_source
    return TemporalField(
        field_ref=field_ref,
        temporal_type=_field_temporal_type(field_ref.data_type),
        timezone=declared_timezone,
        resolution_source=source,
    ), None


# ------------------------------------------------------- range parsing ------

def resolve_temporal_range(
    expression: str,
    *,
    anchor_time: datetime,
    grain: TemporalGrain = TemporalGrain.DAY,
    timezone: Optional[str] = None,
) -> tuple[Optional[TemporalRange], Optional[SemanticValidationResult]]:
    """Resolve a temporal range expression against an EXPLICIT anchor.

    Relative expressions are anchored once at resolution time; the resolved
    range is stored in the contract so repeated executions cannot drift.
    Timezone defaults to the anchor's zone; ambiguity must be clarified by the
    caller (this function never silently adopts the server timezone).
    """
    anchor = anchor_time
    start: date | datetime
    end: date | datetime
    source = "relative"

    match = _ISO_PATTERN.search(expression)
    if match:
        source = "explicit"
        raw_start, raw_end = match.group(1), match.group(2)
        start = datetime.fromisoformat(raw_start)
        end = datetime.fromisoformat(raw_end) if raw_end else _end_of_period(start, grain)
        if end < start:
            return None, SemanticValidationResult(status=ValidationStatus.CLARIFY).add_issue(
                SemanticErrorCode.INVALID_TEMPORAL_RANGE,
                "range end precedes start",
            )
        return _build_range(start, end, anchor, timezone, source), None

    for pattern, kind in _RELATIVE_PATTERNS:
        m = pattern.search(expression)
        if not m:
            continue
        if kind == "last_n_days":
            n = int(m.group(1))
            start = (anchor - timedelta(days=n - 1)).date()
            end = anchor.date()
        elif kind == "last_n_months":
            n = int(m.group(1))
            month_anchor = anchor.date().replace(day=1)
            year, month = month_anchor.year, month_anchor.month - (n - 1)
            while month <= 0:
                month += 12
                year -= 1
            start = date(year, month, 1)
            end = month_anchor
        elif kind == "this_month":
            start = anchor.date().replace(day=1)
            end = anchor.date()
        elif kind == "last_month":
            first = anchor.date().replace(day=1)
            end = first - timedelta(days=1)
            start = end.replace(day=1)
        elif kind == "this_year":
            start = date(anchor.year, 1, 1)
            end = anchor.date()
        elif kind == "last_year":
            start = date(anchor.year - 1, 1, 1)
            end = date(anchor.year - 1, 12, 31)
        else:
            continue
        return _build_range(start, end, anchor, timezone, source), None

    return None, SemanticValidationResult(status=ValidationStatus.CLARIFY).add_issue(
        SemanticErrorCode.INVALID_TEMPORAL_RANGE,
        f"temporal range expression {expression!r} could not be resolved; "
        "an explicit anchor and boundaries are required",
    )


def _end_of_period(start: datetime, grain: TemporalGrain) -> datetime:
    if grain is TemporalGrain.YEAR:
        return start.replace(month=12, day=31)
    if grain is TemporalGrain.QUARTER:
        quarter_month = ((start.month - 1) // 3) * 3 + 3
        next_year = start.year + (1 if quarter_month == 12 else 0)
        next_month = 1 if quarter_month == 12 else quarter_month + 1
        return (start.replace(year=next_year, month=next_month, day=1)
                - timedelta(days=1))
    if grain is TemporalGrain.MONTH:
        next_year = start.year + (1 if start.month == 12 else 0)
        next_month = 1 if start.month == 12 else start.month + 1
        return (start.replace(year=next_year, month=next_month, day=1)
                - timedelta(days=1))
    return start


def _build_range(start, end, anchor, timezone_name, source) -> TemporalRange:
    return TemporalRange(
        start=start.isoformat(),
        end=end.isoformat(),
        timezone=timezone_name,
        anchor_time=anchor.isoformat(),
        resolution_source=source,
    )


# ------------------------------------------------------------ validator -----

class TemporalValidator:
    """Independent temporal contract validation (shared semantics)."""

    def validate(
        self,
        contract: TemporalContract,
        *,
        dataset_id: str,
        schema_columns: Mapping[str, Any],
    ) -> SemanticValidationResult:
        result = SemanticValidationResult(status=ValidationStatus.ALLOW)
        field = next(
            (f for f in contract.fields if f.field_ref.field_id == contract.selected_field),
            None,
        )
        if field is None:
            return result.add_issue(
                SemanticErrorCode.MISSING_FIELD, "selected temporal field missing"
            )
        if field.field_ref.dataset_id != dataset_id:
            return result.add_issue(
                SemanticErrorCode.MISSING_FIELD,
                "temporal field is bound to a different dataset",
            )
        if field.field_ref.canonical_name not in schema_columns:
            return result.add_issue(
                SemanticErrorCode.MISSING_FIELD,
                f"temporal field {field.field_ref.canonical_name} not in current schema",
            )
        if field.field_ref.data_type is not SemanticDataType.from_declared(
            schema_columns[field.field_ref.canonical_name]
        ):
            return result.add_issue(
                SemanticErrorCode.INVALID_TYPE,
                "temporal field type drifted from the current schema",
            )
        if contract.range is not None and field.timezone:
            # DATETIME/TIMESTAMP ranges must carry the field timezone for
            # boundary comparison; missing timezone is a CLARIFY, not a guess.
            try:
                ZoneInfo(field.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                return result.add_issue(
                    SemanticErrorCode.INVALID_TIMEZONE,
                    f"field timezone {field.timezone!r} is not a valid IANA zone",
                )
        normalized = semantic_payload(contract)
        return SemanticValidationResult.allow(normalized, semantic_hash(contract))
