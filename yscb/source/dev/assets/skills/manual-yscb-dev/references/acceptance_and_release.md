# Acceptance, Static Compliance & Release Reference

Covers the 47-rule `dev check` constitution, documentation perspective isolation, Track A `@build` cross-machine restore, and the Track B `[GATED]` release & CI pipeline.

---

## @{num}() Static Compliance (`dev check`) & Overrides

`@{task}("dev.check") [<mod> | --all] [--static-only] [--strict]` enforces 47 universal rules across 6 categories with zero hardcoded module exemptions. All rules default to `FAIL`; `--strict` promotes `WARN` to failure.

- **6 Rule Categories**:
  - `MANIFEST`: Closed 12-key v2 schema, `ModuleId`, `SemVer4`, deps, `venv_group`, entry.
  - `STRUCTURE`: Layout, `README.md`, downstream doc isolation, test fixture inheritance, locale JSON.
  - `IMPORT`: Pure SDK boundary (no internal `core.*`, sibling internals, undeclared third-party packages, or `pickle`).
  - `QUALITY`: AST/symtable hygiene, Python 3.11 syntax, and bans on `Any`, `# type: ignore`, `assert`, `print`, and process caches.
  - `ISOLATION`: Host isolation (no `open`/`os.path`/`pathlib.Path`/`os.environ`/`subprocess`/unmanaged threads/locks/`global`).
  - `CONTRACT`: Contributes JSON & schema validation, in-memory contract compilation, valid onboarding CLI paths, and external validators.
- **Non-Obvious Traps**:
  - `STALE_CONTRACT_ARTIFACT`: NEVER leave `tasks.index.json`, `config.schema.json`, or `contributes/_schema.json` in `module.source://<mod>/`.
  - `PY311_FSTRING_BACKSLASH`: Checked on `tests/*.py` as well; avoid backslashes inside f-string `{...}` expressions.
  - `SDK_PURITY_VIOLATION`: `sdk.py` / `sdk/*.py` may import ONLY stdlib, `core.surface.sdk(.advanced)`, and declared `yscb.<dep>.sdk` (zero relative or internal imports).
  - `TEST_BASE_CLASS_VIOLATION`: Tests MUST inherit `dev.testing` fixtures, never bare `unittest.TestCase`.
  - **`rule_overrides["dev"]` Full-Replacement Trap**: Defining `check.rule_overrides["dev"]` in `config://dev/config.project.json` replaces the entire built-in `dev` map rather than merging; retain all required bridge exemptions.
- **Flags & Declarative Overrides (`config://dev/config.project.json`)**:
  - `--static-only` skips `core.compile_contracts` and external `check_validators`; `--all` adds `workspace-launcher` audit when `yscb.host://yscb.py` or `project://scripts/bootstrap_cabin.py` exists.
  - `check.rule_overrides`: `{ "<mod>": { "<RULE_ID>": ["path/glob.py"] } }` — segment POSIX globs (no `..` or `\`; unknown/reserved IDs raise `CONFIG_INVALID`).
  - `check.rule_severities`: `{ "<RULE_ID>": "FAIL" | "WARN" | "OFF" }`.

---

## @{num}() Documentation Perspective Isolation

| Layer | Paths | Audience & Content | Static Gates |
| :--- | :--- | :--- | :--- |
| **Package Docs** | `module.source://<mod>/README.md`, `assets/{usage,config}_guide.md` | **Downstream users & SDK callers** (public CLI, SDK APIs, config, onboarding only; zero source tree or `dev` internals). | `MODULE_README_MISSING`, `DOCS_PATH_POLLUTION` (no internal paths), `DOCS_INTERNAL_TAG_POLLUTION` (no internal ticket tags) |
| **KB Docs** | Repository `docs/`@{if.begin}(has_skill="standards-docs") (see @{skill}("standards-docs"))@{if.end}() | **Maintainers & architects** (topology, data flows, invariants, ADRs; never duplicate package `README.md`). | Managed separately by repo doc checks |

---

## @{num}() Track A Project-Local `@build` Restore

Keep repo-exclusive modules permanently on `@build`:
1. Commit `module.source://<mod>/` and `yscb.config.json` (pinning `<mod>@build` / `<major>.<minor>.<patch>.build`); keep `.build/` gitignored.
2. On fresh clones, run `@{task}("core.restore")` (or `@{task}("core.install") <mod>@build --force`). Missing `.build.zip` archives are built automatically from `module.source://<mod>/manifest.json`.
3. Daemon modules reload automatically; verify with `@{task}("core.daemon.status")`.

---

## @{num}() Track B Formal Release (`[GATED]`) & CI Verification

> [!CAUTION]
> Live `@{task}("dev.bump")` (no `--dry-run`), `@{task}("dev.change.clear")`, and `@{task}("dev.index_patch")` are `[GATED]`. NEVER run without explicit per-turn developer authorization.

### @{num}() Release Flow
1. **Changesets (`CONDITIONAL`)**: `@{task}("dev.change.add") <mod> --{major|minor|patch|revision} -m "<summary>" [--urgency critical|recommended|optional]` writes conflict-free JSON under `module.source://<mod>/.changes/`. Preview folded `SemVer4` (max bump, max urgency, deduped summary) via `@{task}("dev.change.list") [<mod>]`.
   - **SemVer4 4-Tier Rubric**: `revision` (`X.Y.Z.+1`) = external-invisible internal optimizations/micro-additions/fixes; `patch` (`X.Y.+1.0`) = larger additions, major cross-module fixes, or rare/dead API removals (no migration Task); `minor` (`X.+1.0.0`) = major contract changes requiring an upgrade migration Task for lossless compatibility; `major` (`+1.0.0.0`) = incompatible changes requiring reinstall/reconfiguration.
2. **4-Gate Pre-Check (`SAFE`)**: `@{task}("dev.release_check") [<mod> | --all] [--with-tests] [--all-scopes]` sorts in DAG order (fails on cycles) and checks: **Gate 1** full `dev check`; **Gate 2** >= 1 valid `.changes/*.json`; **Gate 3** target `SemVer4` strictly exceeds all `module.release://<mod>/index.json` versions and `.zip`s; **Gate 4** *(optional `--with-tests`)* `dev test` (or `--all-scopes`).
3. **Dry-Run (`CONDITIONAL` allowlisted)**: `@{task}("dev.bump") [<mod> | --all] [--all-scopes] --dry-run [--sync-launcher] [--with-tests]` (keep exact flag order for auto-approval).
4. **Mandatory Confirmation Card & End Turn**: Before executing live `@{task}("dev.bump")`, `@{task}("dev.change.clear")`, or `@{task}("dev.index_patch")`, present this card and **End Turn** for explicit same-turn approval:

```markdown
### Track B `[GATED]` Release Confirmation Card
- **Target Module(s) & Version(s)**: [<mod>@<SemVer4>, ...]
- **Command**: [exact `dev bump` / `dev change clear` / `dev index-patch` command]
- **Pre-Check & Dry-Run Result**: [PASS summary; `--sync-launcher` / `--with-tests` scope]
- **Irreversible Effects**: [bumps `manifest.json`, writes `module.release://`, clears `.changes/`]
```

5. **Transactional Version Bump (`[GATED]`)**: `@{task}("dev.bump") [<mod> | --all] [--with-tests] [--all-scopes] [--sync-launcher]`.
   - Per module: tunnels bumped `manifest.json` -> packs pure `<ver>.zip` (excludes `tests/`, `<= 20 MiB`, deterministic Zip `create_system=3`, `2020-01-01`, `0o644`) -> updates `module.release://<mod>/index.json` (applying `release.retention` `max_triplets` × `max_revisions_per_triplet`) -> commits.
   - Pre-commit failure removes partial `.zip`, restores `manifest.json`, and keeps `.changes/`.
   - Post-commit deletes consumed `.changes/`, prunes expired `.zip`s, emits ordered `DEV_MODULE_RELEASED_EVENT`, and (`--sync-launcher`, all succeeded) syncs `module.release://yscb.py` + `yscb.py.sha256`.
   - Under `--all`, upstream failure cascade-skips dependent downstream modules with an error.
6. **Index Patch (`[GATED]`)**: `@{task}("dev.index_patch") <mod> --ver <SemVer4> [--status active|pruned] [--yanked|--no-yanked] [--urgency ...] [--summary "..."] [--dep mod=constraint]` patches `index.json` in place (`mod=` removes dep; restoring `active` checks `.zip` existence).

### @{num}() CI Reproducibility
Deterministic Zip metadata and canonical JSON guarantee bit-identical SHA-256 across Linux and Windows:
- Run `@{task}("dev.build") <mod> --release` (zero-mutation clean zip reproduction to `module.release://<mod>/<ver>.zip`) and verify its SHA-256 against `module.release://<mod>/index.json`.
- Run `@{task}("dev.check") --all --strict` -> `@{task}("dev.test") --all --full` before external publishing.

---

## @{num}() Pre-Delivery Checklist

- [ ] **Manifest**: Edited via `dev manifest` only; deps/onboarding accurate; zero stale contract files in `module.source://<mod>/`.
- [ ] **Static Audit**: `@{task}("dev.check") <mod> --strict` exits `0` (0 FAIL, 0 WARN).
- [ ] **Sandbox Tests**: `@{task}("dev.test") <mod>` exits `0` with Auto-Contract 2.0 and 0 `ResourceWarning`.
- [ ] **Deploy & Workflow Sync**: `@{task}("dev.build") <mod> && @{task}("core.install") <mod>@build --force` done (plus `@{task}("agents-workflow.compile_cmd")` & `@{task}("agents-workflow.release_cmd")` if Agent assets/contributes changed).
- [ ] **Docs**: Package docs stay downstream-facing; repo `docs/` updated separately if architecture changed.
- [ ] **Release Discipline**: `.yscbignore` excludes scratch files; Track B commands run ONLY with explicit authorization.
