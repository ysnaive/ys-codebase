# `gdrive-workspace` (YS-Codebase 2.0)

Zero-dependency Tier 0 Google Drive collaborative workspace, remote backup, and Model B+ non-VCS large-file synchronization module.

## Opt-In Sync Space (`/gdws_sync`)

`gdrive-workspace` ships with a zero-entry union anchor space (`gdrive-workspace/gdws_sync`, synthesized as `/gdws_sync`) and syncs **0 files by default** (fail-safe). Opt in explicitly by declaring `"gdws_sync"` in `config://core/contribute.json` (or an opt-in module's `contributes/core.json`), e.g. with `entries`, `exclude`, and `compose`.

## Daily CLI Commands

- `yscb gdrive-workspace sync [paths...] [--pull|--push] [--prefer local|remote] [--delete] [--dry-run] [--confirm-large]`
  - Pure 64-hex SHA-256 three-way reconciliation with `<root>/.yscb_workspace_state.json` `{s, q}` monotonic fast-forward bridging, `<root>/<repo_dir>/<branch>/` Sparse Overlay branches, and symmetric `.trash/` quarantine safety net.
- `yscb gdrive-workspace status [--remote] [--json]`
  - Lock-free read-only MVCC status snapshot (offline by default with explicit `offline` pending-pull note, `watch_paused_reason`, opt-in guidance, and conflict remediation; also backs the `yscb doctor` health probe).
- `yscb gdrive-workspace watch [on|off|toggle] [--json]`
  - Inspect or toggle local background automatic sync (`watch_enabled` in `config.local.json`) with prerequisite checks on `watch on` and automatic recovery after `yscb gcp auth login`.

## Setup & Maintenance Commands

- `yscb gdrive-workspace init <folder_id_or_url> [--local] [--rebind]`
  - Bind a Google Drive folder (supports My Drive and Shared Drives), scaffold `<repo_dir>/<default_branch>/`, `.trash/`, and unified `<root>/README.md`. Switching an existing workspace requires `--rebind`.
- `yscb gdrive-workspace clean [--days 30] [--dry-run]`
  - Remove (or preview with `--dry-run`) aged local/remote quarantine batches and expired resumable upload sessions (`> 7` days).

## Configuration (`GdriveWorkspaceConfig`)

| Field | Default | Layer | Description |
| :--- | :--- | :--- | :--- |
| `root_folder_id` | `""` | `config.project.json` | Bound Google Drive root folder ID |
| `repo_dir` | `"repo"` | `config.project.json` | Pure branch container folder name under Drive root |
| `default_branch` | `"main"` | `config.project.json` | Base branch folder name under `<repo_dir>/` |
| `branch_mode` | `"auto"` | `config.project.json` | `"auto"` (follow `.git/HEAD`) or `"flat-main"` |
| `exclude` | `[]` | `config.project.json` | Extra bilateral soft-ignore glob patterns |
| `include` | `[]` | `config.project.json` | Soft-ignore exemptions (never exempts hard security excludes) |
| `watch_enabled` | `false` | `config.local.json` | Local background watch switch |
| `git_large_file_warn_mb` | `50` | `config.project.json` | Advisory warning threshold for oversized files outside `.gitignore` (`<= 0` disables) |

## Public SDK (`yscb.gdrive_workspace.sdk`)

- `GDWS_SYNC_REF` (`SyncInput -> SyncOutput`), `GDWS_STATUS_REF` (`StatusInput -> StatusOutput`), `GDWS_CLEAN_REF` (`CleanInput -> CleanOutput`).
- Structured diagnostic DTOs: `ConflictItem`, `LargeFileWarning`.
- Optional VS Code integration (`contributes/vscode-support.json`): fixed-height `Google Drive Workspace` dashboard (`render_mode="dashboard"`), conditional status bar, conflict-only Problems diagnostics, and zero-wake offline snapshots (gracefully headless when `vscode-support` is absent).
