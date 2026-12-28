### Google Drive Collaborative Workspace (`gdrive-workspace`)

- **Role**: Opt-in (`/gdws_sync`) bidirectional 3-way cloud sync, off-site backup, and Model B+ large-file routing with zero workspace `.bak`/`.trash`/Shortcut clutter.
- **Daily Commands**:
  - `@{task}("gdrive-workspace.sync_cli")`: `yscb gdrive-workspace sync [paths...] [--pull|--push] [--prefer local|remote] [--delete] [--dry-run] [--confirm-large]`
  - `@{task}("gdrive-workspace.status")`: `yscb gdrive-workspace status [--remote]` (lockless, read-only, offline by default)
  - `@{task}("gdrive-workspace.watch")`: `yscb gdrive-workspace watch [on|off]` (toggle local background watcher)
- **Management**: `@{task}("gdrive-workspace.init")` (bind / `--rebind` Drive root), `@{task}("gdrive-workspace.clean")` (purge expired quarantine & stale resumable uploads).
