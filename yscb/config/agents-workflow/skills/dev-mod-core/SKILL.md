---
name: dev-mod-core
description: Core microkernel guardrails (6-domain DAG, config switches, SemanticUri, virtiofs/WAL, lock ordering, Fail-Closed, /readonly, build/test order). Trigger when: before editing, refactoring, or debugging yscb/source/core/ or root yscb.py.
---

# `core` Microkernel Development Guardrails (`dev-mod-core`)

Verify all six architectural dimensions below before modifying `yscb/source/core/` or root `yscb.py`; consult `kdb.docs://core/` on demand (NEVER guess from memory).

## @{num}() Modes, Config, and Env Switches

- **5-Layer Non-Downgradable `CallerMode`**: `YSCB_CALLER_MODE` may ONLY tighten privileges and NEVER override Agent to `human`/`ci`; detection order MUST be **Agent env keys (`security.agent_env_prefixes`) → CI → `NON_TTY` → `HUMAN_TTY`**, taking precedence over `isatty()`.
- **Config & Env Invariants**: Without `project_root`, `project://` MUST raise `URI_UNDEFINED` (NEVER `os.getcwd()`); `locale` uses an explicit chain (no parent guessing); `security.ci_approve_gated` overrides `YSCB_CI_APPROVE_GATED`; `vfs_access` MUST NOT cross-module grant `config.local://`, `cache://`, `storage.local://`, `config://core/`, or `storage://core/`; register all public `YSCB_*` in `PUBLIC_ENV_ALLOWLIST` (`_YSCB_*` is kernel-private).
- **Warm/Cold & Idle**: `SelfMutationScope.MUTATES_CORE` (`install`/`update`/`rollback`) and `MUTATES_MODULES` MUST be `COLD_ONLY`; `YSCB_FORCE_DAEMON=1` overrides `spawn_probe.json` (`REAP_THRESHOLD=2`); `YSCB_TEST_SANDBOX=1` silences flight logs unless `_YSCB_FORCE_FLIGHT_LOGS` is set; active scheduled tasks with interval `> idle_timeout_sec` exempt the daemon from Idle TTL.

## @{num}() Co-Evolution & Hidden Coupling

- **SDK Layer Mutual Exclusion**: `core.surface.sdk.__all__` (63 symbols, incl. `HealthCheck*`) and `core.surface.sdk.advanced.__all__` (45 symbols) MUST have an empty intersection; `_LAZY_EXPORTS` keys in `sdk/__init__.py` and `foundation/__init__.py` MUST match their sorted `__all__` 100%.
- **`yscb.py` ↔ `core` Protocol Sync**: `BOOTSTRAP_PROTOCOL_VERSION` in `yscb.py` MUST equal `CORE_BOOTSTRAP_PROTOCOL_VERSION` (`core/surface/cli/entrypoint.py`); `_GLOBAL_LAUNCHER_FLAGS` MUST equal `_GLOBAL_RESERVED_FLAGS` (`cli/parser.py`); lazy verification stamp (`env_verify_stamp.json`) and Fail-Closed auto-restore MUST keep `stdout -> stderr` pure under `--json`; keep `DEFAULT_SELF_UPDATE_URL` and `DEFAULT_PROVIDER_URL` separated (`DN-02`).
- **Canonical CLI Coupling**: `format_canonical_cli_command` output is matched directly by `core.restore_default` and downstream `gated_allow_rules` regexes (e.g., `dev.install_local_build`, `dev.release_dry_run`); format changes silently break allowlists.
- **Two-Tier Doc Sync**: Sync `docs/core/{spec,reference}.md` and `yscb/source/core/README.md` when CLI, config, `ErrorCode` (`_map_error_exit_code`), the 14 schemes, 5 built-in extension points (`health_checks`), or public SDK change.

## @{num}() Six-Domain Unidirectional DAG & Isolation Red Lines

Cross-domain wiring uses consumer-defined Ports wired only in `core.surface.bootstrap`; lower domains MUST NEVER import upper domains:

| Layer | Forbidden Imports & Boundary Rationale |
| :--- | :--- |
| `foundation` | No upper domain or third-party package (100% Python 3.11+ stdlib; `core` stays Tier 0 `pip_dependencies: {}`) |
| `filesystem` | No `metadata`/`packaging`/`execution`/`surface` (intra-domain strictly `fs -> vfs -> storage -> space`) |
| `metadata` | ONLY `foundation` + `filesystem.fs`; no `vfs`/`storage`/`space`/`packaging`/`execution`/`surface` (offline without `project_root`) |
| `packaging` | No `execution`/`surface` (static package/env engine; unaware of `Task`/`Daemon`/`QUIESCE`) |
| `execution` | No `surface`; `execution.runtime` MUST NOT import `execution.daemon` (inject `DaemonSpawner` Port) |
| `yscb.py` | No third-party or top-level `core` imports; missing `.modules/core` restore MUST NOT hardcode versions or remote URLs |

- **`Honest-but-Buggy` Red Line (`DN-01`)**: NEVER monkey-patch global `builtins`/`importlib`/`threading` or intercept stacks via `sys._getframe`; Tier 0 isolation stays on `sys.meta_path` (`_ScopedModuleFinder`) and the direct-dep `yscb.<mod>.sdk` DAG.

## @{num}() Lock Ordering, Events, RPC, and `virtiofs` / Windows Traps

- **Strict Lock Order (`DN-07`)**: Package tx `installer.lock -> tx_orchestrator.lock -> package_engine.lock`; `.venv` pool `env_{hash16}.lock -> env_dir_{dirname}.lock -> env_build_{dirname}.lock`; runtime gate `_op_lock -> _cond` (NEVER block on file locks or `thread.join()` under `_cond`). External clients MUST NOT probe `daemon.lock` exclusively (use `spawn.lock` + `spawn_lease.json`).
- **`virtiofs` / Windows Four Defenses (`DN-02`, `DN-03`, `DN-04`, `DN-11`)**:
  1. `AtomicPackageDeployer`: NEVER swap in bare `os.replace`; keep `_replace_dir_with_lock_retry` + `.yscb_probe` + `_inplace_atomic_sync_directory`.
  2. `ModuleDatabase`: Read-only mode MUST keep `?mode=rw` + `PRAGMA query_only = ON`, POSIX `-shm` cleanup, and post-migration write-conn reopen (prevents `virtiofs`/FUSE `SIGBUS`); Windows UNC uses four-slash `file:////`.
  3. `ImmutableVenvPool`: Pre-create physical `lib64`, degrade to `symlinks=False` on non-symlink mounts, enforce `--only-binary=:all:`.
  4. Windows reparse points: intercept ONLY `SYMLINK` (`0xA000000C`) and `MOUNT_POINT` (`0xA0000003`), allowing OneDrive/WOF cloud placeholders.
- **Event / RPC / Worker / Daemon (`DN-06`, `DN-08`, `DN-09`, `DN-10`)**: `TaskLocalOutbox.stage` MUST branch from immutable `base_lineage` via `advance()` (no in-place mutate / global `flush`); `InboundCallHandler.on_call` MUST confirm `CALL_ACCEPTED` before side effects (disconnect fails closed with `TRANSPORT_LOST`; clients never touch `daemon.json`); Tier 1 `_YSCB_WORKER_AUTH_TOKEN` travels via env var only and is popped first, `.wboot_*.json` deletes in `finally` on both ends, crashes isolate only poison-pill modules; `core` mutation drains (`DRAINING`) and exits (NEVER `importlib.reload`).

## @{num}() Silent API, Storage, and Fail-Closed Invariants

- **`SemanticUri(scheme, rel_path)` Two-Arg Pitfall**: Passing `"project://foo"` raises `ValueError`; parse strings via `SemanticUri.parse("project://foo")`, and pass two args only when already split.
- **`SecurityTier` / `gated_allow_rules` Fail-Closed (`DN-05`)**: Corrupt JSON, wrong types, invalid regexes, or symlinks in any `yscb.config*.json` or `config{,.local}/core/config.*.json` clear all allowlists, disable non-interactive/CI approvals, and downgrade `HUMAN_TTY` to `NON_TTY`; `CRITICAL` burns `--approve` and rejects, ignoring all allowlists.
- **Storage & Codec**: `ModuleDatabase`/`BlobVault` persist ONLY under `storage.local://@/` (forbid `GIT_TRACKED`/transient spaces); SQLite `set_authorizer` blocks `_yscb_*` writes; `DataclassCodec` forbids `typing.Any` and calls `evict_module_prefix` on hot unload.
- **`dev` `/readonly` & Contracts**: `yscb/source/core/manifest.json` is `/readonly`-locked (NEVER hand-edit `version`); NEVER commit generated contracts (`tasks.index.json`/`config.schema.json`/`contributes/_schema.json` -> `STALE_CONTRACT_ARTIFACT`).

## @{num}() Build, Test, and Release Order

1. **Verify** (@{skill}("manual-yscb-dev")): `python yscb.py dev check core --strict` → `python yscb.py dev test core -j 2` (`-j 2` on `virtiofs`; sandbox enforces `-W error::ResourceWarning`).
2. **Track A Hot-Deploy**: `python yscb.py dev build core` → `python yscb.py install core@build --force` (atomically switch affected downstream modules if shared SDK/URI/extension contracts changed); running Daemon drains and respawns on next call.
3. **Track B Release**: `dev change add core` + `dev release core` (append `--sync-launcher` if `yscb.py` changed).

## On-Demand Knowledge Base (`kdb.docs://core/`)

- Specs & lookup: [spec.md](@{path}("kdb.docs://core/spec.md")) | [reference.md](@{path}("kdb.docs://core/reference.md")) | [guide.md](@{path}("kdb.docs://core/guide.md")) | Gotchas (`DN-01`–`DN-11`): [DESIGN_NOTES.md](@{path}("kdb.docs://core/DESIGN_NOTES.md"))
- Six-domain design: [foundation.md](@{path}("kdb.docs://core/foundation.md")) | [filesystem.md](@{path}("kdb.docs://core/filesystem.md")) | [metadata.md](@{path}("kdb.docs://core/metadata.md")) | [packaging.md](@{path}("kdb.docs://core/packaging.md")) | [execution.md](@{path}("kdb.docs://core/execution.md")) | [surface.md](@{path}("kdb.docs://core/surface.md"))
