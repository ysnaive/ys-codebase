---
name: manual-yscb-cli
description: "Enforce yscb CLI rules: single-line/quote safety, daemon warm/cold dispatch, -h introspection, 4-tier gates (SAFE/CONDITIONAL/GATED/CRITICAL), and batching. Trigger when: running any yscb CLI command or checking command tiers."
---

# YSCB 2.0 General CLI Rules & Security Gates (`manual-yscb-cli`)

Follow before running any `yscb` command via `@{locale}("agent_tool.run_command")`.

## @{num}() Entry Prefix, Hygiene & Daemon Dispatch

1. **Entry Prefix**: Use the CLI prefix already resolved in skills (e.g., `@{task}("core.status")`; substitute `python3` if `python` is absent). NEVER assume the CLI is missing or hand-edit `plan.md` merely because bare `yscb` is not on `PATH`.
2. **Single-Line & Quote Hygiene**: NEVER embed newlines `\n` or interactive multi-line input (chain with `&&` or `;`). Inside double-quoted args, NEVER nest `"` or backticks `` ` `` (use `'...'` or `[...]`).
3. **Daemon & `warm`/`cold`**: Default is `warm` (auto-started persistent background daemon). `@{task}("core.daemon.start")` detaches automatically and returns immediately (ONLY `--console` needs background terminal launch); `stop`/`status`/`reload` are synchronous. `--cold` runs an isolated process (maintenance `[GATED]`/`[CRITICAL]` default to `COLD_ONLY`). On startup failure, report to the developer—NEVER bypass via env vars or security config.

## @{num}() Direct Execution vs. `-h` Introspection

- Run commands explicitly documented in skills directly without re-running `-h`.
- For unfamiliar commands, flags, or security tiers, NEVER guess—run `<prefix> <group> [subcommand] -h` to verify exact syntax and `Security` tier.

## @{num}() 4-Tier Permission Model

- **`[SAFE]`**: Read-only queries, status, compile/release, gate checks (`status`, `aw compile`, `aw release`, `aw plan status/check`)—run autonomously.
- **`[CONDITIONAL]`**: Reversible config/target updates, cache cleans, closing archives (`aw target add/remove/set`, `config set`, `fs/ast/kdb clean`, `aw plan archive`)—run when authorized and preconditions hold.
- **`[GATED]` (Default-Deny)**: NEVER run without **same-turn** explicit developer approval. After approval, pass the CLI's single-use `--approve=<token>` (never reuse across tasks; workspace `gated_allow_rules` / `security.gated_allow_patterns` allowlists such as `@build` hot-deploy and `dev release --dry-run` downgrade to `[CONDITIONAL]`). Covers:
  - Package mutations: non-`@build` `install`, `remove`, `update`, `restore`;
  - Irreversible overrides: `aw plan override`, `file-lock unlock`;
  - Module-specific `[GATED]` release/repair commands (see §5 and module manuals).
- **`[CRITICAL]` (Human-Terminal-Only)**: Destructive recovery/purge (`purge`, `rollback`) **reject `--approve=<token>` and block non-TTY/AI execution**. NEVER attempt workarounds—ask the developer to run them in an interactive terminal.

## @{num}() Batch & Parallel Read-Only Priority

For multi-target read-only lookups: **1. Prefer a single native multi-target/batch command -> 2. Dispatch 2–5 independent read-only commands in parallel in one turn** (avoid sequential polling). See domain manuals for module batch flags.

## @{num}() Installed Module CLI Extensions

@{slot}("AGENTS_CLI_GUIDE")

## Common Gotchas

- **Ignoring non-zero exit codes / Fix Hints**: Non-zero `@{task}("agents-workflow.plan_check")` means missing content or placeholders—fix per Fix Hint and re-verify; NEVER bypass.
