### `vscode-support`（VS Code 工作區投影與本地擴充）

- **核心定位**：投影 Pylance Regular Package SDK 橋接、單檔 JSON Schema、無損 JSONC `.vscode/settings.json` 與路線 A 本地工作區擴充（`.vscode/extensions/yscb-vscode/`）。
- **黃金用法**：
  - 檢查現況：`python yscb.py vscode status`
  - 預覽同步差異：`python yscb.py vscode sync --dry-run`
  - 執行完整投影：`python yscb.py vscode sync`
  - 可逆還原拆卸：`python yscb.py vscode revert`
- **擴充點接入**：下游模組可於 `contributes/vscode-support.json` 宣告 `views`、`status_bar`、`json_schemas` 與 `diagnostics`，並自 `yscb.vscode_support.sdk` 匯入 `ViewProtocol v1` 強型別 DTO。
