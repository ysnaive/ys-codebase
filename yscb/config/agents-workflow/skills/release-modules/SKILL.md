---
name: release-modules
description: Record dependency-DAG changesets for @build modules, run official packaging/release, and switch local installs to official versions. Trigger ONLY on explicit /release-modules invocation; NEVER auto-trigger.
---

# Project Module Batch Release Workflow (`release-modules`)

> [!CAUTION]
> **B-Strict Gate: NEVER auto-trigger. Run ONLY on explicit `/release-modules`. Routine dev MUST stay on `@build` hot-deploy (see @{skill}("manual-yscb-dev")).**

Track B release workflow: scans root `yscb.config.json` for `@build` (`.build`) modules, folds versions in dependency DAG order via declarative changesets, publishes official packages to `yscb/release/`, and switches local installs to official versions. Follow @{skill}("manual-yscb-cli") for terminal and `[GATED]` rules.

```markdown
/release-modules 5-Step Checklist:
- [ ] Step 1: Scan yscb.config.json for .build / @build modules and run dev change list
- [ ] Step 2: Confirm bump level (--revision/--patch/--minor/--major), urgency, and summary for modules missing changesets, then run dev change add
- [ ] Step 3: Run dev release-check and dev release --all --dry-run, present Preview Confirmation Card, and End Turn for authorization
- [ ] Step 4: After approval, run [GATED] dev release --all [--sync-launcher] with --approve=<token> and install <mods> --force
- [ ] Step 5: If skill-contributing modules were released, run aw compile && aw release --force and report results
```

---

## Execution Steps

### Step @{num}("step"): Scan `@build` Modules & Pending Changesets

1. Filter `installed_modules` in root `yscb.config.json` for versions containing `.build` or `@build`; if none, report nothing to release and exit.
2. Run `@{task}("dev.change.list")` to inspect pending `.changes/*.json` fragments.

### Step @{num}("step"): Add Declarative Changesets (`dev change add`)

1. Apply any bump levels passed with `/release-modules` (e.g., `/release-modules core:patch dev:minor`); default to `--revision` for `@build` modules lacking both a specified level and `.changes/` fragments.
2. For each module missing a changeset, run:
   ```bash
   @{task}("dev.change.add") <mod> --<revision|patch|minor|major> --urgency=<optional|recommended|critical> -m "<one-line release summary>"
   ```

### Step @{num}("step"): Preflight & Dry-Run Preview (Authorization Gate)

Run read-only precheck and dry-run (pre-allowed by `gated_allow_rules`, no `--approve` needed):
```bash
@{task}("dev.release_check") && @{task}("dev.release") --all --dry-run
```
Present a **Preview Confirmation Card** (modules, before/after versions, whether `--sync-launcher` is needed) and **End Turn to await explicit approval**.

### Step @{num}("step"): Execute `[GATED]` Release & Official Switch

After explicit approval in the current turn, execute using the two-step single-use `--approve=<token>`:
1. Fold, package, and update `yscb/release/<mod>/index.json`:
   ```bash
   @{task}("dev.release") --all [--sync-launcher]
   ```
2. Switch local installs from `@build` to official versions:
   ```bash
   @{task}("core.install") <mod1> <mod2> ... --force
   ```

### Step @{num}("step"): Projection Sync & Report

1. If `agents-workflow`, `agents-workflow-coding`, `dev`, `ast`, or `knowledge-db` was released, run `@{task}("agents-workflow.compile_cmd") && @{task}("agents-workflow.release_cmd") --force`.
2. Output a concise release table (module, prior `@build`, official version, status) and remind the developer to commit only `manifest.json`, `yscb/release/<mod>/index.json`, and `yscb.config.json` (`.zip` files are `.gitignore`-excluded).

---

## Common Gotchas

- **NEVER hand-edit `manifest.json` `version`**: Protected by `/readonly` lock; fold versions solely via `dev change add` + `dev release`.
- **NEVER use `update` to replace `@build`**: `update` preserves local `@build` versions; MUST use `install <mod> --force`.
- **NEVER self-sign `[GATED]` tokens**: When first prompted for `--approve=<token>`, stop and ask the developer — never self-approve in an unauthorized turn.
