### Google Drive Collaborative Workspace (`gdrive-workspace`)

- **Role**: Opt-in (`/gdws_sync`) bidirectional 3-way cloud sync, off-site backup, and Model B+ large-file routing with zero workspace `.bak`/`.trash`/Shortcut clutter.
- **Daily Commands**:
  - `@{task}("gdrive-workspace.sync_cli") [paths...] [--pull|--push] [--prefer local|remote] [--delete] [--dry-run] [--confirm-large]` — Bidirectional or one-way 3-way sync.
  - `@{task}("gdrive-workspace.status") [--remote]` — Lockless, read-only status (offline by default).
  - `@{task}("gdrive-workspace.watch") [on|off|toggle]` — Inspect or toggle local background watcher.
- **Management**: `@{task}("gdrive-workspace.init") <folder_id_or_url> [--local] [--rebind]` (bind or replace Drive root), `@{task}("gdrive-workspace.clean") [--days 30] [--dry-run]` (purge expired quarantine & stale resumable uploads).
