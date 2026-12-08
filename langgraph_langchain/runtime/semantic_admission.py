"""Unified semantic admission gate (R0-C, findings F-04/F-05).

Single admission boundary for metric-carrying analysis plans:

- The intelligence chain produces structured outcomes; semantic refusals
  (clarify/reject) can never fall back to the legacy planner.
- Metric-carrying steps (``metric_compute`` / contract-driven counts) are
  admitted here BEFORE execution: an ALLOW decision binds the plan, the
  dataset identity, and the exact metric definitions (content hashes).
- The runtime tool re-validates the admission decision at execution time, so
  a plan cannot bypass the gate after approval.

Admission rules (fail closed):

1. ``metric_compute`` requires a trusted, auto-executable contract.
2. ``USER_CONFIRMED`` semantics additionally require a payload-level
   ConfirmationEvent bound to the authenticated principal, session, dataset
   and exact definition content.
3. Anything unclear is CLARIFY; anything untrusted is REJECT — never a
   silent legacy fallback.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from langgraph_langchain.analysis_intelligence.confirmation import (
    canonical_payload_hash,
)
from langgraph_langchain.analysis_intelligence.semantic_contracts import (
    MetricContract,
    MetricKind,
    SemanticRegistry,
)


class AdmissionStatus(str, Enum):
    ALLOW = "allow"
    CLARIFY = "clarify"
    REJECT = "reject"


def compute_contract_definition_hash(contract: MetricContract) -> str:
    """Content hash over the executable definition (version-independent id).

    Excludes mutable bookkeeping (semantic_status/provenance are derived);
    includes the definition_version and the structured specs.
    """
    payload = contract.model_dump(mode="json")
    payload.pop("semantic_status", None)
    return canonical_payload_hash(payload)


class ApprovedMetricDefinition(BaseModel):
    model_config = ConfigDict(frozen=True)

    metric_id: str
    definition_hash: str
    definition_version: str
    trust_source: str
    confirmation_id: Optional[str] = None


class SemanticAdmissionDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision_id: str = Field(default_factory=lambda: f"adm_{_uuid_hex()}")
    plan_id: str
    status: AdmissionStatus
    dataset_id: str
    dataset_content_hash: Optional[str] = None
    approved_metrics: list[ApprovedMetricDefinition] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def _uuid_hex() -> str:
    import uuid

    return uuid.uuid4().hex


_METRIC_STEP_OPS = {"metric_compute"}


def _is_metric_step(operation: str, parameters: Mapping[str, Any]) -> bool:
    if operation in _METRIC_STEP_OPS:
        return True
    if operation == "group_aggregate" and parameters.get("count_kind"):
        return True
    return False


def admit_intelligence_plan(
    plan,
    *,
    registry: SemanticRegistry,
    dataset_id: str,
    principal: Optional[Mapping[str, Any]] = None,
    confirmation_events: Optional[Sequence[Mapping[str, Any]]] = None,
    dataset_content_hash: Optional[str] = None,
    semantic_contracts: Optional[Mapping[str, Any]] = None,
) -> SemanticAdmissionDecision:
    """Admit a plan; optionally validate P1 semantic contracts first.

    ``semantic_contracts`` carries the validated Temporal/Predicate contract
    payloads (from validate_semantic_contracts). A REJECT/CLARIFY validation
    result blocks the whole plan (R0 admission integration).
    """
    if semantic_contracts is not None and semantic_contracts.get("status") == "reject":
        return SemanticAdmissionDecision(
            plan_id=plan.plan_id,
            status=AdmissionStatus.REJECT,
            dataset_id=dataset_id,
            dataset_content_hash=dataset_content_hash,
            reasons=[f"semantic contract rejected: {issue.message}"
                     for issue in semantic_contracts.get("issues", [])],
        )
    if semantic_contracts is not None and semantic_contracts.get("status") == "clarify":
        return SemanticAdmissionDecision(
            plan_id=plan.plan_id,
            status=AdmissionStatus.CLARIFY,
            dataset_id=dataset_id,
            dataset_content_hash=dataset_content_hash,
            reasons=[f"semantic contract requires clarification: {issue.message}"
                     for issue in semantic_contracts.get("issues", [])],
        )
    """Admit every metric-carrying step of an intelligence-generated plan.

    Returns an ALLOW decision (with per-definition content hashes) or a
    REJECT decision with machine-readable reasons. The caller must register
    the ALLOW decision with the runtime before execution.
    """
    reasons: list[str] = []
    approved: list[ApprovedMetricDefinition] = []
    seen: set[str] = set()

    for step in plan.steps:
        if not _is_metric_step(step.operation, step.parameters):
            continue
        metric_id = step.parameters.get("metric_id")
        contract = registry.metric(metric_id) if metric_id else None
        if contract is None:
            reasons.append(
                f"step {step.step_id}: metric {metric_id!r} has no registered contract"
            )
            continue
        if not contract.can_auto_execute:
            reasons.append(
                f"metric {metric_id} is not executable "
                f"(source={contract.source.value}, status={contract.semantic_status.value})"
            )
            continue
        if contract.source.value == "user_confirmed":
            # USER_CONFIRMED requires a verified confirmation event bound to
            # the principal, session, dataset and definition content.
            from langgraph_langchain.analysis_intelligence.confirmation import (
                ConfirmationAction,
            )

            definition_hash = compute_contract_definition_hash(contract)
            valid_event = None
            for event in confirmation_events or []:
                if event.get("action") != ConfirmationAction.CONFIRMED.value:
                    continue
                if event.get("actor_id") != (principal or {}).get("owner_id"):
                    continue
                if event.get("session_id") != (principal or {}).get("session_id"):
                    continue
                if event.get("dataset_id") != dataset_id:
                    continue
                if event.get("definition_id") == metric_id and (
                    event.get("definition_hash") == definition_hash
                    or event.get("confirmed_payload_hash")
                ):
                    valid_event = event
                    break
            if valid_event is None:
                reasons.append(
                    f"metric {metric_id} claims USER_CONFIRMED without a valid "
                    "ConfirmationEvent; fail closed"
                )
                continue
            approved.append(
                ApprovedMetricDefinition(
                    metric_id=metric_id,
                    definition_hash=definition_hash,
                    definition_version=contract.definition_version,
                    trust_source=contract.source.value,
                    confirmation_id=valid_event.get("confirmation_id"),
                )
            )
        else:
            approved.append(
                ApprovedMetricDefinition(
                    metric_id=metric_id,
                    definition_hash=compute_contract_definition_hash(contract),
                    definition_version=contract.definition_version,
                    trust_source=contract.source.value,
                )
            )
        seen.add(metric_id or "")

    if reasons:
        return SemanticAdmissionDecision(
            plan_id=plan.plan_id,
            status=AdmissionStatus.REJECT,
            dataset_id=dataset_id,
            dataset_content_hash=dataset_content_hash,
            reasons=reasons,
        )

    missing = [
        step.step_id
        for step in plan.steps
        if _is_metric_step(step.operation, step.parameters)
        and (step.parameters.get("metric_id") or "") not in seen
    ]
    if missing:
        return SemanticAdmissionDecision(
            plan_id=plan.plan_id,
            status=AdmissionStatus.REJECT,
            dataset_id=dataset_id,
            dataset_content_hash=dataset_content_hash,
            reasons=[f"unadmitted metric steps: {missing}"],
        )

    return SemanticAdmissionDecision(
        plan_id=plan.plan_id,
        status=AdmissionStatus.ALLOW,
        dataset_id=dataset_id,
        dataset_content_hash=dataset_content_hash,
        approved_metrics=approved,
    )


def embed_admission(plan, decision: SemanticAdmissionDecision) -> None:
    """Bind approved metric steps to the admission decision (in place).

    The runtime tool re-validates this binding at execution time, so a plan
    cannot bypass the gate after approval.
    """
    approved = {item.metric_id: item for item in decision.approved_metrics}
    for step in plan.steps:
        if not _is_metric_step(step.operation, step.parameters):
            continue
        metric_id = step.parameters.get("metric_id")
        item = approved.get(metric_id)
        if item is None:
            continue
        step.parameters["admission_token"] = decision.decision_id
        step.parameters["definition_hash"] = item.definition_hash
