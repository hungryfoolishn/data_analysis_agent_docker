"""Confirmation authenticity domain model (R0-A, findings F-01/F-02).

Trust may ONLY be upgraded to ``USER_CONFIRMED`` by a verified
``ConfirmationEvent`` that binds:

- an authenticated principal (server-derived ``owner_id``; never client input),
- the session that performed the confirmation,
- the exact dataset identity (schema hash + content hash),
- the exact metric definition (id + version + content hash),
- the full confirmed payload (payload hash, reproducible).

Anything else — provider strings, client-supplied trust fields, confidence
values, internal callers — can never produce this state. Missing or invalid
identity fails closed: no ``USER_CONFIRMED`` is produced.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from langgraph_langchain.security import validate_owner_id


class ConfirmationAction(str, Enum):
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    REVOKED = "revoked"


CONFIRMATION_VERSION = "1.0"
CONFIRMATION_SOURCE = "session_confirmation_api"


class ConfirmationError(ValueError):
    """Raised when a confirmation request cannot produce a valid event."""


def canonical_payload_hash(payload: Any) -> str:
    """Stable SHA-256 over a JSON-serializable semantic payload."""
    digest = hashlib.sha256()
    digest.update(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode()
    )
    return digest.hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConfirmationEvent(BaseModel):
    """Immutable record of one authenticated semantic confirmation."""

    model_config = ConfigDict(frozen=True)

    confirmation_id: str = Field(default_factory=lambda: f"conf_{uuid_hex()}")
    confirmation_version: str = CONFIRMATION_VERSION
    actor_id: str
    session_id: str
    dataset_id: str
    dataset_schema_hash: str
    dataset_content_hash: str
    definition_type: str = "metric"  # metric | dimension | temporal | predicate
    definition_id: str
    definition_version: str
    definition_hash: str
    confirmed_payload_hash: str
    action: ConfirmationAction
    source: str = CONFIRMATION_SOURCE
    created_at: str = Field(default_factory=_utc_now)

    @field_validator("actor_id")
    @classmethod
    def _actor_must_be_trusted(cls, value: str) -> str:
        # The actor must come from the server-side trusted identity boundary
        # (security.validate_owner_id). Client-supplied raw values never reach
        # this model: callers must pass identity derived from the
        # authenticated runtime identity context.
        return validate_owner_id(value)


def uuid_hex() -> str:
    import uuid

    return uuid.uuid4().hex


class ConfirmationRequest(BaseModel):
    """Validated input for one confirmation decision.

    Constructed exclusively from trusted server-side identity (runtime
    identity context) plus the pending-clarification payload; raw API bodies
    are never converted into this model directly without identity checks.
    """

    model_config = ConfigDict(frozen=True)

    actor_id: str
    session_id: str
    dataset_id: str
    dataset_schema_hash: str
    dataset_content_hash: str
    definition_type: str = "metric"
    definition_id: str
    definition_version: str
    definition_hash: str
    confirmed_payload_hash: str
    action: ConfirmationAction

    @field_validator("actor_id")
    @classmethod
    def _actor_must_be_trusted(cls, value: str) -> str:
        return validate_owner_id(value)

    def to_event(self) -> ConfirmationEvent:
        return ConfirmationEvent(
            actor_id=self.actor_id,
            session_id=self.session_id,
            dataset_id=self.dataset_id,
            dataset_schema_hash=self.dataset_schema_hash,
            dataset_content_hash=self.dataset_content_hash,
            definition_type=self.definition_type,
            definition_id=self.definition_id,
            definition_version=self.definition_version,
            definition_hash=self.definition_hash,
            confirmed_payload_hash=self.confirmed_payload_hash,
            action=self.action,
        )


class ConfirmationLedger:
    """Append-only store of confirmation events (in-memory per runtime).

    Persistence rides on the runtime session snapshot (events are serialized
    through :meth:`export` / :meth:`restore`). Events are immutable; a revoke
    is a new event referencing the original confirmation_id.
    """

    def __init__(self, events: Iterable[ConfirmationEvent] | None = None) -> None:
        self._events: list[ConfirmationEvent] = list(events or [])

    def record(self, event: ConfirmationEvent) -> ConfirmationEvent:
        for existing in self._events:
            if existing.confirmation_id == event.confirmation_id:
                if existing.model_dump() == event.model_dump():
                    return existing  # idempotent replay
                raise ConfirmationError(
                    f"confirmation_id collision: {event.confirmation_id}"
                )
        self._events.append(event)
        return event

    def events(self) -> list[ConfirmationEvent]:
        return list(self._events)

    def export(self) -> list[dict]:
        return [event.model_dump() for event in self._events]

    @classmethod
    def restore(cls, payload: Iterable[Mapping[str, Any]] | None) -> "ConfirmationLedger":
        events = []
        for item in payload or []:
            try:
                events.append(ConfirmationEvent.model_validate(item))
            except Exception:  # noqa: BLE001 - corrupted entries fail closed
                continue
        return cls(events)

    def find_valid(
        self,
        *,
        actor_id: str,
        session_id: str,
        dataset_id: str,
        dataset_schema_hash: str,
        dataset_content_hash: str,
        definition_id: str,
        definition_version: str,
        definition_hash: str,
    ) -> Optional[ConfirmationEvent]:
        """Return the active CONFIRMED event matching every binding, or None.

        Fail closed: any mismatch (actor/session/dataset/schema/content/
        definition id/version/hash) means no valid confirmation exists.
        """
        revoked: set[str] = set()
        for event in self._events:
            if event.action is ConfirmationAction.REVOKED:
                revoked.add(event.definition_id)
        for event in self._events:
            if event.action is not ConfirmationAction.CONFIRMED:
                continue
            if event.definition_id in revoked:
                continue
            if (
                event.actor_id == actor_id
                and event.session_id == session_id
                and event.dataset_id == dataset_id
                and event.dataset_schema_hash == dataset_schema_hash
                and event.dataset_content_hash == dataset_content_hash
                and event.definition_id == definition_id
                and event.definition_version == definition_version
                and event.definition_hash == definition_hash
            ):
                return event
        return None

    def has_valid_payload_confirmation(
        self,
        *,
        actor_id: str,
        session_id: str,
        dataset_id: str,
        dataset_schema_hash: str,
        dataset_content_hash: str,
        confirmed_payload_hash: str,
    ) -> bool:
        for event in self._events:
            if event.action is not ConfirmationAction.CONFIRMED:
                continue
            if (
                event.actor_id == actor_id
                and event.session_id == session_id
                and event.dataset_id == dataset_id
                and event.dataset_schema_hash == dataset_schema_hash
                and event.dataset_content_hash == dataset_content_hash
                and event.confirmed_payload_hash == confirmed_payload_hash
            ):
                return True
        return False


def require_authenticated_actor(
    *,
    owner_id: Optional[str],
    session_id: Optional[str],
) -> tuple[str, str]:
    """Fail closed without a trusted authenticated identity.

    ``owner_id`` must come from the runtime identity context (server-derived
    and validated by ``security.validate_owner_id``). A session without an
    authenticated owner can never produce USER_CONFIRMED.
    """
    if not owner_id or not session_id:
        raise ConfirmationError(
            "confirmation requires an authenticated identity; "
            "session-only or anonymous confirmation fails closed"
        )
    return validate_owner_id(owner_id), session_id


# ---------------------------------------------------------------- workspace --
# File-backed confirmation ledger for the product confirmation entry: events
# survive the streaming agent lifecycle and are read back on later runs.


def load_workspace_events(path) -> list:
    """Load confirmation events from the session workspace ledger file."""
    try:
        import json as _json
        from pathlib import Path as _Path

        file_path = _Path(path)
        if not file_path.exists():
            return []
        data = _json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        return []
    except Exception:  # noqa: BLE001 - corrupted ledger fails closed
        return []


def record_workspace_event(path, event: ConfirmationEvent) -> None:
    """Append an immutable confirmation event to the workspace ledger."""
    import json as _json
    from pathlib import Path as _Path

    file_path = _Path(path)
    events = load_workspace_events(file_path)
    events.append(event.model_dump())
    tmp = file_path.with_suffix(".tmp")
    tmp.write_text(
        _json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    tmp.replace(file_path)
