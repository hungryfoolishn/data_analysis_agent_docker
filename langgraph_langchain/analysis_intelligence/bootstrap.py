"""Semantic Bootstrap (Analysis Intelligence V1.1 P0.5).

Deterministic pipeline from an unknown dataset to trusted semantics:

    [S1/S2] profiling + schema facts   (reuse build_data_profile, bounded scan)
    [S3]    field candidates           (dimensions / metrics / identifiers)
    [S4]    candidate resolution       (question-term matching, INFERRED only)
    [S5]    clarify / confirm          (no silent binding; user decision required)
    [S6]    semantic snapshot          ((asset, content_hash) keyed, schema invalidation)

Invariants (SEMANTIC_BOOTSTRAP_DESIGN.md):
- Field discovery and semantic confirmation are strictly separated: before S5
  there is NO resolved semantic, only facts and INFERRED candidates.
- INFERRED candidates never auto-execute; they are surfaced as explicit
  clarification questions with samples and cardinalities.
- Provenance and trust are separated: user_explicit / user_confirmed bindings
  become trusted contracts; statistical/rule candidates stay candidates.
- Snapshots never cross dataset identity: the cache key includes the content
  hash and every hit re-validates the schema hash.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from langgraph_langchain.analysis_intelligence.confirmation import (
    ConfirmationAction,
    ConfirmationError,
    ConfirmationEvent,
    ConfirmationLedger,
    canonical_payload_hash,
    require_authenticated_actor,
)
from langgraph_langchain.analysis_intelligence.integration import (
    IntelligenceClarifyOutcome,
)
from langgraph_langchain.runtime.analysis_operations import build_data_profile
from langgraph_langchain.semantic.models import (
    SemanticDimension,
    SemanticEntity,
    SemanticMetric,
    SemanticResolution,
)

_TIME_TOKENS = ("date", "time", "month", "week", "quarter", "year", "period", "day")
_METRIC_NAME_TOKENS = ("count", "num", "qty", "amount", "revenue", "sales", "cost")
_IDENTIFIER_RATIO = 0.95  # unique/row ratio at which a column is an identifier
_MAX_CARDINALITY_DIMENSION = 200
_SAMPLE_COUNT = 5
_QUESTION_EXPLICIT_METRIC = re.compile(r"用\s*([A-Za-z0-9_\\u4e00-\\u9fff]+?)\s*列")

_BOOTSTRAP_PROVIDER = "semantic_bootstrap"


def compute_content_hash(frame: pd.DataFrame) -> str:
    """Stable identity of the dataset content (used for snapshot keying)."""
    try:
        row_hashes = pd.util.hash_pandas_object(frame, index=True)
        digest = hashlib.sha256()
        digest.update(str(list(frame.columns)).encode())
        digest.update(str(int(row_hashes.sum())).encode())
        digest.update(str(len(frame)).encode())
        return digest.hexdigest()
    except Exception:  # noqa: BLE001 - unhashable frames fall back to schema
        digest = hashlib.sha256()
        digest.update(str(sorted(map(str, frame.columns))).encode())
        return digest.hexdigest()


def compute_schema_hash(frame: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    for name, dtype in frame.dtypes.items():
        digest.update(f"{name}:{dtype}".encode())
    return digest.hexdigest()


class BootstrapCandidate(BaseModel):
    """A single S3 field candidate. Always INFERRED, never auto-executable."""

    model_config = ConfigDict(extra="forbid")

    column: str
    role: str  # dimension | metric | identifier | temporal
    dtype: str
    cardinality: Optional[int] = None
    null_ratio: float = 0.0
    samples: list[str] = Field(default_factory=list)
    matched_question_term: Optional[str] = None
    provenance: str = "rule_inference"
    trust_level: str = "inferred"

    def describe(self) -> str:
        parts = [f"{self.column} ({self.role}"]
        if self.cardinality is not None:
            parts.append(f"基数{self.cardinality}")
        if self.samples:
            parts.append("取值样本: " + ", ".join(self.samples))
        if self.null_ratio:
            parts.append(f"缺失率{self.null_ratio:.0%}")
        return ", ".join(parts) + ")"


class SemanticSnapshot(BaseModel):
    """S6 resolved-semantics snapshot (process-level, session+owner scoped).

    R0-A: a snapshot can never restore USER_CONFIRMED trust by itself — the
    confirmation events it references are re-validated against the caller's
    principal, dataset identity and payload hash on every restore (fail
    closed when they do not match).
    """

    model_config = ConfigDict(extra="forbid")

    data_asset_id: str
    content_hash: str
    schema_hash: str
    snapshot_version: str
    created_at: str
    bootstrap_version: str = "1.1.0"
    confirmed_resolution: dict
    rejected_candidates: list[str] = Field(default_factory=list)
    session_id: Optional[str] = None
    owner_id: Optional[str] = None
    confirmation_event_ids: list[str] = Field(default_factory=list)
    confirmed_payload_hash: Optional[str] = None
    events: list[dict] = Field(default_factory=list)


class SemanticSnapshotStore:
    """Process-level snapshot cache.

    Keys are (data_asset_id, content_hash) and every lookup re-validates the
    schema hash, so schema changes invalidate the snapshot. Semantics are never
    shared across dataset identities (different content => different key).
    """

    def __init__(self) -> None:
        self._snapshots: dict[tuple[str, str], SemanticSnapshot] = {}

    def get(self, data_asset_id: str, content_hash: str) -> Optional[SemanticSnapshot]:
        return self._snapshots.get((data_asset_id, content_hash))

    def save(self, snapshot: SemanticSnapshot) -> SemanticSnapshot:
        self._snapshots[(snapshot.data_asset_id, snapshot.content_hash)] = snapshot
        return snapshot

    def invalidate(self, data_asset_id: str, content_hash: str) -> None:
        self._snapshots.pop((data_asset_id, content_hash), None)


DEFAULT_SNAPSHOT_STORE = SemanticSnapshotStore()


def derive_metric_candidates(
    profile,
    question: str = "",
) -> list[BootstrapCandidate]:
    """S3/S4: numeric columns become INFERRED metric candidates.

    Ordering rule: columns whose name carries metric tokens (count/num/amount,
    ...) rank first; name matches against the question rank before the rest.
    Deterministic; never auto-executed.
    """
    lowered_question = question.casefold()
    candidates: list[BootstrapCandidate] = []
    for column in profile.columns:
        if column.dtype not in {"int64", "float64", "int32", "float32", "number"}:
            continue
        if column.unique_count is not None and column.unique_count <= 1:
            continue
        lowered = column.name.casefold()
        matched = lowered if lowered in lowered_question else None
        rank = 0
        if matched:
            rank -= 2
        if any(token in lowered for token in _METRIC_NAME_TOKENS):
            rank -= 1
        summary = column.numeric_summary or {}
        samples = [
            f"min={summary.get('min')}", f"max={summary.get('max')}",
            f"mean={summary.get('mean')}",
        ]
        candidates.append(
            BootstrapCandidate(
                column=column.name,
                role="metric",
                dtype=column.dtype,
                cardinality=column.unique_count,
                null_ratio=column.missing_rate,
                samples=samples,
                matched_question_term=matched,
            )
        )
    candidates.sort(key=lambda c: c.column)
    candidates.sort(key=lambda c: (0 if c.matched_question_term else 1))
    return candidates


def derive_bootstrap_dimension_candidates(
    profile,
    question: str = "",
) -> list[BootstrapCandidate]:
    """S3/S4: low/medium cardinality text columns become INFERRED dimension
    candidates; identifiers are marked and never bound silently."""
    lowered_question = question.casefold()
    row_count = profile.meta.row_count or 0
    candidates: list[BootstrapCandidate] = []
    for column in profile.columns:
        is_text = column.dtype in {"object", "category", "string", "bool"}
        is_time = column.dtype.startswith("datetime") or any(
            token in column.name.lower() for token in _TIME_TOKENS
        )
        if not (is_text or is_time):
            continue
        cardinality = column.unique_count
        if cardinality is not None and row_count and cardinality / row_count >= _IDENTIFIER_RATIO:
            role = "identifier"
        elif is_time:
            role = "temporal"
        elif cardinality is not None and cardinality > _MAX_CARDINALITY_DIMENSION:
            role = "identifier"
        else:
            role = "dimension"
        lowered = column.name.casefold()
        matched = lowered if lowered in lowered_question else None
        samples = [str(value) for value, _ in (column.top_categories or [])][:_SAMPLE_COUNT]
        candidates.append(
            BootstrapCandidate(
                column=column.name,
                role=role,
                dtype=column.dtype,
                cardinality=cardinality,
                null_ratio=column.missing_rate,
                samples=samples,
                matched_question_term=matched,
            )
        )
    candidates.sort(key=lambda c: c.column)
    candidates.sort(
        key=lambda c: (
            0 if (c.matched_question_term and c.role == "dimension") else 1,
            0 if c.role == "dimension" else (1 if c.role == "temporal" else 2),
        )
    )
    return candidates


def render_clarification_questions(
    dimension_candidates: list[BootstrapCandidate],
    metric_candidates: list[BootstrapCandidate],
    question: str,
) -> list[str]:
    """S5: explicit clarification text listing candidates with samples."""
    questions: list[str] = []
    dims = [c.describe() for c in dimension_candidates if c.role == "dimension"]
    metrics = [c.describe() for c in metric_candidates]
    if dims:
        questions.append(
            "问题『" + question + "』中的维度字段未确认。候选维度列（INFERRED，需确认后才会执行）: "
            + "; ".join(dims)
            + "。请指认维度列（回复 dimension=<列名>），不确认则不产出数值。"
        )
    else:
        questions.append(
            "问题『" + question + "』未找到可信的维度字段；如需分组请明确指认列名。"
        )
    if metrics:
        questions.append(
            "指标字段未确认。候选指标列（INFERRED，需确认后才会执行）: "
            + "; ".join(metrics)
            + "。请指认指标列（回复 metric=<列名> 或 '用 <列> 列'）。"
        )
    else:
        questions.append("未发现数值型候选指标列；请确认数据或明确指标列。")
    return questions


_DIMENSION_TERM_PATTERNS = (
    re.compile(r"每个\s*([\u4e00-\u9fff]{2,8}?)(?=[的上中里，。？?!！]|$)"),
    re.compile(r"按\s*([\u4e00-\u9fff]{2,8}?)(?=[的，。？?!！统计]|$)"),
    re.compile(r"各\s*([\u4e00-\u9fff]{2,8}?)(?=[的，。？?!！]|$)"),
)


def _question_dimension_terms(question: str, column: str) -> list[str]:
    """Deterministically extract the user-facing dimension terms from the question.

    The user's own words (部门) become synonyms of the bound physical column
    (dept_name); this is explicit-binding bookkeeping, not silent inference.
    """
    terms = {column}
    for pattern in _DIMENSION_TERM_PATTERNS:
        for match in pattern.finditer(question):
            term = match.group(1)
            # strip trailing generic suffixes (的/上/中/里)
            term = re.sub(r"[的上中里]+$", "", term)
            if len(term) >= 2 and term not in column:
                terms.add(term)
    return sorted(terms)


_METRIC_BOILERPLATE = re.compile(
    r"每个|各|按|分别是?|是多少|有多少|多少|条|个|用|列|统计|分析|进行|数据集|中|记录"
)


def _question_metric_terms(question: str, dimension_columns: list[str]) -> list[str]:
    """Deterministically extract the user-facing metric phrase from the question.

    The user's own words (缺陷数量) become the display alias of the bound
    physical column (defect_count); explicit-binding bookkeeping again.
    """
    clean = question
    for column in dimension_columns:
        clean = clean.replace(column, "")
    for pattern in _DIMENSION_TERM_PATTERNS:
        clean = pattern.sub("", clean)
    clean = _METRIC_BOILERPLATE.sub("", clean)
    runs = [run for run in re.findall(r"[\u4e00-\u9fff]{2,}", clean) if len(run) >= 2]
    return runs


def _resolution_from_semantics(
    question: str,
    metric_column: str,
    dimension_columns: list[str],
    *,
    trust: str = "user_explicit",
) -> SemanticResolution:
    metric_id = re.sub(r"[^a-z0-9]+", "_", metric_column.strip().lower()).strip("_") or "metric"
    metric_terms = _question_metric_terms(question, dimension_columns)
    metric_display = metric_terms[0] if metric_terms else metric_column
    dimension_payloads = []
    entity_ids: list[str] = []
    for column in dimension_columns:
        dim_id = re.sub(r"[^a-z0-9]+", "_", column.strip().lower()).strip("_") or "dimension"
        entity_ids.append(dim_id)
        dimension_payloads.append(
            SemanticDimension(
                id=dim_id,
                display_name=column,
                entity_id=dim_id,
                source_field=column,
                synonyms=_question_dimension_terms(question, column),
            )
        )
    return SemanticResolution(
        provider=_BOOTSTRAP_PROVIDER,
        context_version="v1.1-bootstrap",
        question=question,
        metric_definitions=[
            SemanticMetric(
                id=metric_id,
                name=metric_column,
                display_name=metric_display,
                additivity="additive",
                allowed_dimensions=entity_ids,
                execution_ref={"column": metric_column, "aggregation": "sum"},
            )
        ],
        dimensions=dimension_payloads,
        entities=[
            SemanticEntity(
                id=dim_id,
                name=dim_id,
                display_name=dim_id,
                dimensions=[dim_id],
            )
            for dim_id in entity_ids
        ],
        assumptions=[
            f"semantic bootstrap: metric column {metric_column!r} bound with provenance {trust}"
        ],
    )


def bootstrap_semantics(
    question: str,
    *,
    asset_id: str,
    profile_frame: pd.DataFrame,
    user_bindings: Optional[Mapping[str, Any]] = None,
    store: Optional[SemanticSnapshotStore] = None,
    snapshot_key: Optional[str] = None,
    session_id: Optional[str] = None,
    owner_id: Optional[str] = None,
    confirmation_events: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Optional[SemanticResolution | IntelligenceClarifyOutcome]:
    """Run S1-S6 for a semantic-less request.

    Returns a resolved SemanticResolution only from an explicit user binding or
    a previously confirmed snapshot (whose confirmation events re-validate
    against the current principal and dataset identity — fail closed);
    otherwise an explicit clarification request. Returns None when no
    candidates exist at all (the caller falls back to the legacy planner
    unchanged).
    """
    store = store or DEFAULT_SNAPSHOT_STORE
    profile = build_data_profile(profile_frame, asset_id=asset_id)
    content_hash = snapshot_key or compute_content_hash(profile_frame)
    schema_hash = compute_schema_hash(profile_frame)

    # R0-A (F-02/F-07): snapshots are session+owner scoped. A different
    # session or principal can never reuse another session's confirmations.
    scope_key = f"{session_id or ''}|{owner_id or ''}"
    snapshot = store.get(f"{asset_id}|{scope_key}", content_hash)
    if (
        snapshot is not None
        and snapshot.schema_hash == schema_hash
        and snapshot.bootstrap_version == "1.1.0"
        and snapshot.confirmed_resolution.get("metric_definitions")
    ):
        # Fail closed: the snapshot's confirmation events must still match
        # this principal and dataset identity, and must carry a valid payload
        # confirmation. Without valid events the snapshot degrades to a
        # fresh clarification (never a silent trust restoration).
        if _snapshot_events_valid(
            snapshot,
            actor_id=owner_id or "",
            session_id=session_id or "",
        ) and _payload_events_valid(snapshot.events, confirmation_events):
            resolution = SemanticResolution.model_validate(snapshot.confirmed_resolution)
            resolution.assumptions = [
                *resolution.assumptions,
                f"semantic snapshot hit: {snapshot.snapshot_version}",
            ]
            return resolution
        store.invalidate(f"{asset_id}|{scope_key}", content_hash)

    metric_column: Optional[str] = None
    dimension_columns: list[str] = []
    provenance = "user_explicit"
    if user_bindings:
        metric_column = user_bindings.get("metric_column")
        dimension_columns = list(user_bindings.get("dimension_columns") or [])
        provenance = "user_explicit"
    else:
        explicit = _QUESTION_EXPLICIT_METRIC.search(question)
        if explicit:
            candidate = explicit.group(1)
            if candidate in profile_frame.columns:
                metric_column = candidate
                provenance = "user_explicit"

    if metric_column and metric_column not in profile_frame.columns:
        return IntelligenceClarifyOutcome(
            questions=[f"指定的指标列 {metric_column!r} 不存在于数据集"],
            trace=["bootstrap: user-specified metric column missing"],
        )
    for column in dimension_columns:
        if column not in profile_frame.columns:
            return IntelligenceClarifyOutcome(
                questions=[f"指定的维度列 {column!r} 不存在于数据集"],
                trace=["bootstrap: user-specified dimension column missing"],
            )

    if metric_column and dimension_columns:
        resolution = _resolution_from_semantics(
            question, metric_column, dimension_columns, trust=provenance
        )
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
        event = None
        if session_id and owner_id:
            # The explicit binding IS a user declaration; record it as an
            # authenticated confirmation event (fail closed without identity).
            event = ConfirmationEvent(
                actor_id=owner_id,
                session_id=session_id,
                dataset_id=asset_id,
                dataset_schema_hash=schema_hash,
                dataset_content_hash=content_hash,
                definition_type="semantic_payload",
                definition_id="semantic_bootstrap",
                definition_version="1.1.0",
                definition_hash=payload_hash,
                confirmed_payload_hash=payload_hash,
                action=ConfirmationAction.CONFIRMED,
            )
        if event is None:
            return IntelligenceClarifyOutcome(
                questions=[
                    "user-explicit binding requires an authenticated session; "
                    "confirmation fails closed without an identity"
                ],
                trace=["bootstrap: explicit binding without identity fails closed"],
            )
        resolution.constraints["confirmation_ids"] = [event.confirmation_id]
        resolution.constraints["confirmation_events"] = [event.model_dump()]
        resolution.constraints["confirmed_payload_hash"] = payload_hash
        snapshot = SemanticSnapshot(
            data_asset_id=f"{asset_id}|{scope_key}",
            content_hash=content_hash,
            schema_hash=schema_hash,
            snapshot_version=f"snap_{hashlib.sha1((asset_id + content_hash).encode()).hexdigest()[:12]}",
            created_at=datetime.now(timezone.utc).isoformat(),
            confirmed_resolution=resolution.model_dump(mode="json"),
            session_id=session_id,
            owner_id=owner_id,
            confirmation_event_ids=[event.confirmation_id],
            confirmed_payload_hash=payload_hash,
            events=[event.model_dump()],
        )
        store.save(snapshot)
        return resolution

    # S4/S5: build candidates and ask; never execute INFERRED semantics.
    dimension_candidates = derive_bootstrap_dimension_candidates(profile, question)
    metric_candidates = derive_metric_candidates(profile, question)
    if metric_column and not dimension_columns:
        # metric explicitly bound; only the dimension needs confirmation.
        metric_candidates = [
            c for c in metric_candidates if c.column != metric_column
        ]
        metric_candidates.insert(0, BootstrapCandidate(
            column=metric_column, role="metric", dtype=str(profile_frame[metric_column].dtype),
            cardinality=int(profile_frame[metric_column].nunique()),
            null_ratio=float(profile_frame[metric_column].isna().mean()),
            provenance="user_explicit", trust_level="trusted",
        ))
    if not metric_candidates and not dimension_candidates:
        return None
    questions = render_clarification_questions(dimension_candidates, metric_candidates, question)
    return IntelligenceClarifyOutcome(
        questions=questions,
        candidates={
            "dimensions": [c.model_dump() for c in dimension_candidates],
            "metrics": [c.model_dump() for c in metric_candidates],
            "content_hash": content_hash,
            "schema_hash": schema_hash,
        },
        trace=["bootstrap: INFERRED candidates require user confirmation"],
    )


def confirm_from_payload(
    clarification,
    *,
    question: str,
    asset_id: str,
    schema_hash: str,
    content_hash: str,
    metric_column: str,
    dimension_columns: list[str],
    session_id: str,
    owner_id: str,
    action: str = "confirmed",
    known_columns: Optional[Sequence[str]] = None,
    store: Optional[SemanticSnapshotStore] = None,
    ledger: Optional[ConfirmationLedger] = None,
) -> SemanticResolution:
    """S5 confirm flow from stored clarification facts (no frame required).

    R0-A (F-02): fail closed without a trusted principal — the actor_id must
    come from the runtime identity context (server-derived and validated by
    ``security.validate_owner_id``); session-only or anonymous confirmation
    raises :class:`ConfirmationError` and can never produce USER_CONFIRMED.

    The confirmation is recorded as an immutable ConfirmationEvent bound to
    the actor, session, dataset identity and the exact confirmed payload;
    the confirmed semantics persist as a session-scoped snapshot so identical
    follow-up questions reuse them without re-asking (B-12).
    """
    if known_columns is not None:
        if metric_column not in set(known_columns):
            raise ValueError(f"metric column {metric_column!r} not in dataset")
        for column in dimension_columns:
            if column not in set(known_columns):
                raise ValueError(f"dimension column {column!r} not in dataset")
    actor_id, session_id = require_authenticated_actor(
        owner_id=owner_id, session_id=session_id
    )
    resolution = _resolution_from_semantics(
        question,
        metric_column,
        dimension_columns,
        trust="user_confirmed",
    )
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
    action_enum = ConfirmationAction(action)
    event = ConfirmationEvent(
        actor_id=actor_id,
        session_id=session_id,
        dataset_id=asset_id,
        dataset_schema_hash=schema_hash,
        dataset_content_hash=content_hash,
        definition_type="semantic_payload",
        definition_id="semantic_bootstrap",
        definition_version="1.1.0",
        definition_hash=payload_hash,
        confirmed_payload_hash=payload_hash,
        action=action_enum,
    )
    if ledger is not None:
        ledger.record(event)
    confirmed = action_enum is ConfirmationAction.CONFIRMED
    resolution.constraints["confirmation_ids"] = [event.confirmation_id]
    resolution.constraints["confirmation_events"] = (
        [event.model_dump()] if confirmed else []
    )
    resolution.constraints["confirmed_payload_hash"] = payload_hash
    snapshot_store = store or DEFAULT_SNAPSHOT_STORE
    snapshot_store.save(
        SemanticSnapshot(
            data_asset_id=f"{asset_id}|{session_id}|{actor_id}",
            content_hash=content_hash,
            schema_hash=schema_hash,
            snapshot_version=f"snap_{hashlib.sha1((asset_id + content_hash).encode()).hexdigest()[:12]}",
            created_at=datetime.now(timezone.utc).isoformat(),
            confirmed_resolution=resolution.model_dump(mode="json"),
            rejected_candidates=[
                c for c in (clarification.candidates or {}).get("rejected", [])
            ] if clarification is not None and hasattr(clarification, "candidates") else [],
            session_id=session_id,
            owner_id=actor_id,
            confirmation_event_ids=[event.confirmation_id],
            confirmed_payload_hash=payload_hash,
            events=[event.model_dump()] if confirmed else [],
        )
    )
    return resolution


def confirm_bootstrap(
    clarification: IntelligenceClarifyOutcome,
    *,
    question: str,
    asset_id: str,
    profile_frame: pd.DataFrame,
    metric_column: str,
    dimension_columns: list[str],
    session_id: str,
    owner_id: str,
    action: str = "confirmed",
    store: Optional[SemanticSnapshotStore] = None,
    ledger: Optional[ConfirmationLedger] = None,
) -> SemanticResolution:
    """Frame-backed confirm: computes dataset identity then delegates."""
    if metric_column not in profile_frame.columns:
        raise ValueError(f"metric column {metric_column!r} not in dataset")
    for column in dimension_columns:
        if column not in profile_frame.columns:
            raise ValueError(f"dimension column {column!r} not in dataset")
    return confirm_from_payload(
        clarification,
        question=question,
        asset_id=asset_id,
        schema_hash=compute_schema_hash(profile_frame),
        content_hash=compute_content_hash(profile_frame),
        metric_column=metric_column,
        dimension_columns=dimension_columns,
        session_id=session_id,
        owner_id=owner_id,
        action=action,
        store=store,
        ledger=ledger,
    )


def _snapshot_events_valid(snapshot, *, actor_id: str, session_id: str) -> bool:
    """A snapshot may only be restored by its owning session+principal."""
    if snapshot.owner_id is None and snapshot.session_id is None:
        # Legacy (pre-R0) snapshot: fail closed — it carries no trustworthy
        # confirmation binding and must not restore confirmed semantics.
        return False
    return snapshot.owner_id == actor_id and snapshot.session_id == session_id


def _payload_events_valid(
    events: list,
    confirmation_events: Optional[Sequence[Mapping[str, Any]]],
) -> bool:
    """Events restored from the snapshot must exist in the caller-supplied
    trusted event set (runtime ledger) — a snapshot alone cannot restore
    trust. When no ledger is supplied, fail closed."""
    if not events:
        return False
    if not confirmation_events:
        return False
    known = {
        (e.get("confirmation_id"), e.get("confirmed_payload_hash"))
        for e in confirmation_events
    }
    return all(
        (e.get("confirmation_id"), e.get("confirmed_payload_hash")) in known
        for e in events
    )
