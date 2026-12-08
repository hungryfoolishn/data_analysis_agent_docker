"""Unified semantic contract validation entry (P1.0 + P1.4 Stage 3).

Combines Temporal and Predicate contract validation into a single result that
the Semantic Admission Gate consumes:

- any CLARIFY → the combined contract is CLARIFY (never executes);
- any REJECT → combined REJECT;
- INTERNAL_ERROR never degrades;
- only all-ALLOW produces an ALLOW with a combined semantic hash.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from langgraph_langchain.analysis_intelligence.predicate import (
    PredicateContract,
)
from langgraph_langchain.analysis_intelligence.semantic_shared import (
    SemanticErrorCode,
    SemanticValidationResult,
    ValidationStatus,
    semantic_hash,
)
from langgraph_langchain.analysis_intelligence.temporal import (
    TemporalContract,
    TemporalValidator,
)


def validate_semantic_contracts(
    *,
    temporal_contract: Optional[TemporalContract],
    predicate_contract: Optional[PredicateContract],
    dataset_id: str,
    schema_columns: Mapping[str, Any],
) -> SemanticValidationResult:
    """Validate the combined (temporal + predicate) semantic contract."""
    result = SemanticValidationResult(status=ValidationStatus.ALLOW)
    has_any = False

    if temporal_contract is not None:
        has_any = True
        temporal_result = TemporalValidator().validate(
            temporal_contract,
            dataset_id=dataset_id,
            schema_columns=schema_columns,
        )
        result = _combine(result, temporal_result)
        temporal_hash = temporal_result.semantic_hash or (
            semantic_hash({"temporal": temporal_contract.model_dump(mode="json"),
                           "dataset_id": dataset_id})
        )
    else:
        temporal_hash = None

    if predicate_contract is not None and predicate_contract.predicate_hash:
        has_any = True
        if predicate_contract.dataset_id != dataset_id:
            result = result.add_issue(
                SemanticErrorCode.MISSING_FIELD,
                "predicate contract is bound to a different dataset",
            )
        else:
            predicate_result = SemanticValidationResult.allow(
                {"predicate": predicate_contract.predicate,
                 "dataset_id": predicate_contract.dataset_id},
                predicate_contract.predicate_hash,
            )
            result = _combine(result, predicate_result)
        predicate_hash = predicate_contract.predicate_hash
    else:
        predicate_hash = None

    if not has_any:
        return result.add_issue(
            SemanticErrorCode.INVALID_EXPRESSION,
            "no semantic contract provided to validate",
        )

    if result.status is not ValidationStatus.ALLOW:
        return result

    combined_hash = semantic_hash(
        {
            "dataset_id": dataset_id,
            "temporal_hash": temporal_hash,
            "predicate_hash": predicate_hash,
        }
    )
    return SemanticValidationResult.allow(
        {
            "dataset_id": dataset_id,
            "temporal": temporal_contract.model_dump(mode="json") if temporal_contract else None,
            "predicate": predicate_contract.model_dump(mode="json") if predicate_contract else None,
            "temporal_hash": temporal_hash,
            "predicate_hash": predicate_hash,
        },
        combined_hash,
    )


def _combine(
    base: SemanticValidationResult,
    other: SemanticValidationResult,
) -> SemanticValidationResult:
    status = base.status
    if other.status is ValidationStatus.REJECT:
        status = ValidationStatus.REJECT
    elif other.status is ValidationStatus.CLARIFY and status is ValidationStatus.ALLOW:
        status = ValidationStatus.CLARIFY
    return SemanticValidationResult(
        status=status,
        issues=[*base.issues, *other.issues],
    )
