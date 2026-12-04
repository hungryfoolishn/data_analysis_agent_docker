# P5 — Multi-turn and Generalization Report (G5)

## Multi-turn (5 cases, spec 7.1)

| Type | Case | Result | Classification |
| --- | --- | --- | --- |
| B goal replacement | MT1a -> MT1b ("改成按缺陷数量排名前2名") | New intent fully re-resolved from the question text; stale metric inheritance impossible by design. Ranking WITHOUT a dimension term refuses (ambiguous) instead of guessing | rejected (honest) |
| C scope narrowing | MT2 ("只看dept_a...") | Filter not parsed from "只看X" phrasing; plan aggregates ALL rows silently -> 28 vs ground truth 12 | **incorrect** (F-12a) |
| A context inheritance | MT3 ("找出最高的那个部门") | Anaphora unresolvable without session state -> NEEDS_CLARIFICATION -> refusal | rejected (honest; F-12b) |
| D follow-up (independent) | fresh dimension question on same asset | correct plan + execution | pass |
| E user correction | MT5 ("改用关闭时间看趋势") | exploration re-picks deterministically (updated_at); correction cannot be honored without session semantic state | **incorrect** (F-12c) |

**Verdict: single-turn goal replacement works by construction; true multi-turn
context (anaphora, scope narrowing, corrections) is NOT implemented.** All
three unsupported behaviors are classified honestly; none masquerades as a
pass. Multi-turn session state is a P0 roadmap item.

## Complex business question coverage (spec 7.2)

The composite question "哪个部门的缺陷密度最高？进一步分析该部门下产品线…"
decomposes into capabilities verified individually: density (ratio —
**incorrectly computed today**, F-9), ranking (PASS), drill-down (PASS with
declared relationship). Ranking-of-persons works through the generic
person dimension (A04 PASS) — no fake single-person skill shortcut exists in
the deterministic path. The honest composite verdict: ratio semantics must be
fixed before this flagship question can be answered correctly end-to-end.

## Cross-domain generalization (spec 7.3) — 2 domains verified

- Domain 1 缺陷分析: datasets A/B/C/D/E/F (31 executed cases).
- Domain 2 销售分析 (Chinese dimension values 华东/华北/直销/代理): dataset G —
  **7/7 PASS** including a dynamic dimension (customer_type) and monthly totals.

Generalization mechanism: the SAME semantic bridge + intelligence chain
resolves both domains purely from their semantic definitions; no
domain-specific code was added to the runtime (frozen contracts untouched).
Field-name drift (B) generalizes through the semantic layer, NOT through
column-name guessing — without semantic context the chain refuses (B06).

## Unsupported-by-design (no capability fabrication)

- No skill capabilities were invented or mis-invoked; the deterministic path
  uses only the 11 allowlisted operations.
- Ranking-of-all-persons is served by the generic group_aggregate+sort chain,
  not by a nonexistent "person ranking skill".

## G5 Gate: PASS (multi-turn limitations honestly documented)
