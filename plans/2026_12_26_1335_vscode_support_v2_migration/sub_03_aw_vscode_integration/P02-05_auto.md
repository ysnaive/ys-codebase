# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-26  
> **上游討論**：[P01_requirements_spec.md](./P01_requirements_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

> **合併載體規則**：本檔涵蓋 `code.p02`～`code.p05`，與已定案之 [P01_requirements_spec.md](./P01_requirements_spec.md) 銜接且不重複定義 `## 1.`。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. **`vscode-support`（核心狀態列修復 + `ViewActionSpec` CLI/RPC 對齊）**：
     - `viewCoordinator.ts::buildDaemonStatusBarState` 將狀態列文字恆定為 `${icon} YSCB`（0px 零跳變），並將 `snap.state.toUpperCase() === "RELOADING"` 納入 `isReloading`；`extension.ts` 於 `rpc.onStateChange` 不提前清除 `daemonBusyAction === "reloading"`，且於 `regContribView` 呈現 `resp.empty_message`。
     - `ext_synthesizer.py` 解析 `module://<mod>/tasks.index.json`，於 `yscb-workspace.json` 的 `ViewActionSpec` 附加 `cli_command_path`、`cli_positional_fields` 與 `security_tier`（並將 `item_actions` 命令於 `commandPalette` 隱藏），使 `safetyRouter.ts::buildCliArgvFromTask` 精確組出位置引數 CLI，且 `extension.ts::bindAction` 對 `ONLINE + SAFE + 無 confirm` 動作（如 `set_active`）以 RPC 靜默執行並即刻刷新對應視圖與診斷，休眠時自動回退精準 PTY CLI。
  2. **`agents-workflow`（軟依賴 + 唯讀 Provider + 離線快照）**：
     - `manifest.json` 透過 `dev manifest dep` 新增 `"optional"` 依賴 `vscode-support >= 2.0.0.0`；私有 `agents_workflow/vscode_dtos.py` 以 `try/except ImportError` 保持純無頭零依賴相容（`sdk.py` 零匯入 `vscode-support`）。
     - `agents_workflow/vscode_providers.py` 實作純唯讀 `build_plans_view_response`（三段：`Active Plan`、`Other Open Plans` 排除 `aw.archived://` 並附 `set_active`、`Backlog & Queue` 僅非空出現）、純唯讀 `build_plan_diagnostics_response`（僅評測 Active Plan 單一前沿步階，無寫檔無推進，`IDLE`/`CLOSED`/無焦點 `O(1)` 回空）與 `refresh_vscode_plans_snapshot`（原子寫入 `cache://agents-workflow/vscode_plans_view.json`）。
     - `module_entry.py` 註冊兩個 `cli=None`、`SAFE`、`HYBRID` 任務（`vscode_plans_view`、`vscode_plan_diagnostics`）；`plan_engine.py` 與 `backlog.py` 變更完成後呼叫 `refresh_vscode_plans_snapshot(ctx)`；`contributes/vscode-support.json` 僅宣告 `views.plans` 與 `diagnostics.active_plan_gates`（不含 `status_bar` 與任何 AI 轉態按鈕）。
- **測試策略歸類**：功能擴充＋既有 Bug 修正 →
  - `yscb/source/vscode-support/extension_src/test/extension.test.mjs`：補測狀態列 0px 固定 `YSCB` 文字、`snap.state === "reloading"` 與 `CONNECTING` 判定、`buildCliArgvFromTask` 位置引數組裝。
  - `yscb/source/vscode-support/tests/test_ext_synthesizer.py`：補測 `ViewActionSpec` 附帶 `tasks.index.json` 元資料與 `commandPalette` 隱藏 `item_actions`。
  - `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`：補測無頭回退 DTO（零 `ImportError`）、`vscode_plans_view` 三段拓撲與排除 `aw.archived://`、`vscode_plan_diagnostics` 純唯讀零落盤與 `IDLE`/`CLOSED` `O(1)` 回空、以及離線快照寫入。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/vscode-support/extension_src/src/viewCoordinator.ts` | Modify | 固定狀態列文字 `${icon} YSCB`（0px 零跳變），納入 `state === "reloading"` 至 `isReloading` |
| `yscb/source/vscode-support/extension_src/src/extension.ts` | Modify | `rpc.onStateChange` 保留 `reloading` 鎖態、`regContribView` 渲染 `empty_message`、`bindAction` 支援 ONLINE `SAFE` RPC 靜默執行與離線精準 CLI |
| `yscb/source/vscode-support/extension_src/src/types.ts` | Modify | `ViewActionSpec` 新增選配 `cli_command_path` / `cli_positional_fields` / `security_tier` |
| `yscb/source/vscode-support/extension_src/src/safetyRouter.ts` | Modify | `buildCliArgvFromTask` 支援選配 `cli_command_path` 與 `cli_positional_fields` |
| `yscb/source/vscode-support/vscode_support/ext_synthesizer.py` | Modify | 讀取 `tasks.index.json` 補齊 `ViewActionSpec` CLI/安全元資料，並隱藏 `item_actions` 於 Command Palette |
| `yscb/source/vscode-support/extension_src/src/activityConsole.ts` | New | 純 Node.js 指令引號 Tokenizer、`perf/*.jsonl` UTF-8 安全增量 EOF tailer、ANSI 格式化與自進程 PID 去重 |
| `yscb/source/vscode-support/extension_src/build.mjs` | Modify | 將 `activityConsole.ts` 納入 `--test-modules` 獨立編譯清單供 Node 單元測試 |
| `plans/roadmap/vscode_daemon_live_stream.md` | New | 方案 B（Core Daemon 即時活動串流推播）長期路線圖技術儲備提案 |
| `yscb/source/vscode-support/assets/extension/dist/extension.js` | Modify | 重新編譯單檔 bundle（`< 200 KiB`）並同步更新 `bundle_manifest.json` |
| `yscb/source/vscode-support/assets/extension/bundle_manifest.json` | Modify | 與重建之 `dist/extension.js` SHA-256 同步 |
| `yscb/source/vscode-support/extension_src/test/extension.test.mjs` | Modify | 更新並補齊 0px 狀態列、`reloading` 態與位置引數 CLI 測試 |
| `yscb/source/vscode-support/tests/test_ext_synthesizer.py` | Modify | 補測 `tasks.index.json` 動作元資料合成與 `commandPalette` 隱藏 |
| `yscb/source/agents-workflow/manifest.json` | Modify | 經 `dev manifest dep` 新增 `"optional"` 依賴 `vscode-support >= 2.0.0.0` |
| `yscb/source/agents-workflow/agents_workflow/vscode_dtos.py` | New | 無頭安全回退 DTO（`try/except ImportError` 對接 `yscb.vscode_support.sdk`） |
| `yscb/source/agents-workflow/agents_workflow/vscode_providers.py` | New | `build_plans_view_response`、`build_plan_diagnostics_response`、`refresh_vscode_plans_snapshot` |
| `yscb/source/agents-workflow/module_entry.py` | Modify | 註冊 `vscode_plans_view` 與 `vscode_plan_diagnostics` 兩個 `cli=None` `SAFE` 任務 |
| `yscb/source/agents-workflow/agents_workflow/plan_engine.py` | Modify | 於計畫變更函式完成後呼叫 `refresh_vscode_plans_snapshot(ctx)` |
| `yscb/source/agents-workflow/agents_workflow/backlog.py` | Modify | 於待辦／佇列／路線圖變更函式完成後呼叫 `refresh_vscode_plans_snapshot(ctx)` |
| `yscb/source/agents-workflow/contributes/vscode-support.json` | New | 宣告 `views.plans` 與 `diagnostics.active_plan_gates`（零 `status_bar`、僅 `set_active` 動作） |
| `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py` | Modify | 補齊無頭 DTO、視圖三段拓撲、唯讀診斷與離線快照自動化測試 |

- **ADR-01**：採用 `ext_synthesizer.py` 靜態索引 `tasks.index.json` 補全 `ViewActionSpec` 的 `cli_command_path` / `cli_positional_fields` / `security_tier`，讓 `set_active` 於 Daemon ONLINE 時以 `SAFE` RPC 零終端靜默切換焦點並立即重刷視圖與診斷，於休眠時則精準組出 `agents-workflow plan set-active <plan>`，避免裸 `taskId.split(".")` 導致 CLI 失敗與點擊大頭針彈出雜亂終端。
- **ADR-02**：`agents-workflow` 透過 `vscode_dtos.py` 私有回退層達成 100% 軟依賴隔離（不觸碰 `sdk.py`），且 `vscode_plan_diagnostics` 嚴格僅評測單一聚焦 Active Plan 前沿步階、絕不呼叫 `prepare` 或改寫 `plan.md`，以兼顧即時回饋與零副作用。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
# yscb/source/agents-workflow/agents_workflow/vscode_providers.py
VSCODE_PLANS_SNAPSHOT_URI: Final[SemanticUri] = SemanticUri("cache", "agents-workflow/vscode_plans_view.json")

def build_plans_view_response(ctx: TaskContext) -> ViewTreeResponse: ...
def build_plan_diagnostics_response(ctx: TaskContext) -> WorkspaceDiagnosticsResponse: ...
def refresh_vscode_plans_snapshot(ctx: TaskContext) -> None: ...

# yscb/source/agents-workflow/module_entry.py (AgentsWorkflowModule)
@task(cli=None, name="vscode_plans_view", summary="...", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, interactive_tty=False)
def vscode_plans_view(self, ctx: TaskContext) -> ViewTreeResponse: ...

@task(cli=None, name="vscode_plan_diagnostics", summary="...", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, interactive_tty=False)
def vscode_plan_diagnostics(self, ctx: TaskContext) -> WorkspaceDiagnosticsResponse: ...
```

```typescript
// yscb/source/vscode-support/extension_src/src/safetyRouter.ts
export interface TaskCliActionSpec {
  cli_command_path?: readonly string[];
  cli_positional_fields?: readonly string[];
}
export function buildCliArgvFromTask(
  taskId: string,
  args?: Record<string, unknown>,
  cliSpec?: TaskCliActionSpec,
): string[];
```

- **錯誤與例外契約**：
  - 未安裝 `vscode-support` 時 `agents_workflow.vscode_dtos` 自動切回等價 frozen dataclass，不拋 `ImportError`。
  - `build_plan_diagnostics_response` 遇無效或越界 `issue.file`（含 `..` 或空字串）安全回退至該計畫之 `plan.md`（`line = max(1, line)`），絕不拋出越界異常；無 Active Plan 或計畫已 `IDLE`/`CLOSED` 時立即回傳 `WorkspaceDiagnosticsResponse(items=())`。
  - `refresh_vscode_plans_snapshot` 僅於 `ctx` 缺少 `load_contributes`（單元測試最小 mock）時跳過，真實工作區一律原子寫入 `cache://agents-workflow/vscode_plans_view.json`。
- **Bottom-Up 實作順序**：
  1. `vscode-support` TS 狀態列與 `buildCliArgvFromTask` / `extension.ts` + Python `ext_synthesizer.py` + 重建 bundle 與 `bundle_manifest.json`
  2. `agents-workflow` `manifest.json` optional dep -> `vscode_dtos.py` -> `vscode_providers.py` -> `module_entry.py` -> `plan_engine.py` / `backlog.py` 快照掛鉤 -> `contributes/vscode-support.json`
  3. 雙模組補測與全量回歸 -> Pre-UX 盲審 -> `@build` 熱部署、`aw compile && aw release`、`vscode sync` 驗證

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：
  1. *風險*：`agents-workflow` 在未安裝 `vscode-support` 的隔離沙盒中匯入失敗或 `dev check` 判定違規跨模組匯入。*防護*：`manifest.json` 宣告 `"optional"` 依賴 `vscode-support`，且 `vscode_dtos.py` 以 `try/except ImportError` 回退本地等價 dataclass，並撰寫無 `vscode-support` 之單元測試驗證。
  2. *風險*：背景診斷輪詢在編輯中途誤觸 `prepare` 或改寫 `plan.md`。*防護*：`build_plan_diagnostics_response` 僅呼叫純唯讀 `_evaluate_step_gates`，並於測試中比對前後磁碟檔案雜湊／內容 100% 不變。
  3. *風險*：`set_active` 因 `buildCliArgvFromTask` 拆分 `.` 與 `--selector` 而在點擊時執行失敗。*防護*：`ext_synthesizer.py` 從 `tasks.index.json` 匯出真實 `cli_command_path`/`cli_positional_fields`/`security_tier`，ONLINE 靜默走 `SAFE` RPC，離線精準組 CLI。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/vscode-support/{spec,design,reference}.md`、`docs/agents-workflow/{spec,reference}.md`、`yscb/source/agents-workflow/README.md` | Modify | 留待 `code.p07` 同步更新狀態列 0px 行為、`ViewActionSpec` CLI/RPC 執行契約與 `agents-workflow` VS Code 視圖／診斷貢獻規格 |
| **微觀 (Docstrings)** | `vscode_dtos.py`、`vscode_providers.py`、`ext_synthesizer.py`、`viewCoordinator.ts` | Modify | 撰寫清晰公開 API Docstrings 與 Why-Driven 註解（嚴禁殘留工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：修正 `vscode-support` 狀態列 0px 固定 `YSCB` 文字與 `RELOAD` 狀態，補齊 `ViewActionSpec` `tasks.index.json` 元資料合成、ONLINE `SAFE` RPC 執行、`empty_message` 渲染與重建 `dist/extension.js` + `bundle_manifest.json`（對應 `FR-01`、`FR-02`、`NFR-01`）
- [x] **TASK-02**：完成 `agents-workflow` `manifest.json` 軟依賴、`vscode_dtos.py`、`vscode_providers.py`、`module_entry.py` 任務註冊、`plan_engine.py`/`backlog.py` 離線快照掛鉤與 `contributes/vscode-support.json`（對應 `FR-02`、`FR-03`、`FR-04`、`EC-01`–`EC-04`、`NFR-03`）
- [x] **TASK-03**：於 `extension.test.mjs`、`test_ext_synthesizer.py` 與 `test_plan_engine_and_backlog.py` 補寫新案例並執行 TS、`dev check --all --strict` 與雙模組全量回歸（對應 `NFR-02`）
- [x] **TASK-04**：執行 Pre-UX 盲眼靜態審查、熱部署 `vscode-support@build` 與 `agents-workflow@build`、`aw compile && aw release` 與 `yscb vscode sync` 實機投影驗證（對應 `FR-04`）
- [x] **TASK-05**：實作 `YSCB Console & Live Activity Stream`（`activityConsole.ts` + `extension.ts` `Pseudoterminal` + `ext_synthesizer.py` 命令掛載）、落檔方案 B 路線圖提案 `plans/roadmap/vscode_daemon_live_stream.md`、補齊單元測試並熱部署同步（對應 `FR-05`）
- [x] **TASK-DOC**：同步更新新增／異動公開介面 Docstrings 與 Why-Driven 註解（中觀 `docs/` 留待 `code.p07` 對齊）

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 / TASK-04 | Minor | Pre-UX 盲審檢出 `aw.todo` 診斷需導向 `aw.roadmap://TODO.md` 並於 `diagnostics.watch_globs` 納入 `**/TODO.md`、傘計畫已存在子目錄時仍保留未腳手架化之 pending `aw.sub-plan` 步階、`ViewActionSpec` 增補 `interactive_tty` 守門、`TODO` 節點 ID 加入行號防撞與陣列位置引數展開 | 已即時修正並補測復驗全綠 |
| TASK-01 / TASK-02 | Minor | 開發者實機 UX 微調：① 移除 `Workflow & Plans` 的 `set_active` 按鈕成為 100% 純唯讀導覽；② 將 `Modules & Config` 置底（`Daemon & Runtime` → 貢獻視圖 → `Modules & Config`）；③ 為貢獻視圖加入 `when: "!yscb.hidden.<owner>"` 並由 `setContext` 零重載徹底隱藏/還原整個 foldout 面板 | 已即時修正、同步回寫 P01/P06 並重驗全綠 |
| TASK-01 / TASK-02 | Minor | 開發者實機 UX 第二輪微調：① `ViewNodeCommand` 增補 `preview: bool = False`，使計畫文檔與 `roadmap/*.md` 單擊以原生 `markdown.showPreview` 開啟，`TODO.md`/`QUEUE.md` 維持原始碼編輯器跳行；② `Workflow & Plans` 改為文件結構導覽（計畫資料夾僅展開／收合且於右側摘要顯示當前前沿 step，展開呈現 `plan.md` 置頂的真實檔案與 `sub_XX` 子計畫） | 已即時修正、同步回寫 P01/P06 並重驗全綠 |
