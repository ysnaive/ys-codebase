# Code Quality, Five-Dimension Diagnostics & Lossless Refactoring Standards

Defines the 4 anti-overengineering guardrails, `D1-D5` quality criteria, and `S1-S6` lossless refactoring laws enforced across all software delivery and refactoring.

---

## @{num}() [!] Four Anti-Overengineering Guardrails

1. **100% Behavioral & Error-Semantics Equivalence**: NEVER sneak unauthorized behavior changes into refactors or incremental edits; NEVER downgrade an explicit exception or error code into silently returning `null`/`None`/`false`. All boundary I/O MUST remain identical.
2. **No Pattern Mania**: without genuine polymorphism or lifecycle extension needs, NEVER wrap simple logic in Abstract Factories, empty interfaces, or single-implementation proxies; use native pure functions, guard clauses, and dispatch maps.
3. **No Nano-Functions or LOC-Driven Splits**:
   - **Extraction (`SLAP` / `DRY`)**: extract helpers ONLY for cohesive stages (~15–45 LOC) or real structural duplication; NEVER shred into 3–5 LOC nano-functions or 1-line forwarding wrappers.
   - **File Splits (`S6` / `CCP` / `SRP`)**: split files ONLY to separate orthogonal change axes. **LOC is ONLY an exploration cue, NEVER grounds for splitting** — NEVER force-split a shared-lock state machine or single-accumulator linear pipeline (`0` `P0` / `0` `S6` is healthy).
4. **Self-Documenting Code & Zero Ticket/Audit Comments**:
   - Replace divider comments (`# Step 1: ...`) with named stage functions; delete stale comments and dead code immediately.
   - **[!] Zero Ticket/Audit ID Invariant**: **NEVER leave tracking IDs (`FR-XX`, `EC-XX`, `DR-XX`, `[P01:DR-01]`, `D1-D5`, `S1-S6`, `F-01`, `M-05`, `REV-XX`) or historical notes ("removed legacy X") in production comments, docstrings, or `///` XML docs**. Keep ONLY "Why" invariants, trade-offs, gotchas, and Public API contracts.

---

## @{num}() Five-Dimension Quality Criteria (`D1-D5`)

| ID | Dimension | Daily Coding & Review Gates | Laws |
| :---: | :--- | :--- | :---: |
| **`D1`** | **Cohesion & Abstraction** | • **SRP/CCP**: NEVER mix orthogonal change axes in one file/class (e.g., models + I/O parsing + UI).<br>• **SLAP**: public entrypoints orchestrate cleanly without inline regex, bit-twiddling, or raw I/O.<br>• **Stateful vs. Stateless**: extract pure logic (no `self`/`this` state access) into stateless functions; NEVER scatter unencapsulated private cache fields across `partial class` files. | `S1`, `S2`, `S5`, `S6` |
| **`D2`** | **Coupling & Topology** | • **ADP**: maintain a strict unidirectional DAG; eliminate circular and in-method deferred imports.<br>• **Zero Forwarding Shells & Dead Code**: NEVER leave 1-line shells after extraction; delete dead code ONLY after `callers` + full-text dual check confirms 0 refs (ruling out POCOs, generics `<T>`, virtual dispatch, `[InternalsVisibleTo]`, Source Generators/reflection). | `S2`, `S6` |
| **`D3`** | **Control Flow & Complexity** | • **Nesting Cap (`<= 3` levels)**: flatten Arrow Anti-patterns with early-return guard clauses.<br>• **DRY Skeletons**: unify repeated "pre-check -> acquire -> translate error -> cleanup" patterns into shared wrappers. | `S1`, `S3`, `S4` |
| **`D4`** | **Contracts & Resources** | • **Typed Contracts**: forbid > 5–6 loose positional params or untyped raw dicts (`dict`/`Map`/`any`) passing core state.<br>• **RAII / Transparent Errors**: NEVER swallow errors in bare `except`/`catch`; wrap handles, temp dirs, locks, and pipes in `with`/`using`/`defer`/`try...finally`. | `S3`, `S5` |
| **`D5`** | **Architectural Idioms** | • **Core Abstractions**: MUST use project VFS/URI, logging, and config proxies.<br>• **Constants & Layering**: hoist magic literals; lower-layer core modules NEVER depend upward on optional business modules. | `S5`, `S6` |

---

## @{num}() Six Lossless Refactoring Laws (`S1-S6`)

1. **`S1` Stage Decomposition**: break multi-stage methods (> ~60–80 LOC) into 3–5 linear domain-stage helpers (`_validate` -> `_prepare` -> `_execute` -> `_commit`) so the public entrypoint reads as a clean pipeline.
2. **`S2` Stateless Extraction**: move methods reading/writing no instance state (or only 1–2 config constants) to module-level pure functions. **[!] Zero Forwarding Shells**: NEVER leave `_fn = staticmethod(_fn)` or 1-line `return _fn(...)` wrappers; update intra-module and `tests/` call sites in sync.
3. **`S3` Isomorphic Aggregation**: extract shared control-flow/resource wrappers. **[!] 20% Divergence & DIM Guard**: audit divergent branch invariants (thresholds, cache flags, diagnostic order, partial vs. full overwrite) line by line and preserve 100%; update `Dummy*`/`Mock*` test doubles when removing compat branches (e.g., `hasattr`). For C# DIM / Java `default`, NEVER write `((IInterface)this).Method(...)` (infinite virtual recursion); extract an interface `static` helper.
4. **`S4` Guard Clauses & Dispatch Maps**: invert preconditions at function top to keep main flow at indent level 1; replace 3–4+ symmetric branches with a constant dispatch map.
5. **`S5` Data Clumps & Read-Only Collections**: wrap recurring param groups or cross-stage dicts into named immutable types (`dataclass`/`NamedTuple`/`struct`/`record`). **[!] Preserve Collection Capabilities**: expose read-only lists as `IReadOnlyList<T>`/`IReadOnlyCollection<T>`/`Sequence[T]`/`tuple[T, ...]` (preserving length & indexing); NEVER downgrade to single-pass `IEnumerable<T>`/`Iterator[T]`.
6. **`S6` Orthogonal Splits & Three No-Split Gates**: split ONLY across orthogonal change axes; for C# `partial class` sharing > 5–7 private fields, pair with `S5` state struct.
   - **[!] Three No-Split Gates (NEVER Split Across Modules)**: (1) state machines sharing one transaction/process lock and in-memory state tables; (2) linear rule pipelines sharing one Context and `Report` accumulator; (3) `__file__` self-fingerprinting files or strict "folder = Public Namespace" layouts (requires `Mode A` impact check).
   - **Compat Entrypoints**: `Mode A` deletes old forwarding files outright and updates all callers; `Mode B` keeps facade re-exports for public contracts ONLY — pure internal utilities dual-verified (`callers` + full-text) to have **0 external cross-module refs** collapse directly.
