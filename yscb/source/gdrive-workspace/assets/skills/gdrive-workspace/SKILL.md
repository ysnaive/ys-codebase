---
name: gdrive-workspace
description: "Google Drive 2.0 bidirectional 3-way sync, Model B+ large-file routing, symmetric quarantine cleanup, and background watcher. Trigger when initializing, syncing, or resolving cloud workspace conflicts/warnings."
---

# Google Drive Collaborative Workspace (`gdrive-workspace`)

Follow @{skill}("manual-yscb-cli") for quoting and permission tiers. Sync uses zero-default opt-in: declare `"gdws_sync"` in `config://core/contribute.json` to join `/gdws_sync`.

## @{num}() Commands

| Command | Tier / Lock | Purpose |
| :--- | :--- | :--- |
| `@{task}("gdrive-workspace.status") [--remote]` | `[SAFE]` / lockless | Read-only branch, watermarks, pending pushes/pulls, conflicts, and Git large-file warnings (offline by default) |
| `@{task}("gdrive-workspace.sync_cli") [paths...] [--pull\|--push] [--prefer local\|remote] [--delete] [--dry-run] [--confirm-large]` | `[CONDITIONAL]` / `gdws:sync` | Bidirectional or one-way 3-way sync; resolve conflicts with `--prefer local\|remote` |
| `@{task}("gdrive-workspace.watch") [on\|off]` | `[CONDITIONAL]` | Inspect or toggle local background polling/file-watcher sync |
| `@{task}("gdrive-workspace.init") <folder_id_or_url> [--local] [--rebind]` | `[CONDITIONAL]` / `gdws:sync` | Bind Drive root folder and pre-create `<repo_dir>/<default_branch>/`, `.trash/`, `<root>/README.md` (`--rebind` replaces binding) |
| `@{task}("gdrive-workspace.clean") [--days 30] [--dry-run]` | `[CONDITIONAL]` / `gdws:sync` | Purge (or preview) expired quarantine items (`storage.local://gdrive-workspace/quarantine/` and `<root>/.trash/`) and stale resumable uploads |

## @{num}() Guardrails

- **Never hand-create remote branch folders or edit `state.db` / `.yscb_workspace_state.json` outside `ScopedVfs`**; manage all sync and branch overlays solely via `gdrive-workspace sync`.
- **Large-Push Brake**: On `SECURITY_GATED` upload-size warnings, run `--dry-run` to inspect or widen `exclude`; pass `--confirm-large` only after developer confirmation.
- **Never create `.bak` / `.conflict` / `.gdwsignore` files**: Resolve conflicts via `gdrive-workspace sync [paths...] --prefer local|remote` (losing copy moves to symmetric quarantine). Read-only Core VFS spaces (e.g., unauthorized `module.source://`) safely yield `skipped_protected` on pull.
