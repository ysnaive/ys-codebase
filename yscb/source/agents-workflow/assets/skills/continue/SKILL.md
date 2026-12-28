---
name: continue
description: 'Consume handoff.md or extract a recovery capsule to resume an existing plan. Trigger ONLY on explicit @{skill}("continue") or an explicit request to resume a plan.'
---

# Resume Plan & Restore Context (`continue`)

Resumes an unclosed plan (`ACTIVE`, `PAUSED`, `IDLE`, parent, or `sub_<NN>_<slug>`) in `@{path}("aw.plans://")` via burn-after-reading `handoff.md` or deterministic recovery capsules. Subsequent work follows @{skill}("plan") (for new plans/steps use @{skill}("plan"); for multi-step autonomous cruising, confirm the breakpoint first, then switch to @{skill}("auto") on instruction).

## @{num}() State Recovery Checklist

```markdown
continue checklist:
- [ ] 1. Run `@{task}("agents-workflow.plan_status")` to verify focus, then run `@{task}("agents-workflow.plan_resume", detail="usage")` (with `--model`)
- [ ] 2. If `@{locale}("agent_tool.run_command")` is unavailable (read-only sandbox), run the Fallback below to inspect `handoff.md` and `plan.md` frontier
- [ ] 3. Read the CLI-reported frontier `Guide:` / `Reference docs`, output the resume card, and proceed
```

- **Multi-Plan Focus Safety**: If multiple active plans exist without locked focus, **NEVER guess**—ask the developer. Use `@{task}("agents-workflow.plan_set_active", detail="usage")` to switch workspace focus; for parallel non-primary plans, **NEVER alter `active_plan`**—pass `-p <plan_rel>` on `plan resume` and every subsequent `plan` call. See `@{path}("skill://plan/references/handoff.md")` §3 for the dual-path resume contract.
- **Read-Only Sandbox Fallback (ONLY without `@{locale}("agent_tool.run_command")`)**: Read `handoff.md` if present (delete it once write access returns), then locate the `[/]` frontier in `plan.md` `## 1. Timeline` (follow `aw.sub-plan@<slug>#<NN>` into `sub_<NN>_<slug>/plan.md`).
- **Mandatory Pre-Edit Guide Read**: Before editing any frontier artifact, read the `Guide:` / `Reference docs` reported by `plan resume` / `plan check` and the matching node contract in @{skill}("plan").

## @{num}() Resume Card (NEVER Dump Historical Docs)

```markdown
### [CONTINUE] Plan Context Restored
- **Target Plan**: `<plan_rel>` (`plan.md`)
- **Current Frontier**: [restored `[/]` step & bound artifact]
- **Recovery Source**: [consumed & deleted `handoff.md` / deterministic recovery capsule]
- **Next Action**: [1 concrete immediate action (use @{skill}("pause") to freeze midway)]
```

## Common Gotchas

- **NEVER bypass `@{task}("agents-workflow.plan_resume")` by scanning the repo**: Handoff snapshots and recovery capsules already distill breakpoints, traps, and unchecked items.
- **NEVER edit frontier files before reading the frontier `Guide:`**: Reading the contract first avoids `@{task}("agents-workflow.plan_check")` failures.
- **NEVER hijack focus during explicit parallel sessions**: When multiple active plans lack focus or parallel sessions are declared, confirm the target plan and pass `-p <plan_rel>` instead of overwriting `active_plan`.
