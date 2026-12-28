# YS-Codebase `dev` 2.0 Module

Pure-stdlib Tier 0 developer toolchain for scaffolding, validating, testing, building, and releasing Core 2.0 modules (`dependencies: core >=2.0.0.0`).

## Quickstart: Local Module Development (Track A)

```bash
# 1. Scaffold a new Core 2.0 module under module.source://<name>/
python yscb.py dev create my_tool --desc "My custom YSCB 2.0 module"

# 2. Run static governance, manifest v2, SDK boundary, and contract checks
python yscb.py dev check my_tool --strict

# 3. Run isolated sandbox tests (auto-builds @build & enforces -W error::ResourceWarning)
python yscb.py dev test my_tool --all-scopes

# 4. Build deterministic <ver>.build.zip and hot-deploy locally
python yscb.py dev build my_tool && python yscb.py install my_tool@build --force
```

> [!NOTE]
> When `dev` is installed, its `contributes/core.json` registers `gated_allow_rules` that pre-authorize pure local `install <mod>@build [--force] [--offline]` hot-deployment and zero-mutation `dev bump ... --dry-run` previews without requiring a `--approve=<token>`.

## CLI Reference

| Command | Security | Description |
| :--- | :--- | :--- |
| `dev create <name> [--desc "..."]` | `[CONDITIONAL]` | Scaffold a Core 2.0 module under `module.source://<name>/`. |
| `dev check [name \| --all/-a] [--strict] [--static-only]` | `[SAFE]` | Validate manifest v2, SDK import boundaries, host isolation, contributes schemas, and contract compilation (`--all` also audits workspace launcher scripts). |
| `dev test [name \| --all/-a] [options]` | `[SAFE]` | Run isolated two-tier sandbox tests. Runs `Logical` + `Contract` by default; pass `--e2e`, `--stress`, `--perf`, `--manual` to select specific tracks, `--full` (`Logical+Contract+E2E+Stress`), or `--all-scopes` (`Logical+Contract+E2E+Stress+Performance`, excluding `Manual`). Options: `-k <expr>`, `--list`, `--network`, `--no-contract`, `--no-build`, `--no-check`, `-j <N>`, `--sequential`, `--timeout <sec>`, `--keep-sandbox`, `--max-failures <N>`, `-v`, `--allow-empty`. |
| `dev build [name \| --all/-a] [--release] [--no-check] [--no-clean]` | `[CONDITIONAL]` | Run pre-build static check, compile `tasks.index.json`, `config.schema.json`, and `contributes/_schema.json`, and emit deterministic `module.build://<mod>/<ver>.build.zip` (or with `--release`, emit clean `module.release://<mod>/<ver>.zip` with zero manifest/index mutation and without cleaning `module.release://`). |
| `dev manifest show <mod>` | `[SAFE]` | Inspect `module.source://<mod>/manifest.json`. |
| `dev manifest set <mod> [--description\|--entry\|--venv-group\|--clear-venv-group\|--eager-warmup/--no-eager-warmup\|--onboarding "..."]` | `[CONDITIONAL]` | Update non-version manifest fields through the readonly tunnel (version bumps go through `dev change add` + `dev bump`). |
| `dev manifest dep <mod> <dep> [constraint] [--optional] [--hint "..."] [--remove]` | `[CONDITIONAL]` | Add, update, or remove a module dependency in `dependencies` or `optional`. |
| `dev manifest pip <mod> <pkg> [constraint] [--remove]` | `[CONDITIONAL]` | Add, update, or remove a PEP 503/440 entry in `pip_dependencies`. |
| `dev change add <mod> --{major\|minor\|patch\|revision} -m "..." [--urgency critical\|recommended\|optional]` | `[CONDITIONAL]` | Record a pending changeset fragment under `module.source://<mod>/.changes/`. |
| `dev change list [mod]` | `[SAFE]` | List pending changesets and preview folded target SemVer4 version(s) (omit `mod` to list all modules with pending changes). |
| `dev change clear <mod>` | `[GATED]` | Clear all pending changeset fragments for a source module. |
| `dev release-check [name \| --all/-a] [--with-tests] [--all-scopes]` | `[SAFE]` | Run pre-flight static checks, changeset validation, version monotonicity gates, and optional tests. |
| `dev bump [name \| --all/-a] --dry-run [--with-tests] [--all-scopes] [--sync-launcher]` | `[CONDITIONAL]*` | Preview folded versions and release gates without mutating disk (`gated_allow_rules`). |
| `dev bump [name \| --all/-a] [--with-tests] [--all-scopes] [--sync-launcher]` | `[GATED]` | Fold changesets in DAG order, bump `manifest.json`, emit clean `<ver>.zip` to `module.release://`, update `index.json`, and emit `dev.module_released`. |
| `dev index-patch <mod> --ver <ver> [--status active\|pruned] [--yanked/--no-yanked] [--urgency ...] [--summary "..."] [--dep mod=constraint]` | `[GATED]` | Patch post-release metadata in `module.release://<mod>/index.json` and recompute active `versions`. |

## Configuration (`config://dev/config.project.json`)

| Key | Default | Description |
| :--- | :--- | :--- |
| `check.rule_overrides` | `{...}` | Per-module, per-rule relative POSIX glob file exemptions for `dev check`. |
| `check.rule_severities` | `{}` | Override rule severity (`FAIL`, `WARN`, `OFF`) declaratively. |
| `test.max_kept_sandboxes` | `3` | Rolling cap of retained failed test sandboxes under `cache://dev/sandboxes/` (`>= 1`). |
| `test.default_timeout_sec` | `300.0` | Per-worker hard timeout in seconds (`0` disables). |
| `test.default_jobs` | `0` | Default parallel test worker count (`0` = auto up to 8, `1` = serial). |
| `release.retention.max_revisions_per_triplet` | `null` | Optional cap of retained active revisions per `major.minor.patch` triplet (`null` keeps all). |
| `release.retention.max_triplets` | `null` | Optional cap of retained active triplets per module (`null` keeps all). |

## Public SDK, Testing Kit & Extension Points

- **SDK (`from yscb.dev.sdk import ...`)**: Exposes 14 `TaskRef` constants (`DEV_CREATE_REF`, `DEV_CHECK_REF`, `DEV_BUILD_REF`, `DEV_TEST_REF`, `DEV_CHANGE_{ADD,LIST,CLEAR}_REF`, `DEV_MANIFEST_{SHOW,SET,DEP,PIP}_REF`, `DEV_RELEASE_CHECK_REF`, `DEV_BUMP_REF`, `DEV_INDEX_PATCH_REF`), `DevConfig`, `DEV_EXTENSION_POINTS`, and `DEV_MODULE_RELEASED_EVENT`.
- **Testing Kit (`from dev.testing import ...`)**: Provides `LogicalTestFixture`, `WorkspaceTestFixture`, `CleanRoomTestFixture`, track decorators (`@logical_test`, `@contract_test`, `@e2e_test`, `@stress_test`, `@perf_test`, `@manual_test`), `@requires(TestRequirement.*)`, `@non_parallelizable`, `@test_timeout`, `@parametrize`, and typed assertions (`assert_outcome_ok`, `assert_cli_ok`, `assert_yscb_error`, etc.).
- **Contributes Extension Point (`contributes/dev.json`)**: External modules can register custom `check_validators` (`task_id`, `trigger_contributes_targets`) invoked automatically during `dev check` (skipped under `--static-only`).

## Further Reading

- Quick usage card: [assets/usage_guide.md](assets/usage_guide.md)
- Configuration guide: [assets/config_guide.md](assets/config_guide.md)
- Agent skill manual: [assets/skills/manual-yscb-dev/SKILL.md](assets/skills/manual-yscb-dev/SKILL.md)
