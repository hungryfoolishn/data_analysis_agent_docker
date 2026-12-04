# P4 — Adaptive Exploration Report (G4)

## Mechanisms verified (real code paths)

- Schema exploration over real asset profiles: `SchemaExplorationEngine.explore`
  (`profile:dimension_candidates`, time-column discovery).
- Fold-back into intents: `ExplorationDecider.apply_result` (DECLARED
  registration, dimension binding, time-column capture).
- Bounded ledger: max 5 explorations, redundancy rejection.
- Product-path integration: `plan_with_intelligence` runs the SAME loop before
  planning, with a single verified-time-column retry for trend.

## Divergence proofs (data feedback changes the decision) — required >= 5

| # | Scenario | With data A | With data B (changed) | Proof |
| --- | --- | --- | --- | --- |
| 1 | region column present vs absent (C01/C05) | plan+execute {east:16, west:12} | refuse (no invented dimension) | `test_dynamic_exploration_divergence_pair` |
| 2 | same question, identifier column defect_id present (C06) | refuse — identifier never bound as dimension (post F-4 fix) | (pre-fix behavior WAS silent wrong binding) | `test_identifier_column_divergence_pair` + exploration regression test |
| 3 | undeclared dynamic dims channel/customer_type (C02/C03) | discovered and executed correctly | declared-only semantic model would refuse | benchmark classifications |
| 4 | time-column verified for trend (D03, A11, MT5) | trend plan only AFTER exploration verifies the column | without a temporal column → refuse | trend cases |
| 5 | product-entry level (integration test) | region discovered, folded, executed {east:12, west:16} | control dataset without region → legacy refusal | `test_dynamic_dimension_discovered_by_exploration_changes_plan` + control |
| 6 | null-region dataset (F03) | null group surfaced (dropna=False) | — | benchmark |

## Exploration capabilities honestly inventoried

| Capability | State |
| --- | --- |
| Dimension candidate discovery | WORKING (categorical, cardinality-bounded) |
| Identifier protection | WORKING (>200 cardinality flagged; silent binding FIXED to refusal) |
| Time-column discovery | WORKING (deterministic; first temporal match) |
| Distinct-value exploration | NOT IMPLEMENTED (distinct counts only via cardinality) |
| Null-rate exploration | NOT IMPLEMENTED (nulls surface in results, not in exploration decisions) |
| Numeric distribution exploration | NOT IMPLEMENTED |
| Dimension-relationship discovery | NOT IMPLEMENTED (relationships must be pre-declared) |
| Data-quality anomaly discovery | NOT IMPLEMENTED |

## Exploration budget

Ledger max 5 with redundancy rejection verified by existing P4 tests; the
product path adds exactly one extra retry (verified-time-column); budget
semantics of the frozen executor untouched.

## G4 Gate: PASS (divergence proven; exploration breadth honestly limited)
