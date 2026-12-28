# Lossless Refactoring Handoff & Quantitative Acceptance Table

Load on demand ONLY when approved @{skill}("code-audit") prescriptions execute in `aw.revision` / `code.full` / `aw.batch`.

## @{num}() Pre-Edit Handoff Contract

- **Mandatory SSOT**: read `@{path}("aw.standard://CodeQualityStandards.md")` §2–§3 in full before editing (`D1-D5` criteria, `S1-S6` lossless laws, 20% divergence check, DIM recursion guard, read-only collections, and the 3 no-split gates).
- **Mode A/B & Caller Sync**: honor the locked lifecycle mode in `R{NN}_code-audit.md` §1 — in `Mode A` (and dual-verified 0-external-ref private helpers in `Mode B`), update intra-module and `tests/` call sites in sync with zero 1-line forwarding shells; in `Mode B`, keep signature- and exception-compatible facade re-exports for public contracts ONLY.

## @{num}() Before / After Quantitative Comparison Table

Attach to the closure report (`P07_walkthrough.md` or `revision_log.md`) after full regression passes:

| Metric | Before | After | Delta | Structural Summary |
| :--- | :---: | :---: | :---: | :--- |
| **Target File LOC** | `[X]` | `[Y]` | `[±Z%]` | Splits, boilerplate consolidation, dead-code removal |
| **Max Function LOC** | `[X]` | `[Y]` | `[-Z%]` | `S1` pipeline orchestration |
| **Max Nesting Depth** | `[X]` | `[Y]` | `[-Z]` | `S4` guard clauses & dispatch maps |
| **Stateless Extractions / Dead Code Removed** | `0` | `[N]` | `+N` | `S2` extractions & forwarding-shell cleanup |
| **Automated Regression Pass Rate** | `[N/N]` | `[N/N]` | `100% lossless` | Full behavioral & error-semantics equivalence |
