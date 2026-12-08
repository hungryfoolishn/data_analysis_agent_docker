"""P1 Preflight Stage 4: Temporal x Predicate composition contract (P1-11)."""
from __future__ import annotations
from datetime import datetime
from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict
from langgraph_langchain.analysis_intelligence.predicate import PredicateNode
from langgraph_langchain.analysis_intelligence.temporal import TemporalRange


class CompositionStatus(str, Enum):
    ALLOW = "allow"; CLARIFY = "clarify"; REJECT = "reject"; EMPTY_RESULT = "empty_result"


class CompositionResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: CompositionStatus
    effective_start: Optional[str] = None
    effective_end: Optional[str] = None
    merged_from: list = []
    reasons: list = []


def _extract_time_conditions(node, time_column):
    conditions = []
    if node.op in ("and", "or"):
        for child in node.args or []:
            conditions.extend(_extract_time_conditions(child, time_column))
    elif node.op in ("gt", "gte", "lt", "lte", "eq") and node.column == time_column:
        conditions.append((node.op, node.value))
    return conditions


def compose_temporal_predicate(temporal_range, predicate, *, time_column):
    if temporal_range is None or predicate is None:
        return CompositionResult(status=CompositionStatus.ALLOW,
                                 merged_from=["temporal_range"] if temporal_range else [])
    tr_start = datetime.fromisoformat(temporal_range.start)
    tr_end = datetime.fromisoformat(temporal_range.end)
    conditions = _extract_time_conditions(predicate, time_column)
    if not conditions:
        return CompositionResult(status=CompositionStatus.ALLOW,
                                 effective_start=temporal_range.start,
                                 effective_end=temporal_range.end,
                                 merged_from=["temporal_range"])
    eff_start = tr_start; eff_end = tr_end; conflicting = False
    for op, value in conditions:
        qv = datetime.fromisoformat(str(value))
        if op in ("gt", "gte"):
            if qv > eff_start: eff_start = qv
            elif qv >= eff_end: conflicting = True
        elif op in ("lt", "lte"):
            if qv < eff_end: eff_end = qv
            elif qv <= eff_start: conflicting = True
        elif op == "eq":
            if eff_start <= qv <= eff_end: eff_start = qv; eff_end = qv
            else: conflicting = True
    if conflicting or eff_start > eff_end:
        return CompositionResult(status=CompositionStatus.EMPTY_RESULT,
                                 reasons=["temporal range and query predicate have no overlap"])
    return CompositionResult(status=CompositionStatus.ALLOW,
                             effective_start=eff_start.isoformat(),
                             effective_end=eff_end.isoformat(),
                             merged_from=["temporal_range", "query_predicate"])
