# Batch Final Acceptance & Deferred Issues Disposition (`aw.batch-review`)

Defines sub-plan aggregation, deferred-issue disposition, and final sign-off for `aw.batch`'s end anchor `aw.batch-review`. Ledger operations follow @{skill}("plan").

## @{num}() Carrier, Preconditions & Checklist

- **Carrier**: `batch_summary.md` in the parent plan dir (template `@{path}("aw.template://batch_summary.tmpl.md")`), paired with optional `deferred_issues.md`.
- **Gate Preconditions**: `plan.md` MUST have **>= 1 completed `aw.sub-plan`** before `aw.batch-review`. If `deferred_issues.md` has non-empty `DI-XX` entries, §2 MUST disposition every `DI-XX` ID or the gate fails.

```markdown
aw.batch-review checklist:
- [ ] 1. Confirm all `aw.sub-plan` steps are finished (`CLOSED` or authorized `SKIPPED`), and run cross-sub-plan global verification
- [ ] 2. Write `batch_summary.md` from `@{path}("aw.template://batch_summary.tmpl.md")` (§1 deliverables, §3 overall summary)
- [ ] 3. Check parent `deferred_issues.md`: disposition every `DI-XX` in §2 (follow-up fix / log TODO / roadmap / keep as-is), or state "No deferred issues"
- [ ] 4. Keep §4 `- [ ]` unchecked, run `@{task}("agents-workflow.plan_check")` to verify `[WAITING_APPROVAL]`, present §3 card, and End Turn
```

## @{num}() Disposition & Follow-Up

- **Explicit Per-Item Presentation**: Include source sub-plan, empirical facts, impact, and concrete options for every `DI-XX`—never gloss over or silently drop entries.
- **After Sign-Off**:
  - For immediate fixes, append a revision or sub-plan via `@{task}("agents-workflow.plan_add")`, or log to @{skill}("todo") / @{skill}("roadmap").
  - Once accepted, check `batch_summary.md` §4 `- [x]` and run `@{task}("agents-workflow.plan_check")` to reach `IDLE`; append `aw.close` on developer instruction.

## @{num}() Batch Acceptance Card (Mandatory End Turn)

```markdown
### [BATCH-REVIEW] aw.batch-review Final Acceptance Awaiting Sign-Off
- **Artifacts**: `batch_summary.md`, `plan.md` (+ optional `deferred_issues.md`)
- **Sub-Plans**: [X / N completed + global verification results]
- **Deferred Issues**: [No deferred issues, or DI-01..NN list with recommended dispositions]
- **Confirmation Needed**: Confirm deliverables and deferred-issue dispositions? Upon approval I will check off acceptance and prepare closure.
```
