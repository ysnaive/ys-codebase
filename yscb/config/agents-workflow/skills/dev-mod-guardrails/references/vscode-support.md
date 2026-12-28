# `vscode-support` Module Development Guardrails

Verify all five invariant dimensions below before modifying `yscb/source/vscode-support/` (see hub `SKILL.md` and @{skill}("manual-yscb-dev") for shared lifecycle and `/readonly` contract rules).
KB: `@{path}("kdb.docs://vscode-support/README.md")` | `@{path}("kdb.docs://vscode-support/spec.md")` | `@{path}("kdb.docs://vscode-support/design.md")` | `@{path}("kdb.docs://vscode-support/reference.md")` | `@{path}("kdb.docs://vscode-support/DESIGN_NOTES.md")`

## @{num}() Python / TypeScript Dual-Half Sync & Packaging

- **Rebuild & Sync Hash**: After any `extension_src/src/*.ts` edit, run `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test` to regenerate `assets/extension/dist/extension.js` (`< 200 KiB`) and `assets/extension/bundle_manifest.json` (100% SHA-256 match, enforced by `dev check` and `test_bundle_sync.py`).
- **`.yscbignore` Isolation**: `.build.zip` MUST exclude `extension_src/` and `node_modules/`, shipping only `assets/extension/dist/extension.js`, `bundle_manifest.json`, and SVG icons.
- **Windows-Host `virtiofs` npm**: Install dev deps inside containers with `npm install --no-bin-links --no-audit --no-fund --no-package-lock`; run typecheck via `node node_modules/typescript/bin/tsc --noEmit`.

## @{num}() Config Switches, `hidden_modules`, and Projection Invariants

- **`VscodeSupportConfig` (`sdk.py`)**: `status_poll_ms` MUST be in `[500, 30000]`; `hidden_modules` entries MUST match `MODULE_ID_PATTERN` (`^[a-z][a-z0-9_-]{0,63}$`), deduplicated and sorted.
- **Zero-Reload & Anti-Lockout `hidden_modules`**: Project `hidden_modules` ONLY into `yscb-workspace.json` (never alter `package.json`, avoiding reloads); `extension.ts` pauses that module's `views`, `status_bar`, `diagnostics`, and polling at runtime. NEVER hide `core` or `vscode-support` system views, and **`stub_bridge.py` MUST NEVER read `hidden_modules`** (keeps Pylance `yscb.<mod>.sdk` available).
- **Pylance Anti-`./yscb.py` Shadowing (`stub_bridge.py`)**: Write both `yscb/__init__.py` and `<pkg>/__init__.py` under `cache://@/typings/yscb/` and set `python.analysis.stubPath` (takes precedence over root `./yscb.py`); NEVER rely on `extraPaths` alone.
- **JSONC Same-Offset Edit Order (`jsonc.py`)**: Sort edits descending by `(start, end, seq)` so appending to a single-line object inserts the new key first, then `,` at the same offset, preserving comments and unmanaged keys.
- **Symmetric Cleanup**: Disabling `sync_local_extension`/`sync_pylance_stubs` or running `revert` MUST remove materialized dirs and all 6 managed top-level keys.

## @{num}() Extension Security, RPC v2, and Offline Invariants (`extension_src/`)

- **Zero Wakeup & Zero Idle TTL Pollution**: `RpcConnectionFsm` connects to 127.0.0.1 RPC v2 ONLY after `daemon.json.workspace_root === realYscbRoot` via `fs.realpathSync.native` (0 TCP across cross-host bind mounts); background observation and `CONTROL_STATUS` (incl. shared status-bar/Daemon polling) MUST NOT refresh Daemon Idle TTL; clicking a sleeping status bar MUST NOT implicitly spawn the Daemon.
- **RPC & CLI Encoding**: `HELLO` uses `protocol: 2`; `CONTROL_*` uses `stream_id: 0` + `meta.req_id`; `--cold --json` returns `TaskOutcome` (`{ok, value: {summary, data}}`); root-mounted `core.*` tasks strip `core.`; `perf/*.jsonl` uses `trace_id`, `profiler_summary` uses `by_task`.
- **PTY Env Sanitization & Zero-`argv` Secrets**: Because `vscode.window.createTerminal({ env })` overlay-merges, `buildSanitizedHumanPtyEnvDelta` MUST assign `null` to all 28 AI/CI keys/prefixes and set `xterm-256color` when `TERM=dumb`; pass secrets ONLY over 127.0.0.1 TCP RPC — NEVER in CLI `argv` or direct Node.js `config.local` reads.
- **Sandboxed URI & `.jsonl` Reads**: `resolveSandboxedUri` MUST block `..`, unbound `@/`, escaping/dangling symlinks, and the denylist (`config.local`, `daemon.json`, `.env*`, `.git/config`); `readJsonlChunkSafe` MUST locate `0x0A` in raw `Buffer` before UTF-8 decoding.

## @{num}() `Contributes 2.0` & Materialization Contracts

- **Identifier Allowlist (`CONTRIB_ID_PATTERN`)**: Extension keys and `ViewActionSpec.id` MUST match `^[a-z][a-z0-9_]{0,63}$` (no `-`).
- **Four-Step Materialization Order (`ext_synthesizer.py`)**: Write strictly in order `SVG → dist/extension.js → yscb-workspace.json → package.json` to align with `extension.ts` hash-drift checks.

## @{num}() Module Verify & Hot-Deploy Specifics

1. **TS Verify**: `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test`
2. **Python Verify**: `@{task}("dev.check") vscode-support --strict` → `@{task}("dev.test") vscode-support -j 2` (use `--all-scopes` only for major cross-module/core projection changes)
3. **Hot-Deploy**: `@{task}("dev.build") vscode-support && @{task}("core.install") vscode-support@build --force` (run `@{task}("vscode-support.sync")` to refresh monorepo projections)
4. **Two-Tier Docs**: Sync `docs/vscode-support/{spec,design,reference,DESIGN_NOTES}.md`, `README.md`, and `assets/{usage_guide,config_guide}.md` on `sdk.py`, config, or extension-point changes.

## Common Gotchas

- **Forgetting TS rebuild after `extension_src/src/*.ts` edits**: Leaves `bundle_manifest.json` SHA-256 stale and fails `dev check` / `test_bundle_sync.py`; always run `npm run typecheck && npm run build && npm test`.
- **Relying on `extraPaths` without `python.analysis.stubPath`**: Root `./yscb.py` shadows `yscb.<mod>.sdk` in Pylance; keep both `yscb/__init__.py` and `<pkg>/__init__.py` under `cache://@/typings/yscb/`.
- **Reading `hidden_modules` in `stub_bridge.py` or waking Daemon on status-bar click**: Hiding a module must never strip its Pylance SDK stubs, and passive observation/clicks must never refresh Daemon Idle TTL or spawn the Daemon.
