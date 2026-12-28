---
name: how-to-config-yscb
description: Audit YSCB 2.0 module configs, URI spaces, host targets, and role boundaries, then apply confirmed fixes and compile/release. Trigger ONLY on explicit @{skill}("how-to-config-yscb") or an explicit request to configure YSCB.
---

# YSCB 2.0 Configuration Audit & Adaptive Setup (`how-to-config-yscb`)

End-to-end loop: read-only discovery -> proposal card confirmation -> confirmed config edits + compile/release gate -> clean-session handoff.

---

## @{num}() Core Principles

1. **Audit First, Write After Approval**: Steps 1–2 run ONLY read-only inspection and `[SAFE]` CLI—**NEVER edit config files** before developer approval.
2. **All-Green Short-Circuit**: If all checks, targets, role boundaries, and modules are `🟢 [OK]`, output a compact all-green card and End Turn immediately.
3. **First-Party Trinity Alignment**: One root scan aligns `project_role.md`, domain snippets, and semantic search spaces together to prevent drift.
4. **Two-Tier Config Split**: Team-shared rules/paths/`contribute.json` go to `config://<mod>/config.project.json` and `config://agents-workflow/contribute.json`; personal `release_targets` and local overrides go via `@{task}("agents-workflow.target_set")` / `@{task}("core.config.set") ... --local` (NEVER hand-edit `config.local/`); verify `.gitignore` covers `config.local/`, `storage.local/`, `*.local.json`.
5. **Zero Startup Pollution**: Keep cross-module diagnostics strictly here—never bloat daily @{skill}("context-init").

---

## @{num}() 4-Step Interactive Setup Loop

```markdown
how-to-config-yscb checklist:
- [ ] 1. Run base [SAFE] probes, inspect root layout & .gitignore, and run module diagnostics
- [ ] 2. Branch (all-green short-circuit vs. diagnostic + draft proposal card) and End Turn
- [ ] 3. On approval, write project configs & Layer-1 snippets, then run @{task}("agents-workflow.compile_cmd") -> @{task}("agents-workflow.release_cmd")
- [ ] 4. Output completion card and advise a fresh session
```

### Step 1: Discovery & Diagnostics

1. **Run `[SAFE]` Probes** (`@{locale}("agent_tool.run_command")`):
   - `@{task}("core.status")` | `@{task}("core.config.list")` | `@{task}("core.uri.check")`
   - `@{task}("agents-workflow.target_list")` | `@{task}("agents-workflow.list_cmd") slots` | `@{task}("agents-workflow.list_cmd") skills`
2. **Inspect Root Layout & `.gitignore`**: Separate first-party dirs (source/tests/docs) from runtime black boxes; check `.gitignore` for `config.local/`, `storage.local/`, `*.local.json`.
3. **Inspect `agents-workflow` Config**: Verify `paths.{plans,archived,roadmap}`, `skill_prefix`/`skill_postfix`, and `release_targets`. Read `config://agents-workflow/contribute.json` via `@{locale}("agent_tool.view_file")` ONLY if present to verify `PROJECT_ROLE_AND_BOUNDARIES` (absence is normal `🟡 [Unconfigured]`).
4. **Module Config Diagnostics**:

@{slot}("HOW_TO_CONFIG_MODULES")

### Step 2: Proposal Card (Mandatory End Turn)

- **All `🟢 [OK]`**: Output compact all-green summary, ask if any tweaks are wanted, and End Turn.
- **Any `🟡 [Unconfigured]` / `🔴 [Error]`**: Read [config-draft-templates.md](./references/config-draft-templates.md), present the health table (with target tier) and first-party draft, request approval, and **End Turn**.

### Step 3: Apply Fixes & 2-Step Gate

After approval, edit project-tier configs and Layer-1 snippets via `@{locale}("agent_tool.file_edit")` (apply local-tier settings via `@{task}("agents-workflow.target_set")` / `@{task}("core.config.set") ... --local`), then run in order:
1. `@{task}("agents-workflow.compile_cmd")` — require **all 9 static gates 0 Error / 0 Warning** (fix errors before releasing).
2. `@{task}("agents-workflow.release_cmd")` — project to active `release_targets` (adjust first via `@{task}("agents-workflow.target_set")` / `@{task}("agents-workflow.target_add")` if needed).

### Step 4: Clean-Session Handoff Card

```markdown
### Project Configuration Aligned & Released
- **Updated Files**: [written config & snippet paths]
- **Gate Check**: `@{task}("agents-workflow.compile_cmd")` [PASS] / `@{task}("agents-workflow.release_cmd")` [PASS]
- **Next Step**: Open a **fresh conversation** and run @{skill}("context-init") or @{skill}("plan") without diagnostic noise.
```

## Common Gotchas

- **NEVER hardcode `.agents/` or `.claude/` in `project_role.md`**: Derive active host paths dynamically from `@{task}("agents-workflow.target_list")`.
- **NEVER skip compile/release after editing `contribute.json` or snippets, and NEVER re-read all Layer-2 outputs**: Passing `compile` then `release` verifies and activates everything cleanly.
