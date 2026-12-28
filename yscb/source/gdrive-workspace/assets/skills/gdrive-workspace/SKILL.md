---
name: gdrive-workspace
description: "Sync, bind, and clean Google Drive 2.0 collaborative workspaces: bidirectional 3-way sync, Model B+ large-file routing, quarantine cleanup, and watcher control. Trigger when: initializing, syncing, or resolving Drive conflicts/warnings."
compatibility: "Requires gcp-support OAuth credentials and gdws_sync space in config://core/contribute.json."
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

## @{num}() Guardrails & Destructive-Action Confirmation

- **Mandatory `--dry-run` + Confirmation Card + End Turn**:
  - **`sync --delete`**: Directly deletes target files **bypassing quarantine** (irreversible). Run `@{task}("gdrive-workspace.sync_cli") ... --delete --dry-run` first.
  - **`clean` (live)**: Permanently purges expired local/remote quarantine and stale resumable uploads. Run `@{task}("gdrive-workspace.clean") --dry-run` first.
  - **`init --rebind`**: Replaces the active Drive root binding (`root_folder_id`). Verify target folder and current state via `@{task}("gdrive-workspace.status")` first.
  - Before executing any of the three above, present this card and **End Turn** for explicit developer approval:

```markdown
### Drive High-Impact Action Confirmation Card
- **Action & Exact Command**: [`sync --delete` | `init --rebind` | live `clean`]
- **Preview / Scope**: [dry-run delete/purge counts or old -> new `root_folder_id`]
- **Irreversible Impact**: [bypasses quarantine / permanently purges quarantine / switches remote root]
```

- **Large-Push Brake**: On `SECURITY_GATED` upload-size warnings, run `--dry-run` to inspect or widen `exclude`; pass `--confirm-large` only after developer confirmation.
- **Managed State Only**: Never hand-create remote branch folders, edit `state.db` / `.yscb_workspace_state.json`, or create `.bak` / `.conflict` / `.gdwsignore` files; resolve conflicts solely via `@{task}("gdrive-workspace.sync_cli") [paths...] --prefer local|remote`.

## Common Gotchas

- **Zero files synced on first run**: `/gdws_sync` is opt-in and fails safe with 0 files until `"gdws_sync"` is declared in `config://core/contribute.json`.
- **Conflict resolution vs. `--delete`**: `--prefer local|remote` moves the losing copy to symmetric quarantine, whereas `--delete` permanently removes files without quarantine.
- **Protected VFS spaces on pull**: Read-only Core VFS spaces (e.g., unauthorized `module.source://`) safely report `skipped_protected` rather than overwriting protected files.
