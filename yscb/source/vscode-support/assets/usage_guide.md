### `vscode-support` — VS Code Workspace Projection & Local Extension

- **Role**: Projects the Pylance Regular Package SDK bridge, single-file JSON Schemas, lossless JSONC `.vscode/settings.json`, and local workspace extension (`.vscode/extensions/yscb-vscode/`).
- **Commands**:
  - Status: `python yscb.py vscode status`
  - Dry-run diff: `python yscb.py vscode sync --dry-run`
  - Full sync: `python yscb.py vscode sync`
  - Revert: `python yscb.py vscode revert`
- **Extensions**: Modules contribute `views`, `status_bar`, `json_schemas`, and `diagnostics` in `contributes/vscode-support.json` using typed `ViewProtocol v1` DTOs from `yscb.vscode_support.sdk`.
