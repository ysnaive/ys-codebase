### `vscode-support` — VS Code Workspace Projection & Local Extension

- **Role**: Projects the Pylance Regular Package SDK bridge, single-file JSON Schemas, lossless JSONC `.vscode/settings.json`, and local workspace extension (`.vscode/extensions/yscb-vscode/`).
- **Commands**:
  - `@{task}("vscode-support.status")` — Inspect settings, schemas, SDK bridge, and local extension status.
  - `@{task}("vscode-support.sync") [--dry-run]` — Preview diff (`--dry-run`) or apply full workspace projection.
  - `@{task}("vscode-support.revert")` — Reversibly strip managed VS Code settings and generated artifacts.
- **Extensions**: Modules contribute `views`, `status_bar`, `json_schemas`, and `diagnostics` in `contributes/vscode-support.json` using typed `ViewProtocol v1` DTOs from `yscb.vscode_support.sdk`.
