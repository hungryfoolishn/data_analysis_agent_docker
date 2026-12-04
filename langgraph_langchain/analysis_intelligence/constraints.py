"""Constraint-aware planning (V1.0, P3).

Bridges a validated AnalysisIntent to the existing allowlisted plan contract
(``runtime.general_planner``), enforcing metric/dimension compatibility BEFORE a plan
can execute. Plans reference their intent and can never rewrite the user goal.
Revisions are explicit, bounded and auditable.
"""
from __future__ import annotations

from typing import Mapping, Optional, Sequence
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from langgraph_langchain.analysis_intelligence.intent import (
    AnalysisIntent,
    AnalysisType,
    IntentStatus,
)
from langgraph_langchain.analysis_intelligence.semantic_contracts import (
    CompatibilityStatus,
    CompatibilityValidator,
    SemanticRegistry,
)
from langgraph_langchain.runtime.general_planner import (
    PLAN_OPERATIONS,
    GeneralAnalysisPlan,
    GeneralPlanStep,
    validate_general_plan,
)


class PlanningBlockedError(ValueError):
    """Raised when an intent cannot legally become a plan."""

    def __init__(self, reasons: Sequence[str]) -> None:
        self.reasons = list(reasons)
        super().__init__("; ".join(self.reasons))


class PlanningOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent_id: str
    plan: Optional[GeneralAnalysisPlan] = None
    blocked_reasons: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    revision_count: int = 0


_AGG_BY_CONTRACT = {
    "sum": "sum",
    "count": "count",
    "average": "mean",
    "distinct_count": "count",
    "ratio": "mean",  # ratio re-computation is governed by validation_rules; the
    # deterministic operation layer recomputes from numerator/denominator columns.
}


class IntentPlanner:
    """Intent -> validated GeneralAnalysisPlan with semantic constraint checks."""

    def __init__(
        self,
        registry: SemanticRegistry,
        *,
        compatibility: Optional[CompatibilityValidator] = None,
    ) -> None:
        self._registry = registry
        self._compatibility = compatibility or CompatibilityValidator(registry)

    def plan_from_intent(
        self,
        intent: AnalysisIntent,
        *,
        input_asset_ids: Sequence[str],
        asset_columns: Mapping[str, Sequence[str]],
        time_column: Optional[str] = None,
    ) -> PlanningOutcome:
        blocked: list[str] = []
        preconditions: list[str] = []
        if intent.status in (IntentStatus.NEEDS_CLARIFICATION, IntentStatus.UNSUPPORTED):
            raise PlanningBlockedError(
                [*intent.status_reasons, "cannot plan for an unresolved or unsupported intent"]
            )
        if intent.status is IntentStatus.NEEDS_EXPLORATION:
            raise PlanningBlockedError(
                [
                    *intent.status_reasons,
                    "exploration required before planning: resolve unknowns from the data first",
                ]
            )
        metric_ids = intent.metric_ids()
        if not metric_ids and intent.analysis_type is not AnalysisType.OVERVIEW:
            raise PlanningBlockedError(["intent resolved no metric; cannot plan"])

        # Semantic constraint gate: every metric x dimension combination must be
        # VALID (CONDITIONAL requires explicit precondition acknowledgment).
        for metric_id in metric_ids:
            contract = self._registry.metric(metric_id)
            if contract is None or not contract.source.is_trusted:
                blocked.append(f"metric {metric_id} lacks a trusted contract")
                continue
            missing = [c for c in contract.required_columns if not any(
                c in columns for columns in asset_columns.values()
            )]
            if missing:
                blocked.append(
                    f"metric {metric_id} requires columns {missing} not present in the asset"
                )
            for dim_id in intent.dimension_ids():
                report = self._compatibility.check(
                    metric_id, dim_id, data_asset_id=input_asset_ids[0] if input_asset_ids else None
                )
                if report.status is CompatibilityStatus.INVALID:
                    blocked.append(
                        f"invalid combination {metric_id} x {dim_id}: {report.reason}"
                    )
                elif report.status is CompatibilityStatus.UNKNOWN:
                    blocked.append(
                        f"unverified combination {metric_id} x {dim_id}: {report.reason}"
                    )
                elif report.status is CompatibilityStatus.CONDITIONAL:
                    preconditions.extend(report.preconditions)
        # Product-validation fix (G3): explicit user filters are part of the
        # analysis semantics. They must be applied by the plan (filter steps)
        # or block planning — silently dropping them produced wrong numbers.
        all_asset_columns = {
            column for columns in asset_columns.values() for column in columns
        }
        parsed_filters: list[tuple[str, str, object]] = []
        for filter_column, raw in intent.filters.items():
            physical_column = self._resolve_filter_column(filter_column, intent)
            if physical_column is None or physical_column not in all_asset_columns:
                blocked.append(
                    f"filter column {filter_column} not present in the asset"
                )
                continue
            filter_column = physical_column
            raw_stripped = raw.strip()
            if raw_stripped.startswith(">"):
                operator = "gt"
                value: object = raw_stripped[1:].strip()
            elif raw_stripped.startswith("<"):
                operator = "lt"
                value = raw_stripped[1:].strip()
            else:
                operator = "eq"
                value = raw_stripped
            try:
                value = float(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                pass
            parsed_filters.append((filter_column, operator, value))
        if blocked:
            raise PlanningBlockedError(blocked)

        if intent.analysis_type is AnalysisType.DRILL_DOWN and intent.drill_down:
            report = self._compatibility.check_drill_down(
                metric_ids[0],
                intent.drill_down.parent_dimension,
                intent.drill_down.child_dimension,
                data_asset_id=input_asset_ids[0] if input_asset_ids else None,
            )
            if report.status is not CompatibilityStatus.VALID:
                raise PlanningBlockedError([f"drill-down blocked: {report.reason}"])

        plan = self._build_plan(intent, input_asset_ids, asset_columns, time_column, parsed_filters)
        errors = validate_general_plan(plan, asset_columns=asset_columns)
        if errors:
            raise PlanningBlockedError([f"generated plan failed validation: {e}" for e in errors])
        return PlanningOutcome(
            intent_id=intent.intent_id,
            plan=plan,
            preconditions=preconditions,
        )

    def _resolve_filter_column(self, term: str, intent: AnalysisIntent) -> Optional[str]:
        """Resolve a filter column term to a physical asset column.

        The intent parser records the matched registry term (which may be an
        alias such as 缺陷数量), so filter terms are resolved through the
        registry: metric aliases map to the metric value column, dimension
        aliases map to their source column. Physical column names pass through.
        """
        if term in intent.metric_ids():
            return self._value_column(term)
        metric, _ = self._registry.resolve_metric(term)
        if metric is not None:
            return self._value_column(metric.metric_id)
        dimension, _ = self._registry.resolve_dimension(term)
        if dimension is not None and dimension.source_column:
            return dimension.source_column
        return term

    def _value_column(self, metric_id: str) -> str:
        contract = self._registry.metric(metric_id)
        if contract is None:
            return metric_id
        if contract.numerator and contract.denominator:
            return contract.numerator
        return contract.required_columns[-1]

    def _build_plan(
        self,
        intent: AnalysisIntent,
        input_asset_ids: Sequence[str],
        asset_columns: Mapping[str, Sequence[str]],
        time_column: Optional[str],
        parsed_filters: Optional[list[tuple[str, str, object]]] = None,
    ) -> GeneralAnalysisPlan:
        asset_id = input_asset_ids[0]
        steps: list[GeneralPlanStep] = []
        inspect = GeneralPlanStep(
            step_id=f"step_{uuid4().hex}",
            operation="inspect",
            input_refs=[asset_id],
            parameters={},
            expected_output="dataframe",
            depends_on=[],
            rationale="Inspect the registered input before analysis.",
        )
        steps.append(inspect)
        previous = inspect.step_id
        metric_id = intent.metric_ids()[0] if intent.metric_ids() else None
        contract = self._registry.metric(metric_id) if metric_id else None
        value_column = self._value_column(metric_id) if metric_id else ""
        agg = _AGG_BY_CONTRACT.get(contract.aggregation if contract else "sum", "sum")

        def add_step(
            operation: str,
            parameters: dict,
            depends: list[str],
            rationale: str,
            input_refs: Optional[list[str]] = None,
        ) -> str:
            step = GeneralPlanStep(
                step_id=f"step_{uuid4().hex}",
                operation=operation,
                input_refs=input_refs if input_refs is not None else [asset_id],
                parameters=parameters,
                # Product-validation fix: the declared output type must match
                # the operation spec (e.g. summarize emits "metric"); a
                # hardcoded "dataframe" made every summarize plan invalid.
                expected_output=PLAN_OPERATIONS[operation]["output"],
                depends_on=depends,
                rationale=rationale,
            )
            steps.append(step)
            return step.step_id

        for filter_column, operator, value in parsed_filters or []:
            previous = add_step(
                "filter",
                {"column": filter_column, "operator": operator, "value": value},
                [previous],
                f"Apply user filter {filter_column} {operator} {value}",
            )
        dim_id = intent.dimensions[0].entity_id if intent.dimensions else None
        if intent.analysis_type is AnalysisType.DRILL_DOWN and intent.drill_down:
            # Drill-down is a hierarchical breakdown along the verified
            # parent-child path: one multi-key aggregation over the source
            # frame.  Sequential single-key aggregations would lose the child
            # column after the first transform and are not executable.
            add_step(
                "group_aggregate",
                {
                    "group_by": [
                        intent.drill_down.parent_dimension,
                        intent.drill_down.child_dimension,
                    ],
                    "metric": value_column,
                    "agg": agg,
                },
                [previous],
                (
                    f"Hierarchical drill-down [{intent.drill_down.parent_dimension}, "
                    f"{intent.drill_down.child_dimension}] "
                    f"(verified relationship path)"
                ),
            )
        elif intent.analysis_type is AnalysisType.RANKING and intent.ranking:
            aggregated_column = value_column
            if dim_id:
                previous = add_step(
                    "group_aggregate",
                    {"group_by": dim_id, "metric": value_column, "agg": agg},
                    [previous],
                    f"Aggregate {value_column} by {dim_id} before ranking (collection scope)",
                )
                # group_aggregate renames the value column to f"{metric}_{agg}".
                aggregated_column = f"{value_column}_{agg}"
            params: dict = {
                "by": aggregated_column,
                "ascending": intent.ranking.direction == "asc",
            }
            if intent.ranking.top_n:
                params["top_n"] = intent.ranking.top_n
            sort_refs = (
                [f"{previous}.output"] if previous != inspect.step_id else None
            )
            add_step(
                "sort",
                params,
                [previous],
                "Rank by metric value; TopN enforced at presentation",
                input_refs=sort_refs,
            )
        elif intent.analysis_type is AnalysisType.TREND:
            if not time_column:
                raise PlanningBlockedError(
                    ["trend planning requires a verified time column; explore the data first"]
                )
            add_step(
                "trend",
                {"time_column": time_column, "value_column": value_column},
                [previous],
                "Time trend over the verified time column",
            )
        elif dim_id:
            add_step(
                "group_aggregate",
                {"group_by": dim_id, "metric": value_column, "agg": agg},
                [previous],
                f"Aggregate {value_column} by {dim_id}",
            )
        else:
            add_step(
                "summarize",
                {"metric": value_column, "agg": agg},
                [previous],
                f"Summarize {value_column}",
            )
        return GeneralAnalysisPlan(
            user_goal=intent.user_goal,
            input_asset_ids=list(input_asset_ids),
            steps=steps,
        )


class PlanRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision_id: str
    revision_index: int
    reason: str
    trigger_evidence: list[str] = Field(default_factory=list)
    previous_plan_id: Optional[str] = None
    new_plan_id: str
    changed_task_ids: list[str] = Field(default_factory=list)
    preserved_result_task_ids: list[str] = Field(default_factory=list)


class PlanRevisionLedger:
    """Bounded, auditable plan revisions.

    - MAX_REVISIONS total per analysis; further revision attempts are refused.
    - Every revision records reason, trigger evidence, previous/new plan ids and
      which task results are preserved (successful results are never dropped).
    - The user goal is immutable across revisions.
    """

    MAX_REVISIONS = 3

    def __init__(self, *, user_goal: str) -> None:
        self._user_goal = user_goal
        self._revisions: list[PlanRevision] = []

    @property
    def revisions(self) -> list[PlanRevision]:
        return list(self._revisions)

    @property
    def exhausted(self) -> bool:
        return len(self._revisions) >= self.MAX_REVISIONS

    def record(
        self,
        *,
        reason: str,
        trigger_evidence: Sequence[str],
        previous_plan_id: Optional[str],
        new_plan_id: str,
        changed_task_ids: Sequence[str] = (),
        preserved_result_task_ids: Sequence[str] = (),
    ) -> PlanRevision:
        if self.exhausted:
            raise PlanningBlockedError(
                [
                    f"plan revision budget exhausted ({self.MAX_REVISIONS}); "
                    "the analysis must terminate with its current results"
                ]
            )
        revision = PlanRevision(
            revision_id=f"rev_{uuid4().hex}",
            revision_index=len(self._revisions) + 1,
            reason=reason,
            trigger_evidence=list(trigger_evidence),
            previous_plan_id=previous_plan_id,
            new_plan_id=new_plan_id,
            changed_task_ids=list(changed_task_ids),
            preserved_result_task_ids=list(preserved_result_task_ids),
        )
        self._revisions.append(revision)
        return revision

    def assert_goal_unchanged(self, new_goal: str) -> None:
        if new_goal != self._user_goal:
            raise PlanningBlockedError(
                ["plan revision attempted to rewrite the user goal; refused"]
            )
