# Single-Step Fast Iteration & Controlled Revision (`aw.revision`)

Defines roles, upgrade breaker, multi-round convergence, and pass gate for `aw.revision`. Scheduling follows @{skill}("plan").

## @{num}() Carrier, Three Roles & Upgrade Breaker

- **Carrier**: `revision_log.md` (template `@{path}("aw.template://revision_log.tmpl.md")`). `@{task}("agents-workflow.plan_new")` / `@{task}("agents-workflow.plan_add")` / `@{task}("agents-workflow.plan_insert")` with `aw.revision[@<topic>]` auto-assigns monotonic `#01`/`#02` (`aw.revision[@<topic>]#<NN>`) and appends `### [REV-<NN>]`.
- **Three Roles**:
  1. **Standalone Quick Fix**: `@{task}("agents-workflow.plan_new") <slug> -s aw.revision[@<topic>]` for well-scoped edits, copy polish, or config tweaks.
  2. **Controlled Mid-Research Experiment**: During `aw.research`, isolate small approved workspace experiments exceeding `poc/` via `@{task}("agents-workflow.plan_insert") aw.revision@<exp>`—never edit production assets silently.
  3. **Post-Delivery Polish**: Append to an unarchived plan (`IDLE` or pre-acceptance) via `@{task}("agents-workflow.plan_add") aw.revision[@<topic>]` to preserve audit history.
- **Upgrade Circuit Breaker**: If edits outgrow single-step scope, touch core architecture/cross-module deps, or break external contracts, **halt immediately** and escalate to @{skill}("discuss"). After sign-off, if superseding an active unpassed `aw.revision`, clear it via authorized `@{task}("agents-workflow.plan_override") --skip` before running `@{task}("agents-workflow.plan_add") <formal-workflow>` (open a new plan or `aw.sub-plan@<slug>` if the target workflow uses an incompatible `revision_log.md` format or is an independent topic, avoiding `ANTI_TAMPER` conflicts).

@{slot}("WORKFLOW_REVISION_GUIDES")

## @{num}() Multi-Round Convergence & Subsequent Revisions

- **In-Place Convergence**: When iterating multiple rounds on the same `[REV-0N]`, **update that section in place with the final summary** instead of keeping a noisy play-by-play.
- **Subsequent Rounds**: Start a new round via `@{task}("agents-workflow.plan_add") aw.revision[@<topic>]`—NEVER edit passed historical sections (triggers `ANTI_TAMPER` rollback).

## @{num}() Pass Gate

1. Apply edits and fill every field under `### [REV-0N]` (Modified Files, Change Summary, Verification)—**zero blank fields or placeholders**.
2. After verification, check `- [x]` in that section and run `@{task}("agents-workflow.plan_check")`.

## @{num}() Completion Card (Mandatory End Turn)

```markdown
### [REV] aw.revision Complete
- **Artifacts**: `revision_log.md`, `plan.md`
- **Summary**: [[REV-0N] 1–2 lines on changes & verification]
- **Modified Files**: [key paths]
- **Confirmation Needed**: `@{task}("agents-workflow.plan_check")` passed. Append another step, or add `aw.close` to close (archiving requires explicit `plan archive` approval)?
```
