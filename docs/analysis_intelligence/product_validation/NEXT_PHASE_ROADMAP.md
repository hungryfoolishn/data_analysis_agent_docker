# Next Phase Roadmap (based on real validation results)

## P0 — blocking product usage

| Item | Gap | Code scope | Acceptance | Prereq |
| --- | --- | --- | --- | --- |
| R-P0-1 | Semantic registry bootstrapping for datasets WITHOUT semantic definitions (today: legacy path only; B06/F06 refusals) | analysis_intelligence/integration.py (additive bootstrap from DataProfile with DECLARED trust + user confirmation) | arbitrary uploaded dataset plans deterministically or asks, never guesses | none |
| R-P0-2 | Ratio metric semantics (defect_density) — implement SUM(num)/SUM(denominator) per group per declared metric definition; zero/empty denominators produce explicit undefined, never mean-of-ratios | analysis_intelligence/constraints.py (ratio emission), runtime/analysis_operations.py (ratio recompute op) | E04 benchmark flips incorrect->pass; zero-denominator case refuses | metric definitions carry numerator/denominator columns |
| R-P0-3 | Count semantics from question keywords (计数/count) selecting the documented aggregation | intent.py (aggregation keyword → contract override with provenance) | A07/B04/C07/E03/F04 flip incorrect->pass | none |

## P1 — analysis correctness

| Item | Gap | Code scope | Acceptance |
| --- | --- | --- | --- |
| R-P1-1 | Trend granularity: aggregate to declared granularity BEFORE trend; detect duplicate/missing periods and surface them | constraints.py (pre-aggregation step), trend case ground truths | A11/D01/D02 flip incorrect->pass |
| R-P1-2 | Growth with zero/empty base: refuse or emit explicit "undefined" instead of inf | trend/analysis_operations | E06 flips incorrect->pass |
| R-P1-3 | Product-path claims: bind final numbers into verified Claims (AnalysisState) before report gate | runtime/analysis_report.py + reasoning.py wiring | every API-response number carries a SUPPORTED claim |
| R-P1-4 | Parser defects: 每个月/按月 granularity markers captured as dimension terms; single-char aliases skipped | intent.py group regex | A12 phrasing variants pass; no ambiguity regression |
| R-P1-5 | Count semantics dedup: explicit duplicate-row policy per metric definition | metric contract constraint | F04 classification becomes explicit |

## P2 — adaptive analysis and generalization

| Item | Gap | Acceptance |
| --- | --- | --- |
| R-P2-1 | Distinct-value / null-rate / distribution exploration feeding decisions | >= 3 new divergence-pair benchmark cases |
| R-P2-2 | Dimension-relationship discovery (or validated declaration flow) so dynamic dims can join drill-down | C04 flips rejected->pass |
| R-P2-3 | Multi-turn session state (anaphora, scope narrowing, corrections) | MT2/MT3/MT5 flip incorrect/rejected->pass |
| R-P2-4 | Third business domain validation (运营效率/项目交付) | >= 5 new pass cases |

## P3 — product experience

| Item | Gap | Acceptance |
| --- | --- | --- |
| R-P3-1 | Clarification UX: surface intent ambiguity reasons to the user (currently internal) | API returns structured clarification questions |
| R-P3-2 | Evidence display: expose claim/evidence binding in the report/UI | UI shows evidence per conclusion |
| R-P3-3 | LLM intent parsing as candidate generator UNDER the deterministic gates | ambiguity reduction measured on the benchmark (no gate weakening) |

## Explicitly out of scope (future standalone projects)

- Runtime V2 default enablement; frozen security/isolation contracts.
- Finance domain pack changes.
- Multi-agent orchestration redesign.
