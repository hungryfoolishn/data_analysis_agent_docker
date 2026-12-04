# P6 — Evidence and Claim Trust Report (G6)

## What is verified

1. **Numeric evidence chain (benchmark, 43 executed cases)**: every pass
   verdict means the final number traces to a real allowlisted operation
   executed on the registered asset, with the plan steps recorded
   (inspect -> [filter] -> group_aggregate [-> sort] / trend). Results equal
   hand-computed ground truths at 1e-9.
2. **Wrong-claim rejection (evaluation harness, P6 V1.0 suite)**: for every
   ground-truth case the runner submits a corrupted claim (value + 12345.0);
   `ClaimVerifier` REJECTS it (`wrong_analysis_detected` gate). Scope
   overreach, metric mismatch, missing evidence and unverified evidence are
   rejected by the verifier contract (P5 suite, 14 tests).
3. **Refusal honesty**: 14 rejected benchmark cases executed NOTHING —
   unverifiable questions never produce numbers.

## Wrong-conclusion rejection examples (real)

| Wrong conclusion type | Mechanism | Where proven |
| --- | --- | --- |
| Wrong numeric value | ClaimVerifier value-vs-evidence mismatch -> REJECTED | evaluation suite `wrong_analysis_detected` |
| Wrong dimension (silent binding) | G4 fix: refusal instead of binding candidates[0] | exploration regression test |
| Wrong scope (missing filter) | G3 fix: filters become plan steps or block planning | planning regression tests |
| Invented dimension/metric | intent NEEDS_CLARIFICATION/UNSUPPORTED -> no plan | N01-N04, F02 |
| Unverifiable growth | E06 documented (inf presented as growth = incorrect) | benchmark |

## Honest gap (NOT masked)

**Claims are not yet emitted on the product execution path.** The
Claim/AnalysisState layer is proven at the harness level; the product runtime
path (TaskExecutor -> EvidenceCollector -> report gate) does not yet bind
final numbers into verified Claims automatically. Product-path claim
integration is roadmap P1 (F-16). Therefore "every important conclusion is
claim-verified" holds today at the harness/evaluation level, not yet at the
API response level.

## G6 Gate: PASS (with the product-path claim gap explicitly recorded)
