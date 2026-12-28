---
name: pause
description: 'Freeze plan progress into a burn-after-reading handoff.md snapshot. Trigger ONLY on explicit @{skill}("pause") or an explicit request to pause and hand off.'
---

# Freeze Progress & Handoff Snapshot (`pause`)

Freezes context, unpersisted agreements, and restart steps into `handoff.md` before interrupting or switching sessions. Ledger rules follow @{skill}("plan"); 5-element contract and `PAUSED` gate rules live in `@{path}("skill://plan/references/handoff.md")`.

## Freeze Checklist

```markdown
pause checklist:
- [ ] 1. Lock target plan via `@{task}("agents-workflow.plan_current")` and `@{task}("agents-workflow.plan_status")` (ask developer if multiple active plans lack focus)
- [ ] 2. Run `@{task}("agents-workflow.plan_insert") aw.handoff --model "<Model>"`, write all 5 elements in `handoff.md` per `@{path}("skill://plan/references/handoff.md")` §2 (zero placeholders), and run `@{task}("agents-workflow.plan_check", detail="usage")` to park in `PAUSED`
- [ ] 3. Output the freeze card below and End Turn immediately
```

- **Multi-Plan Safety**: If `plan current` is `none` and multiple plans are active, **NEVER guess**—ask the developer. Use `@{task}("agents-workflow.plan_set_active", detail="usage")` to switch workspace focus; when pausing a non-primary plan in parallel, **NEVER alter `active_plan`**—pass `-p <plan_rel>` explicitly on `plan insert` and `plan check`.

## Freeze Card (Mandatory End Turn)

```markdown
### [PAUSE] Session Context Frozen
- **Handoff File**: `@{path}("aw.plans://")/<plan_rel>/handoff.md` (`PAUSED`)
- **Frozen Breakpoint**: [interrupted step & status]
- **Immediate Step 1 on Resume**: [exact first file or command]
- **Next Session**: Invoke @{skill}("continue") to burn-after-reading and resume
```

## Common Gotchas

- **NEVER rush half-baked unverified edits while pausing**: Freeze the clean state honestly instead of forcing unfinished changes.
- **NEVER skip `@{task}("agents-workflow.plan_check")` or write a vague handoff**: `handoff.md` deletes on resume; omitting unpersisted coordinates forces rediscovery, and residual placeholders block `@{task}("agents-workflow.plan_resume")`.
