# Lossless Refactoring Playbook & Quantitative Acceptance Table

Load on demand ONLY when approved @{skill}("code-audit") prescriptions execute in `aw.revision` / `code.full` / `aw.batch`. **SSOT for `S1-S6`, 20% divergence, DIM recursion guard, read-only collections, and the 3 no-split gates lives in `@{path}("aw.standard://CodeQualityStandards.md")` §1 & §3** — MUST read before editing.

## @{num}() `D1-D5` -> `S1-S6` Implementation Checklist

| Law | Smells | Mandatory Pre-Edit Invariants & Mode A/B Rules (`CodeQualityStandards.md §3`) |
| :---: | :---: | :--- |
| **`S1`** | `D1`, `D3` | Extract cohesive stages (~15–45 LOC); NEVER shred into 3–5 LOC nano-functions. |
| **`S2`** | `D1`, `D2` | **Zero 1-line forwarding shells** post-extraction; in `Mode A` (and 0-external-ref private helpers in `Mode B`), migrate `tests/` call sites in sync. |
| **`S3`** | `D3`, `D4` | Audit **20% divergence branch invariants** line by line and update `Dummy*`/`Mock*` test doubles in sync; for C# DIM / Java `default`, extract an interface `static` helper to prevent infinite virtual recursion. |
| **`S4`** | `D3` | Flatten nesting to `<= 3` levels with guard clauses; replace 3–4+ symmetric branches with a constant dispatch map. |
| **`S5`** | `D4`, `D5` | Encapsulate data clumps into named immutable structures; keep `IReadOnlyList`/`Sequence`/`tuple` (NEVER downgrade to single-pass iterators). |
| **`S6`** | `D1`, `D2` | Check the **3 no-split gates** first (shared-lock state machine / single-accumulator pipeline / self-fingerprinting or folder-as-Public-Namespace); `Mode A` deletes old aliases outright; `Mode B` keeps facade re-exports for public contracts ONLY. |

## @{num}() Before / After Quantitative Comparison Table

Attach to the closure report (`P07_walkthrough.md` or `revision_log.md`) after full regression passes:

| Metric | Before | After | Delta | Structural Summary |
| :--- | :---: | :---: | :---: | :--- |
| **Target File LOC** | `[X]` | `[Y]` | `[±Z%]` | Splits, boilerplate consolidation, dead-code removal |
| **Max Function LOC** | `[X]` | `[Y]` | `[-Z%]` | `S1` pipeline orchestration |
| **Max Nesting Depth** | `[X]` | `[Y]` | `[-Z]` | `S4` guard clauses & dispatch maps |
| **Stateless Extractions / Dead Code Removed** | `0` | `[N]` | `+N` | `S2` extractions & forwarding-shell cleanup |
| **Automated Regression Pass Rate** | `[N/N]` | `[N/N]` | `100% lossless` | Full behavioral & error-semantics equivalence |
