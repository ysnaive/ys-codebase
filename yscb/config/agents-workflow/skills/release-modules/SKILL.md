---
name: release-modules
description: 'Explicit @{skill}("release-modules") ONLY (NEVER auto-trigger): bump, dogfood official local releases, and hand off CI publish to dl.ysnaive.com/yscb.'
---

# Project Module Batch Release Workflow (`release-modules`)

> [!CAUTION]
> **B-Strict Gate: NEVER auto-trigger. Run ONLY on explicit `@{skill}("release-modules")`. Routine dev MUST keep ONLY actively edited modules on `@build` hot-deploy (see @{skill}("manual-yscb-dev")).**

Track B release workflow for the `ys-codebase` mother repo (`default_provider: "./yscb/release"`): scans `yscb.config.json` for `.build` modules (plus explicit targets or pending `.changes/`), folds versions in hard-dependency DAG order via `dev bump`, immediately switches local installs from `@build` to the freshly built official packages in `./yscb/release` for genuine dogfooding, and hands off automated `--all-scopes` verification & GCS publishing (`https://dl.ysnaive.com/yscb`) to `.github/workflows/release-pipeline.yml`. Follow @{skill}("manual-yscb-cli") for terminal and `[GATED]` rules.

```markdown
@{skill}("release-modules") 5-Step Checklist:
- [ ] Step 1: Scan yscb.config.json for .build modules (and explicit targets / dev change list) and check yscb.py __version__
- [ ] Step 2: Confirm bump level (--revision/--patch/--minor/--major), urgency, and summary, then run dev change add
- [ ] Step 3: Run dev release-check and dev bump --all --dry-run, present Preview Confirmation Card, and End Turn for authorization
- [ ] Step 4: After approval, run [GATED] dev bump --all [--sync-launcher] and install <mods> --force (local ./yscb/release official dogfooding)
- [ ] Step 5: Run aw compile && aw release --force (if needed) + ci_release_pipeline.py detect, then report files to commit & push
```

---

## Execution Steps

### Step @{num}("step"): Scan `.build` Modules & Pending Changesets

1. Filter `installed_modules` in root `yscb.config.json` for versions containing `.build` or `@build` (combined with explicit targets passed with `@{skill}("release-modules")`, e.g. `core:patch ast:minor`, and `@{task}("dev.change.list")`). If none, report nothing to release and exit.
2. Check whether root `yscb.py` `__version__` is strictly greater than `https://dl.ysnaive.com/yscb/yscb.py` (CI auto-publishes `yscb.py` + `.sha256` whenever `core` verification passes).
3. For **retroactive metadata-only fixes** on an already-published version (upper-bound `--dep`, `--yanked`, `--urgency`, `--summary`), skip Steps 2–3 and use `@{task}("dev.index_patch")` (`[GATED]`): CI detects `index-only patch` diffs and syncs `index.json` without rebuilding `.zip`.

### Step @{num}("step"): Add Declarative Changesets (`dev change add`)

1. Choose bump level per the workspace **SemVer4 4-Tier Semantic Rubric** (default to `--revision` for `.build` targets lacking both a specified level and `.changes/` fragments):
   | Level | Version Delta | Semantic Scope |
   | :--- | :---: | :--- |
   | `--revision` | `X.Y.Z.+1` | External-invisible internal optimizations, micro-additions, and internal bug fixes |
   | `--patch` | `X.Y.+1.0` | Larger backward-compatible additions, major cross-module fixes, or rare/dead API removals (no migration task needed) |
   | `--minor` | `X.+1.0.0` | Significant contract changes requiring an upgrade migration Task for lossless compatibility |
   | `--major` | `+1.0.0.0` | Incompatible breaking changes requiring re-installation and re-configuration of the module |
2. For each target module missing a changeset, run:
   ```bash
   @{task}("dev.change.add") <mod> --<revision|patch|minor|major> --urgency=<optional|recommended|critical> -m "<one-line release summary>"
   ```

### Step @{num}("step"): Preflight & Dry-Run Preview (Authorization Gate)

Run read-only precheck and dry-run (pre-allowed by `gated_allow_rules`, no `--approve` needed; keep exact flag order `--all --dry-run`):
```bash
@{task}("dev.release_check") && @{task}("dev.bump") --all --dry-run
```
Present a **Preview Confirmation Card** (modules, before → after versions, urgency, whether `--sync-launcher` / `CHANGELOG.md` is included) and **End Turn to await explicit approval**.

### Step @{num}("step"): Execute `[GATED]` Bump & Local Official Dogfooding Switch

After explicit approval in the current turn, execute using single-use `--approve=<token>`:
1. Fold versions in hard-dependency DAG order (mutual `optional` hints allowed), update `/readonly` `manifest.json`, emit deterministic `<ver>.zip` (`.gitignore`-excluded) + `yscb/release/<mod>/index.json`, and clear `.changes/`:
   ```bash
   @{task}("dev.bump") --all [--sync-launcher]
   ```
2. Immediately switch released modules from `@build` to their newly built official versions in local `./yscb/release` (stop daemon first if `core` is included) so only modules under active development stay `.build`:
   ```bash
   @{task}("core.install") <mod1> <mod2> ... --force
   ```

### Step @{num}("step"): Projection Sync, CI Pre-Check & Report

1. If any released module contains `contributes/agents-workflow.json`, run `@{task}("agents-workflow.compile_cmd") && @{task}("agents-workflow.release_cmd") --force`.
2. Run `python3 scripts/ci_release_pipeline.py detect --remote-url https://dl.ysnaive.com/yscb --out /tmp/yscb-ci-detect.json` to confirm `detect_errors == {}` and exact pending targets.
3. Output a concise release table (module, prior `@build`, official version, status) and remind the developer to commit `yscb/source/<mod>/manifest.json`, `yscb/release/<mod>/index.json`, `yscb.config.json`, and `CHANGELOG.md` (`.zip` / `yscb/release/yscb.py*` are `.gitignore`-excluded), then push to trigger `.github/workflows/release-pipeline.yml` (non-`main` runs dry-run verification; `main` publishes passing, dependency-satisfied modules to `gs://dl.ysnaive.com/yscb/` via WIF).

---

## Common Gotchas

- **NEVER hand-edit `manifest.json` `version`**: Protected by `/readonly` lock; fold versions solely via `dev change add` + `dev bump`.
- **NEVER use `update` to replace `@build`**: `update` preserves local `@build` versions; MUST use `install <mod> --force`.
- **NEVER mutate historical `index.json` immutable fields (`version`, `sha256`, `released_at`)**: CI `detect` blocks tampered history; use `dev index-patch` for patchable metadata only.
- **NEVER self-sign `[GATED]` tokens or `git push` unprompted**: Always stop and obtain same-turn developer authorization first.
