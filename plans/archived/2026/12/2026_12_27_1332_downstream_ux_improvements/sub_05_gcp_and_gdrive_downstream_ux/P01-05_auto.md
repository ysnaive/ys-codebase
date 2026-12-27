# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游討論**：[../discuss_downstream_ux_spec.md](../discuss_downstream_ux_spec.md)｜[../downstream_ux_spec.md](../downstream_ux_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `gcp-support` `auth status` 分級指引與無頭／`--no-browser` 引導 | `AuthStatusOutput.render_text` 依 `(client_configured, credentials_present, missing_scopes, token_valid)` 分級輸出明確操作指引（含 Desktop OAuth JSON 下載指引與 `fresh=False` 自動刷新說明）；`--no-browser` 明確告知瀏覽器跳轉 `127.0.0.1:1` 失敗屬預期行為；偵測無頭環境（透過 `ctx.caller_env`，禁用 `os.environ`）時於互動提示優先建議 `--no-browser`。 | DR-01 | P0 |
| **FR-02** | `gcp-support` 純本地 `health_checks` 探針 | 新增純本地零網路 `gcp-support.health_check`（核驗 `client_secret`、`credentials.json` 與貢獻 `oauth_scopes` 覆蓋率，回報 `action_required` 或 `ok`）並於 `gcp-support/contributes/core.json` 註冊至 `core` `health_checks`。 | DR-07, DR-08 | P0 |
| **FR-03** | `gdrive-workspace` `watch_paused_reason` 揭露與自動恢復 | `StatusOutput` 與 `WatchOutput` 揭露 `watch_paused_reason`；訂閱 `CONFIG_CHANGED_EVENT` 並搭配輪詢低頻核驗憑證狀態（透過宣告相依之 `gcp-support.auth.status`，零跨模組 VFS 越權），於重新授權後自動清除 `_watch_auth_paused` 恢復背景同步。 | DR-01, DR-08 | P0 |
| **FR-04** | `gdrive-workspace` `watch on` 健檢、0 opt-in 提示、衝突修復與離線標註 | `watch on` 前置健檢 `root_folder_id`、憑證與 Daemon 在線狀態並輸出警告；`/gdws_sync` 0 opt-in 檔時於 `init`/`status`/`sync` 提示設定 `config://core/contribute.json`；`StatusOutput` 衝突項補齊 `remediation` 並於離線模式標註 `pending_pull=offline (pass --remote to check)`；以 `dev manifest set --onboarding` 補齊 `onboarding`（嚴禁恢復 `gdws` 別名）。 | DR-01, DR-02 | P1 |
| **FR-05** | `gdrive-workspace` `health_checks` 探針與全倉總文件同步 | 新增純本地 `gdrive-workspace.health_check`（支援 `--remote` 選配遠端查詢）並註冊至 `gdrive-workspace/contributes/core.json`；同步根目錄 `README.md` 與 `docs/{gcp-support,gdrive-workspace}/` 及隨包 `README.md`，實機執行 `python yscb.py doctor --cold` 驗收全 7 下游模組探針。 | DR-07, DR-08 | P0 |
| **EC-01** | 零網路預設與無 `os.environ` 逃逸 | `gcp-support.health_check` 與預設 `gdrive-workspace.health_check(remote=False)` 必為 0 網路請求；`gcp-support` 與 `gdrive-workspace` 全程經 `ctx.caller_env`／`ctx.vfs`／`ctx.call`，零領域偏見。 | DR-07, DR-08 | P0 |
| **NFR-01** | 全倉 `dev check --all --strict` 與預設 scope 回歸全綠 | `dev check --all --strict --cold` 10/10 全過；`dev test {gcp-support,gdrive-workspace} -j 2 --cold`（預設 scope）全過；熱部署後 `doctor` 呈現完整 7 模組探針。 | DR-01 | P0 |

- **既有踩坑與限制備忘**：嚴禁恢復 `gdws` 縮寫別名（DR-02）；修改 `gdrive-workspace/manifest.json` 一律透過 `python yscb.py dev manifest set gdrive-workspace --onboarding ...`；禁在源碼匯入 `os.environ`、`pathlib.Path`。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  - `gcp-support`：`gcp_support/oauth_loopback.py`（無頭提示）→ `module_entry.py`（`AuthStatusOutput` 分級提示、`--no-browser` 說明、`gcp-support.health_check`）+ `contributes/core.json`。
  - `gdrive-workspace`：`sdk.py`（`StatusOutput` 擴充欄位與呈現、`SyncOutput.notes`）→ `gdrive_workspace/reconciler.py`（回傳 `remote_checked`、`opted_in_files`、0 opt-in 提示）→ `module_entry.py`（`WatchOutput`、`watch on` 健檢、`on_config_changed` 與輪詢自動解除 `_watch_auth_paused`、`gdrive-workspace.health_check`）+ `contributes/core.json` + `manifest.json`。
- **測試策略歸類**：既有業務功能擴充 + 可觀測性與恢復邏輯補強 → 擴充 `gcp-support/tests/` 與 `gdrive-workspace/tests/` 既有子系統測試，跑預設 scope `dev test -j 2 --cold`。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/gcp-support/{module_entry.py,gcp_support/oauth_loopback.py,contributes/core.json}` | Modify/Add | 分級授權指引、無頭／`--no-browser` 說明、純本地 `gcp-support.health_check` 與 `health_checks` 註冊。 |
| `yscb/source/gdrive-workspace/{sdk.py,module_entry.py,gdrive_workspace/reconciler.py,contributes/core.json,manifest.json}` | Modify | `watch_paused_reason` 揭露與自動恢復、`watch on` 前置健檢、0 opt-in 提示、離線標註與衝突修復建議、`gdrive-workspace.health_check` 與 `onboarding`。 |
| `README.md`、`docs/{gcp-support,gdrive-workspace}/*`、隨包 `README.md` | Modify | 同步根目錄下游 Day-0 / `doctor` / `restore` 指南與雙模組參考文檔。 |

- **ADR-01**：`gdrive-workspace` 僅透過 `manifest.dependencies` 宣告之 `gcp-support.auth.status` 與標準 `CONFIG_CHANGED_EVENT` 感知憑證刷新並自動解除 `_watch_auth_paused`，零跨模組 `config.local://` 越權讀取且零修改 `core`。

---

## 3. 介面與例外契約規格 (P03)

```python
# gcp-support/module_entry.py
def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult: ...

# gdrive-workspace/sdk.py
@dataclass(frozen=True, slots=True)
class StatusOutput(HumanRenderable, ExitCodeProvider):
    ...
    watch_paused_reason: str = ""
    remote_checked: bool = False
    opted_in_files: int = -1

# gdrive-workspace/module_entry.py
def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult: ...
```

- **錯誤與例外契約**：`gcp-support.health_check` 與 `gdrive-workspace.health_check(remote=False)` 純本地 0 網路且不拋未捕捉例外；`on_config_changed` 安全容錯不中斷事件流。
- **Bottom-Up 實作順序**：`gcp-support` → `gdrive-workspace` → `dev manifest set` → `dev check --all --strict` + `dev test -j 2 --cold` → `@build` 熱部署 → 實機 `python yscb.py doctor --cold` 全 7 模組驗收 → 全倉文檔同步。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若 `gdrive-workspace` 在未授權或未綁定工作區呼叫 `health_check(remote=False)`，必須在未觸發任何網路 API 前於本地判斷 `root_folder_id` 與本機狀態，確保 `yscb doctor` 恆常 `<50ms` 完成且絕不因 Google OAuth 未登入而噴網路異常。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **專案根部** | `README.md` | Modify | 補充下游 Day-0 自動還原、`yscb doctor` 健康檢查與自動同步體驗說明。 |
| **中觀 (`docs/`)** | `docs/gcp-support/reference.md`, `docs/gdrive-workspace/reference.md` | Modify | 同步 `health_check` 探針、分級指引、`watch_paused_reason` 與離線標註契約。 |
| **隨包 (`README.md`)** | `yscb/source/gcp-support/README.md`, `yscb/source/gdrive-workspace/README.md` | Modify | 同步下游健康檢查與設定說明。 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `gcp-support` 分級指引、無頭／`--no-browser` 引導、純本地 `gcp-support.health_check` 與 `contributes/core.json`。
- [x] **TASK-02**：實作 `gdrive-workspace` `watch_paused_reason` 揭露與自動恢復、`watch on` 健檢、0 opt-in 提示、離線標註、衝突建議、`gdrive-workspace.health_check` 與 `onboarding`。
- [x] **TASK-03**：補齊雙模組測試並通過 `dev check --all --strict --cold`、`dev test -j 2 --cold`（預設 scope）、`@build` 熱部署、實機 `doctor` 全 7 探針驗證與文檔同步。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| - | Minor | 無偏差 | - |
