"""Bridge the product semantic layer into the Analysis Intelligence V1.0 chain.

Product-validation G1 remediation: before this module existed, the V1.0
intelligence chain (semantic contracts -> intent -> constraint-checked plan ->
exploration fold-back) was consumed only by tests and the evaluation harness —
the product planning entry (`analysis_workflow.prepare_file_analysis`) went
straight to the legacy DeterministicAnalysisPlanner.

This module closes that gap without changing any frozen behavior:

1. The product's `SemanticResolution` (already produced by the
   SemanticContextProvider protocol) is bridged into a `SemanticRegistry`.
   Only definitions that bind to real asset columns are bridged; everything
   ambiguous is skipped with an explicit reason (never guessed).
2. The user goal is resolved into an intent; NEEDS_EXPLORATION unknowns are
   verified against the real asset profile through the SAME exploration trust
   path used everywhere else, and folded back into the intent.
3. The IntentPlanner emits a GeneralAnalysisPlan that the authoritative
   `validate_general_plan` accepts; any block or unresolved unknown degrades
   to the legacy planner with the full trace preserved for auditability.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

import pandas as pd

from langgraph_langchain.analysis_intelligence.confirmation import (
    ConfirmationAction,
    canonical_payload_hash,
)
from langgraph_langchain.analysis_intelligence.constraints import (
    IntentPlanner,
    PlanningBlockedError,
    PlanningClarificationError,
    PlanningUnsupportedError,
)
from langgraph_langchain.analysis_intelligence.exploration import (
    ExplorationDecider,
    ExplorationLedger,
    ExplorationQuestion,
    SchemaExplorationEngine,
    SchemaProfile,
)
from langgraph_langchain.analysis_intelligence.intent import (
    AnalysisIntent,
    IntentResolver,
    IntentStatus,
)
from langgraph_langchain.analysis_intelligence.semantic_contracts import (
    CountKind,
    CountSpec,
    DimensionContract,
    DimensionRelationship,
    MetricContract,
    MetricKind,
    RatioSpec,
    RelationshipType,
    SemanticRegistry,
    TrustLevel,
    ValidationStatus,
)
from langgraph_langchain.runtime.general_planner import GeneralAnalysisPlan
from langgraph_langchain.semantic.models import SemanticResolution

_ADDITIVE_AGGREGATIONS = {"additive": "sum", "semi_additive": "sum"}
_KIND_BY_AGGREGATION = {"count": MetricKind.COUNT, "average": MetricKind.AVERAGE}


def _identifier(value: str) -> Optional[str]:
    """Normalize an external id into a contract-safe identifier, or None."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")
    if not cleaned or not re.match(r"^[a-z][a-z0-9_]{1,63}$", cleaned):
        return None
    return cleaned


@dataclass(frozen=True)
class RegistryBridge:
    registry: SemanticRegistry
    skipped: list[str] = field(default_factory=list)
    # V1.1: structured ambiguity/reject channels (never mixed into "skipped").
    ambiguities: list[str] = field(default_factory=list)
    missing_columns: list[str] = field(default_factory=list)


def _payload_confirmation_valid(
    events: Sequence[Mapping[str, Any]],
    *,
    actor_id: Optional[str],
    session_id: Optional[str],
    dataset_id: str,
    payload_hash: str,
) -> bool:
    """Verify a payload-level ConfirmationEvent against the caller-supplied
    trusted event set (from the runtime confirmation ledger).

    Fail closed: without an authenticated actor/session binding, exact dataset
    identity and an exact payload-hash match there is no confirmation.
    """
    if not actor_id or not session_id:
        return False
    for event in events:
        if event.get("action") != ConfirmationAction.CONFIRMED.value:
            continue
        if event.get("actor_id") != actor_id:
            continue
        if event.get("session_id") != session_id:
            continue
        if event.get("dataset_id") != dataset_id:
            continue
        if event.get("confirmed_payload_hash") != payload_hash:
            continue
        return True
    return False


def _count_spec_from_ref(
    execution_ref: Mapping[str, Any], declared_column: Optional[str]
) -> tuple[Optional[CountSpec], Optional[str]]:
    """Build a structured count spec from a metric execution_ref.

    Returns (spec, error). A declared count_spec payload is authoritative; the
    legacy ``aggregation: count`` maps to a non-null count (the exact semantics
    the runtime has always executed for ``count``). A distinct spec without an
    entity key is an explicit error — it must never silently become a row count.
    """
    payload = execution_ref.get("count_spec")
    if isinstance(payload, dict):
        try:
            spec = CountSpec.model_validate(payload)
        except Exception as exc:  # noqa: BLE001 - surfaced as ambiguity
            return None, str(exc)
        if spec.count_kind is CountKind.NON_NULL and not spec.source_field and declared_column:
            spec = spec.model_copy(update={"source_field": declared_column})
        return spec, None
    if execution_ref.get("aggregation") == "count":
        if not declared_column:
            return None, "count metric without a declared column"
        return CountSpec(count_kind=CountKind.NON_NULL, source_field=declared_column), None
    return None, None


def _ratio_spec_from_ref(
    execution_ref: Mapping[str, Any],
) -> tuple[Optional[RatioSpec], Optional[str]]:
    """Build a structured ratio spec from a metric execution_ref.

    The ratio_policy is mandatory: a ratio declaration without an explicit
    policy is an ambiguity that must be clarified, never defaulted.
    """
    payload = execution_ref.get("ratio_spec")
    if isinstance(payload, dict):
        try:
            return RatioSpec.model_validate(payload), None
        except Exception as exc:  # noqa: BLE001 - surfaced as ambiguity
            return None, str(exc)
    numerator = execution_ref.get("numerator")
    denominator = execution_ref.get("denominator")
    policy = execution_ref.get("ratio_policy")
    if isinstance(numerator, dict) and isinstance(denominator, dict) and policy:
        try:
            spec = RatioSpec(
                numerator=numerator, denominator=denominator, ratio_policy=policy
            )
        except Exception as exc:  # noqa: BLE001 - surfaced as ambiguity
            return None, str(exc)
        return spec, None
    return None, None


def build_registry_from_resolution(
    resolution: SemanticResolution,
    *,
    data_asset_id: str,
    known_columns: Sequence[str],
    confirmation_events: Optional[Sequence[Mapping[str, Any]]] = None,
    principal: Optional[Mapping[str, Any]] = None,
) -> RegistryBridge:
    """Bridge a product SemanticResolution into a V1.0 SemanticRegistry.

    Only definitions that bind unambiguously to physical asset columns are
    bridged; ambiguous definitions are skipped with recorded reasons instead of
    being guessed (semantic honesty invariant).
    """
    registry = SemanticRegistry()
    skipped: list[str] = []
    ambiguities: list[str] = []
    missing_columns: list[str] = []
    columns = {str(column) for column in known_columns}
    # R0-A (F-01): trust is NEVER derived from a provider string. Declared
    # semantic providers keep trusted_definition; bootstrap-origin semantics
    # are untrusted (INFERRED) unless a verified ConfirmationEvent for the
    # exact confirmed payload exists in the caller-supplied trusted event set.
    trust_level = TrustLevel.TRUSTED_DEFINITION
    payload_hash = canonical_payload_hash(
        {
            "metric_definitions": [
                metric.model_dump(mode="json")
                for metric in resolution.metric_definitions
            ],
            "dimensions": [
                dimension.model_dump(mode="json")
                for dimension in resolution.dimensions
            ],
        }
    )
    payload_confirmed = False
    if resolution.provider == "semantic_bootstrap" and confirmation_events:
        payload_confirmed = _payload_confirmation_valid(
            confirmation_events,
            actor_id=principal.get("owner_id") if principal else None,
            session_id=principal.get("session_id") if principal else None,
            dataset_id=data_asset_id,
            payload_hash=payload_hash,
        )

    dimension_ids_by_entity: dict[str, list[str]] = {}
    bridged_dimensions: dict[str, str] = {}  # entity_id -> first source column
    for entity in resolution.entities:
        mapped = [
            _identifier(dim_id)
            for dim_id in (entity.dimensions or entity.grain or [])
        ]
        mapped = [m for m in mapped if m]
        if mapped:
            dimension_ids_by_entity[entity.id] = mapped

    # --- dimensions ---
    for dimension in resolution.dimensions:
        source_field = dimension.source_field
        if not source_field or source_field not in columns:
            skipped.append(
                f"dimension {dimension.id}: source_field {source_field!r} not in asset columns"
            )
            if source_field:
                missing_columns.append(str(source_field))
            continue
        dimension_id = _identifier(source_field)
        if dimension_id is None:
            skipped.append(f"dimension {dimension.id}: unusable source_field identifier")
            continue
        aliases = [
            alias
            for alias in (dimension.display_name, dimension.id, *dimension.synonyms)
            if alias
        ]
        registry.register_dimension(
            DimensionContract(
                dimension_id=dimension_id,
                name=dimension.display_name or dimension.id,
                aliases=aliases,
                source="dataset_defined",
                source_column=source_field,
                data_asset_id=data_asset_id,
                confidence=1.0,
                validation_status=ValidationStatus.VERIFIED,
            )
        )
        if entity_id := dimension.entity_id:
            bridged_dimensions.setdefault(entity_id, dimension_id)

    # --- relationships (entity-level declarations mapped to verified
    # dimension paths only when both sides resolve to bridged columns) ---
    for relationship in resolution.relationships:
        if relationship.cardinality != "one-to-many":
            skipped.append(
                f"relationship {relationship.id}: unsupported cardinality {relationship.cardinality}"
            )
            continue
        parent_dim = bridged_dimensions.get(relationship.from_entity)
        child_dim = bridged_dimensions.get(relationship.to_entity)
        if not parent_dim or not child_dim or parent_dim == child_dim:
            skipped.append(
                f"relationship {relationship.id}: cannot map both entities to bridged dimensions"
            )
            continue
        registry.register_relationship(
            DimensionRelationship(
                relation_id=relationship.id,
                parent_dimension=parent_dim,
                child_dimension=child_dim,
                relationship_type=RelationshipType.PARENT_CHILD,
                mapping_key=parent_dim,
                validation_status=ValidationStatus.VERIFIED,
            )
        )

    # --- metrics ---
    for metric in resolution.metric_definitions:
        bridged = _bridge_metric(
            metric,
            resolution=resolution,
            columns=columns,
            registry=registry,
            bridged_dimensions=bridged_dimensions,
            data_asset_id=data_asset_id,
            skipped=skipped,
            ambiguities=ambiguities,
            missing_columns=missing_columns,
            trust_level=trust_level,
            payload_confirmed=payload_confirmed,
        )
        if bridged:
            continue

    return RegistryBridge(
        registry=registry,
        skipped=skipped,
        ambiguities=ambiguities,
        missing_columns=missing_columns,
    )


def _bridge_metric(
    metric,
    *,
    resolution,
    columns: set[str],
    registry: SemanticRegistry,
    bridged_dimensions: Mapping[str, str],
    data_asset_id: str,
    skipped: list[str],
    ambiguities: list[str],
    missing_columns: list[str],
    trust_level: TrustLevel = TrustLevel.TRUSTED_DEFINITION,
    payload_confirmed: bool = False,
) -> bool:
    """Bridge one metric definition; returns True when the metric is registered."""
    from langgraph_langchain.semantic.models import SemanticMetric

    assert isinstance(metric, SemanticMetric)
    execution_ref = metric.execution_ref or {}
    declared_column = execution_ref.get("column") or execution_ref.get("value_column")
    count_spec, count_error = _count_spec_from_ref(execution_ref, declared_column)
    ratio_spec, ratio_error = _ratio_spec_from_ref(execution_ref)
    aggregation = execution_ref.get("aggregation")
    if not aggregation:
        aggregation = _ADDITIVE_AGGREGATIONS.get(metric.additivity, "average")

    if ratio_error:
        ambiguities.append(f"metric {metric.id}: {ratio_error}")
        return False
    if count_error:
        if "entity" in count_error or "source_field" in count_error:
            ambiguities.append(
                f"metric {metric.id}: distinct count without an entity key; the entity "
                "key must be clarified (never degrade to a row count)"
            )
        else:
            ambiguities.append(f"metric {metric.id}: {count_error}")
        return False

    if aggregation == "ratio" and ratio_spec is None and count_spec is None:
        ambiguities.append(
            f"metric {metric.id}: ratio declared without an explicit ratio_policy "
            "(ratio_of_sums vs average_of_ratios); clarify before planning"
        )
        return False
    if aggregation == "distinct_count" and count_spec is None:
        ambiguities.append(
            f"metric {metric.id}: distinct_count without an entity key; clarify instead "
            "of degrading to a row count"
        )
        return False

    # Required physical columns.
    if ratio_spec is not None:
        required_columns = [ratio_spec.numerator.column, ratio_spec.denominator.column]
    elif count_spec is not None:
        required_columns = [
            column
            for column in (
                [count_spec.source_field] if count_spec.source_field else []
            )
            + ([count_spec.condition.column] if count_spec.condition else [])
        ]
        if not required_columns and declared_column:
            required_columns = [declared_column]
    else:
        required_columns = [declared_column] if declared_column else []
    missing = [column for column in required_columns if column not in columns]
    if missing:
        skipped.append(
            f"metric {metric.id}: required column(s) {missing} not present in the asset"
        )
        missing_columns.extend(missing)
        return False

    value_column = declared_column or required_columns[0]
    compatible: list[str] = []
    for dim_id in metric.allowed_dimensions:
        mapped = _identifier(dim_id)
        entity_mapped = bridged_dimensions.get(dim_id)
        candidate = None
        if mapped and registry.dimension(mapped) is not None:
            candidate = mapped  # declared dimension bridged to the asset
        elif entity_mapped and registry.dimension(entity_mapped) is not None:
            candidate = entity_mapped  # entity-level mapping
        elif mapped and mapped in columns:
            # Domain-declared compatibility (semantic model fact); the
            # column exists in the asset. Whether the column is usable as
            # a dimension is proven by exploration before any plan uses it.
            candidate = mapped
        if candidate:
            compatible.append(candidate)
        else:
            skipped.append(
                f"metric {metric.id}: allowed dimension {dim_id!r} not bridged to the asset"
            )
    aliases = [
        alias for alias in (metric.display_name, metric.name, metric.id) if alias
    ]
    metric_identifier = _identifier(metric.id) or _identifier(metric.name)
    if metric_identifier is None:
        skipped.append(f"metric {metric.id}: unusable metric identifier")
        return False

    if count_spec is not None:
        metric_kind = (
            MetricKind.DISTINCT_COUNT
            if count_spec.count_kind is CountKind.DISTINCT
            else MetricKind.COUNT
        )
        definition_version = "1.1.0"
    elif ratio_spec is not None:
        metric_kind = MetricKind.RATIO
        definition_version = "1.1.0"
    else:
        metric_kind = _KIND_BY_AGGREGATION.get(aggregation, MetricKind.BASIC)
        definition_version = "1.0.0"
        if metric_kind is MetricKind.COUNT:
            definition_version = "1.0.0"

    contract_kwargs: dict = {}
    if count_spec is not None:
        contract_kwargs["count_spec"] = count_spec
    if ratio_spec is not None:
        contract_kwargs["ratio_spec"] = ratio_spec
        # legacy compatibility fields consumed by _value_column / validators
        contract_kwargs["numerator"] = ratio_spec.numerator.column
        contract_kwargs["denominator"] = ratio_spec.denominator.column
    contract = MetricContract(
        metric_id=metric_identifier,
        name=metric.name,
        aliases=aliases,
        metric_kind=metric_kind,
        aggregation=aggregation,
        required_columns=required_columns or [value_column],
        compatible_dimensions=compatible,
        supported_granularity=["monthly", "daily", "quarterly", "yearly"],
        source=(
            TrustLevel.USER_CONFIRMED
            if resolution.provider == "semantic_bootstrap" and payload_confirmed
            else (
                TrustLevel.INFERRED_CANDIDATE
                if resolution.provider == "semantic_bootstrap"
                else trust_level
            )
        ),
        confidence=(
            0.0
            if (
                resolution.provider == "semantic_bootstrap"
                and not payload_confirmed
            )
            else 1.0
        ),
        definition_version=definition_version,
        **contract_kwargs,
    )
    try:
        registry.register_metric(contract)
    except ValueError as exc:
        # Duplicate id / alias conflict: never silently pick one interpretation.
        ambiguities.append(f"metric {metric.id}: {exc}")
        return False
    return True


@dataclass(frozen=True)
class IntelligencePlanOutcome:
    general_plan: GeneralAnalysisPlan
    intent_status: str
    trace: list[str] = field(default_factory=list)
    admission: Any = None  # SemanticAdmissionDecision (runtime.semantic_admission)


@dataclass(frozen=True)
class IntelligenceClarifyOutcome:
    """The chain identified ambiguity and needs an explicit user decision.

    No plan is produced and nothing executes (semantic honesty invariant).
    """

    questions: list[str] = field(default_factory=list)
    candidates: dict = field(default_factory=dict)
    trace: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class IntelligenceRejectOutcome:
    """The chain refused to plan with explicit machine-readable reasons.

    Semantic refusals NEVER fall back to the legacy planner (R0-C).
    """

    reasons: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class IntelligenceUnsupportedOutcome:
    """The request is explicitly outside Analysis Intelligence scope.

    Only this outcome may trigger the (safe) legacy fallback — historical
    compatibility for requests the intelligence chain never supported.
    """

    reasons: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)


def plan_with_intelligence(
    goal: str,
    *,
    asset_id: str,
    asset_columns: Mapping[str, Sequence[str]],
    resolution: Optional[SemanticResolution],
    profile_frame: pd.DataFrame,
    bootstrap: bool = False,
    user_bindings: Optional[Mapping[str, Any]] = None,
    principal: Optional[Mapping[str, Any]] = None,
    confirmation_events: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Optional[
    IntelligencePlanOutcome
    | IntelligenceClarifyOutcome
    | IntelligenceRejectOutcome
    | IntelligenceUnsupportedOutcome
]:
    """Run the intelligence chain for a product planning request.

    Returns:
    - IntelligencePlanOutcome: validated plan.
    - IntelligenceClarifyOutcome: explicit ambiguity; nothing executes.
    - IntelligenceRejectOutcome: explicit refusal with machine-readable reasons.
    - None: the chain cannot decide; the caller falls back to the legacy
      deterministic planner (historical behavior, unchanged).
    """
    columns = list(next(iter(asset_columns.values()))) if asset_columns else []

    if resolution is None:
        # V1.1 P0.5: bootstrap pipeline (profiling -> candidates -> clarify /
        # confirm -> snapshot). Disabled by default keeps the legacy behavior.
        if bootstrap:
            from langgraph_langchain.analysis_intelligence.bootstrap import (
                bootstrap_semantics,
            )

            outcome = bootstrap_semantics(
                goal,
                asset_id=asset_id,
                profile_frame=profile_frame,
                user_bindings=user_bindings,
                session_id=(principal or {}).get("session_id"),
                owner_id=(principal or {}).get("owner_id"),
                confirmation_events=confirmation_events,
            )
            if outcome is None:
                return None
            if isinstance(outcome, (IntelligenceClarifyOutcome, IntelligenceRejectOutcome)):
                return outcome
            resolution = outcome
        else:
            return None

    bridge = build_registry_from_resolution(
        resolution,
        data_asset_id=asset_id,
        known_columns=columns,
        confirmation_events=confirmation_events,
        principal=principal,
    )
    trace = [f"registry: {len(bridge.registry.trusted_metrics())} metrics bridged"]
    trace.extend(f"skipped: {reason}" for reason in bridge.skipped)
    if bridge.ambiguities:
        # Ambiguity (e.g. alias conflict, missing ratio policy) is never resolved
        # by silently picking one candidate.
        questions = list(bridge.ambiguities)
        if any("entity key" in q for q in questions):
            # C-10: distinct count without an entity key must surface the
            # candidate key columns (never degrade to a row count).
            from langgraph_langchain.runtime.analysis_operations import build_data_profile

            profile = build_data_profile(profile_frame, asset_id=asset_id)
            candidate_keys = list(profile.candidate_keys or [])
            if candidate_keys:
                questions.append(f"候选实体键列: {', '.join(candidate_keys)}")
            else:
                questions.append(
                    "数据集无唯一标识列，未找到候选实体键列；请从以下列中指认实体键（全部列: "
                    + ", ".join(str(c) for c in profile_frame.columns) + "）"
                )
        trace.append("metric ambiguity detected; clarify required")
        return IntelligenceClarifyOutcome(
            questions=questions,
            trace=trace,
        )
    if not bridge.registry.trusted_metrics():
        if bridge.missing_columns:
            trace.append("metric columns missing from the asset; refused")
            return IntelligenceRejectOutcome(reasons=list(bridge.skipped), trace=trace)
        trace.append("no executable metric bridged; legacy planner required")
        return None

    resolver = IntentResolver(bridge.registry, known_columns=columns)
    intent = resolver.resolve(goal, intent_id="intent_product_planning")
    trace.append(f"intent_status={intent.status.value}")

    profile = SchemaProfile(
        data_asset_id=asset_id,
        columns={name: str(dtype) for name, dtype in profile_frame.dtypes.items()},
        cardinalities={c: int(profile_frame[c].nunique()) for c in profile_frame.columns},
    )
    decider = ExplorationDecider(bridge.registry)
    ledger = ExplorationLedger()
    time_column: Optional[str] = None
    while intent.status is IntentStatus.NEEDS_EXPLORATION and not ledger.exhausted:
        question = decider.next_question(intent, data_asset_id=asset_id)
        if question is None:
            trace.append("exploration: no further questions")
            break
        result = SchemaExplorationEngine().explore(question, profile, bridge.registry)
        ledger.record(result)
        decider.apply_result(intent, result, data_asset_id=asset_id)
        if result.time_column:
            time_column = result.time_column
        trace.append(
            f"exploration {result.exploration_id} decision={result.decision.value}"
        )

    if intent.status is IntentStatus.UNSUPPORTED:
        trace.append(f"intent unsupported ({intent.status.value}); legacy fallback allowed")
        return IntelligenceUnsupportedOutcome(
            reasons=[*intent.status_reasons], trace=trace
        )
    if intent.status in (
        IntentStatus.NEEDS_CLARIFICATION,
        IntentStatus.NEEDS_EXPLORATION,
    ):
        # R0-C: unresolved semantics must surface as an explicit clarification;
        # the legacy planner may not guess on the chain's behalf.
        trace.append(f"intent not plannable ({intent.status.value}); clarify required")
        return IntelligenceClarifyOutcome(
            questions=[*intent.status_reasons, *intent.ambiguity],
            trace=trace,
        )

    planner = IntentPlanner(bridge.registry)
    try:
        outcome = planner.plan_from_intent(
            intent,
            input_asset_ids=[asset_id],
            asset_columns=dict(asset_columns),
            time_column=time_column,
        )
    except PlanningClarificationError as exc:
        trace.append(f"clarification required: {exc.questions}")
        return IntelligenceClarifyOutcome(questions=list(exc.questions), trace=trace)
    except PlanningUnsupportedError as exc:
        # Explicitly out of intelligence scope (e.g. forecast): the historical
        # legacy fallback remains allowed for exactly this outcome class.
        trace.append(f"unsupported by intelligence: {exc.reasons}")
        return IntelligenceUnsupportedOutcome(reasons=list(exc.reasons), trace=trace)
    except PlanningBlockedError as exc:
        # Planning contract: trend requires a verified time column. Follow the
        # same exploration trust path, then retry planning exactly once.
        if not any("verified time column" in reason for reason in exc.reasons):
            # Semantic refusals (missing columns, untrusted definitions,
            # invalid combinations, distinct without entity key...) NEVER
            # fall back to the legacy planner (R0-C / F-05).
            trace.append(f"planning blocked: {exc.reasons}")
            return IntelligenceRejectOutcome(reasons=list(exc.reasons), trace=trace)
        time_question = ExplorationQuestion(
            question_id="q_time_product_planning",
            question="Which column is a usable time column for the trend?",
            target="time_column",
            data_asset_id=asset_id,
        )
        time_result = SchemaExplorationEngine().explore(time_question, profile, bridge.registry)
        ledger.record(time_result)
        if not time_result.time_column:
            trace.append("time-column exploration could not verify a time column")
            return None
        time_column = time_result.time_column
        trace.append(f"time_column verified: {time_column}")
        try:
            outcome = planner.plan_from_intent(
                intent,
                input_asset_ids=[asset_id],
                asset_columns=dict(asset_columns),
                time_column=time_column,
            )
        except PlanningUnsupportedError as exc_retry:
            trace.append(f"unsupported by intelligence: {exc_retry.reasons}")
            return IntelligenceUnsupportedOutcome(
                reasons=list(exc_retry.reasons), trace=trace
            )
        except PlanningBlockedError as exc_retry:
            trace.append(f"planning blocked after retry: {exc_retry.reasons}")
            return IntelligenceRejectOutcome(reasons=list(exc_retry.reasons), trace=trace)

    trace.append(f"plan_steps={[step.operation for step in outcome.plan.steps]}")

    # R0-C: unified semantic admission gate — every metric-carrying step is
    # admitted (or the whole plan is refused) before any execution can happen.
    from langgraph_langchain.runtime.semantic_admission import (
        admit_intelligence_plan,
    )

    decision = admit_intelligence_plan(
        outcome.plan,
        registry=bridge.registry,
        dataset_id=asset_id,
        principal=principal,
        confirmation_events=confirmation_events,
    )
    if decision.status.value == "reject":
        trace.append(f"admission rejected: {decision.reasons}")
        return IntelligenceRejectOutcome(reasons=list(decision.reasons), trace=trace)
    if decision.status.value == "clarify":
        trace.append(f"admission requires clarification: {decision.reasons}")
        return IntelligenceClarifyOutcome(
            questions=list(decision.reasons), trace=trace
        )
    from langgraph_langchain.runtime.semantic_admission import embed_admission

    embed_admission(outcome.plan, decision)
    trace.append(f"admission allowed: {decision.decision_id}")
    return IntelligencePlanOutcome(
        general_plan=outcome.plan,
        intent_status=intent.status.value,
        trace=trace,
        admission=decision,
    )


def coerce_semantic_resolution(value: object) -> Optional[SemanticResolution]:
    """Best-effort conversion of the product semantic_context into a resolution.

    The agent receives `semantic_context` as a payload from the session layer;
    when it carries a valid SemanticResolution contract the intelligence chain
    can be used. Anything else returns None (legacy planner path, unchanged).
    """
    if isinstance(value, SemanticResolution):
        return value
    if isinstance(value, dict):
        try:
            return SemanticResolution.model_validate(value)
        except Exception:  # noqa: BLE001 - degrade to legacy path deliberately
            return None
    return None
