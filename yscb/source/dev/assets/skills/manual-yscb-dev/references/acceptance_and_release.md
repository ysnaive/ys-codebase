# Acceptance, Static Compliance & Release Reference

Covers the 47-rule `dev check` constitution, documentation perspective isolation, Track A `@build` cross-machine restore, and the Track B `[GATED]` release & CI pipeline.

---

## @{num}() Static Compliance (`dev check`) & Overrides

`@{task}("dev.check") [<mod> | --all] [--static-only] [--strict]` enforces **47 universal rules** (`KNOWN_RULE_IDS`) with zero hardcoded module exemptions. All rules default to `FAIL`; `--strict` promotes `WARN` to failure.

| Category | Count | Rules (`KNOWN_RULE_IDS`) |
| :--- | :---: | :--- |
| `MANIFEST` | 1 | `MANIFEST_INVALID` (closed 12-key schema, `schema_version: 2`, valid `ModuleId`/`SemVer4`/deps/`venv_group`/entry) |
| `STRUCTURE` | 10 | `LEGACY_HOOK_FILE`, `STALE_CONTRACT_ARTIFACT` (no `tasks.index.json`/`config.schema.json`/`contributes/_schema.json` in source), `SCATTERED_CONFIG_FILE`, `INVALID_CONFIGURABLE_FILE`, `LEFTOVER_TEMP_FILE`, `TEST_BASE_CLASS_VIOLATION`, `MODULE_README_MISSING`, `DOCS_PATH_POLLUTION`, `DOCS_INTERNAL_TAG_POLLUTION`, `LOCALE_JSON_INVALID` |
| `IMPORT` | 6 | `FORBIDDEN_CORE_IMPORT`, `INVALID_YSCB_SDK_IMPORT`, `CROSS_MODULE_SOURCE_IMPORT`, `UNDECLARED_THIRD_PARTY_IMPORT`, `FORBIDDEN_PICKLE_IMPORT`, `SDK_PURITY_VIOLATION` |
| `QUALITY` | 13 | `SYNTAX_ERROR`, `PY311_FSTRING_BACKSLASH` (checked on `tests/*.py` too), `SYMTABLE_UNDEFINED`, `SYMTABLE_UNUSED_LOCAL`, `UNUSED_OR_DUPLICATE_IMPORT`, `DUPLICATE_DEF`, `MUTABLE_DEFAULT_ARG`, `FORBIDDEN_ANY`, `FORBIDDEN_TYPE_IGNORE`, `FORBIDDEN_ASSERT`, `FORBIDDEN_PRINT`, `FORBIDDEN_PROCESS_CACHE`, `FORBIDDEN_DYNAMIC_REFLECTION` |
| `ISOLATION` | 12 | `FORBIDDEN_IMPLICIT_CWD`, `FORBIDDEN_SYS_PATH_MUTATION`, `FORBIDDEN_OS_ENVIRON`, `FORBIDDEN_RAW_OPEN`, `FORBIDDEN_OS_PATH`, `FORBIDDEN_HOST_PATHLIB`, `FORBIDDEN_SUBPROCESS`, `FORBIDDEN_THREADING_LOCK`, `FORBIDDEN_UNMANAGED_THREAD`, `FORBIDDEN_DAEMON_KILLER`, `FORBIDDEN_GLOBAL_STMT`, `LAUNCHER_STATIC_VIOLATION` |
| `CONTRACT` | 5 | `CONTRIBUTES_JSON_INVALID`, `CONTRIBUTES_SCHEMA_VIOLATION`, `CONTRACT_COMPILE_FAILED`, `INVALID_ONBOARDING_COMMAND`, `EXTERNAL_VALIDATOR_ERROR` |

- **Flags**: `--static-only` skips `core.compile_contracts` and external `check_validators`; `--all` adds `workspace-launcher` audit when `yscb.host://yscb.py` or `project://scripts/bootstrap_cabin.py` exists.
- **Declarative Overrides (`config://dev/config.project.json`)**:
  - `check.rule_overrides`: `{ "<mod>": { "<RULE_ID>": ["path/glob.py"] } }` — segment POSIX globs (no `..` or `\`; unknown/reserved IDs raise `CONFIG_INVALID`).
  - `check.rule_severities`: `{ "<RULE_ID>": "FAIL" | "WARN" | "OFF" }`.
  - **Warning**: Defining `rule_overrides["dev"]` replaces the entire default `dev` map; retain all required bridge exemptions.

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
> Live `@{task}("dev.release")` (no `--dry-run`), `@{task}("dev.change.clear")`, and `@{task}("dev.index_patch")` are `[GATED]`. NEVER run without explicit per-turn developer authorization.

### @{num}() Release Flow
1. **Changesets (`CONDITIONAL`)**: `@{task}("dev.change.add") <mod> --{major|minor|patch|revision} -m "<summary>" [--urgency critical|recommended|optional]` writes conflict-free JSON under `module.source://<mod>/.changes/`. Preview folded `SemVer4` (max bump, max urgency, deduped summary) via `@{task}("dev.change.list") [<mod>]`.
2. **4-Gate Pre-Check (`SAFE`)**: `@{task}("dev.release_check") [<mod> | --all] [--with-tests] [--all-scopes]` sorts in DAG order (fails on cycles) and checks: **Gate 1** full `dev check`; **Gate 2** >= 1 valid `.changes/*.json`; **Gate 3** target `SemVer4` strictly exceeds all `module.release://<mod>/index.json` versions and `.zip`s; **Gate 4** *(optional `--with-tests`)* `dev test` (or `--all-scopes`).
3. **Dry-Run (`CONDITIONAL` allowlisted)**: `@{task}("dev.release") [<mod> | --all] [--all-scopes] --dry-run [--sync-launcher] [--with-tests]` (keep exact flag order for auto-approval).
4. **Transactional Release (`[GATED]`)**: `@{task}("dev.release") [<mod> | --all] [--with-tests] [--all-scopes] [--sync-launcher]`.
   - Per module: tunnels bumped `manifest.json` -> packs pure `<ver>.zip` (excludes `tests/`, `<= 20 MiB`, deterministic Zip `create_system=3`, `2020-01-01`, `0o644`) -> updates `module.release://<mod>/index.json` (applying `release.retention` `max_triplets` × `max_revisions_per_triplet`) -> commits.
   - Pre-commit failure removes partial `.zip`, restores `manifest.json`, and keeps `.changes/`.
   - Post-commit deletes consumed `.changes/`, prunes expired `.zip`s, emits ordered `DEV_MODULE_RELEASED_EVENT`, and (`--sync-launcher`, all succeeded) syncs `module.release://yscb.py` + `yscb.py.sha256`.
   - Under `--all`, upstream failure cascade-skips dependent downstream modules with an error.
5. **Index Patch (`[GATED]`)**: `@{task}("dev.index_patch") <mod> --ver <SemVer4> [--status active|pruned] [--yanked|--no-yanked] [--urgency ...] [--summary "..."] [--dep mod=constraint]` patches `index.json` in place (`mod=` removes dep; restoring `active` checks `.zip` existence).

### @{num}() CI Reproducibility
Deterministic Zip metadata and canonical JSON guarantee bit-identical SHA-256 across Linux and Windows:
- Run `@{task}("dev.check") --all --strict` -> `@{task}("dev.test") --all --full`.
- Verify archive SHA-256 against `module.release://<mod>/index.json` before external publishing.

---

## @{num}() Pre-Delivery Checklist

- [ ] **Manifest**: Edited via `dev manifest` only; deps/onboarding accurate; zero stale contract files in `module.source://<mod>/`.
- [ ] **Static Audit**: `@{task}("dev.check") <mod> --strict` exits `0` (0 FAIL, 0 WARN).
- [ ] **Sandbox Tests**: `@{task}("dev.test") <mod>` exits `0` with Auto-Contract 2.0 and 0 `ResourceWarning`.
- [ ] **Deploy & Workflow Sync**: `@{task}("dev.build") <mod> && @{task}("core.install") <mod>@build --force` done (plus `@{task}("agents-workflow.compile_cmd")` & `@{task}("agents-workflow.release_cmd")` if Agent assets/contributes changed).
- [ ] **Docs**: Package docs stay downstream-facing; repo `docs/` updated separately if architecture changed.
- [ ] **Release Discipline**: `.yscbignore` excludes scratch files; Track B commands run ONLY with explicit authorization.
