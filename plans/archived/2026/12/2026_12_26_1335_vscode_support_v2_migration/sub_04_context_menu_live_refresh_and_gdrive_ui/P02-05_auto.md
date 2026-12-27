# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游規格**：[P01_requirements_spec.md](./P01_requirements_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. **`vscode-support`（通用右鍵＋背景即時刷新＋離線防卡死）**：
     - `sdk.py` 擴充 `ViewNode`（可選 `resource_uri`/`resource_kind`）與 `ViewActionSpec`（支援 `local_command` 本地沙盒檔案動作與 `run_in_terminal`），零硬編碼任何業務模組。
     - `ext_synthesizer.py` 為全部貢獻視圖統一合成 6 項通用右鍵命令（`yscb.node.{openInEditor,openPreview,openPreviewSide,revealInExplorer,copyRelativePath,copyPath}`），透過 `view =~ /^yscb\.contrib\./ && viewItem =~ /\bres:(file|md|any)\b/` 精準掛載至 `view/item/context`；`item_actions` 同步支援 `local_command` 與 `run_in_terminal`。
     - `extension.ts` / `rpcClient.ts` / `viewCoordinator.ts` / `offlineStore.ts`：① `ONLINE` 輪詢追蹤 `snap.tasks_handled` 與 `snap.boot_id`，遞增即刷新所有可見貢獻視圖／狀態列／診斷；② 監聽 `onDidChangeWindowState` 切回視窗自動重連與刷新；③ 自動為每個 `offline_snapshot_uri` 建立檔案監聽，並於 `SLEEPING` 狀態低頻檢查 `daemon.json` 存在性與離線快照 `mtimeMs` 變化（嚴格 0 喚醒）；④ `RpcConnectionFsm` 對同端 `ECONNREFUSED` 採有限次數（上限 3 次）退避重試，消除啟動競態永久黑名單。
  2. **`agents-workflow`（Workflow & Plans 項目右鍵）**：
     - `vscode_dtos.py` / `vscode_providers.py` / `contributes/vscode-support.json`：檔案節點自動繼承通用右鍵；計畫與子計畫目錄節點補齊 `resource_uri`/`resource_kind="dir"` 與 `item_actions`（`open_plan_editor`、`open_plan_preview`、`set_active_plan`、頂層 `CLOSED` 計畫限定 `archive_plan`）。
  3. **`gdrive-workspace`（軟依賴接入 `vscode-support`）**：
     - `manifest.json` 宣告 `optional: vscode-support >= 2.0.0.0`；新增 `contributes/vscode-support.json`、`vscode_dtos.py`、`vscode_providers.py`；`reconciler.py` 拆出 `compute_status_with_details` 零重複取得 `pending_push_paths`；`module_entry.py` 新增 `watch toggle`、純唯讀 `vscode_view`/`vscode_status_bar`/`vscode_diagnostics` 任務與寫入後離線快照同步（`last_sync_summary.json`、`vscode_view.json`、`vscode_status_bar.json`）。Large Files 僅於 Status 概覽顯示統計，嚴格不發 Problems Warning。
- **測試策略歸類**：功能擴充＋既有業務 Bug 修正 → ① `yscb/source/vscode-support/extension_src/test/extension.test.mjs`（補測 `resolveNodeResource`、`RpcConnectionFsm` 啟動競態有界重試、離線快照 `mtimeMs` 變化偵測、`tasks_handled` 連動觸發）；② `yscb/source/vscode-support/tests/test_ext_synthesizer.py`（補測 `ViewNode.resource_uri`/`ViewActionSpec.local_command` 與通用 `view/item/context` 合成）；③ `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`（擴充 `test_vscode_plans_view_diagnostics_readonly_and_offline_snapshot` 驗證目錄 `resource_uri` 與右鍵 `action_ids`）；④ `yscb/source/gdrive-workspace/tests/test_watcher_and_cli.py`（新增 `vscode_view`/`vscode_status_bar`/`vscode_diagnostics`/無頭回退/無 DB 零建庫/Large File 僅統計零 Warning/離線快照測試）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/vscode-support/sdk.py` | Modify | 擴充 `ViewNode.resource_uri/resource_kind` 與 `ViewActionSpec.local_command/run_in_terminal` |
| `yscb/source/vscode-support/vscode_support/ext_synthesizer.py` | Modify | 合成 6 項通用 `view/item/context` 命令與序列化 `local_command`/`run_in_terminal` |
| `yscb/source/vscode-support/extension_src/src/types.ts` | Modify | 同步 `ViewNode`、`ViewActionSpec` TS 型別 |
| `yscb/source/vscode-support/extension_src/src/viewCoordinator.ts` | Modify | 新增 `resolveNodeResource`、`buildNodeContextValue` 與純函式輔助 |
| `yscb/source/vscode-support/extension_src/src/rpcClient.ts` | Modify | 啟動競態 `ECONNREFUSED` 有界退避重試，保留跨端 0 TCP 隔離 |
| `yscb/source/vscode-support/extension_src/src/offlineStore.ts` | Modify | 新增離線快照 `mtimeMs` 指紋檢查工具 `statOfflineSnapshotKey` |
| `yscb/source/vscode-support/extension_src/src/extension.ts` | Modify | 實作 6 項通用右鍵命令、`local_command`、`tasks_handled` 連動、視窗焦點回復、離線快照監聽與低頻 `stat` |
| `yscb/source/vscode-support/assets/extension/dist/extension.js` | Modify | 重編打包產物（`< 200 KiB`）與 `bundle_manifest.json` 同步 |
| `yscb/source/agents-workflow/agents_workflow/vscode_dtos.py` | Modify | 回退 `ViewNode` 補齊 `resource_uri` / `resource_kind` |
| `yscb/source/agents-workflow/agents_workflow/vscode_providers.py` | Modify | 計畫與子計畫目錄節點補齊 `resource_uri`、`resource_kind="dir"` 與右鍵 `action_ids`/`action_args` |
| `yscb/source/agents-workflow/contributes/vscode-support.json` | Modify | 宣告 `item_actions`（`open_plan_editor`/`open_plan_preview`/`set_active_plan`/`archive_plan`） |
| `yscb/source/gdrive-workspace/manifest.json` | Modify | 透過 `dev manifest dep` 新增 `optional: vscode-support >= 2.0.0.0` |
| `yscb/source/gdrive-workspace/contributes/vscode-support.json` | New | 宣告 `views.workspace`、`status_bar.alerts` 與 `diagnostics.conflicts` |
| `yscb/source/gdrive-workspace/gdrive_workspace/vscode_dtos.py` | New | 無頭回退 `ViewProtocol v1` DTO 適配器 |
| `yscb/source/gdrive-workspace/gdrive_workspace/vscode_providers.py` | New | 純唯讀 `Google Drive Workspace` 視圖、條件狀態列、純衝突診斷與離線快照同步 |
| `yscb/source/gdrive-workspace/gdrive_workspace/reconciler.py` | Modify | 抽離 `compute_status_with_details` 回傳 `(StatusOutput, pending_push_paths)` |
| `yscb/source/gdrive-workspace/module_entry.py` | Modify | 支援 `watch toggle`、註冊 `vscode_*` 任務並於狀態異動後同步離線快照 |

- **ADR-01**：以 `ViewNode.resource_uri`/`resource_kind`＋通用 `view/item/context` 承載所有貢獻視圖共用檔案／目錄右鍵，以 `ViewActionSpec.local_command` 承載目錄跨檔本地開啟（如右鍵開 `plan.md`），零喚醒且零模組硬編碼。
- **ADR-02**：以 `control_status` 既有 `tasks_handled` 遞增信號連動可見貢獻視圖刷新，搭配 `onDidChangeWindowState`＋`offline_snapshot_uri` 雙重監聽／低頻 `stat` 解決 `virtiofs` 漏事件與離線死快取，維持 0 閒置 RPC 與 0 喚醒 Daemon。
- **ADR-03**：`gdrive-workspace` 將非 dry-run `sync` 衝突持久化至 `cache://gdrive-workspace/last_sync_summary.json` 供純唯讀零網路視圖／條件狀態列／Problems 面板讀取；Large Files 嚴格僅計入 Status 統計不發 Warning。
- **ADR-04**：升級 `Daemon & Runtime` 與支援 `ContributedViewSpec.render_mode="dashboard"` 之貢獻視圖（`Workflow & Plans`、`Google Drive Workspace`）為共用緊湊型 Webview 儀表板，採 VS Code 原生 `data-vscode-context` + `webview/context` 保留完整原生右鍵選單；透過 `include_git_changes` + `git_changes_exclude_uris` 在 TS 層直連 `vscode.git` API（零子程序、零領域偏見）；並以 `DaemonRefreshTracker.selfDispatchedBudget` 消除 `tasks_handled` 自循環刷新。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
# yscb/source/vscode-support/sdk.py
LocalViewCommand = Literal[
    "open_file", "open_preview", "open_preview_side",
    "reveal_in_explorer", "copy_relative_path", "copy_path",
]

@dataclass(frozen=True, slots=True)
class ViewActionSpec:
    id: str
    title: str
    task_id: Optional[TaskId] = None
    local_command: Optional[LocalViewCommand] = None
    icon: str = "play"
    inline: bool = True
    run_in_terminal: bool = False
    default_args: JsonObject = field(default_factory=_empty_json_object)
    confirm_message: Optional[str] = None

@dataclass(frozen=True, slots=True)
class ViewNode:
    id: str
    label: str
    description: str = ""
    tooltip: str = ""
    icon: str = ""
    icon_color: Literal["", "green", "yellow", "red", "blue", "muted"] = ""
    expanded: bool = False
    command: Optional[ViewNodeCommand] = None
    action_ids: tuple[str, ...] = ()
    action_args: Mapping[str, JsonObject] = field(default_factory=_empty_nested_args)
    children: tuple[ViewNode, ...] = ()
    resource_uri: Optional[SemanticUri] = None
    resource_kind: Literal["", "file", "dir"] = ""

# yscb/source/gdrive-workspace/gdrive_workspace/reconciler.py
def compute_status_with_details(
    ctx: TaskContext, db: ModuleDatabase, cfg: GdriveWorkspaceConfig, req: StatusInput, *,
    drive: Optional[DriveClient] = None, initial_wm: Optional[WatermarkSnapshot] = None,
    case_sensitive_fs: Optional[bool] = None,
) -> tuple[StatusOutput, tuple[str, ...]]: ...
```

- **錯誤與例外契約**：`ViewActionSpec` 若同時未設或同時設定 `task_id` 與 `local_command` 拋出 `ValueError`；所有本地右鍵路徑經 `resolveSandboxedUri` 違反邊界／黑名單一律拋出 `ACCESS_DENIED`；`gdrive-workspace` `watch` 接受 `on`/`off`/`toggle`，其餘非法字串拋出 `YscbError(ErrorCode.CONFIG_INVALID)`；無 `state.db` 或無頭環境嚴格零建庫零崩潰。
- **Bottom-Up 實作順序**：① `vscode-support` (`sdk.py` → `ext_synthesizer.py` → `extension_src/src/*.ts` → `npm build & test` → `dev test & build & install @build`) → ② `agents-workflow` (`vscode_dtos.py` → `vscode_providers.py` → `contributes/vscode-support.json` → `dev test & build & install @build`) → ③ `gdrive-workspace` (`manifest.json` → `reconciler.py` → `vscode_dtos.py` → `vscode_providers.py` → `module_entry.py` → `contributes/vscode-support.json` → `dev test & build & install @build`) → ④ `vscode sync` 與實機自檢。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：① `RpcConnectionFsm` 重試退避是否會在 Daemon 異常死檔下造成 CPU/Socket 風暴？解法：限定同 `boot_id` 最多 3 次退避重試（`250ms/600ms/1200ms`），耗盡即標記 `staleBootId` 靜默休眠，且僅在 `daemon.json` 出現新 `boot_id` 或 `mtimeMs` 變更／使用者焦點重檢時解除；② `gdrive-workspace` 視圖在無 `state.db` 時若呼叫 `open_state_db` 會建空 SQLite 檔違反零副作用！解法：`vscode_providers.py` 先以 `ctx.vfs.exists(SemanticUri.parse(STATE_DB_URI))` 檢查，不存在時走純設定＋本機掃描分支絕不開庫。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/vscode-support/reference.md`, `docs/vscode-support/design.md`, `docs/gdrive-workspace/README.md` | Modify | 補充 `ViewNode.resource_uri`/`ViewActionSpec.local_command`、即時刷新與離線防卡死機制、`gdrive-workspace` VS Code 介面 |
| **微觀 (Docstrings)** | `sdk.py`, `ext_synthesizer.py`, `vscode_providers.py` (`aw`/`gdrive-workspace`), `reconciler.py` | Modify | 更新新增公開 DTO 欄位與 Why-Driven 註解 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**（對應 `FR-01`、`FR-03`、`EC-01`、`EC-02`、`NFR-01`、`NFR-02`）：擴充 `vscode-support` 通用檔案／目錄右鍵、`ViewActionSpec.local_command/run_in_terminal`、背景即時刷新與離線快取防卡死修復並編譯打包
- [x] **TASK-02**（對應 `FR-02`、`EC-01`、`EC-04`）：更新 `agents-workflow` `Workflow & Plans` 目錄 `resource_uri` 與右鍵 `item_actions`
- [x] **TASK-03**（對應 `FR-04`、`FR-05`、`EC-03`、`EC-04`、`NFR-01`、`NFR-02`）：實作 `gdrive-workspace` 軟依賴 `vscode-support` 介面、離線快照、`watch toggle` 與純衝突診斷（Large Files 僅統計零 Warning）
- [x] **TASK-04**（對應 `FR-01`~`FR-05`、`EC-01`~`EC-04`、`NFR-03`）：補齊 TS 與三模組 Python 單元／邊界測試、熱部署 `@build` 並執行 `vscode sync`
- [x] **TASK-DOC**（對應 `NFR-03`）：同步更新新增／異動公開介面 Docstrings 與 Why-Driven 註解（中觀 `docs/` 留待 `code.p07` 對齊）
- [x] **TASK-05**（UX 延伸強化）：修復 `tasks_handled` 自循環刷新；升級 `Daemon & Runtime`、`Workflow & Plans`（含 `#XX Title Case`、`↑ Parent` 麵包屑、`No Active` 態、`vscode.git` `Changed Files` 與 `Backlog & Queue` 右鍵 Promote/Remove）與 `Google Drive Workspace` 為統一精簡緊湊型儀表板（原生 `webview/context` 右鍵）

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-05 | Major | 實機驗收延伸：單行 TreeView 截斷長計畫名且 `tasks_handled` 觸發自循環；經開發者拍板於 `sub_04` 一併升級三視圖為統一精簡儀表板＋`vscode.git` 變動檔＋`Backlog` 右鍵 Promote | 已回寫 ADR-04 與 TASK-05 |
