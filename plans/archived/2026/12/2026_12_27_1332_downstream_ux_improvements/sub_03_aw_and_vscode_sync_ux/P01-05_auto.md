# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游討論**：[../discuss_downstream_ux_spec.md](../discuss_downstream_ux_spec.md)｜[../downstream_ux_spec.md](../downstream_ux_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `agents-workflow` `auto_sync` 與事件報錯持久化 | `AwConfig` 新增 `auto_sync: bool = True`（含首次自動重釋出）；`_rematerialize_on_event` 檢核 `auto_sync` 並必檢 `ReleaseReport.ok`，失敗時寫入 `cache://agents-workflow/last_release_status.json`、記 `ctx.logger.error` 並拋 `YscbError`；成功時清除錯誤態。 | DR-03 | P0 |
| **FR-02** | 純唯讀 `check_release_freshness` 與指紋補洞 | 從 `_try_short_circuit_release` 抽離純唯讀 `check_release_freshness(ctx)`（回傳 `fresh|stale|missing|error_last_release` 與原因清單），供 `health_checks` 探針與狀態查詢復用；`_collect_source_uris` 補收 `locales/{aw_cfg.language}.json`；`_inject_managed_block` 偵測 `BEGIN`/`END` 標記不成對時改拋結構化錯誤不重複插塊；`run_target_mutate` 消除事件與手動雙重重釋出（或由短迴路零寫入）。 | DR-03, DR-07 | P0 |
| **FR-03** | `agents-workflow` 計畫引擎、多宿主與 `context-init` DX | ① 僅存在唯一開放頂層計畫且 `active_plan` 未設時自動解析該計畫；② `ANTI_TAMPER` 退回補填 `frontier_outputs / frontier_guides / frontier_skills`；③ `plan resume` 門禁失敗保留 `line` / `fix_hint` 明細；④ 修正 `builtins_plan_hooks` 不存在之 `aw.discuss prepare` 提示；⑤ Orphan Target 報錯附 `yscb aw target remove <id>` 修復提示，多宿主並聯 `divergences` 發出 `WARN`；⑥ 註冊 `health_checks` 探針（`agents-workflow.health_check`）並更新 `context-init` 改用 `@{task}("core.doctor")`（嚴守全模組零領域偏見）。 | DR-07, DR-08 | P1 |
| **FR-04** | `agents-workflow-coding` Fix Hint URI 轉相對路徑 | `gates.py` 5 處 `aw.template://...` Fix Hint 改以 `ctx.vfs` 解析為專案相對路徑（無法解析時安全降級），對齊 `markdown_verifier.py`。 | DR-01 | P2 |
| **FR-05** | `vscode-support` `status` 漂移修正、事件報錯與 `health_checks` | ① `VscodeProjectionReport` 增 `status_mode: bool = False`（消除 `vscode status` 誤印 `[DRY-RUN]`）；② `run_status` 比對模組 `assets/extension/dist/extension.js` 與磁碟 bundle 雜湊、偵測擴充目錄缺失（`sync_local_extension=True`）及預期 `settings.json`/stubs 漂移並提示 `python yscb.py vscode sync`；③ 事件處理器檢 `report.ok` 失敗拋錯；④ 首次物化擴充目錄印出「Install Workspace Extension」引導；⑤ 註冊 `health_checks` 探針並補齊 `manifest.json:onboarding`。 | DR-07, DR-08 | P0 |
| **EC-01** | 非法標記與缺模板邊界 | 宿主入口檔殘留孤立 `BEGIN` 缺 `END` 時拒絕重複插塊並給明確修復指引；`aw.health_check` 與 `vscode.health_check` 純唯讀絕不寫盤。 | DR-03, DR-07 | P0 |
| **NFR-01** | 零 `knowledge-db` 硬依賴與雙半部同步 | `agents-workflow` 在無 `knowledge-db` 沙盒 0 錯誤編譯通過；不更動 `extension_src/` 維持 bundle SHA-256 同步；全模組零領域偏見。 | DR-08 | P0 |

- **既有踩坑與限制備忘**：遵循 `dev-mod-aw`、`dev-mod-aw-coding`、`dev-mod-vscode-support` — 禁匯入 `pathlib.Path`/`os.path`/`posixpath`；`aw` 測試先 `@build` 熱部署再 `aw compile` / `aw release`；`agents-workflow-coding` 維持 `subagents` 三態與 `testing` 雙態條件編譯；修改 `vscode-support/manifest.json` 走 `dev manifest set --onboarding`。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：`agents-workflow`（`sdk.py` → `releaser.py` / `compiler.py` / `packaging_cli.py` / `plan_ledger.py` / `plan_engine.py` / `builtins_plan_hooks.py` → `module_entry.py` + `contributes/core.json` + `assets/skills/context-init/SKILL.md`）→ `agents-workflow-coding`（`gates.py`）→ `vscode-support`（`sdk.py` → `workspace_sync.py` → `module_entry.py` + `contributes/core.json` + `manifest.json`）。
- **測試策略歸類**：既有業務功能擴充 + Bug 修正 → 於三模組既有子系統測試檔補寫正負向案例並跑三模組全量回歸。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/sdk.py`、`module_entry.py`、`contributes/core.json` | Modify | 新增 `AwConfig.auto_sync`、修復 `_rematerialize_on_event`、新增 `agents-workflow.health_check` 並註冊至 `health_checks`。 |
| `yscb/source/agents-workflow/agents_workflow/{releaser,compiler,packaging_cli,plan_ledger,plan_engine,builtins_plan_hooks}.py` | Modify | 抽離 `check_release_freshness`、補 `locales/{lang}.json`、修 `_inject_managed_block`、修 `target` 雙重觸發、Orphan Target 提示與並聯警告、單一開放計畫自動解析與門禁提示增強。 |
| `yscb/source/agents-workflow/assets/skills/context-init/SKILL.md` | Modify | 對接 `@{task}("core.doctor")` 取代串行多支健康查詢。 |
| `yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | Modify | 5 處 `aw.template://` Fix Hint 轉專案相對實體路徑。 |
| `yscb/source/vscode-support/{sdk,module_entry,contributes/core.json,vscode_support/workspace_sync.py}` | Modify | 修 `vscode status` 模式與真實漂移比對、事件報錯、首同步引導、新增 `vscode-support.health_check` 並補 `onboarding`。 |

- **ADR-01**：`agents-workflow` 事件重釋出失敗時既寫入 `cache://agents-workflow/last_release_status.json`（供後續唯讀 `check_release_freshness` 與 `doctor` 持續可見），同時拋出 `YscbError`（讓當前前景 `event_diagnostics` 與 Daemon `recent_background_errors` 即時浮現），雙軌消除靜默過期。

---

## 3. 介面與例外契約規格 (P03)

```python
# agents-workflow/agents_workflow/releaser.py
@dataclass(frozen=True, slots=True)
class ReleaseFreshnessReport:
    status: str  # "fresh" | "stale" | "missing" | "error_last_release"
    reasons: tuple[str, ...] = ()
    active_targets: tuple[str, ...] = ()

def check_release_freshness(ctx: TaskContext) -> ReleaseFreshnessReport: ...

# agents-workflow / vscode-support module_entry.py
def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult: ...
```

- **錯誤與例外契約**：`_inject_managed_block` 遇單邊孤立標記拋 `YscbError(ErrorCode.BUSINESS_FAILURE, ...)` 附手動修復指引；事件重釋出失敗拋 `YscbError`；`health_check` 純唯讀絕不拋出未捕捉例外。
- **Bottom-Up 實作順序**：`agents-workflow` → `agents-workflow-coding` → `vscode-support` → 三模組全量測試與 `@build` 熱部署 → `aw compile` + `aw release`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若 `resolve_plan_selector` 對唯一開放計畫自動解析，可能影響既有測試刻意驗證「未設 `active_plan` 須報錯」的斷言（若有複數計畫或 0 計畫仍必報錯）。先查 `agents-workflow/tests/` 確認既有測試邊界，確保僅於「剛好 1 個未關閉開放計畫且無歧義」時自動解析（若既有測試明確斷言 1 個計畫未設 `active_plan` 須報錯，則核對契約規格妥善處理）。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/agents-workflow/{spec,reference,compiler,plan_engine}.md`, `docs/vscode-support/{spec,reference}.md` | Modify | 同步 `auto_sync`、唯讀新鮮度探針、`health_checks` 註冊、`vscode status` 漂移語意。 |
| **隨包 (`README.md`)** | `yscb/source/agents-workflow/README.md`, `yscb/source/vscode-support/README.md` | Modify | 同步下游組態與健康檢查說明。 |
| **微觀 (Docstrings)** | 上述異動源碼檔 | Modify | 維持精簡 Docstring，零工單編號。 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `agents-workflow` `auto_sync=True`、事件報錯持久化、純唯讀 `check_release_freshness`（含指紋補洞）、`_inject_managed_block` 防重複與 `target` 防重複觸發。
- [x] **TASK-02**：實作 `agents-workflow` 計畫引擎／多宿主 DX 增強、`agents-workflow.health_check` 註冊與 `context-init` 對接 `core.doctor`。
- [x] **TASK-03**：實作 `agents-workflow-coding` `gates.py` Fix Hint 轉專案相對實體路徑。
- [x] **TASK-04**：實作 `vscode-support` `status` 模式與真實漂移比對、事件報錯、首同步引導、`vscode-support.health_check` 與 `onboarding` 補齊。
- [x] **TASK-05**：補寫三模組測試並通過 `dev test` 全量回歸、熱部署三模組 `@build`、執行 `aw compile` + `aw release` 與雙層文檔同步。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| - | Minor | 無偏差 | - |
