### `vscode-support` 組態健檢項目

- **組態檔位置**：專案層 `config://vscode-support/config.project.json`；本機層 `config.local://vscode-support/config.local.json`。
- **關鍵欄位檢核**：
  - `auto_sync`（預設 `true`）：若不希望重載自動更新 `.vscode/`，可改為 `false` 改採手動 `python yscb.py vscode sync`。
  - `sync_local_extension`（預設 `true`）：純非 VS Code 環境或無需側邊欄面板時，可於本機層覆寫為 `false` 自動清理 `.vscode/extensions/yscb-vscode/`。
  - `sync_pylance_stubs`（預設 `true`）：若已在 `pyrightconfig.json`、`pyproject.toml` 或 `.vscode/settings.json` 手寫自訂 `stubPath`，`vscode status` 會回報衝突告警並保留使用者設定。
  - `status_poll_ms`（預設 `2000`，範圍 `500`～`30000`）：建議僅於本機層依開發機負載調整在線心跳週期。
  - `hidden_modules`（預設 `[]`）：建議於本機層設定以零重載收合暫時不關心的業務模組貢獻 UI 與背景輪詢（不影響 Pylance `yscb.<mod>.sdk` 型別補全）。
- **Dev Container 建議**：於 `devcontainer.json` 設定 `"init": true` 回收背景子進程；同一時間僅於宿主机或容器其中一端啟動常駐 Daemon。
