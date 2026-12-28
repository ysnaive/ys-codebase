# Scope Matrix, Mode A/B Verification & Delegation (`code-audit`)

## @{num}() Inclusive Scope Matrix (`Project ⊃ Module ⊃ File`)

Broader scopes MUST include all micro diagnostics of narrower scopes — NEVER inspect only high-level wiring while missing single-file rot:

| Scope | Micro (File/Class — Mandatory) | Meso (Module/Subsystem) | Macro (Cross-Module/Project) |
| :--- | :--- | :--- | :--- |
| **`File`** | Run `D1-D5` per file (`S1` stages, `S2` stateless methods, `S3` duplicated skeletons, `S4` nesting, `S5` data clumps, `S6` orthogonal axes). | Check inbound callers & lexical refs to public symbols. | N/A |
| **`Module`** | **Full #1 `S1-S6` micro scan across all module files**. | Intra-module cycles (`D2`), dead code, cross-file boilerplate/DTOs (`S3`/`S5`), submodule splits (`S6`), public entry convergence. | External-module & test inbound callers. |
| **`Project`** | **Full #1 deep `S1-S6` scan of core files per module**. | **Full #2 intra-module coupling & entry governance**. | Cross-module boundary violations (`D5`), cross-module dead code, duplicated utilities, prioritized hotspot matrix. |

## @{num}() Mode A / Mode B Verification Rules

Lifecycle mode is locked 100% by the developer in Step 1 — NEVER guess:
- **`Mode A` (Convergence / Breaking Cleanup Allowed)**: locate compat aliases, forwarding shells, obsolete branches, and redundant base classes; gather all callers across production, examples, and `tests/` via @{skill}("manual-ast") (`@{task}("ast.callers")` / `@{task}("ast.refs")`) + `@{task}("ast.grep")` (native single-file grep only for unindexed files) into "Callers to Update in Sync"; update callers in one pass and delete legacy entrypoints.
- **`Mode B` (Maintenance / Strict Backward Compat — 2 Tiers)**:
  1. **Tier 1 (Public Contracts & Cross-Module Entrypoints -> Facade Protection)**: keep signature- and exception-compatible facade re-exports for exports in `__all__`, primary facades, public headers, plugin registries, or symbols with cross-module inbound refs.
  2. **Tier 2 (Pure Internal Utilities -> Direct Convergence)**: symbols NOT exported/registered AND dual-verified (call graph + full-text) to have 0 external cross-module refs collapse directly like `Mode A` with **zero forwarding shells**.

## @{num}() Dead-Code Dual Verification Gate (`Call-Graph + Lexical`)

`@{task}("ast.query_nodes") --orphans-only` or `callers == 0` **NEVER proves 0 references**. Before flagging any symbol for `D2` deletion, dual-verify across production and `tests/` with `@{task}("ast.refs")` / `@{task}("ast.callers")` + `@{task}("ast.grep")` (native single-file grep only for unindexed files) to rule out:
1. **Pure Data Types** (`class`/`struct`/`enum`/`interface`/POCO/DTO) used in field types, annotations, or generic `<T>` args.
2. **Polymorphic / Template Dispatch**: `virtual`/`override` methods called via base pointers or interfaces.
3. **Static/Internal Fields & Test Probes**: cross-file constants or `[InternalsVisibleTo]` test hooks.
4. **Reflection & Codegen**: `[Attribute]` / `@Decorator`, serialization contracts, or Source Generators.
5. **Declarative Config / Registries**: JSON/YAML manifests, entrypoint strings, or plugin declarations.
@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)

## @{num}() Read-Only Multi-Track Delegation & Return Contracts

| Scope | Track Options | Execution (100% Read-Only; Zero Edits) |
| :--- | :--- | :--- |
| **`File`** | **`[Track 1] Inline`** | Main agent runs `D1-D5` and falsification via ranged reads `@{locale}("agent_tool.file_read_range")`; zero subagent overhead. |
| **`Module`** | **`[Track 2A] Inline` / `[Track 2B] Blind Subagent`** | `2A` minimizes tokens; `2B` delegates read-only scan & adversarial check per @{skill}("blind-subagent") and `@{path}("aw.standard://BlindSubagentStandards.md")`. |
| **`Project`** | **`[Track 3A] Sequential` / `[Track 3B] N-Way Parallel`** | `3A` inventories inline; `3B` dispatches <= 3–4 parallel read-only blind subagents/wave by module shard; main agent synthesizes (edits wait for signed-off `aw.batch`/`code.full`). |

For `Track 2B` / `3B`, obey `@{path}("aw.standard://BlindSubagentStandards.md")` (max 3–4 parallel/wave; zero anchoring — forbid reading `plans/`):
- **`Mode I` (Single-Report Sharded Scan — Default)**: subagent returns a `<=400`-token summary (contracts, `S1/S2` candidates, `D1-D5` coordinates, test commands); main agent merges into `R{NN}_code-audit.md`.
- **`Mode II` (External `aw.batch` Sub-Plan Audit ONLY)**: ONLY inside an approved `aw.batch` container may subagents write `sub_XX/R{NN}_code-audit.md` directly and return a `<50`-token receipt (e.g., `sub_01 R01 written | P0:1 P1:4 P2:2`).
- **Adversarial Falsification**: dispatch a Devil's Advocate (Archetype 3) on high-risk `P0` splits, `D2` deletions, or `S3` merges to challenge polymorphic dispatch and 20% divergence invariants.
@{if.end}()
