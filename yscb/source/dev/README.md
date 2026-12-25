# YS-Codebase `dev` 2.0 Module

Pure-stdlib Tier 0 developer toolchain for scaffolding, validating, testing, building, and releasing Core 2.0 modules (`dependencies: core >=2.0.0.0`).

## Quickstart: Local Module Development (Track A)

```bash
# 1. Scaffold a new Core 2.0 module under module.source://<name>/
python3 yscb.py dev create my_tool --desc "My custom YSCB 2.0 module"

# 2. Run static governance, manifest v2, SDK boundary, and contract checks
python3 yscb.py dev check my_tool --strict

# 3. Run isolated sandbox tests (auto-builds @build & enforces -W error::ResourceWarning)
python3 yscb.py dev test my_tool --all-scopes

# 4. Build deterministic <ver>.build.zip and hot-deploy locally
python3 yscb.py dev build my_tool && python3 yscb.py install my_tool@build --force
```

> [!NOTE]
> When `dev` is installed, its `contributes/core.json` registers `gated_allow_rules` that pre-authorize pure local `install <mod>@build --force` hot-deployment and zero-mutation `dev release --dry-run` previews without requiring a `--approve=<token>`.

## CLI Reference

| Command | Security | Description |
| :--- | :--- | :--- |
| `dev create <name> [--desc "..."]` | `[CONDITIONAL]` | Scaffold a Core 2.0 module under `module.source://<name>/`. |
| `dev check [name \| --all] [--strict] [--static-only]` | `[SAFE]` | Validate manifest v2, SDK import boundaries, host isolation, contributes schemas, and contract compilation. |
| `dev test [name \| --all] [options]` | `[SAFE]` | Run isolated two-tier sandbox tests (`Logical` + `Contract` by default; add `--e2e`, `--stress`, `--perf`, `--manual`, `--full`, or `--all-scopes`; filter with `-k <expr>`, `--list`, `-j <N>`, `--no-build`, `--no-check`, `--keep-sandbox`). |
| `dev build [name \| --all] [--no-check] [--no-clean]` | `[CONDITIONAL]` | Run pre-build check, compile `tasks.index.json`, `config.schema.json`, and `contributes/_schema.json`, and emit `module.build://<mod>/<ver>.build.zip`. |
| `dev manifest show <mod>` | `[SAFE]` | Inspect `module.source://<mod>/manifest.json`. |
| `dev manifest set / dep / pip` | `[CONDITIONAL]` | Update non-version manifest fields, module dependencies, or `pip_dependencies` through the readonly tunnel. |
| `dev change add <mod>` | `[CONDITIONAL]` | Record a pending changeset fragment under `module.source://<mod>/.changes/`. |
| `dev change list [mod \| --all]` | `[SAFE]` | List pending changesets and preview folded target SemVer4 version(s). |
| `dev change clear <mod>` | `[GATED]` | Clear all pending changeset fragments for a source module. |
| `dev release-check [name \| --all] [--with-tests] [--all-scopes]` | `[SAFE]` | Run pre-flight static checks, changeset validation, and version monotonicity gates. |
| `dev release [name \| --all] --dry-run` | `[CONDITIONAL]*` | Preview folded versions and release gates without mutating disk (`gated_allow_rules`). |
| `dev release [name \| --all] [--with-tests] [--all-scopes] [--sync-launcher]` | `[GATED]` | Fold changesets in DAG order, publish clean archives to `module.release://`, update `index.json`, and emit `dev.module_released`. |
| `dev index-patch <mod> --ver <ver> [...]` | `[GATED]` | Patch post-release metadata (`--status`, `--yanked`, `--urgency`, `--summary`, `--dep`) in `module.release://<mod>/index.json`. |

## Configuration (`config://dev/config.project.json`)

| Key | Default | Description |
| :--- | :--- | :--- |
| `check.rule_overrides` | `{...}` | Per-module, per-rule relative file path exemptions for `dev check`. |
| `check.rule_severities` | `{}` | Override rule severity (`FAIL`, `WARN`, `OFF`) declaratively. |
| `test.max_kept_sandboxes` | `3` | Rolling cap of retained failed test sandboxes under `cache://dev/sandboxes/`. |
| `test.default_timeout_sec` | `300.0` | Per-worker hard timeout in seconds (`0` disables). |
| `test.default_jobs` | `0` | Default parallel test worker count (`0` = auto, `1` = serial). |
| `release.retention.max_revisions_per_triplet` | `null` | Optional cap of retained revisions per `major.minor.patch` triplet (`null` keeps all). |
| `release.retention.max_triplets` | `null` | Optional cap of retained triplets per module (`null` keeps all). |

## Public SDK & Extension Points

- **SDK (`from yscb.dev.sdk import ...`)**: Exposes 14 `TaskRef` constants (`DEV_CREATE_REF`, `DEV_CHECK_REF`, `DEV_BUILD_REF`, `DEV_TEST_REF`, `DEV_CHANGE_{ADD,LIST,CLEAR}_REF`, `DEV_MANIFEST_{SHOW,SET,DEP,PIP}_REF`, `DEV_RELEASE_CHECK_REF`, `DEV_RELEASE_REF`, `DEV_INDEX_PATCH_REF`) and `DEV_MODULE_RELEASED_EVENT`.
- **Contributes Extension Point (`contributes/dev.json`)**: External modules can register custom `check_validators` (`task_id`, `trigger_contributes_targets`) invoked automatically during `dev check` (unless `--static-only` is passed).

## Further Reading

- Quick usage card: [assets/usage_guide.md](assets/usage_guide.md)
- Configuration guide: [assets/config_guide.md](assets/config_guide.md)
- Agent skill manual: [assets/skills/manual-yscb-dev/SKILL.md](assets/skills/manual-yscb-dev/SKILL.md)
