### `vscode-support` Configuration Checklist

- **Config Files**: `config://vscode-support/config.project.json` (project) and `config.local://vscode-support/config.local.json` (local).
- **Key Fields**:
  - `auto_sync` (`true`): Set `false` to disable auto-updates to `.vscode/` on reload and run `python yscb.py vscode sync` manually.
  - `sync_local_extension` (`true`): Override `false` locally in non-VS Code setups to auto-clean `.vscode/extensions/yscb-vscode/`.
  - `sync_pylance_stubs` (`true`): Existing manual `stubPath` in `pyrightconfig.json`, `pyproject.toml`, or `.vscode/settings.json` triggers a `vscode status` conflict warning and is preserved.
  - `status_poll_ms` (`2000`, range `500`–`30000`): Tune locally for heartbeat cadence based on machine load.
  - `hidden_modules` (`[]`): Set locally to hide unneeded module UI/polling with zero reload (preserves Pylance `yscb.<mod>.sdk` completion).
- **Dev Container**: Set `"init": true` in `devcontainer.json` to reap child processes; run the Daemon on one side (host or container) only.
