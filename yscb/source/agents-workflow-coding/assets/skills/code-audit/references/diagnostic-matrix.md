# Five-Dimension Static Diagnostic Matrix & Severity Criteria

3-tier severity criteria and `D1-D5` diagnostic matrix for @{skill}("code-audit") (`R{NN}_code-audit.md`), aligned with `@{path}("aw.standard://CodeQualityStandards.md")`.

## @{num}() Severity Criteria & Zero-Prescription Stop-Loss Gate

- **`P0` (Critical Defects / Mixed Orthogonal Axes / Resource Hazards)**: circular dependencies, cross-module mutation of private state, silent error swallowing, leaked resources (handles/locks/subprocess pipes on error or timeout), contract violations, bypassing core path/security abstractions, or **one file mixing orthogonal change axes (violating CCP/SRP, e.g., protocol parsing + state machine + UI)**.
  - **Orthogonality Over LOC**: LOC is ONLY an exploration cue — NEVER grounds for `P0` or `S6`. A cohesive shared-lock state machine or single-accumulator linear pipeline is NOT `D1/P0`; NEVER force-split it.
- **`P1` (Structural Coupling / Maintainability)**: SLAP violations (orchestrators mixing low-level detail), fake instance methods or residual 1-line `S2` forwarding shells, duplicated control-flow skeletons, nesting > 3 levels, long parameter lists / untyped dict state passing (including private cache fields scattered across `partial class` parts), or dual-verified 0-ref dead code.
- **`P2` (Local Polish)**: magic constants, divider comments replaceable by named stages, ticket/audit ID comments, redundant temps, or stale comment blocks.

> [!IMPORTANT]
> **Convergence Stop-Loss Gate (`P0 = 0` & `P1 = 0`)**: If the target yields **`P0 = 0` and `P1 = 0`** (at most minor `P2`), mark all dimensions `Pass` and recommend closing as-is in `§3`. NEVER invent splits or abstractions to avoid an empty list.

## @{num}() `D1-D5` Probes & Refactoring Index (Full Specs: `@{path}("aw.standard://CodeQualityStandards.md")` §2)

| Dim | Core Audit Focus | AST / Static Probes | Laws |
| :---: | :--- | :--- | :---: |
| **`D1`** | Mixed orthogonal axes (SRP/CCP), SLAP, fake instance methods, scattered `partial` private fields | `@{task}("ast.query_nodes") --min-lines`, `@{task}("ast.outline") [-m]` | `S1`, `S2`, `S5`, `S6` |
| **`D2`** | Circular deps (ADP), `S2`/`S6` 1-line shells, `Mode A` compat aliases, 0-ref dead code | `@{task}("ast.query_nodes") --orphans-only` + @{skill}("manual-ast") `@{task}("ast.refs")` + `@{task}("ast.grep")` dual check (native single-file grep only for unindexed files; apply exclusions in `exploration-and-delegation.md` §3) | `S2`, `S6` |
| **`D3`** | Nesting `<= 3` levels, long procedures, cross-method duplicated skeletons | `@{task}("ast.outline")` + `@{task}("ast.slice_parts")` | `S1`, `S3`, `S4` |
| **`D4`** | > 5–6 loose params / raw dict state, error swallowing, lock/handle/subprocess leaks | `@{task}("ast.slice_parts") -p signature` + direct read of error/resource paths | `S3`, `S5` |
| **`D5`** | Bypassing infrastructure abstractions, magic constants, ticket-ID comments, reverse core deps | `@{task}("ast.grep")` scan for ticket/audit ID comments + project-injected audit standards (if present in SKILL.md) | `S5`, `S6` |

## @{num}() `R{NN}_code-audit.md` Structure (`aw.research@code-audit`)

Uses the 3-section free-body template (`@{path}("aw.template://RXX_research_report.tmpl.md")`):
- **`§1 Background & Objectives`**: locked scope (`File`/`Module`/`Project`), `Mode A/B`, shard list, and `P0/P1/P2` criteria.
- **`§2 Core Analysis & Evaluation`**: tiered `D1-D5` table (`File:Line | Dim | P0/P1/P2 | Smell | S1-S6 Law`), public contract boundary list, dual-verified `D2` dead-code / 0-external-ref internal utility list, lossless `S1-S6` prescriptions, and false-positive falsification / caller blast-radius findings.
- **`§3 Conclusion & Next Steps`**: `P0/P1/P2` totals and delivery track recommendation (`aw.revision` / `code.full` / `aw.batch` / `aw.close`, or @{skill}("todo") / @{skill}("roadmap"); recommend closing as-is when `P0=0, P1=0`), keeping `- [ ]` unchecked for sign-off.
