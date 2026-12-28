# `vscode-support` 2.0 — VS Code 工作區投影、Pylance SDK 橋接與路線 A 本地擴充

`vscode-support`（CLI 別名 `vscode`，公開契約 `yscb.vscode_support.sdk`）為 YS-Codebase 2.0 官方選配 IDE 整合模組，採「純標準庫 Python 靜態工作區投影器 + VS Code 1.89+ 原生工作區本地擴充（路線 A）」雙半部架構，提供多專案版本隔離、Dev Container 同域共置與零全域 `.vsix` 污染體驗。

---

## 1. 核心能力

1. **防 `yscb.py` 遮蔽之 Regular Package SDK 型別橋接**：
   - 於 `cache://@/typings/yscb/` 鏡像所有活躍模組之 `sdk.py` 與 `sdk/` 子套件並配置 `python.analysis.stubPath`（優先於根目錄 `./yscb.py`），同時將活躍模組源碼根目錄與已啟用 Tier 1 虛擬環境 `site-packages` 合併至 `python.analysis.extraPaths`。
2. **單檔級 JSON Schema 投影與無損 JSONC 修補**：
   - 消費 `core.schema.inspect` 與 `json_schemas` 擴充點物化 `project://.vscode/schemas/`，並以 Token-Preserving 局部修補引擎維護 `.vscode/settings.json` 之 6 個託管頂層鍵，100% 保留手寫註解、非託管設定與既有非託管尾逗號。
3. **路線 A 本地擴充（`project://.vscode/extensions/yscb-vscode/`）**：
   - 隨工作區動態合成含 `"extensionKind": ["workspace"]` 與品牌圖示之 `package.json`，提供 0px 固定寬度底部狀態列（`<icon> YSCB`＋Hover 遙測與快捷動作；遇退化或未確認背景錯誤切換為紅色錯誤膠囊並附 `Copy`/`Close`/`Daemon Log` 錯誤日誌懸浮卡，按 Daemon `boot_id` 獨立記帳）、精簡定高 `Daemon & Runtime` 儀表板（含 `HEALTH` 錯誤日誌懸浮卡、`IN-FLIGHT` 詳情、懸停標題動作與 **`YSCB Console` 互動指令／全域活動串流終端**）、居中之貢獻模組視圖（支援 `tree`/`dashboard` 雙渲染模式、`ViewHeaderCard` 麵包屑／步驟 `n / m` 不裁切進度與 KPI、通用檔案／目錄右鍵選單與選配 `vscode.git` 變動檔清單）、獨立 `Daemon Profiling` 視圖與置底 `Modules & Config`（VS Code Settings 風格雙層 Config GUI 與本機 `hidden_modules` 零重載折疊隱藏開關），以及 `Contributes 2.0` 宣告式業務視圖／狀態列／Problems 診斷底座。
   - 嚴格休眠零喚醒、在線背景觀測零 Idle TTL 污染、機密欄位零 `argv` 暴露與免 Shell 真實 PTY 執行。
4. **完全可逆拆卸**：
   - 執行 `yscb vscode revert` 或移除 `vscode-support` 自身時，完整還原 2.0 託管設定並清除 `.vscode/schemas/`、`.vscode/extensions/yscb-vscode/` 與 `cache://@/typings/`。

---

## 2. CLI 指令速查

```bash
# 唯讀檢視 [STATUS]：比對 .vscode/settings.json 託管狀態、SDK 橋接、Schema 數與本地／模組擴充雜湊漂移
python yscb.py vscode status [--json]

# 同步 Pylance SDK 橋接、JSON Schema、.vscode/settings.json 與路線 A 本地擴充（亦提供 yscb doctor 探針）
python yscb.py vscode sync [--dry-run] [--json]

# 乾淨移除所有 2.0 託管設定、.vscode/schemas/、本地擴充與 typings 橋接
python yscb.py vscode revert [--json]
```

首次於受信任工作區完成 `yscb vscode sync` 後，於 VS Code 擴充推薦區點擊一次 **Install Workspace Extension** 即可僅在當前工作區啟用 `yscb-vscode`。

---

## 3. 組態欄位（`VscodeSupportConfig`）

| 欄位 | 型別 | 預設值 | 說明 |
| :--- | :--- | :--- | :--- |
| `auto_sync` | `bool` | `true` | 是否於工作區重載或組態變更事件時自動執行同步 |
| `sync_local_extension` | `bool` | `true` | 是否物化 `.vscode/extensions/yscb-vscode/`（設為 `false` 時自動清理） |
| `sync_pylance_stubs` | `bool` | `true` | 是否生成 `cache://@/typings/yscb/` 並配置 `stubPath`（設為 `false` 時自動清理） |
| `status_poll_ms` | `int` | `2000` | 視窗聚焦且 Daemon 在線時之狀態刷新毫秒數（範圍 `500`～`30000`） |
| `hidden_modules` | `tuple[str, ...]` | `()` | 本機零重載隱藏指定模組之貢獻 UI 與背景輪詢（不影響 Pylance `yscb.<mod>.sdk` 橋接） |

---

## 4. `Contributes 2.0` 擴充點（`contributes/vscode-support.json`）

下游模組可零前端程式碼宣告以下四個擴充點（所有鍵名與 `ViewActionSpec.id` 必符合 `^[a-z][a-z0-9_]{0,63}$`）：

- `views`（`Mapping[str, ContributedViewSpec]`）：側邊欄可折疊原生 TreeView 或宣告式儀表板（`render_mode: "tree" | "dashboard"`，支援 `ViewHeaderCard` 麵包屑／步驟進度／KPI 指標），由唯讀 `SAFE` `@task` 回傳 `ViewTreeResponse`。
- `status_bar`（`Mapping[str, ContributedStatusBarSpec]`）：狀態列膠囊徽章，回傳 `StatusBarBadgeResponse`。
- `json_schemas`（`Mapping[str, JsonSchemaBindingSpec]`）：自訂 `fileMatch` 與 `schema_uri` 綁定。
- `diagnostics`（`Mapping[str, ContributedDiagnosticsSpec]`）：VS Code Problems 面板批次診斷回報，回傳 `WorkspaceDiagnosticsResponse`。
