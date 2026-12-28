# Phase 03: API & Exception Contract (`code.p03`)

```markdown
code.p03 checklist:
- [ ] 1. Define all new/changed public & cross-module signatures aligned with P01 (FR/EC) and P02
- [ ] 2. Declare preconditions, postconditions, and explicit exception contracts for every interface
- [ ] 3. Order a Bottom-Up acyclic DAG for P04/P05 task breakdown
- [ ] 4. Write artifact -> run @{task}("agents-workflow.plan_check") -> output status card & End Turn
```

## @{num}() Carrier & Core Guardrails

- **Carrier**: `P03_api_spec.md` (`@{path}("aw.template://P03_api_spec.tmpl.md")`) in split mode; `P{XX}-{YY}_auto.md` `§3` in continuous mode.
- **Signature-Only Invariant**: declare ONLY classes, DTOs, full type-hinted signatures, pre/post invariants, and exception contracts — **NEVER paste function implementation bodies**.
- **Explicit Exception Contracts**: declare exact error codes / custom exception classes and triggers; NEVER specify generic exceptions or silent-catch contracts.

## @{num}() Two-Section Authoring (`§1` & `§2`)

1. **`§1` Public Interfaces & Signatures**: list every new/modified class, function, DTO, or CLI interface with file path, visibility, full type signature (preserve read-only collection types: `Sequence[T]` / `tuple[T, ...]` / `IReadOnlyList<T>`), pre/postconditions, and `[P03:DR-XX]`.
2. **`§2` Errors, Exceptions & Bottom-Up Topology**: specify error codes/exceptions, triggers, and recovery behavior, followed by a strict Bottom-Up implementation order (`base types & constants -> pure logic & core components -> facade SDK / CLI`) with zero cycles.

@{slot}("CODE_P03_GUIDES")

## @{num}() Exit Checkpoint

After `@{task}("agents-workflow.plan_check")` passes, output ONLY this card and **End Turn**:

```markdown
### 🔌 code.p03 API & Exception Contract Persisted
- **Artifact**: `plans/{plan_name}/P03_api_spec.md` (Ledger: `plan.md`)
- **Summary**: Interfaces `[N]` / Key exceptions & `[P03:DR-XX]` / Bottom-Up order
- **Next Action**: Confirm API signatures and exception contracts — proceed to `code.p04` (Implementation Plan & Doc Impact)?
```
