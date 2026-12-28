# Phase 01: Requirements Specification (`code.p01`)

```markdown
code.p01 checklist:
- [ ] 1. Read finalized discuss_*.md and P01_requirements_spec.tmpl.md
- [ ] 2. Translate confirmed DR-XX 1:1 into FR-XX / EC-XX / NFR-XX with objective acceptance criteria
- [ ] 3. Stop and ask on any ambiguity (NEVER speculate or bundle extra scope)
- [ ] 4. Write artifact -> run @{task}("agents-workflow.plan_check") -> output status card & End Turn
```

## @{num}() Carrier & Gate Contract

- **Carrier**: `P01_requirements_spec.md` (`@{path}("aw.template://P01_requirements_spec.tmpl.md")`) in split mode; `P{XX}-{YY}_auto.md` `§1` in @{skill}("auto") mode (**NEVER co-locate split and merged carriers for the same phase** -> `[CONFLICT]`).
- **Hard Gate (`gate_p01`)**: MUST declare >= 1 active `FR-XX`, `EC-XX`, or `NFR-XX` ID (`ID_MATRIX`) with zero unresolved placeholders or non-portable absolute paths.

## @{num}() Requirement Categories & Traceability Root

- **1:1 Translation & Zero Scope Creep**: translate ONLY approved upstream decisions; NEVER sneak in extensions or violate `Explicitly Excluded`.

| Category | ID Format | Objective Standard |
| :--- | :--- | :--- |
| **Functional (FR)** | `FR-{XX}` | Verifiable acceptance criteria; zero vague adjectives. |
| **Edge Case (EC)** | `EC-{XX}` | Null/empty, bounds, missing paths, timeouts, malformed input, concurrency defenses. |
| **Non-Functional (NFR)** | `NFR-{XX}` | Measurable thresholds (latency, memory, cross-platform, security/isolation). |

- **Traceability Lock (`DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT`)**: every active `FR/EC/NFR` flows through `code.p02`–`code.p06`; dropping any active ID fails downstream gates.
- **Phase Decisions (`[P01:DR-XX]`)**: record fine-grained translation trade-offs inline or in `plan.md`.

@{slot}("CODE_P01_GUIDES")

## @{num}() Exit Checkpoint

After `@{task}("agents-workflow.plan_check")` passes, NEVER dump the file in chat — output ONLY this card and **End Turn**:

```markdown
### 📋 code.p01 Requirements Spec Persisted
- **Artifact**: `plans/{plan_name}/P01_requirements_spec.md` (Ledger: `plan.md`)
- **Summary**: FR `[N]`, EC `[N]`, NFR `[N]` (Decisions: `[P01:DR-XX]`)
- **Next Action**: Confirm requirements and boundaries — proceed to `code.p02` (Architecture Design)?
```
