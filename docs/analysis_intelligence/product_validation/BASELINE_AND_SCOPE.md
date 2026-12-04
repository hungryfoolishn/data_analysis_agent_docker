# G0 — Baseline and Scope

## Verified baseline (all checked, not assumed)

| Item | Value | Verification |
| --- | --- | --- |
| Branch | codex/analysis-intelligence-product-validation | git worktree add |
| Worktree | /python/pragrams/data_analysis_agent_product_validation (independent, does not touch user workspaces) | git status clean |
| Base commit | 892d25e8ff22d23c8023110c01b43415e6e7e010 | git rev-parse |
| Remote origin | git@github.com:hungryfoolishn/data_analysis_agent_docker.git | git remote -v |
| Remote branch tip | 892d25e8 (= local) | git ls-remote |
| Freeze tag | analysis-intelligence-v1.0-freeze -> 892d25e8 | git tag |
| V1.0 chain | 16de0ab..892d25e8, 9 commits, base 13d02f4 in ancestry | git log |
| Frozen architecture diff | EMPTY (security/execution_policy/container_manager/path_safety/capability_adapter/executor) | git diff --name-only |
| Known baseline failures | test_dashboard.py::test_individual_metrics_endpoints, test_dashboard.py::test_dashboard_display_format | reproduced on this worktree |
| FINAL_REPORT verdict | ACCEPTED (2040 passed / 2 failed / 13 skipped at freeze) | docs/analysis_intelligence/FINAL_REPORT.md |

## Scope of this validation

1. Product-entry call-chain audit + minimal integration remediation where the
   V1.0 chain was bypassed (G1).
2. Multi-dataset evaluation with independent ground truth (>= 6 datasets,
   >= 50 cases, >= 10 negative/ambiguous, >= 5 multi-turn, >= 5 dynamic).
3. Numerical correctness, dynamic-exploration divergence proof, multi-turn and
   cross-domain generalization, evidence/claim trust.
4. Product maturity level assessment + roadmap. Defect fixes are strictly
   bounded; frozen contracts untouched.

## Environment note

The previous server worktree (data_analysis_agent_analysis_intelligence) lost
its .git/worktrees registration (metadata deleted outside this task); the
freeze commit object remains intact in the main repo object store. This task
uses a NEW worktree and does not modify the stale one.

## G0 Gate: PASS
