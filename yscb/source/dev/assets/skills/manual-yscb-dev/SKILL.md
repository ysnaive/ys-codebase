---
name: manual-yscb-dev
description: "Develop, test, build, and release Core 2.0 modules: 3-tier isolation, pure-SDK contracts, Contributes 2.0/Skill Packs, sandbox tests, and Track A @build vs Track B [GATED] release. Trigger when: editing module.source://, manifests, contributes, or deploying @build."
---

# Core 2.0 Module Development & Dogfooding Manual (`manual-yscb-dev`)

Follow @{skill}("manual-yscb-cli") for CLI quoting, daemon dispatch, and `[GATED]` rules. Author all changes under `module.source://`.

```markdown
Track A Local Loop:
- [ ] Step @{num}("step"): Static & contract audit — @{task}("dev.check") <mod> --strict
- [ ] Step @{num}("step"): Sandbox tests — @{task}("dev.test") <mod> [-k <expr>]
- [ ] Step @{num}("step"): Build & hot-deploy — @{task}("dev.build") <mod> && @{task}("core.install") <mod>@build --force
- [ ] Step @{num}("step"): (If agent assets/contributes changed) @{task}("agents-workflow.compile_cmd") && @{task}("agents-workflow.release_cmd")
```

---

## @{num}() 3-Tier Space Isolation

| Tier | Semantic Space | Constraint |
| :--- | :--- | :--- |
| **1: Source** | `module.source://<mod>/` | **SSOT**. Author 100% of code, assets, contributes, and tests here. |
| **2: Sandbox** | `cache://dev/sandboxes/` | **Disposable Test Gate**. Managed by `@{task}("dev.test")`; retains only recent failures (`test.max_kept_sandboxes`). |
| **3: Runtime / Release** | `module://<mod>/`, `module.release://<mod>/` | **Materialized Artifacts**. NEVER edit directly; update via `@{task}("core.install")`, `@{task}("dev.build") --release`, or `@{task}("dev.bump")`. |

---

## @{num}() Dual-Track Lifecycle

### @{num}() Track A: Local Dogfooding & Project-Local `@build`
- **Auto-Approved Allowlist**: With `dev` installed, `gated_allow_rules` auto-approves pure local `<mod>@build` installs (`dev.install_local_build`) and zero-mutation `@{task}("dev.bump") ... --dry-run` (`dev.bump_dry_run`). Adding non-`@build` specs, `--provider`, or `--ignore-sha256` reverts to `[GATED]`.
- **Permanent Project-Local `@build`**: Keep repo-exclusive modules (internal tools, private automations, local skill packs) on `@build` without release version churn. On fresh clones, `@{task}("core.restore")` or `@{task}("core.install") <mod>@build` packages directly from `module.source://<mod>/`.

### @{num}() Track B: Formal Release (`[GATED]` Default-Deny)
- **Safe / Non-Destructive Prep**: Record fragments (`@{task}("dev.change.add")`), preview folded `SemVer4` (`@{task}("dev.change.list")`), verify gates (`@{task}("dev.release_check")`), reproduce clean `.zip` (`@{task}("dev.build") <mod> --release`), and dry-run (`@{task}("dev.bump") ... --dry-run`).
- **`[GATED]` Redlines**: Live `@{task}("dev.bump")` (no `--dry-run`), `@{task}("dev.change.clear")`, `@{task}("dev.index_patch")`, and non-`@build` `@{task}("core.install")` / `@{task}("core.update")` / `@{task}("core.remove")`.
- **Mandatory Confirmation Gate**: Before any live Track B `[GATED]` command, run `@{task}("dev.release_check")` and `@{task}("dev.bump") ... --dry-run`, present this card, and **End Turn** for explicit same-turn approval:

```markdown
### Track B `[GATED]` Release Confirmation Card
- **Target Module(s) & Version(s)**: [<mod>@<SemVer4>, ...]
- **Command**: [exact `dev bump` / `dev change clear` / `dev index-patch` command]
- **Pre-Check & Dry-Run Result**: [PASS summary; `--sync-launcher` / `--with-tests` scope]
- **Irreversible Effects**: [bumps `manifest.json`, writes `module.release://`, clears `.changes/`]
```

---

## @{num}() Rigid Guardrails

1. **Single-Pass Default-Track Loop**: Run default `Logical + Contract` in `@{task}("dev.test")` (auto-runs pre-check and `@build` sync — skip pre-test `dev build`, pass `--no-build` only if unchanged, and skip post-install re-testing because `@build` install unpacks the verified archive). Limit `--all-scopes` to single-module core-contract changes.
2. **`@build` Before `aw compile/release`**: After editing `agents-workflow` or any module's `assets/` or `contributes/agents-workflow.json`, build and install `<mod>@build --force` BEFORE compiling or releasing workflows (`aw compile` reads `module://`, not `module.source://`).
3. **Protected Manifest & Zero Stale Contracts**: NEVER hand-edit `manifest.json` (use `@{task}("dev.manifest.set")` / `dep` / `pip`; never edit `version`) or leave `tasks.index.json`, `config.schema.json`, or `contributes/_schema.json` in `module.source://<mod>/`.

---

## @{num}() Reference Navigation

Load only the reference matching your task:

| Task | Reference | Coverage |
| :--- | :--- | :--- |
| Scaffolding, `module_entry.py` / `sdk.py`, DTOs, VFS, Config, Tier 0/1 | [sdk_and_cli_contract.md](./references/sdk_and_cli_contract.md) | `dev create` / `dev manifest`, pure-SDK `Module` & `@task`, frozen DTOs, `ScopedVfs`, `SemanticUri`, typed `Config`, Tier 0/1 |
| Host extension points, Donor `contributes/*.json`, pure Skill Packs | [contributes_and_skill_packs.md](./references/contributes_and_skill_packs.md) | Contributes 2.0 Host/Donor schemas, Skill Pack blueprint, macro standard pointer, pack verify loop |
| Sandbox tests, tracks, requirements, leaks, or timeouts | [testing_and_sandbox.md](./references/testing_and_sandbox.md) | Fixtures (`Logical`/`Workspace`/`CleanRoom`/`AutoContract`), 3-axis tracks, `-k`, `-W error::ResourceWarning` |
| `dev check`, doc isolation, `@build` restore, or Track B release | [acceptance_and_release.md](./references/acceptance_and_release.md) | 6 `dev check` rule categories & traps, doc isolation@{if.begin}(has_skill="standards-docs") (see @{skill}("standards-docs"))@{if.end}(), Track A restore, Track B release & CI |

---

## @{num}() Common Gotchas

- **Editing `module://` or host skill dirs**: Overwritten on the next install or `aw release`; edit `module.source://<mod>/` only.
- **Misordered `--dry-run` flags**: `dev.bump_dry_run` enforces exact order (`[--all] [--all-scopes] --dry-run [--sync-launcher] [--with-tests]`); misordering reverts to `[GATED]`.
- **Bare `python -m unittest`**: Blocked by `LogicalTestFixture.setUp()` (`YSCB_DEV_TEST_WORKER_CONTEXT_FILE`); always use `@{task}("dev.test")`.
