---
doc_type: "coding.reference"
status: "active"
source_paths:
  - "yscb/source/vscode-support/sdk.py"
  - "yscb/source/vscode-support/module_entry.py"
  - "yscb/source/vscode-support/contributes/core.json"
  - "yscb/source/vscode-support/contributes/dev.json"
  - "yscb/source/vscode-support/contributes/vscode-support.json"
  - "yscb/source/vscode-support/contributes/knowledge-db.json"
  - "yscb/source/vscode-support/contributes/agents-workflow.json"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./design.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-28"
---

# `vscode-support` 2.0 精確查表規格 (`reference`)

本手冊彙整 `vscode-support` 2.0 的 CLI 指令、組態契約、`Contributes 2.0` 擴充點與 `ViewProtocol v1` 公開 SDK 簽名。

---

## 1. CLI 指令與事件／驗證器路由

| 入口 | `TaskId` | 安全等級 | 鎖與併發 | 核心行為 |
| :--- | :--- | :---: | :---: | :--- |
| `yscb vscode status [--json]` | `vscode-support.status` | `SAFE` | 無鎖唯讀 | 輸出 `[STATUS]` 模式，比對 `.vscode/settings.json` 託管鍵、Schema、`typings/yscb/` 與本地／模組擴充雜湊漂移 |
| `yscb vscode sync [--dry-run] [--json]` | `vscode-support.sync` | `CONDITIONAL` | `vscode:sync` (`SERIALIZE`) | 同步 SDK 橋接、Schema、JSONC 設定與路線 A 本地擴充（首次物化附擴充安裝提示，停用時反向清理） |
| `yscb vscode revert [--json]` | `vscode-support.revert` | `CONDITIONAL` | `vscode:sync` (`SERIALIZE`) | 移除 2.0 託管設定並刪除 `.vscode/schemas/`、本地擴充與 `cache://@/typings/` |
| `@on_event(WORKSPACE_RELOADED_EVENT)` | `vscode-support.on_reloaded` | `SAFE` | `vscode:sync` (`SERIALIZE`) | `auto_sync=True` 時執行同步對帳（失敗顯式記日誌並拋錯） |
| `@on_event(CONFIG_CHANGED_EVENT)` | `vscode-support.on_config_changed` | `SAFE` | `vscode:sync` (`SERIALIZE`) | `auto_sync=True` 時執行同步對帳（失敗顯式記日誌並拋錯） |
| `contributes/core.json` `health_checks` | `vscode-support.health_check` | `SAFE` | 無鎖唯讀 | 註冊至 `core` `health_checks` 擴充點，供 `yscb doctor` 檢測投影漂移 |
| `@on_event(MODULE_REMOVING_EVENT)` | `vscode-support.on_self_removing` | `SAFE` | `vscode:sync` (`SERIALIZE`) | 僅當 `"vscode-support" in payload.modules` 時觸發完整 `revert` |
| `contributes/dev.json` `check_validators` | `vscode-support.validate_contributes_and_bundle` | `SAFE` | 無鎖唯讀 | 校驗 `CONTRIB_ID_PATTERN`、動作 ID 唯一性與 `bundle_manifest.json` 源文件 SHA-256 |

---

## 2. 組態契約 (`VscodeSupportConfig`)

| 欄位 | 型別 | 預設值 | 範圍與約束 |
| :--- | :--- | :---: | :--- |
| `auto_sync` | `bool` | `True` | 控制重載／組態變更事件是否自動同步 |
| `sync_local_extension` | `bool` | `True` | `False` 時自動移除 `.vscode/extensions/yscb-vscode/` |
| `sync_pylance_stubs` | `bool` | `True` | `False` 時自動移除 `cache://@/typings/` 與受管 `stubPath` |
| `status_poll_ms` | `int` | `2000` | 必須為純整數且介於 `[500, 30000]`，否則拋 `ValueError` |
| `hidden_modules` | `tuple[str, ...]` | `()` | 每個元素必符合 `MODULE_ID_PATTERN`（`^[a-z][a-z0-9_-]{0,63}$`）並去重排序；零重載隱藏對應模組貢獻 UI 且不影響 Pylance 橋接 |

---

## 3. `Contributes 2.0` 四大擴充點 (`VSCODE_EXTENSION_POINTS`)

所有擴充點字典鍵名與 `ViewActionSpec.id` 皆強制受 `CONTRIB_ID_PATTERN`（`^[a-z][a-z0-9_]{0,63}$`）約束：

| 擴充點 | `payload_type` | `MergeStrategy` | 說明 |
| :--- | :--- | :---: | :--- |
| `views` | `Mapping[str, ContributedViewSpec]` | `MERGE` | 側邊欄原生 TreeView 或宣告式儀表板（`title`, `provider_task`, `watch_globs`, `order`, `offline_snapshot_uri`, `render_mode`, `include_git_changes`, `git_changes_exclude_uris`, `header_actions`, `item_actions`） |
| `status_bar` | `Mapping[str, ContributedStatusBarSpec]` | `MERGE` | 狀態列膠囊徽章（`provider_task`, `watch_globs`, `offline_snapshot_uri`, `alignment`, `priority`） |
| `json_schemas` | `Mapping[str, JsonSchemaBindingSpec]` | `MERGE` | 自訂 JSON `file_match` 至 `schema_uri` 綁定 |
| `diagnostics` | `Mapping[str, ContributedDiagnosticsSpec]` | `MERGE` | Problems 面板批次診斷提供者（`title`, `provider_task`, `watch_globs`） |

---

## 4. `yscb.vscode_support.sdk` 公開常數與 DTO

- **常數與驗證器**：`VIEW_PROTOCOL_VERSION = 1`、`MAX_VIEW_TREE_DEPTH = 12`、`MAX_VIEW_TOTAL_NODES = 1000`、`CONTRIB_ID_PATTERN`、`MODULE_ID_PATTERN`、`validate_contrib_identifier`。
- **ViewProtocol v1 回傳與宣告 DTO**：`ViewTreeResponse`（含選配 `header_card: ViewHeaderCard | None`）、`ViewHeaderCard`（支援 `title` / `subtitle` / `badge` / `badge_tone`、傘狀父層麵包屑 `breadcrumb_label` / `breadcrumb_tooltip` / `breadcrumb_command` / `breadcrumb_resource_uri`、步驟進度 `progress_done` / `progress_total` / `progress_label`、告警 `alert_text` / `alert_tone`、`metrics` 及 `resource_uri` / `resource_kind` / `command` / `action_ids` / `action_args`）、`ViewMetricItem`、`ViewNode`（支援 `resource_uri` / `resource_kind` 啟用通用檔案與目錄右鍵選單）、`ViewNodeCommand`（`open_file` 支援選配 `preview: bool = False` / `open_diff` / `run_task` / `pick_and_run` / `open_config`）、`ViewActionSpec`（`task_id` 與 `local_command` 互斥，支援 `confirm_message` 與 `run_in_terminal`）、`QuickPickItemSpec`、`StatusBarBadgeResponse`、`WorkspaceDiagnosticsResponse`、`WorkspaceDiagnosticItem`。
- **任務輸入輸出與 `TaskRef`**：`VscodeSyncInput`、`VscodeProjectionReport`（繼承 `HumanRenderable`）、`VSCODE_STATUS_REF`、`VSCODE_SYNC_REF`、`VSCODE_REVERT_REF`。
