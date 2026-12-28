---
name: context-init
description: 'Load core standards, CLI gates, and active plan outlines to warm-start a session. Trigger ONLY on explicit @{skill}("context-init") or an explicit request to initialize context.'
---

# Project Context Warm-Start (`context-init`)

Loads core discipline, workspace boundaries, CLI gates, and active plan outlines at minimal token cost (**outline-only; NEVER deep-read plan details**).

## Warm-Start Checklist

```markdown
context-init checklist:
- [ ] 1. Read host entry standards (`AGENTS.md` / `CLAUDE.md`) or `@{path}("aw.standard://AgentsStandards.md")` via `@{locale}("agent_tool.view_file")` ONLY if not already preloaded in system context
- [ ] 2. Review @{skill}("manual-yscb-cli") 4-tier gates (and skim optional project overview if present)
- [ ] 3. Run `@{task}("core.doctor")` and `@{task}("agents-workflow.plan_status")` (optionally `@{task}("core.list")` for exact versions)
- [ ] 4. Output the warm-start status card below and End Turn immediately
```

### Step Rules & Anti-Bloat Red Lines

- **Standards & Optional Overview**: Confirm role/first-party boundaries, core principles, and skill routing from preloaded system context (read the host entry file or `@{path}("aw.standard://AgentsStandards.md")` ONLY if not already preloaded), plus @{skill}("manual-yscb-cli") (`[SAFE]`/`[CONDITIONAL]`/`[GATED]`/`[CRITICAL]`).@{if.begin}(module="knowledge-db") If `@{path}("kdb.docs://")/_project/` has overview docs (`OVERVIEW.md`, `STANDARDS.md`, `ARCHITECTURE.md`), skim ONLY the top positioning summary (skip silently if absent).@{if.end}()
- **Health & Plan Outlines**: Run `@{task}("core.doctor")` and `@{task}("agents-workflow.plan_status")` via `@{locale}("agent_tool.run_command")` (use `python3` if `python` is unavailable). If `@{task}("core.doctor")` / `@{task}("core.status")` reports Daemon offline (on-demand CLI ready), no daemon start is needed—all module commands run directly.
- **Read-Only Fallback**: ONLY if terminal execution or the entry script is unavailable, list `@{path}("aw.plans://")` subdirs read-only. NEVER assume the CLI is missing just because bare `yscb` is not on `PATH`.
- **[!] Anti-Bloat Red Line**: **NEVER read any `plan.md` body, phase specs, or `handoff.md`** during warm-start—defer those to @{skill}("continue").

@{slot}("WORKFLOW_CONTEXTINIT")

### Warm-Start Status Card (Mandatory End Turn)

NEVER dump standards prose; output ONLY this card and End Turn:

```markdown
### Project Context Initialized
- **Core Discipline**: Zero speculation / SSOT throttling / conditional skill routing / 4-tier CLI gates loaded
- **Workspace Health**: [summary & fix items from `@{task}("core.doctor")`]
- **Active Plans Outline**: [active plan names & frontier states / No active plans]
- **Ready**: What would you like to work on? (Resume: @{skill}("continue") | Plan: @{skill}("plan") | Coach: @{skill}("how-to-yscb") | Config: @{skill}("how-to-config-yscb"))
```

## Common Gotchas

- **NEVER deep-read plan files or preload other skills' `references/` during warm-start**: Keep context clean and load references strictly on demand.
- **NEVER fail on missing optional files**: Missing `_project/` docs or empty `@{path}("aw.plans://")` is normal—note cleanly in the card.
