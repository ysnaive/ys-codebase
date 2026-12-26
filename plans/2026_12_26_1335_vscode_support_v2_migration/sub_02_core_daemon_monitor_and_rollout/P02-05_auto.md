# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan: P02–P05)

> **建立日期**：2026-12-26  
> **上游需求**：[P01_requirements_spec.md](./P01_requirements_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. **Python 契約與合成層（`sdk.py` → `ext_synthesizer.py`）**：`VscodeSupportConfig` 擴充 `hidden_modules: tuple[str, ...]`（去重排序＋模組 ID 驗證）；`synthesize_local_extension` 將 `hidden_modules` 投影至 `yscb-workspace.json` 並在 `package.json` 註冊 `yscb.hideModule` / `yscb.unhideModule`（綁定 `yscb.modulesConfig` 行內眼睛按鈕）、`yscb.daemonStatusBarMenu` 與 `yscb.openLatestDaemonLog` 命令；`stub_bridge.py` 刻意不讀取 `hidden_modules`，保證 Pylance `yscb.<mod>.sdk` 永遠不受個人隱藏開關影響。
  2. **TS 本地擴充層（`types.ts` → `offlineStore.ts` → `viewCoordinator.ts` → `extension.ts`）**：
     - `offlineStore.ts`：新增無句柄 `findLatestLogUri(realYscbRoot, subdir)` 與 `readRecentPerfLogs` 附帶來源檔相對 URI（`cache://logs/perf/<file>`）。
     - `viewCoordinator.ts`：擴充 `buildDaemonRuntimeNodes` 完整投影 `DaemonStatusSnapshot` 全遙測（`uptime_sec`、`degraded_modules`、`quiesce_state`、`active_locks`、`recent_background_errors`、`in_flight_tasks` 之 `priority`/`trace_id`、`WorkerProcessSnapshot` 之 `group`/`alive`/`peak_rss_mb`/`recycle_count`）與 `Logs & Diagnostics` 節點；新增純函式 `buildDaemonStatusBarState`、`computeNextHiddenModules`、`isModuleUiHidden` 及 `RefreshCoordinator.setSuspended`。
     - `extension.ts`：掛載 Core Daemon 底部 `StatusBarItem`（共用單次 `CONTROL_STATUS` 輪詢，零新增 RPC）；掛載 `hidden_modules` 零重載過濾與 `Modules & Config` 行內眼睛按鈕寫回 `config.local`（`core.config.set --local`）。
  3. **母倉治理與實機落地層**：新增 `yscb/config/agents-workflow/skills/dev-mod-vscode-support/SKILL.md` 並透過 `contribute.json` + `snippets/dev_mod_routing.md` + `aw release` 注入 `AGENTS.md`；安裝 `vscode-support@build`、清理母倉 `.vscode/settings.json` 1.x `_yscb_managed` 殘留並執行 `vscode sync`。
- **測試策略歸類**：`功能擴充` → 既有子系統測試檔擴充：`yscb/source/vscode-support/tests/test_ext_synthesizer.py`（`hidden_modules` 校驗／去重／manifest 輸出與 Pylance 隔離）、`yscb/source/vscode-support/extension_src/test/extension.test.mjs`（Daemon 全遙測上樹、狀態列狀態機、最新日誌定位、`RefreshCoordinator.setSuspended` 與 `computeNextHiddenModules`），以及 `dev check --all --strict`、`aw compile` 與母倉實機 `vscode sync` 冪等驗收。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/vscode-support/sdk.py` | Modify | 新增 `MODULE_ID_PATTERN` 與 `VscodeSupportConfig.hidden_modules` 校驗與去重正規化 |
| `yscb/source/vscode-support/configurable/config.project.json.tmpl` | Modify | 預設組態範本補列 `"hidden_modules": []` |
| `yscb/source/vscode-support/vscode_support/ext_synthesizer.py` | Modify | 輸出 `hidden_modules` 至 `yscb-workspace.json`，註冊 Daemon 狀態列選單／日誌／模組隱藏命令與行內選單 |
| `yscb/source/vscode-support/extension_src/src/types.ts` | Modify | 擴充 `WorkspaceManifest.hidden_modules`、`DaemonStatusBarState` 與 `PerfTimingRow.source_uri` |
| `yscb/source/vscode-support/extension_src/src/offlineStore.ts` | Modify | 新增 `findLatestLogUri`（無句柄定位最新 `.jsonl`）並為磁碟 Perf 紀錄附帶 `source_uri` |
| `yscb/source/vscode-support/extension_src/src/viewCoordinator.ts` | Modify | 擴充 `buildDaemonRuntimeNodes`、新增 `buildDaemonStatusBarState`、`computeNextHiddenModules`、`RefreshCoordinator.setSuspended` |
| `yscb/source/vscode-support/extension_src/src/extension.ts` | Modify | 接線 Core Daemon 底部狀態列膠囊、快速選單、日誌直開、`hidden_modules` 零重載過濾與行內眼睛切換 |
| `yscb/source/vscode-support/assets/extension/{dist/extension.js,bundle_manifest.json}` | Modify | 重新編譯單檔 bundle 並同步 SHA-256 清單 |
| `yscb/source/vscode-support/tests/test_ext_synthesizer.py` | Modify | 補測 `VscodeSupportConfig.hidden_modules` 驗證、去重、`yscb-workspace.json` 輸出與 Pylance 橋接不受影響 |
| `yscb/source/vscode-support/extension_src/test/extension.test.mjs` | Modify | 補測 Daemon 全遙測節點、狀態列狀態機、最新日誌定位、`setSuspended` 與 `hidden_modules` 計算 |
| `yscb/config/agents-workflow/skills/dev-mod-vscode-support/SKILL.md` | New | 母倉被動攔截開發手冊 |
| `yscb/config/agents-workflow/{contribute.json,snippets/dev_mod_routing.md}` | Modify | 登記 `dev-mod-vscode-support` 與 `AGENTS.md` 強制路由列 |
| `.vscode/settings.json` | Modify | 清除 1.x `_yscb_managed` 與舊 `./ys_codebase/...` 殘留，交由 `yscb vscode sync` 2.0 冪等接管 |

- **ADR-01（`hidden_modules` 單一真相與內建防鎖死）**：`hidden_modules` 存於標準 `VscodeSupportConfig`（團隊可設預設、個人透過 `config.local` 覆寫），前端點選眼睛按鈕直接複用既有 `saveConfigField(..., local=true)` 持久化並同步記憶體集合達成零重載隱藏；`core` 與 `vscode-support` 內建系統視圖永不被隱藏以避免無法回復；`stub_bridge.py` 完全不讀取 `hidden_modules`，確保 Pylance 型別補全零退化。
- **ADR-02（Daemon 狀態列共用單次 `CONTROL_STATUS` 輪詢）**：Core Daemon 狀態列直接由 `refreshBuiltins()` 既有 `latestSnap` 驅動，零額外 RPC 與零 Idle TTL 污染；休眠態點擊僅開 QuickPick 選單而非自動喚醒 Daemon。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
MODULE_ID_PATTERN: Final[re.Pattern[str]]

@dataclass(frozen=True, slots=True)
class VscodeSupportConfig:
    auto_sync: bool = True
    sync_local_extension: bool = True
    sync_pylance_stubs: bool = True
    status_poll_ms: int = 2000
    hidden_modules: tuple[str, ...] = ()
```

```ts
export interface DaemonStatusBarState {
  text: string;
  tooltip: string;
  severity: "normal" | "warning" | "error";
}

export interface DaemonLogShortcuts {
  latestDaemonLogUri: string | null;
  latestPerfLogUri: string | null;
}

export function findLatestLogUri(realYscbRoot: string, subdir: "daemon" | "perf"): string | null;
export function buildDaemonStatusBarState(connectionState: string, snap: DaemonStatusSnapshot | null): DaemonStatusBarState;
export function buildDaemonRuntimeNodes(connectionState: string, snap: DaemonStatusSnapshot | null, logs?: DaemonLogShortcuts): ViewNode[];
export function computeNextHiddenModules(current: readonly string[], modId: string, hide: boolean): string[];
```

- **錯誤與例外契約**：`VscodeSupportConfig.__post_init__` 遇非 `tuple`、非 `str` 元素或不符 `MODULE_ID_PATTERN` 者拋出 `ValueError`；`findLatestLogUri` 遇目錄不存在／無 `.jsonl` 回傳 `null`；開啟日誌一律經 `resolveSandboxedUri` 攔截越界與 symlink（拋 `ACCESS_DENIED`），不存在檔案顯示提示而不崩潰。
- **Bottom-Up 實作順序**：`sdk.py` & `config.project.json.tmpl` → `ext_synthesizer.py` → `types.ts` → `offlineStore.ts` → `viewCoordinator.ts` → `extension.ts` → `npm run typecheck && npm run build && npm test` → Python/TS 補測 → `dev-mod-vscode-support` 技能與 `aw release` → `dev build` / `install @build` / 清理 `.vscode/settings.json` / `vscode sync`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若將 `hidden_modules` 過濾誤做在 Python `package.json` 合成期，隱藏／顯示會被迫重新跑 `vscode sync` 並重載 VS Code 視窗；解法是 `package.json` 維持靜態宣告全部已安裝模組貢獻，改由 `extension.ts` 在執行期依 `hiddenModules` 集合與 `RefreshCoordinator.setSuspended` 即時清空並暫停輪詢，實現真正的零重載切換。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/vscode-support/{spec,design,reference}.md`、`yscb/source/vscode-support/{README.md,assets/config_guide.md}` | Modify | 留待 `kdb.sync-docs` / `code.p07` 同步 `hidden_modules`、Daemon 全遙測與狀態列說明 |
| **微觀 (Docstrings)** | `sdk.py`、`ext_synthesizer.py`、`viewCoordinator.ts`、`offlineStore.ts` | Modify | 補齊公開契約 Docstring 與 Why-Driven 註解（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `VscodeSupportConfig.hidden_modules` 與 `ext_synthesizer.py` 清單／命令合成（對應 `FR-04`, `EC-02`）
- [x] **TASK-02**：實作 Core Daemon 全遙測上樹、底部狀態列常駐膠囊、日誌直開與 `hidden_modules` 零重載過濾並重建 bundle（對應 `FR-01`, `FR-02`, `FR-03`, `FR-04`, `EC-01`, `EC-03`, `NFR-01`）
- [x] **TASK-03**：建立 `dev-mod-vscode-support` 被動攔截技能並完成 `aw compile && aw release`（對應 `FR-05`）
- [x] **TASK-04**：補寫 Python 與 Node.js TS 自動化測試並執行全量回歸與 Pre-UX 靜態盲審（對應 `NFR-02`, `NFR-03`）
- [x] **TASK-05**：母倉安裝 `vscode-support@build`、清理 `.vscode/settings.json` 1.x 殘留並執行 `yscb vscode sync` 驗證冪等（對應 `FR-06`, `EC-04`）
- [x] **TASK-DOC**：同步更新新增／異動公開介面 Docstrings 與 Why-Driven 註解（中觀 `docs/` 留待 `code.p07` 對齊）

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 / TASK-04 | Minor | Pre-UX 盲審檢出 `ContainerState` 小寫 `"ready"`、側邊欄隱藏時狀態列凍結、休眠態 Config GUI 本機儲存覆寫與 7 項細部防護，已全數原地修正並補測重建 | 已修正並重過全量測試 |
| UX-Polish | Minor | 依開發者實機回饋精簡側邊欄（2 面板＋收折 `URI Spaces`＋0 筆動態區塊免洗版）、左側狀態列一鍵啟停按鈕、眼睛按鈕樂觀零延遲切換、去背 `256x256` YS PNG 圖示，以及 `core` 與本倉預設 TTL 調為 `600s` | 已修正、重建熱部署並重過全量測試 |
