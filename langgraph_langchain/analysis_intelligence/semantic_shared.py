"""Shared Semantic Contract base layer (P1.0 + P1.4 Stage 1).

Single source of truth for the semantics shared by the Temporal Contract and
the Predicate AST:

- Field references (identity, alias resolution, dataset binding)
- The unified semantic type system (no LLM-supplied trusted types)
- The unified validation result (ALLOW / CLARIFY / REJECT + error taxonomy)
- Three-valued NULL logic shared by every backend
- AST limits (depth / node budget) shared by every expression language
- Stable canonical serialization and semantic hashing

Nothing in this module executes expressions. It only defines and validates
the semantic contracts that planners, the admission gate and executors share.
"""
from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Iterable, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ----------------------------------------------------------------- types ----

class SemanticDataType(str, Enum):
    """Unified field type system shared by Temporal and Predicate contracts."""

    INTEGER = "integer"
    FLOAT = "float"
    DECIMAL = "decimal"
    STRING = "string"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    TIMESTAMP = "timestamp"
    UNKNOWN = "unknown"

    @property
    def is_numeric(self) -> bool:
        return self in (SemanticDataType.INTEGER, SemanticDataType.FLOAT,
                        SemanticDataType.DECIMAL)

    @property
    def is_temporal(self) -> bool:
        return self in (SemanticDataType.DATE, SemanticDataType.DATETIME,
                        SemanticDataType.TIMESTAMP)

    @classmethod
    def from_declared(cls, value: Any) -> "SemanticDataType":
        """Normalize a declared dtype string into the unified type system.

        Declared types only ever come from the schema resolver or verified
        type inference — never directly from LLM output (an LLM-declared type
        must be re-verified against the schema before it becomes trusted).
        """
        text = str(value or "").strip().lower()
        aliases = {
            "int": cls.INTEGER, "int64": cls.INTEGER, "int32": cls.INTEGER,
            "bigint": cls.INTEGER, "integer": cls.INTEGER,
            "float": cls.FLOAT, "float64": cls.FLOAT, "double": cls.FLOAT,
            "real": cls.FLOAT, "double precision": cls.FLOAT,
            "decimal": cls.DECIMAL, "numeric": cls.DECIMAL,
            "str": cls.STRING, "string": cls.STRING, "text": cls.STRING,
            "varchar": cls.STRING, "object": cls.STRING, "category": cls.STRING,
            "bool": cls.BOOLEAN, "boolean": cls.BOOLEAN,
            "date": cls.DATE,
            "datetime": cls.DATETIME, "datetime64": cls.DATETIME,
            "timestamp": cls.TIMESTAMP, "timestamptz": cls.TIMESTAMP,
        }
        for key, resolved in aliases.items():
            if text == key or text.startswith(key):
                return resolved
        return cls.UNKNOWN


_NUMERIC_FAMILY = {SemanticDataType.INTEGER, SemanticDataType.FLOAT,
                   SemanticDataType.DECIMAL}
_TEMPORAL_FAMILY = {SemanticDataType.DATE, SemanticDataType.DATETIME,
                    SemanticDataType.TIMESTAMP}


def types_compatible(field_type: SemanticDataType, literal_type: SemanticDataType) -> bool:
    """Shared type-compatibility rule for comparisons (Temporal + Predicate)."""
    if field_type is SemanticDataType.UNKNOWN or literal_type is SemanticDataType.UNKNOWN:
        return False
    if field_type.is_numeric and literal_type.is_numeric:
        return True
    if field_type.is_temporal and literal_type.is_temporal:
        # DATE vs DATETIME/TIMESTAMP comparisons are defined by the temporal
        # conversion rules (date widens to midnight in its own zone).
        return True
    if field_type is SemanticDataType.BOOLEAN and literal_type is SemanticDataType.BOOLEAN:
        return True
    if field_type is SemanticDataType.STRING and literal_type is SemanticDataType.STRING:
        return True
    return False


def literal_semantic_type(value: Any) -> SemanticDataType:
    if value is None:
        return SemanticDataType.UNKNOWN
    if isinstance(value, bool):
        return SemanticDataType.BOOLEAN
    if isinstance(value, int):
        return SemanticDataType.INTEGER
    if isinstance(value, float):
        return SemanticDataType.FLOAT
    if isinstance(value, str):
        return SemanticDataType.STRING
    return SemanticDataType.UNKNOWN


# ------------------------------------------------------------- field refs ---

class FieldRef(BaseModel):
    """Dataset-bound field reference.

    Identity is (dataset_id, table_id, canonical_name); display names and
    aliases resolve through a FieldResolver and never bypass it.
    """

    model_config = ConfigDict(frozen=True)

    field_id: str
    canonical_name: str
    source_name: str
    data_type: SemanticDataType
    nullable: bool = True
    semantic_role: Optional[str] = None
    dataset_id: str
    table_id: Optional[str] = None
    field_metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def identity(self) -> tuple[str, str, str]:
        return (self.dataset_id, self.table_id or "", self.canonical_name)


class FieldResolver:
    """Deterministic alias/canonical resolution over a verified schema.

    ``columns`` maps physical column names to declared dtypes (from the
    schema resolver or verified inference). Ambiguity is never resolved by
    picking the first candidate.
    """

    def __init__(
        self,
        *,
        dataset_id: str,
        columns: Mapping[str, Any],
        table_id: Optional[str] = None,
        aliases: Optional[Mapping[str, Sequence[str]]] = None,
        semantic_roles: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.dataset_id = dataset_id
        self.table_id = table_id
        self._columns: dict[str, SemanticDataType] = {}
        for name, dtype in columns.items():
            self._columns[str(name)] = SemanticDataType.from_declared(dtype)
        self._aliases: dict[str, list[str]] = {}
        for canonical, names in (aliases or {}).items():
            if canonical in self._columns:
                for alias in names:
                    self._aliases.setdefault(str(alias).strip(), []).append(canonical)
        self._roles: dict[str, str] = dict(semantic_roles or {})

    @property
    def known_columns(self) -> set[str]:
        return set(self._columns)

    def resolve(self, term: str) -> tuple[Optional[FieldRef], str]:
        """Resolve a term to a FieldRef.

        Returns ``(field_ref, error_code)``; exactly one of the two is set.
        error codes: MISSING_FIELD / AMBIGUOUS_FIELD.
        """
        lowered = str(term).strip()
        if lowered in self._columns:
            return self._build(lowered), ""
        alias_targets = sorted(set(self._aliases.get(lowered, [])))
        if len(alias_targets) == 1:
            return self._build(alias_targets[0]), ""
        if len(alias_targets) > 1:
            return None, "AMBIGUOUS_FIELD"
        # case-insensitive fallback for schema fidelity (never for semantics)
        case_matches = sorted(name for name in self._columns if name.lower() == lowered.lower())
        if len(case_matches) == 1:
            return self._build(case_matches[0]), ""
        if len(case_matches) > 1:
            return None, "AMBIGUOUS_FIELD"
        return None, "MISSING_FIELD"

    def _build(self, canonical: str) -> FieldRef:
        return FieldRef(
            field_id=canonical,
            canonical_name=canonical,
            source_name=canonical,
            data_type=self._columns[canonical],
            nullable=True,
            semantic_role=self._roles.get(canonical),
            dataset_id=self.dataset_id,
            table_id=self.table_id,
        )


# ------------------------------------------------- validation results -------

class ValidationStatus(str, Enum):
    ALLOW = "allow"
    CLARIFY = "clarify"
    REJECT = "reject"


class SemanticErrorCode(str, Enum):
    UNSUPPORTED = "unsupported"
    INVALID_TYPE = "invalid_type"
    AMBIGUOUS_FIELD = "ambiguous_field"
    MISSING_FIELD = "missing_field"
    INVALID_EXPRESSION = "invalid_expression"
    INVALID_TEMPORAL_RANGE = "invalid_temporal_range"
    INVALID_TIMEZONE = "invalid_timezone"
    LIMIT_EXCEEDED = "limit_exceeded"
    INTERNAL_ERROR = "internal_error"


# Error taxonomy → outcome mapping (shared by Temporal and Predicate).
_ERROR_OUTCOME = {
    SemanticErrorCode.AMBIGUOUS_FIELD: ValidationStatus.CLARIFY,
    SemanticErrorCode.INVALID_TEMPORAL_RANGE: ValidationStatus.CLARIFY,
    SemanticErrorCode.INVALID_TIMEZONE: ValidationStatus.CLARIFY,
    SemanticErrorCode.INVALID_TYPE: ValidationStatus.REJECT,
    SemanticErrorCode.MISSING_FIELD: ValidationStatus.REJECT,
    SemanticErrorCode.INVALID_EXPRESSION: ValidationStatus.REJECT,
    SemanticErrorCode.LIMIT_EXCEEDED: ValidationStatus.REJECT,
    SemanticErrorCode.UNSUPPORTED: ValidationStatus.REJECT,
    SemanticErrorCode.INTERNAL_ERROR: ValidationStatus.REJECT,
}


def outcome_for_error(code: SemanticErrorCode) -> ValidationStatus:
    """Shared error→outcome rule. INTERNAL_ERROR never degrades to CLARIFY."""
    return _ERROR_OUTCOME[code]


class ValidationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: SemanticErrorCode
    message: str
    location: Optional[str] = None


class SemanticValidationResult(BaseModel):
    """Unified validation result consumed by Planner/Admission/API."""

    model_config = ConfigDict(frozen=True)

    status: ValidationStatus
    issues: list[ValidationIssue] = Field(default_factory=list)
    normalized_contract: Optional[dict[str, Any]] = None
    semantic_hash: Optional[str] = None

    def add_issue(self, code: SemanticErrorCode, message: str,
                  location: Optional[str] = None) -> "SemanticValidationResult":
        """Return a result updated with the issue (status tightened by the
        shared error→outcome rule). INTERNAL_ERROR dominates."""
        issue = ValidationIssue(code=code, message=message, location=location)
        outcome = outcome_for_error(code)
        status = self.status
        if self.status is ValidationStatus.ALLOW or (
            self.status is ValidationStatus.CLARIFY and outcome is ValidationStatus.REJECT
        ):
            status = outcome
        return SemanticValidationResult(
            status=status,
            issues=[*self.issues, issue],
            normalized_contract=self.normalized_contract,
            semantic_hash=self.semantic_hash,
        )

    @classmethod
    def allow(cls, normalized: dict[str, Any], semantic_hash: str) -> "SemanticValidationResult":
        return cls(status=ValidationStatus.ALLOW,
                   normalized_contract=normalized, semantic_hash=semantic_hash)


# ------------------------------------------------------- three-valued logic -

class TriBool(str, Enum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"


def tri(value: Optional[bool]) -> TriBool:
    return TriBool.UNKNOWN if value is None else (TriBool.TRUE if value else TriBool.FALSE)


def tri_and(values: Iterable[TriBool]) -> TriBool:
    items = list(values)
    if any(v is TriBool.FALSE for v in items):
        return TriBool.FALSE
    if any(v is TriBool.UNKNOWN for v in items):
        return TriBool.UNKNOWN
    return TriBool.TRUE


def tri_or(values: Iterable[TriBool]) -> TriBool:
    items = list(values)
    if any(v is TriBool.TRUE for v in items):
        return TriBool.TRUE
    if any(v is TriBool.UNKNOWN for v in items):
        return TriBool.UNKNOWN
    return TriBool.FALSE


def tri_in(member: Optional[Any], candidates: Sequence[Optional[Any]]) -> TriBool:
    """Shared three-valued IN semantics (P1-05).

    - x IN (a, b, NULL): TRUE if x matches any non-NULL candidate;
      UNKNOWN if x is NULL or no match but NULL is in the list;
      FALSE if x is not NULL and doesn't match and NULL is not in list.
    - The NULL literal contributes UNKNOWN, never TRUE.
    """
    non_null = [c for c in candidates if c is not None]
    has_null = len(non_null) < len(candidates)
    if member is None:
        return TriBool.UNKNOWN
    for c in non_null:
        if type(member) is type(c) or (
            isinstance(member, (int, float)) and isinstance(c, (int, float))
            and not isinstance(member, bool) and not isinstance(c, bool)
        ):
            if member == c:
                return TriBool.TRUE
    if has_null:
        return TriBool.UNKNOWN
    return TriBool.FALSE


# ------------------------------------------------------------- AST limits ---

MAX_AST_DEPTH = 8
MAX_AST_NODES = 32


class LimitExceededError(ValueError):
    """Raised when an expression exceeds the shared AST budget."""


def check_ast_budget(node: Any, *, max_depth: int = MAX_AST_DEPTH,
                     max_nodes: int = MAX_AST_NODES) -> None:
    """Shared depth/node budget walk (structural; type-agnostic).

    ``node`` is any nested structure of mappings/lists (AST dicts).
    """
    count = 0

    def walk(item: Any, depth: int) -> None:
        nonlocal count
        count += 1
        if count > max_nodes:
            raise LimitExceededError(f"expression exceeds {max_nodes} nodes")
        if depth > max_depth:
            raise LimitExceededError(f"expression exceeds depth {max_depth}")
        if isinstance(item, Mapping):
            for value in item.values():
                walk(value, depth + 1)
        elif isinstance(item, (list, tuple)):
            for value in item:
                walk(value, depth + 1)

    walk(node, 0)


# ---------------------------------------------------- canonical hashing -----

def semantic_hash(payload: Any) -> str:
    """Stable semantic hash over a canonical JSON serialization.

    - JSON with sorted keys; no Python reprs.
    - Mapping payloads must bind ``dataset_id`` (dataset/schema context), so
      identical field names across datasets never share unverified contracts.
    """
    if isinstance(payload, Mapping):
        require_bound_dataset(payload)
    digest = hashlib.sha256()
    digest.update(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode()
    )
    return digest.hexdigest()


def require_bound_dataset(payload: Mapping[str, Any]) -> str:
    """Return the dataset binding from a contract payload, refusing unbound
    contracts (hashes must consider dataset/schema context)."""
    dataset_id = payload.get("dataset_id")
    if not dataset_id:
        raise ValueError("contract payload must bind dataset_id before hashing")
    return str(dataset_id)
