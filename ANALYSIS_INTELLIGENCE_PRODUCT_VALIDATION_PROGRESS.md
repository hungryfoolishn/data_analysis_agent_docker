# Analysis Intelligence Product Validation — Progress

Branch: codex/analysis-intelligence-product-validation
Base: 892d25e8 (V1.0 freeze tip) | Worktree: /python/pragrams/data_analysis_agent_product_validation

## Current: G2 (datasets & benchmark)

## Completed
- G0 PASS: baseline verified (BASELINE_AND_SCOPE.md)
- G1 PASS: call-chain audit + integration remediation (P1_...AUDIT.md)
  - integration.py bridge + plan_with_intelligence wired into prepare_file_analysis + agent session
  - 5 call-chain tests incl. product-level divergence proof + control experiment
  - Findings: F-1 V1.0 bypass (FIXED), F-2 legacy Chinese planning gap (documented), F-3 clarification contract (documented)
  - Suites: 27/27 integration+product-path; intelligence+planner suites green; dashboard baseline pair unchanged

## Findings ledger
- F-1 (P0, fixed): product entry bypassed V1.0 chain
- F-2 (P1, documented): legacy planner invalid plans for Chinese goals
- F-3 (P2, documented): unresolvable goals raise clarification (agent handles)
- F-4 (open): semantic registry bootstrapping for datasets without semantic definitions — deferred to roadmap

## Next
- G2: 6 datasets, >= 50 cases, independent ground truth
