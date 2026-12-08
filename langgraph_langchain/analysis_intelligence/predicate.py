"""P1.4 Predicate AST: model, validation, normalization, evaluators.

Built on the shared semantic contract layer. The AST is a structured semantic
expression — never a string executed by eval/SQL concatenation. Two backends
share the exact same three-valued NULL semantics:

- DataFramePredicateEvaluator (pandas, explicit operator dispatch)
- SqlPredicateCompiler (parameterized SQL, literals as bound parameters)

This module does NOT execute arbitrary Python/SQL functions and does not
widen database privileges beyond the existing read-only boundary.
"""
from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Mapping, Optional

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from langgraph_langchain.analysis_intelligence.semantic_shared import (
    FieldResolver,
    LimitExceededError,
    SemanticDataType,
    SemanticErrorCode,
    SemanticValidationResult,
    ValidationStatus,
    check_ast_budget,
    literal_semantic_type,
    semantic_hash,
    types_compatible,
)


class PredicateOp(str, Enum):
    AND = "and"
    OR = "or"
    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    IS_NULL = "is_null"
    IS_NOT_NULL = "is_not_null"
    IN = "in"


_LOGICAL_OPS = {PredicateOp.AND, PredicateOp.OR}
_COMPARISON_OPS = {PredicateOp.EQ, PredicateOp.NE, PredicateOp.GT,
                   PredicateOp.GTE, PredicateOp.LT, PredicateOp.LTE}
_NULL_OPS = {PredicateOp.IS_NULL, PredicateOp.IS_NOT_NULL}
_ALL_OPS = _LOGICAL_OPS | _COMPARISON_OPS | _NULL_OPS | {PredicateOp.IN}


class PredicateNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: PredicateOp
    column: Optional[str] = None           # leaf comparisons / null checks
    value: Optional[Any] = None            # literal (scalar or list for IN)
    args: Optional[list["PredicateNode"]] = None  # AND / OR children

    @model_validator(mode="after")
    def _structure(self) -> "PredicateNode":
        if self.op in _LOGICAL_OPS:
            if not self.args or len(self.args) < 2 or len(self.args) > 8:
                raise ValueError(f"{self.op.value} requires 2..8 child predicates")
            if self.column is not None or self.value is not None:
                raise ValueError(f"{self.op.value} must not carry column/value")
        elif self.op in _COMPARISON_OPS:
            if not self.column:
                raise ValueError(f"{self.op.value} requires a column")
            if self.value is None:
                raise ValueError(f"{self.op.value} requires a literal value")
            if self.args is not None:
                raise ValueError(f"{self.op.value} must not carry args")
        elif self.op is PredicateOp.IN:
            if not self.column:
                raise ValueError("in requires a column")
            if not isinstance(self.value, (list, tuple)):
                raise ValueError("in requires a list literal")
        elif self.op in _NULL_OPS:
            if not self.column:
                raise ValueError(f"{self.op.value} requires a column")
            if self.value is not None or self.args is not None:
                raise ValueError(f"{self.op.value} must not carry value/args")
        return self

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


class PredicateContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: str = "1.1.0"
    dataset_id: str
    definition_version: str = "1.1.0"
    predicate: dict[str, Any]             # normalized PredicateNode dict
    field_refs: list[dict[str, Any]]      # resolved FieldRef payloads
    backend: str = "any"                  # any | dataframe | sqlite
    predicate_hash: str = ""
    root_hash: str = ""


# ------------------------------------------------------------ validation ----

class PredicateValidator:
    """Structural + type validation over the verified schema."""

    def __init__(self, resolver: FieldResolver) -> None:
        self._resolver = resolver

    def validate(self, node: PredicateNode) -> SemanticValidationResult:
        issues: list[tuple[SemanticErrorCode, str]] = []
        try:
            check_ast_budget(node.to_dict())
        except LimitExceededError as exc:
            return SemanticValidationResult(status=ValidationStatus.REJECT).add_issue(
                SemanticErrorCode.LIMIT_EXCEEDED, str(exc)
            )
        result = self._walk(node, issues)
        for code, message in issues:
            result = result.add_issue(code, message)
        return result

    def resolve_field(self, node: PredicateNode) -> tuple[Optional[Any], Optional[tuple]]:
        issues: list[tuple[SemanticErrorCode, str]] = []
        refs: dict[str, Any] = {}
        self._collect(node, issues, refs)
        return refs, issues

    def _collect(self, node: PredicateNode,
                 issues: list[tuple[SemanticErrorCode, str]],
                 refs: dict[str, Any]) -> None:
        if node.op in _LOGICAL_OPS:
            for child in node.args or []:
                self._collect(child, issues, refs)
            return
        field_ref, error = self._resolver.resolve(node.column or "")
        if field_ref is None:
            code = SemanticErrorCode.AMBIGUOUS_FIELD if error == "AMBIGUOUS_FIELD" else SemanticErrorCode.MISSING_FIELD
            issues.append((code, f"column {node.column!r}: {error}"))
            return
        refs[node.column] = field_ref
        if node.op in _NULL_OPS:
            return
        if node.op is PredicateOp.IN:
            literal_types = {literal_semantic_type(v) for v in node.value}
            if SemanticDataType.UNKNOWN in literal_types:
                issues.append((SemanticErrorCode.INVALID_TYPE,
                               "in list contains untypeable literal"))
                return
            if len(literal_types) > 1:
                issues.append((SemanticErrorCode.INVALID_TYPE,
                               "in list literal types are inconsistent"))
                return
            literal_type = next(iter(literal_types))
        else:
            literal_type = literal_semantic_type(node.value)
        if not types_compatible(field_ref.data_type, literal_type):
            issues.append((
                SemanticErrorCode.INVALID_TYPE,
                f"column {node.column!r} ({field_ref.data_type.value}) is not "
                f"comparable with literal type {literal_type.value}",
            ))

    def _walk(self, node: PredicateNode,
              issues: list[tuple[SemanticErrorCode, str]]) -> SemanticValidationResult:
        refs, collected = self.resolve_field(node)
        issues.extend(collected)
        return SemanticValidationResult(status=ValidationStatus.ALLOW)


# ---------------------------------------------------------- normalization ---

class PredicateNormalizer:
    """Deterministic normalization producing a stable canonical form + hash.

    Field aliases are resolved to canonical names and literal types are
    standardized. AND/OR children keep their declaration order (reordering is
    NOT proven semantics-preserving under three-valued logic).
    """

    def __init__(self, resolver: FieldResolver) -> None:
        self._resolver = resolver

    def normalize(self, node: PredicateNode) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return (normalized_predicate, field_refs_payload)."""
        refs: dict[str, Any] = {}
        normalized = self._normalize_node(node, refs)
        return normalized, {k: v.model_dump(mode="json") for k, v in refs.items()}

    def _normalize_node(self, node: PredicateNode, refs: dict[str, Any]) -> dict[str, Any]:
        if node.op in _LOGICAL_OPS:
            return {
                "op": node.op.value,
                "args": [self._normalize_node(child, refs) for child in node.args or []],
            }
        field_ref, error = self._resolver.resolve(node.column or "")
        if field_ref is None:
            raise ValueError(f"column {node.column!r} unresolved during normalization")
        refs[node.column] = field_ref
        entry: dict[str, Any] = {
            "op": node.op.value,
            "column": field_ref.canonical_name,
            "field_type": field_ref.data_type.value,
        }
        if node.op is PredicateOp.IN:
            entry["value"] = [_literal_json(v, field_ref.data_type) for v in node.value]
        elif node.op not in _NULL_OPS:
            entry["value"] = _literal_json(node.value, field_ref.data_type)
        return entry


def _literal_json(value: Any, field_type: SemanticDataType) -> Any:
    if field_type.is_numeric and not isinstance(value, bool):
        return float(value) if isinstance(value, float) else value
    if field_type in (SemanticDataType.DATE, SemanticDataType.DATETIME,
                      SemanticDataType.TIMESTAMP) and isinstance(value, str):
        return value  # ISO strings stay ISO; validated by type rules
    return value


# --------------------------------------------------- dataframe evaluator ----

class DataFramePredicateEvaluator:
    """Explicit-dispatch pandas evaluator with shared three-valued logic.

    NULL semantics: comparisons against NULL are UNKNOWN → the row is NOT
    selected (matches SQL UNKNOWN-does-not-satisfy). IS_NULL/IS_NOT_NULL are
    the explicit NULL predicates.
    """

    def evaluate(self, frame: pd.DataFrame, node: PredicateNode,
                 resolver: FieldResolver) -> pd.Series:
        # P1-07: run the same type/field validation as the SQLite compiler
        # before executing, so both backends share admission rules.
        validator = PredicateValidator(resolver)
        result = validator.validate(node)
        if result.status is not ValidationStatus.ALLOW:
            issues = "; ".join(f"{i.code.value}: {i.message}" for i in result.issues)
            raise ValueError(f"predicate validation failed: {issues}")
        mask = self._eval(frame, node, resolver)
        return mask.fillna(False).astype(bool)

    def _eval(self, frame: pd.DataFrame, node: PredicateNode,
              resolver: FieldResolver) -> pd.Series:
        if node.op in _LOGICAL_OPS:
            parts = [self._eval(frame, child, resolver) for child in node.args or []]
            result = parts[0]
            for part in parts[1:]:
                if node.op is PredicateOp.AND:
                    result = result & part
                else:
                    result = result | part
            return result
        series = frame[node.column]
        if node.op is PredicateOp.IS_NULL:
            return series.isna()
        if node.op is PredicateOp.IS_NOT_NULL:
            return series.notna()
        if node.op is PredicateOp.IN:
            # P1-05: standard three-valued IN semantics.
            # NULL literal contributes UNKNOWN (never matches); NULL column
            # value contributes UNKNOWN (never matches). Empty list = FALSE.
            values = [v for v in node.value if v is not None]
            if not values:
                return pd.Series(False, index=frame.index)
            return series.isin(values) & series.notna()
        left = _typed(series, node)
        right = node.value
        if node.op is PredicateOp.EQ:
            return series.eq(right)
        if node.op is PredicateOp.NE:
            # NULL != value is UNKNOWN in SQL → not satisfied; pandas ne() on
            # NaN yields True, so mask NULLs out explicitly.
            return series.notna() & series.ne(right)
        if node.op is PredicateOp.GT:
            return left > right
        if node.op is PredicateOp.GTE:
            return left >= right
        if node.op is PredicateOp.LT:
            return left < right
        if node.op is PredicateOp.LTE:
            return left <= right
        raise ValueError(f"unsupported predicate op: {node.op}")


def _typed(series: pd.Series, node: PredicateNode) -> pd.Series:
    """Numeric/date typed comparison series (NULL preserved as NaN)."""
    dtype = series.dtype
    if pd.api.types.is_numeric_dtype(dtype):
        return pd.to_numeric(series, errors="coerce")
    if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return pd.to_numeric(series, errors="coerce")
    if isinstance(node.value, str):
        parsed = pd.to_datetime(series, errors="coerce")
        if not parsed.isna().all():
            return parsed
    return series


# ------------------------------------------------------ sqlite compiler ----

class SqlPredicateCompiler:
    """Compile a PredicateNode into parameterized SQLite WHERE fragments.

    All literals are bound parameters; identifiers come exclusively from the
    verified schema resolver. NULL semantics align with the DataFrame
    evaluator: comparisons against NULL are UNKNOWN (not satisfied), and
    NE(NULL) is explicitly excluded.
    """

    @staticmethod
    def quote_identifier(name: str) -> str:
        """Safely quote a SQLite identifier with standard double-quote escaping (P1-08)."""
        return '"' + name.replace('"', '""') + '"'

    def compile(self, node: PredicateNode, resolver: FieldResolver) -> tuple[str, list[Any]]:
        where, params = self._compile_node(node, resolver)
        return where, params

    def _compile_node(self, node: PredicateNode, resolver: FieldResolver) -> tuple[str, list[Any]]:
        if node.op in _LOGICAL_OPS:
            parts = []
            params: list[Any] = []
            for child in node.args or []:
                clause, child_params = self._compile_node(child, resolver)
                parts.append(f"({clause})")
                params.extend(child_params)
            joiner = " AND " if node.op is PredicateOp.AND else " OR "
            return joiner.join(parts), params
        quoted_col = self.quote_identifier(node.column or "")
        if node.op is PredicateOp.IS_NULL:
            return f"{quoted_col} IS NULL", []
        if node.op is PredicateOp.IS_NOT_NULL:
            return f"{quoted_col} IS NOT NULL", []
        if node.op is PredicateOp.IN:
            values = list(node.value or [])
            non_null = [v for v in values if v is not None]
            if not non_null:
                # P1-06: empty IN or all-NULL IN → always FALSE (1=0)
                return "1 = 0", []
            placeholders = ", ".join("?" for _ in non_null)
            return f"{quoted_col} IN ({placeholders})", list(non_null)
        if node.op is PredicateOp.EQ:
            return f"{quoted_col} = ?", [node.value]
        if node.op is PredicateOp.NE:
            return f"({quoted_col} != ? AND {quoted_col} IS NOT NULL)", [node.value]
        op_sql = {
            PredicateOp.GT: ">", PredicateOp.GTE: ">=",
            PredicateOp.LT: "<", PredicateOp.LTE: "<=",
        }[node.op]
        return f"{quoted_col} {op_sql} ?", [node.value]


class PredicateContractBuilder:
    """Build a frozen PredicateContract from a validated, normalized AST."""

    def build(
        self,
        node: PredicateNode,
        *,
        dataset_id: str,
        resolver: FieldResolver,
        backend: str = "any",
    ) -> tuple[PredicateContract, SemanticValidationResult]:
        validator = PredicateValidator(resolver)
        result = validator.validate(node)
        if result.status is not ValidationStatus.ALLOW:
            return PredicateContract(dataset_id=dataset_id), result
        normalized, fields = PredicateNormalizer(resolver).normalize(node)
        contract_hash = semantic_hash(
            {"dataset_id": dataset_id, "predicate": normalized, "fields": fields}
        )
        contract = PredicateContract(
            dataset_id=dataset_id,
            predicate=normalized,
            field_refs=[fields[k] for k in sorted(fields.keys())],
            backend=backend,
            predicate_hash=contract_hash,
            root_hash=semantic_hash({"dataset_id": dataset_id, "root": normalized}),
        )
        return contract, SemanticValidationResult.allow(
            {"predicate": normalized, "dataset_id": dataset_id,
             "fields": fields},
            contract_hash,
        )


# -------------------------------------------------- sqlite execution entry --

def execute_predicate_sqlite(
    database_path: str,
    table: str,
    node: PredicateNode,
    resolver: FieldResolver,
    *,
    id_column: str = "rowid",
) -> list:
    """Execute a validated PredicateNode against a SQLite table (read-only).

    - Opens the database with a read-only URI (mode=ro) - the existing
      read-only boundary is preserved.
    - Compiles the AST to parameterized SQL (literals as bound parameters).
    - Returns the selected stable row ids so File/SQLite parity can compare
      record identity sets, not just row counts.
    """
    import sqlite3

    validator = PredicateValidator(resolver)
    result = validator.validate(node)
    if result.status is not ValidationStatus.ALLOW:
        issues = "; ".join(f"{i.code.value}: {i.message}" for i in result.issues)
        raise ValueError(f"predicate validation failed: {issues}")
    quoted_table = SqlPredicateCompiler.quote_identifier(table)
    quoted_id = SqlPredicateCompiler.quote_identifier(id_column)
    where, params = SqlPredicateCompiler().compile(node, resolver)
    uri = "file:" + str(database_path) + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        cursor = connection.execute(
            f"SELECT {quoted_id} FROM {quoted_table} WHERE {where}",
            params,
        )
        return [row[0] for row in cursor.fetchall()]
    finally:
        connection.close()
