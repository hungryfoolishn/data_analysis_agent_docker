"""P1 Preflight Stage 5: Growth Rate comparison contract (P1-03)."""
from __future__ import annotations
from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict, model_validator
from langgraph_langchain.analysis_intelligence.semantic_shared import semantic_hash
from langgraph_langchain.analysis_intelligence.temporal import TemporalGrain


class ComparisonType(str, Enum):
    MOM = "mom"; QOQ = "qoq"; YOY = "yoy"; WOW = "wow"; CUSTOM = "custom"


class AlignmentPolicy(str, Enum):
    NATURAL_PERIOD = "natural_period"; EXACT_DATE = "exact_date"


class MissingComparisonPolicy(str, Enum):
    NULL = "null"; OMIT = "omit"; ERROR = "error"


class ZeroBasePolicy(str, Enum):
    NULL = "null"; UNDEFINED = "undefined"; CLARIFY = "clarify"; ERROR = "error"


class NullBasePolicy(str, Enum):
    NULL = "null"; OMIT = "omit"; ERROR = "error"


class GrowthComparisonContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    contract_version: str = "1.1.0"
    dataset_id: str
    comparison_type: ComparisonType
    grain: TemporalGrain
    offset: Optional[int] = None
    zero_base_policy: ZeroBasePolicy
    null_base_policy: NullBasePolicy
    missing_comparison_policy: MissingComparisonPolicy
    alignment_policy: AlignmentPolicy = AlignmentPolicy.NATURAL_PERIOD
    timezone: Optional[str] = None
    definition_version: str = "1.1.0"
    allow_incomplete_current: bool = False

    @model_validator(mode="after")
    def _validate(self):
        if self.comparison_type is ComparisonType.CUSTOM and self.offset is None:
            raise ValueError("custom comparison requires an explicit offset")
        grain_map = {ComparisonType.MOM: TemporalGrain.MONTH,
                     ComparisonType.QOQ: TemporalGrain.QUARTER,
                     ComparisonType.YOY: TemporalGrain.YEAR,
                     ComparisonType.WOW: TemporalGrain.WEEK}
        if self.comparison_type in grain_map and self.grain is not grain_map[self.comparison_type]:
            raise ValueError(f"{self.comparison_type.value} requires grain={grain_map[self.comparison_type].value}")
        return self

    def semantic_hash(self):
        return semantic_hash({
            "dataset_id": self.dataset_id,
            "comparison_type": self.comparison_type.value,
            "grain": self.grain.value,
            "zero_base_policy": self.zero_base_policy.value,
            "null_base_policy": self.null_base_policy.value,
            "missing_comparison_policy": self.missing_comparison_policy.value,
            "alignment_policy": self.alignment_policy.value,
            "definition_version": self.definition_version,
        })


class ZeroBaseStatus(str, Enum):
    NORMAL = "normal"; BOTH_ZERO = "both_zero"; PREVIOUS_ZERO = "previous_zero"
    PREVIOUS_NULL = "previous_null"; CURRENT_NULL = "current_null"
    PREVIOUS_NEGATIVE = "previous_negative"; MISSING_PERIOD = "missing_period"
