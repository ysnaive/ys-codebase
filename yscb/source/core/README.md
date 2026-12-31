# `core` — YS-Codebase 2.0 Microkernel

`core` is the zero-dependency, Python 3.11+ standard-library microkernel powering the YS-Codebase 2.0 modular CLI ecosystem. Paired with the pure-stdlib root launcher (`yscb.py`), it provides unified task dispatch, a per-workspace warm daemon, semantic VFS and SQLite WAL storage, 2×2 configuration governance, Contributes 2.0 extension aggregation, offline package and Tier 1 `.venv` management, and a 4-tier CLI security gate.

- **Zero external runtime dependencies**: Runs on stock Python 3.11+ with no third-party packages required for Tier 0 modules.
- **Two-tier execution model**: Pure-stdlib modules execute in the shared Tier 0 interpreter; modules declaring `pip_dependencies` execute inside content-addressed, isolated Tier 1 virtual environments over full-duplex loopback RPC.
- **Zero-import CLI**: Command routing, argument validation, spelling suggestions, and `-h`/`--help` read compiled `tasks.index.json` metadata without importing module code.

---

## Quickstart & Built-in CLI Reference

Invoke through the workspace launcher (`python yscb.py ...` or `python3 yscb.py ...`). Global flags (`-h`/`--help`, `--json`, `--cold`, `--approve=<token>`, `--host-dir=<path>`, `--profile`, `--profile-mem`) apply across all commands.

```bash
# 1. Initialize a workspace and materialize core
python yscb.py init --provider=<url_or_local_path> --yscb-root=./yscb

# 2. Check workspace, daemon, module, and virtual environment health
python yscb.py status
```

| Command | Tier | Description |
| :--- | :---: | :--- |
| `yscb init [--provider=...] [--yscb-root=...] [--offline] [--fix]` | Bootstrap | Initialize or repair `yscb.config.json` and materialize `core` (launcher primitive). |
| `yscb self-update [--url=...] [--sha256=...] [--offline]` | Bootstrap | Verify SHA-256 and AST, then atomically update `yscb.py` (launcher primitive). |
| `yscb status` | `SAFE` | Inspect workspace, daemon (including sandbox auto-spawn pause & degraded modules), module drift, snapshot, and Tier 1 `.venv` health. |
| `yscb doctor [--remote] [--strict]` | `SAFE` | Run two-phase workspace static checks and module `health_checks` probes with deduplicated recommended fixes (`0` ok/warn, `1` on error or any non-ok with `--strict`). |
| `yscb list [--remote]` | `SAFE` | List installed modules, versions, execution tiers, and optional remote availability. |
| `yscb install <spec>...` | `GATED` | Transactionally install or upgrade modules with dependency solving and `@on_migrate`. |
| `yscb update [mod...]` | `GATED` | Upgrade installed modules within major-version bounds (core-first ordering). |
| `yscb remove <mod>...` (`rm`) | `GATED` | Uninstall module(s) while preserving `config/` and `storage/` data (`--clean` clears local cache/storage). |
| `yscb restore` | `GATED` (`CONDITIONAL` default) | Re-materialize all modules declared in `yscb.config.json` from provider/mirror (`core.restore_default` allowlists `restore` / `restore --offline`; `--ignore-sha256`/`--provider`/`--force` stay `GATED`). |
| `yscb reload` | `CONDITIONAL` | Re-materialize installed modules from local mirror and resynchronize workspace state. |
| `yscb rollback [snapshot_id]` | `CRITICAL` | Restore a `SnapshotVault` backup and re-materialize modules (human TTY only). |
| `yscb purge <mod>...` | `CRITICAL` | Uninstall module(s) and permanently erase all config, cache, and storage data (human TTY only). |
| `yscb daemon start\|stop\|status\|reload` | `SAFE` / `CONDITIONAL` | Manage the per-workspace background warm daemon (`status` is `SAFE`). |
| `yscb config list\|get\|inspect\|set\|unset\|reload` | `SAFE` / `CONDITIONAL` | Inspect or atomically update 2×2 workspace and machine-local module configs. |
| `yscb env list\|check\|repair\|gc` | `SAFE` / `CONDITIONAL` | Inspect (`--deep` optional), repair, or garbage-collect Tier 1 virtual environments. |
| `yscb gitignore status\|sync` | `SAFE` / `CONDITIONAL` | Preview or synchronize the managed rule block in `project://.gitignore`. |
| `yscb file-lock status\|sync\|lock\|unlock` | `SAFE` / `CONDITIONAL` / `GATED` | Inspect, sync, apply, or emergency-unlock (`GATED`) OS readonly attributes. |
| `yscb schema inspect <mod>` | `SAFE` | Inspect public module configuration and extension-point JSON Schemas. |
| `yscb contributes list\|check\|inspect` | `SAFE` | Inspect and validate Contributes 2.0 extension points and provenance. |
| `yscb uri list\|resolve\|to-uri\|check` | `SAFE` | Inspect and resolve Scheme B semantic URI mounts. |
| `yscb fs spaces\|match\|ls\|hash\|status\|diff\|ack-cursor\|scan\|clean` | `SAFE` / `CONDITIONAL` | Query, scan, diff, and manage compiled logical file spaces and WAL cursors. |

### Exit Codes

| Code | Meaning |
| :---: | :--- |
| `0` | Success (or `-h`/`--help` rendered) |
| `1` | General or business error |
| `2` | Argument, option, or schema validation failure (`codec_validation_failed`) |
| `3` | Unknown command or task (`task_not_found`) |
| `4` | Security gate, permission, or TTY denial (`security_gated`, `access_denied`, `tty_required`) |
| `124` | Execution or lock timeout (`task_timeout`) |
| `130` | Cancellation signal (`task_cancelled`) |

---

## Workspace Layout & 2×2 Configuration Matrix

A workspace host directory contains `yscb.py`, `yscb.config.json` (and optional `yscb.config.local.json`), plus the managed workspace root (`yscb_root`, defaulting to `.yscb` or configured as `./yscb`):

```text
<host_dir>/
├── yscb.py                         # Pure-stdlib launcher
├── yscb.config.json                # Team-tracked host manifest (yscb_root, default_provider, installed_modules)
├── yscb.config.local.json          # Machine-local host overrides (gitignored)
└── <yscb_root>/                    # e.g. ./yscb/ or ./.yscb/
    ├── config/<mod>/               # Team-tracked module configs & contribute.json overrides
    ├── config.local/<mod>/         # Machine-local overrides & secrets (gitignored)
    ├── storage/<mod>/              # Team-tracked durable module data
    ├── storage.local/<mod>/        # Machine-local SQLite WAL databases & indexes (gitignored)
    ├── .modules/<mod>/             # Materialized installed module packages
    ├── .cache/                     # Ephemeral daemon endpoints, CLI task index, flight logs
    ├── .snapshots/                 # SnapshotVault backups (config/ + storage/ + yscb.config.json)
    └── .venv/                      # Content-addressed Tier 1 virtual environments
```

| Scope | Team-Tracked (Git) | Machine-Local (Gitignored) |
| :--- | :--- | :--- |
| **Host** | `yscb.config.json` | `yscb.config.local.json` |
| **Module** | `<yscb_root>/config/<mod>/config.project.json` | `<yscb_root>/config.local/<mod>/config.local.json` |

Effective values merge in order: **module defaults -> `config.project.json` -> `config.local.json`** (objects merge recursively; lists and scalars replace cleanly).

---

## 4-Tier Security Model & Controlled Allowlists

Every task declares a `SecurityTier` enforced against the detected `CallerMode` (`HUMAN_TTY`, `AGENT`, `NON_TTY`, or `CI_PIPELINE`):

| Security Tier | `HUMAN_TTY` | `AGENT` / `NON_TTY` | `CI_PIPELINE` |
| :--- | :--- | :--- | :--- |
| **`SAFE`** | Executes directly | Executes directly | Executes directly |
| **`CONDITIONAL`** | Executes directly | Executes directly in foreground workspace | Executes directly in foreground workspace |
| **`GATED`** | Interactive `[y/N]` prompt (unless allowlisted) | Two-step single-use `--approve=<token>` bound to task & arguments (unless allowlisted) | Blocked unless allowlisted, `--approve=<token>`, or `security.ci_approve_gated=true` |
| **`CRITICAL`** | Interactive explicit confirmation word; `--approve` forbidden | **Always hard-blocked** (human terminal required) | **Always hard-blocked** |

- **Allowlists (`GATED` only — never `CRITICAL`)**: Configure `security.gated_allow_patterns` (Python regexes matched with `re.fullmatch()` against the canonical CLI string) or rely on built-in/module `gated_allow_rules` (`core` includes `core.restore_default` for `^restore(?: --offline)?$`; control via `security.allow_contributed_gated_rules`, default `true`, or disable specific rules in `config/core/contribute.json` with `"enabled": false`).
- **Lazy pre-command verification**: `yscb.py` maintains a fast 3-stat stamp (`.cache/core/env_verify_stamp.json`) and re-verifies immediately on `yscb.config.json`/`.modules/`/Python changes or every `env_verify_interval_sec` (default `21600`s / 6h). When `auto_restore_on_drift` is `true` (default), non-diagnostic commands automatically delegate `restore` (progress on `stderr`, `--json` `stdout` untouched, Fail-Closed under security config corruption) before running.
- **Additional switches**: `security.allow_noninteractive_approve` (default `true`), `security.ci_approve_gated` (default `false`; falls back to `YSCB_CI_APPROVE_GATED=1`), and `security.agent_env_prefixes`.
- **Fail-closed guarantee**: Any malformed or symlinked security config clears all allowlists and disables non-interactive approvals. Single-use approval tokens expire after 300 seconds and burn on first use or mismatch. Non-interactive launcher mutations (`yscb init --fix`, `yscb self-update`) require `--allow-bootstrap-mutation`.

---

## Public SDK Entrypoints (For Module Developers)

Core exposes two strictly disjoint public SDK facades with zero reflection overhead:

- **`core.surface.sdk`** (63 symbols — primary module authoring surface):
  - Declarative module & task DSL: `Module`, `TaskGroup`, `ModuleEnv`, `@task`, `@on_event`, `@periodic`, `@on_migrate`, `Arg`, `Option`, `define_event`, `MigrationRequest`.
  - Execution & runtime primitives: `TaskContext` (including controlled TTY I/O `tty_write`/`tty_read_line`/`tty_read_secret`), `TaskOutcome`, `TaskRef`, `CORE_CONFIG_SET_REF`, `ConfigSetInput`, `ConfigSetOutput`, `HealthCheckInput`, `HealthCheckItem`, `HealthCheckResult`, `SpaceClient` (including batch `status_many`/`list_files_many`/`diff_many`/`scan_many`/`resolve_uris`), `SecurityTier`, `DispatchMode`, `ConcurrencyMode`, `ProcessResult`, `CancellationToken`, `ProgressEvent`, `HumanRenderable`, `ExitCodeProvider`, `Empty`.
  - Storage, VFS, spaces, contributes & errors: `ScopedVfs` (including atomic `write_stream` and `owner_only` `0o600` file mode), `ModuleDatabase`, `BlobVault`, `SchemaMigration`, `SpaceSpec`, `SpaceDiffBatch`, `SpaceFileEntry`, `SpaceStatusSnapshot`, `ExtensionPointSpec`, `ContribField`, `MergeStrategy`, `HostPath`, `SemanticUri`, `SpaceId`, `SpacePath`, `compile_dag`, `secret_field`, `YscbError`, `ErrorCode`.
  - Standard system events: `CONFIG_CHANGED_EVENT`, `MODULE_INSTALLED_EVENT`, `MODULE_REMOVING_EVENT`, `SPACE_REGISTRY_CHANGED_EVENT`, `SPACE_UPDATED_EVENT`, `WORKSPACE_RELOADED_EVENT`.
- **`core.surface.sdk.advanced`** (45 symbols — host integration, embedding & diagnostics):
  - Embedded/remote client & testing: `YscbClient` (`YscbClient.local` / `YscbClient.connect`), `InMemoryModule`, `ClientRoutingPolicy`, `ExecutionPriority`, `TaskMetadata`, `YscbModule`, `format_output`, `JsonObject`, `JsonValue`.
  - Profiling, logging & metadata inspection: `Profiler`, `ProfilerSession`, `NullProfiler`, `render_profiler_tree`, `StructuredLogger`, `LogLevel`, `LocaleCatalog`, `AggregatedContributes`, `ProvenanceGraph`, `SemVer4`, `VersionConstraint`, `VfsStat`, `VfsCapabilities`, `SnapshotReader`, `WriteTransaction`, `ConsumerCursor`, `HashPolicy`.

### Minimal Module Example

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from core.surface.sdk import Arg, Module, SecurityTier, TaskContext, task


@dataclass(frozen=True, slots=True)
class GreetInput:
    name: Annotated[str, Arg(summary="Name to greet")] = "world"


@dataclass(frozen=True, slots=True)
class GreetOutput:
    message: str


class GreetingModule(Module):
    id = "hello"
    description = "Minimal Tier 0 YS-Codebase 2.0 module"

    @task(cli=("greet",), summary="Greet a target", security=SecurityTier.SAFE)
    def greet(self, req: GreetInput, ctx: TaskContext) -> GreetOutput:
        _ = ctx
        return GreetOutput(message=f"Hello, {req.name}!")
```
