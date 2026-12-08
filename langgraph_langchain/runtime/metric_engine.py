"""Deterministic, domain-agnostic Metric Engine (Analysis Intelligence V1.1 P0.4).

Responsibility boundary (blueprint §9):

- Executes structured metric definitions (count_spec / ratio_spec) with
  deterministic pandas semantics. NO business/domain rules live here: a sales
  conversion rate and an R&D defect density run through exactly the same code
  path, differing only in their MetricContract.
- Validates a restricted expression AST before execution. Allowed operators
  only: ``agg`` (sum/mean/count/nunique), ``div``, ``row_div`` and ``count``.
  Arbitrary Python/SQL, ``eval``, dynamic imports and LLM-generated executable
  code are impossible by construction.
- Reuses the allowlisted base operations (filter/numeric coercion/groupby)
  instead of re-implementing a second aggregation engine.
- Attaches real calculation evidence (numerator/denominator intermediates,
  warnings, result) to the output frame. Evidence is produced by the real
  execution, never reconstructed afterwards.

Execution stages (every stage explicit):

    SOURCE (filtered frame)
      -> ROW_EXPRESSION (row_div, average_of_ratios only)
      -> AGGREGATION (sum/mean over the scope)
      -> POST_AGGREGATION_EXPRESSION (div of aggregated values)
      -> RESULT (validated, full float precision)
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

import pandas as pd

__all__ = [
    "MetricEngineError",
    "ALLOWED_OPS",
    "AGG_FUNCS",
    "COUNT_KINDS",
    "CONDITION_OPS",
    "RATIO_SPEC_KEYS",
    "MetricEngine",
    "build_expression",
    "validate_expression",
]


class MetricEngineError(ValueError):
    """Raised when a metric definition cannot be executed deterministically."""


ALLOWED_OPS = frozenset({"agg", "div", "row_div", "count"})
AGG_FUNCS = frozenset({"sum", "mean", "count", "nunique"})
COUNT_KINDS = frozenset({"row", "non_null", "distinct", "conditional_row"})
CONDITION_OPS = frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "in"})
RATIO_SPEC_KEYS = frozenset({
    "numerator", "denominator", "ratio_policy", "entity_grain",
    "zero_denominator_policy", "null_policy", "unit",
})
COUNT_SPEC_KEYS = frozenset({
    "count_kind", "source_field", "distinct_key", "condition", "null_policy",
    "predicate",
})


def build_expression(ratio_spec: Mapping[str, Any]) -> dict:
    """Deterministically derive the restricted AST from a ratio spec.

    The AST is generated from the declared contract only; nothing here accepts
    free-form formulas. It is validated again by :func:`validate_expression`
    before execution (defense in depth).
    """
    numerator = ratio_spec.get("numerator") or {}
    denominator = ratio_spec.get("denominator") or {}
    num_column = numerator.get("column")
    den_column = denominator.get("column")
    if not isinstance(num_column, str) or not isinstance(den_column, str):
        raise MetricEngineError("ratio spec operands must reference columns")
    policy = ratio_spec.get("ratio_policy")
    if policy == "ratio_of_sums":
        return {
            "op": "div",
            "args": [
                {"op": "agg", "func": "sum", "column": num_column},
                {"op": "agg", "func": "sum", "column": den_column},
            ],
        }
    if policy == "average_of_ratios":
        return {
            "op": "agg",
            "func": "mean",
            "input": {
                "op": "row_div",
                "args": [
                    {"op": "column", "column": num_column},
                    {"op": "column", "column": den_column},
                ],
            },
        }
    raise MetricEngineError(f"unsupported ratio policy: {policy!r}")


def validate_expression(expression: Any, columns: Iterable[str]) -> list[str]:
    """Structural DAG validation of a restricted metric expression.

    Checks: operator whitelist, node structure, aggregate function whitelist,
    column existence and type-shape consistency. Any violation is returned as
    an error string; non-empty means the expression must not execute.
    """
    known = set(columns)
    errors: list[str] = []

    def _visit(node: Any, depth: int = 0) -> str | None:
        """Return the node kind: 'scalar' (frame-level), 'series' (row-level)."""
        if depth > 16:
            errors.append("expression nesting exceeds the allowed depth")
            return None
        if not isinstance(node, Mapping):
            errors.append(f"expression node must be a mapping, got {type(node).__name__}")
            return None
        op = node.get("op")
        if op not in ALLOWED_OPS:
            errors.append(f"expression operator {op!r} is not allowed")
            return None
        if op == "agg":
            func = node.get("func")
            if func not in AGG_FUNCS:
                errors.append(f"agg func {func!r} is not allowed")
                return "scalar"
            if "input" in node:
                kind = _visit(node["input"], depth + 1)
                if kind != "series":
                    errors.append("agg over input requires a row-level expression")
                unexpected = set(node) - {"op", "func", "input"}
                if unexpected:
                    errors.append(f"agg node has unknown keys: {sorted(unexpected)}")
                return "scalar"
            column = node.get("column")
            if not isinstance(column, str) or not column:
                errors.append("agg requires a column reference")
                return "scalar"
            if column not in known:
                errors.append(f"agg references unknown column {column!r}")
            unexpected = set(node) - {"op", "func", "column"}
            if unexpected:
                errors.append(f"agg node has unknown keys: {sorted(unexpected)}")
            return "scalar"
        if op == "div":
            args = node.get("args")
            if not isinstance(args, list) or len(args) != 2:
                errors.append("div requires exactly two arguments")
                return "scalar"
            for arg in args:
                kind = _visit(arg, depth + 1)
                if kind != "scalar":
                    errors.append("div arguments must be scalar (aggregated) values")
            unexpected = set(node) - {"op", "args"}
            if unexpected:
                errors.append(f"div node has unknown keys: {sorted(unexpected)}")
            return "scalar"
        if op == "row_div":
            args = node.get("args")
            if not isinstance(args, list) or len(args) != 2:
                errors.append("row_div requires exactly two column arguments")
                return "series"
            for arg in args:
                if not isinstance(arg, Mapping) or arg.get("op") != "column":
                    errors.append("row_div arguments must be column references")
                    continue
                column = arg.get("column")
                if not isinstance(column, str) or not column:
                    errors.append("row_div requires column names")
                elif column not in known:
                    errors.append(f"row_div references unknown column {column!r}")
            unexpected = set(node) - {"op", "args"}
            if unexpected:
                errors.append(f"row_div node has unknown keys: {sorted(unexpected)}")
            return "series"
        # op == "count"
        count_kind = node.get("count_kind")
        if count_kind not in COUNT_KINDS:
            errors.append(f"count_kind {count_kind!r} is not allowed")
            return "scalar"
        column = node.get("column")
        if count_kind in {"non_null", "distinct"}:
            if not isinstance(column, str) or not column:
                errors.append(f"count_kind {count_kind} requires a column")
            elif column not in known:
                errors.append(f"count references unknown column {column!r}")
        condition = node.get("condition")
        if count_kind == "conditional_row":
            if not isinstance(condition, Mapping) or condition.get("op") not in CONDITION_OPS:
                errors.append("conditional_row requires a restricted condition")
            elif not isinstance(condition.get("column"), str):
                errors.append("conditional_row condition requires a column")
            elif condition["column"] not in known:
                errors.append(f"condition references unknown column {condition['column']!r}")
        elif condition is not None:
            errors.append("condition is only valid for conditional_row counts")
        unexpected = set(node) - {"op", "count_kind", "column", "condition"}
        if unexpected:
            errors.append(f"count node has unknown keys: {sorted(unexpected)}")
        return "scalar"

    _visit(expression)
    return errors


def _jsonable_groups(series: pd.Series) -> dict[str, Any]:
    return {
        ("(null)" if pd.isna(key) else str(key)): (
            None if pd.isna(value) else float(value)
        )
        for key, value in series.items()
    }


class MetricEngine:
    """Execute validated metric definitions over a dataframe scope."""

    def validate_definition(
        self,
        *,
        ratio_spec: Mapping[str, Any] | None = None,
        count_spec: Mapping[str, Any] | None = None,
        columns: Iterable[str],
    ) -> list[str]:
        """Validate a structured definition and its derived AST before execution."""
        errors: list[str] = []
        known = list(columns)
        if (ratio_spec is None) == (count_spec is None):
            errors.append("exactly one of ratio_spec / count_spec is required")
            return errors
        if ratio_spec is not None:
            unexpected = set(ratio_spec) - RATIO_SPEC_KEYS
            if unexpected:
                errors.append(f"ratio_spec has unknown keys: {sorted(unexpected)}")
            for side in ("numerator", "denominator"):
                operand = ratio_spec.get(side)
                if (
                    not isinstance(operand, Mapping)
                    or not isinstance(operand.get("column"), str)
                    or operand.get("aggregation") not in {"sum", "mean"}
                ):
                    errors.append(
                        f"ratio_spec {side} must be a column+sum/mean leaf reference"
                    )
            if any("must be a column" in e for e in errors):
                return errors
            if ratio_spec.get("ratio_policy") not in {"ratio_of_sums", "average_of_ratios"}:
                errors.append(
                    "ratio_policy must be explicit (ratio_of_sums or average_of_ratios)"
                )
                return errors
            errors.extend(validate_expression(build_expression(ratio_spec), known))
            policy = ratio_spec.get("ratio_policy")
            if policy == "average_of_ratios" and not ratio_spec.get("entity_grain"):
                errors.append("average_of_ratios requires an explicit entity_grain")
        else:
            unexpected = set(count_spec) - COUNT_SPEC_KEYS
            if unexpected:
                errors.append(f"count_spec has unknown keys: {sorted(unexpected)}")
            count_kind = count_spec.get("count_kind")
            if count_kind not in COUNT_KINDS:
                errors.append(f"count_kind {count_kind!r} is not allowed")
            elif count_kind in {"non_null", "distinct"} and not count_spec.get("source_field"):
                errors.append(f"count_kind {count_kind} requires source_field")
            condition = count_spec.get("condition")
            predicate_ast = count_spec.get("predicate")
            if count_kind == "conditional_row":
                if predicate_ast is None and (
                    not isinstance(condition, Mapping)
                    or condition.get("op") not in CONDITION_OPS
                ):
                    errors.append("conditional_row requires a restricted condition")
                elif (
                    isinstance(condition, Mapping)
                    and isinstance(condition.get("column"), str)
                    and condition["column"] not in known
                ):
                    errors.append(
                        f"condition references unknown column {condition['column']!r}"
                    )
            elif condition is not None or predicate_ast is not None:
                errors.append("condition/predicate is only valid for conditional_row counts")
        return errors

    # ------------------------------------------------------------------ #
    # execution                                                          #
    # ------------------------------------------------------------------ #

    def execute(
        self,
        frame: pd.DataFrame,
        *,
        ratio_spec: Mapping[str, Any] | None = None,
        count_spec: Mapping[str, Any] | None = None,
        group_by: Sequence[str] | None = None,
        metric_id: str,
        definition_version: str = "1.1.0",
        definition_hash: str | None = None,
    ) -> pd.DataFrame:
        """Execute one metric definition; returns a result frame with evidence."""
        errors = self.validate_definition(
            ratio_spec=ratio_spec,
            count_spec=count_spec,
            columns=frame.columns,
        )
        if errors:
            raise MetricEngineError("; ".join(errors))
        if group_by:
            missing = [column for column in group_by if column not in frame.columns]
            if missing:
                raise MetricEngineError(f"unknown group columns: {missing}")
        if count_spec is not None:
            return self._execute_count(
                frame, count_spec, group_by=list(group_by) if group_by else None,
                metric_id=metric_id, definition_version=definition_version,
                definition_hash=definition_hash,
            )
        return self._execute_ratio(
            frame, ratio_spec or {}, group_by=list(group_by) if group_by else None,
            metric_id=metric_id, definition_version=definition_version,
            definition_hash=definition_hash,
        )

    # ---- count ------------------------------------------------------- #

    def _execute_count(
        self,
        frame: pd.DataFrame,
        count_spec: Mapping[str, Any],
        *,
        group_by: Sequence[str] | None,
        metric_id: str,
        definition_version: str,
        definition_hash: str | None = None,
    ) -> pd.DataFrame:
        from langgraph_langchain.runtime.analysis_operations import (
            _conditional_subset,
            _count_value,
        )

        count_kind = count_spec["count_kind"]
        metric = count_spec.get("source_field")
        condition = count_spec.get("condition")
        predicate_ast = count_spec.get("predicate")
        if count_kind in {"non_null", "distinct"} and (not metric or metric not in frame.columns):
            raise MetricEngineError(
                f"count_kind {count_kind} requires a source field present in the data"
            )
        if predicate_ast is not None:
            # P1.4: structured predicate AST execution (shared semantics with
            # the SQLite compiler). Validated against the frame columns.
            from langgraph_langchain.analysis_intelligence.predicate import (
                DataFramePredicateEvaluator,
                PredicateNode,
                PredicateValidator,
            )
            from langgraph_langchain.analysis_intelligence.semantic_shared import (
                FieldResolver,
                SemanticErrorCode,
                SemanticValidationResult,
                ValidationStatus,
            )

            node = PredicateNode.model_validate(predicate_ast)
            columns = {name: str(dtype) for name, dtype in frame.dtypes.items()}
            resolver = FieldResolver(dataset_id=metric_id or "engine", columns=columns)
            validation = PredicateValidator(resolver).validate(node)
            if validation.status is not ValidationStatus.ALLOW:
                raise MetricEngineError(
                    "; ".join(f"{i.code.value}: {i.message}" for i in validation.issues)
                )
            mask = DataFramePredicateEvaluator().evaluate(frame, node, resolver)
            subset = frame.loc[mask]
            if group_by:
                base_keys = frame.groupby(list(group_by), dropna=False).size().index
                grouped = (
                    subset.groupby(list(group_by), dropna=False)
                    .size()
                    .reindex(base_keys, fill_value=0)
                )
                value_name = f"{metric_id or metric or 'records'}_{count_kind}_count"
                output = grouped.reset_index(name=value_name)
                output.attrs["metric_evidence"] = dict(
                    MetricEngine._base_count_evidence(
                        metric_id, definition_version, count_kind, metric,
                        None, list(group_by), len(frame),
                        _jsonable_groups(grouped), [],
                    ),
                    predicate=predicate_ast,
                    status="computed",
                )
                output.attrs["metric_evidence"]["predicate"] = predicate_ast
                return output.sort_values(value_name, ascending=False).reset_index(drop=True)
            value = float(len(subset))
            value_name = f"{metric_id or metric or 'records'}_{count_kind}_count"
            output = pd.DataFrame({value_name: [value]})
            evidence = MetricEngine._base_count_evidence(
                metric_id, definition_version, count_kind, metric,
                None, None, len(frame), value, [],
            )
            evidence["predicate"] = predicate_ast
            output.attrs["metric_evidence"] = evidence
            return output
        if group_by:
            base_keys = frame.groupby(list(group_by), dropna=False).size().index
            if count_kind == "row":
                grouped = frame.groupby(list(group_by), dropna=False).size().reindex(base_keys, fill_value=0)
            elif count_kind == "non_null":
                grouped = (
                    frame.groupby(list(group_by), dropna=False)[metric]
                    .count()
                    .reindex(base_keys, fill_value=0)
                )
            elif count_kind == "distinct":
                grouped = (
                    frame.groupby(list(group_by), dropna=False)[metric]
                    .nunique(dropna=True)
                    .reindex(base_keys, fill_value=0)
                )
            else:
                subset = _conditional_subset(frame, condition or {})
                grouped = (
                    subset.groupby(list(group_by), dropna=False)
                    .size()
                    .reindex(base_keys, fill_value=0)
                )
            value_name = f"{metric_id or metric or 'records'}_{count_kind}_count"
            output = grouped.reset_index(name=value_name)
            evidence_result = _jsonable_groups(grouped)
        else:
            value = _count_value(frame, metric, count_kind, condition)
            value_name = f"{metric_id or metric or 'records'}_{count_kind}_count"
            output = pd.DataFrame({value_name: [value]})
            evidence_result = None if pd.isna(value) else float(value)
        output.attrs["metric_evidence"] = {
            "operation": "count",
            "metric_id": metric_id,
            "definition_version": definition_version,
            "definition_hash": definition_hash,
            "count_kind": count_kind,
            "source_field": metric if count_kind in ("non_null", "distinct") else None,
            "entity_key": metric if count_kind == "distinct" else None,
            "condition": dict(condition) if isinstance(condition, Mapping) else None,
            "group_by": list(group_by) if group_by else None,
            "input_scope": {"rows": int(len(frame))},
            "result": evidence_result,
            "warnings": [],
            "status": "computed",
        }
        if group_by:
            output = output.sort_values(value_name, ascending=False).reset_index(drop=True)
        return output

    # ---- ratio ------------------------------------------------------- #

    def _execute_ratio(
        self,
        frame: pd.DataFrame,
        ratio_spec: Mapping[str, Any],
        *,
        group_by: Sequence[str] | None,
        metric_id: str,
        definition_version: str,
        definition_hash: str | None = None,
    ) -> pd.DataFrame:
        from langgraph_langchain.runtime.analysis_operations import _numeric

        # The derived AST is validated again right before execution; the plan
        # layer cannot substitute a different expression for the declared spec.
        expression_errors = validate_expression(build_expression(ratio_spec), frame.columns)
        if expression_errors:
            raise MetricEngineError("; ".join(expression_errors))

        numerator = ratio_spec.get("numerator") or {}
        denominator = ratio_spec.get("denominator") or {}
        num_column = numerator.get("column")
        den_column = denominator.get("column")
        policy = ratio_spec.get("ratio_policy")
        zero_policy = ratio_spec.get("zero_denominator_policy", "undefined")
        null_policy = ratio_spec.get("null_policy", "include_null_denominator_rows")
        warnings: list[str] = []

        num = _numeric(frame, num_column)
        den = _numeric(frame, den_column)

        if policy == "ratio_of_sums":
            work_num, work_den, work_frame = num, den, frame
            if null_policy == "exclude_rows_with_null_denominator":
                mask = den.notna()
                if int((~mask).sum()):
                    warnings.append(
                        f"excluded {int((~mask).sum())} rows with null denominator "
                        f"({null_policy})"
                    )
                work_num, work_den, work_frame = num[mask], den[mask], frame.loc[mask]
            if group_by:
                num_agg = self._grouped_sums(work_frame, work_num, list(group_by))
                den_agg = self._grouped_sums(work_frame, work_den, list(group_by))
            else:
                num_agg = pd.Series({"__overall__": work_num.sum(min_count=1)})
                den_agg = pd.Series({"__overall__": work_den.sum(min_count=1)})
            ratio = num_agg / den_agg
            num_intermediate, den_intermediate = num_agg, den_agg
            if group_by:
                for key, den_value in den_agg.items():
                    label = "(null)" if pd.isna(key) else str(key)
                    if pd.isna(den_value):
                        warnings.append(f"denominator undefined for group {label}")
                    elif den_value == 0:
                        if zero_policy == "error":
                            raise MetricEngineError(
                                f"zero denominator for group {label} (policy=error)"
                            )
                        if zero_policy == "undefined":
                            warnings.append(
                                f"zero denominator for group {label}; ratio undefined"
                            )
                        elif zero_policy == "exclude_group":
                            warnings.append(f"group {label} excluded (zero denominator)")
            if zero_policy == "exclude_group" and group_by:
                valid = den_agg.notna() & (den_agg != 0)
                ratio = ratio[valid.reindex(ratio.index, fill_value=False)]
            ratio = ratio.replace([float("inf"), float("-inf")], float("nan"))
        elif policy == "average_of_ratios":
            entity = ratio_spec.get("entity_grain")
            if not entity:
                raise MetricEngineError(
                    "average_of_ratios requires an explicit entity_grain"
                )
            if entity == "__row__":
                row_ratio = num / den
                num_intermediate, den_intermediate = num, den
                valid = den.notna() & (den != 0)
                excluded = int((~valid).sum())
                if excluded:
                    if zero_policy == "error":
                        raise MetricEngineError(
                            f"{excluded} individuals have zero/undefined denominators "
                            "(policy=error)"
                        )
                    warnings.append(
                        f"excluded {excluded} individuals with zero/undefined denominator "
                        f"(policy={zero_policy})"
                    )
                series = row_ratio[valid]
                if group_by:
                    ratio = series.groupby(
                        [frame.loc[series.index, column] for column in group_by],
                        dropna=False,
                    ).mean()
                else:
                    ratio = pd.Series({"__overall__": series.mean()})
            else:
                if entity not in frame.columns:
                    raise MetricEngineError(
                        f"entity_grain column {entity!r} is not present in the data"
                    )
                entity_key = frame[entity]
                ent_keys = (
                    [frame[column] for column in group_by] + [entity_key]
                    if group_by
                    else [entity_key]
                )
                ent_num = num.groupby(ent_keys, dropna=False).sum(min_count=1)
                ent_den = den.groupby(ent_keys, dropna=False).sum(min_count=1)
                ent_ratio = ent_num / ent_den
                num_intermediate, den_intermediate = ent_num, ent_den
                valid_entity = ent_den.notna() & (ent_den != 0)
                excluded = int((~valid_entity).sum())
                if excluded:
                    if zero_policy == "error":
                        raise MetricEngineError(
                            f"{excluded} entities have zero/undefined denominators "
                            "(policy=error)"
                        )
                    warnings.append(
                        f"excluded {excluded} entities with zero/undefined denominator "
                        f"(policy={zero_policy})"
                    )
                ent_ratio = ent_ratio[valid_entity]
                if group_by:
                    ratio = ent_ratio.groupby(
                        level=list(range(len(group_by))), dropna=False
                    ).mean()
                else:
                    ratio = pd.Series({"__overall__": ent_ratio.mean()})
            ratio = ratio.replace([float("inf"), float("-inf")], float("nan"))
        else:
            raise MetricEngineError(f"Unsupported ratio policy: {policy!r}")

        value_name = str(metric_id)
        if group_by:
            output = ratio.reset_index(name=value_name)
            output.columns = [*group_by, value_name]
        else:
            value = float(ratio.iloc[0])
            output = pd.DataFrame({value_name: [value]})
        evidence_result = (
            _jsonable_groups(ratio)
            if group_by
            else (None if pd.isna(ratio.iloc[0]) else float(ratio.iloc[0]))
        )
        if group_by:
            num_values = _jsonable_groups(num_intermediate)
            den_values = _jsonable_groups(den_intermediate)
        else:
            num_value = num_intermediate.iloc[0]
            den_value = den_intermediate.iloc[0]
            num_values = None if pd.isna(num_value) else float(num_value)
            den_values = None if pd.isna(den_value) else float(den_value)
        output.attrs["metric_evidence"] = {
            "operation": "ratio",
            "metric_id": metric_id,
            "definition_version": definition_version,
            "definition_hash": definition_hash,
            "ratio_policy": policy,
            "expression": build_expression(ratio_spec),
            "numerator": {
                "column": num_column,
                "aggregation": numerator.get("aggregation", "sum"),
                "values": num_values,
            },
            "denominator": {
                "column": den_column,
                "aggregation": denominator.get("aggregation", "sum"),
                "values": den_values,
            },
            "calculation": {"operator": "divide", "policy": policy},
            "zero_denominator_policy": zero_policy,
            "null_policy": null_policy,
            "group_by": list(group_by) if group_by else None,
            "input_scope": {"rows": int(len(frame))},
            "result": evidence_result,
            "warnings": warnings,
            "status": "computed",
        }
        return output

    @staticmethod
    def _base_count_evidence(
        metric_id, definition_version, count_kind, metric, condition,
        group_by, input_rows, result, warnings,
    ) -> dict[str, Any]:
        return {
            "operation": "count",
            "metric_id": metric_id,
            "definition_version": definition_version,
            "count_kind": count_kind,
            "source_field": metric if count_kind in ("non_null", "distinct") else None,
            "entity_key": metric if count_kind == "distinct" else None,
            "condition": dict(condition) if isinstance(condition, Mapping) else None,
            "group_by": list(group_by) if group_by else None,
            "input_scope": {"rows": int(input_rows)},
            "result": result,
            "warnings": list(warnings),
            "status": "computed",
        }

    @staticmethod
    def _grouped_sums(
        frame: pd.DataFrame, series: pd.Series, group_by: Sequence[str]
    ) -> pd.Series:
        return series.groupby(
            [frame[column] for column in group_by], dropna=False
        ).sum(min_count=1)
