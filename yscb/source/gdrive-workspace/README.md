# `gdrive-workspace` (YS-Codebase 2.0)

Zero-dependency Tier 0 Google Drive collaborative workspace, remote backup, and Model B+ non-VCS large-file synchronization module (`alias: gdws`).

## Daily CLI Commands

- `yscb gdws sync [paths...] [--pull|--push] [--prefer local|remote] [--delete] [--dry-run] [--confirm-large]`
  - Pure 64-hex SHA-256 three-way reconciliation with `_workspace_state.json` `{s, q}` monotonic fast-forward bridging, Sparse Overlay branches, and symmetric quarantine safety net.
- `yscb gdws status [--remote] [--json]`
  - Lock-free read-only MVCC status snapshot (offline by default; zero SQLite writes).
- `yscb gdws watch [on|off] [--json]`
  - Inspect or toggle local background automatic sync (`watch_enabled` in `config.local.json`).

## Setup & Maintenance Commands

- `yscb gdws init <folder_id_or_url> [--local] [--rebind]`
  - Bind a Google Drive folder (supports My Drive and Shared Drives). Switching an existing workspace requires `--rebind`.
- `yscb gdws clean [--days 30] [--delete]`
  - Remove aged local/remote quarantine batches and expired resumable upload sessions (`> 7` days).

## Configuration (`GdriveWorkspaceConfig`)

| Field | Default | Layer | Description |
| :--- | :--- | :--- | :--- |
| `root_folder_id` | `""` | `config.project.json` | Bound Google Drive root folder ID |
| `branch_mode` | `"auto"` | `config.project.json` | `"auto"` (follow `.git/HEAD`) or `"flat-main"` |
| `exclude` | `[]` | `config.project.json` | Extra bilateral soft-ignore glob patterns |
| `include` | `[]` | `config.project.json` | Soft-ignore exemptions (never exempts hard security excludes) |
| `watch_enabled` | `false` | `config.local.json` | Local background watch switch |
| `git_large_file_warn_mb` | `50` | `config.project.json` | Advisory warning threshold for oversized files outside `.gitignore` (`<= 0` disables) |

## Public SDK (`yscb.gdrive_workspace.sdk`)

- `GDWS_SYNC_REF` (`SyncInput -> SyncOutput`), `GDWS_STATUS_REF` (`StatusInput -> StatusOutput`), `GDWS_CLEAN_REF` (`CleanInput -> CleanOutput`).
- Structured diagnostic DTOs: `ConflictItem`, `LargeFileWarning`.
