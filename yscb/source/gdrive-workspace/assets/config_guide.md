### `gdrive-workspace` Configuration Checklist

- **Files & Opt-In**: `config://gdrive-workspace/config.project.json`, `config.local://gdrive-workspace/config.local.json`, and `"gdws_sync"` in `config://core/contribute.json` (undeclared `/gdws_sync` fails safe with 0 files).
- **Core Fields**:
  - `root_folder_id`: Bound Drive root ID (set via `yscb gdrive-workspace init <folder_id_or_url>`; `--rebind` to replace).
  - `repo_dir` / `default_branch`: Remote branch-container folder (default `"repo"`) and base branch folder (default `"main"`).
  - `branch_mode`: `"auto"` (tracks `.git/HEAD`, falls back to `default_branch`) or `"flat-main"`.
  - `exclude` / `include`: Soft-ignore/exemption globs over default build excludes (cannot exempt hard security excludes like `.env`, `*.key`).
  - `watch_enabled` (local): Toggle background auto-sync.
  - `git_large_file_warn_mb`: Non-blocking warning threshold for Git-tracked large files (default `50` MiB; `<= 0` disables).
- **Verify**: Run `@{task}("gdrive-workspace.status")` — confirm aligned watermarks, 0 `large_git_file_warnings`, and 0 `conflicts`.
