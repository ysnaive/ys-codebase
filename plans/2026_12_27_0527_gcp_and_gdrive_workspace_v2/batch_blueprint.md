# 批次子計畫藍圖與授權契約 (Batch Blueprint)

> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

> **批次自治紀律**：本藍圖獲開發者簽核後，須**先執行 `python yscb.py aw plan check` 過站推前沿至 `aw.batch-review`**，再透過 `python yscb.py aw plan insert aw.sub-plan@<s1> ...` 插隊執行並由中繼子計畫各自自治選用合適工作流；各中繼子計畫仍須通過自身全套必要驗證與門禁，僅豁免中繼人工簽核停靠，最終統一收斂至 `aw.batch-review` 總驗收。

---

## 1. 批次總目標與範圍邊界 (Batch Goal & Scope)

- **批次總目標與驗收準則**：
  - 依 `R01_gcp_support_v2_design.md` 與 `R02_gdrive_workspace_v2_design.md` 已審批拍板之架構設計，循依賴 DAG 順序完成 **Core 2.0 最小基座原語補齊 → `gcp-support 2.0` → `gdrive-workspace 2.0`** 之完整實作、自動化測試、知識庫文檔與本地 `@build` 熱部署。
  - 全域驗收門檻：`core`、`gcp-support`、`gdrive-workspace` 三模組均以 **0 豁免**通過 `dev check <mod> --strict`、全量回歸於 `-W error::ResourceWarning` 達成 `0` 警告（涵蓋 `R01` 4 項安全/續傳/並發門檻與 `R02` 11 大狀態機劇本 A～K）、`kdb docs check --strict` 全綠，且 `aw release` 正常投射新增技能與速查卡。
- **既有資產查重與復用**：
  - 完整復用 Core 2.0 `ScopedVfs`、`SpaceClient`、`ModuleDatabase`、`ExtensionPointSpec`、`TaskContext.run_process`、`DataclassCodec`、`secret_field`、`@periodic` / `@on_event(SPACE_UPDATED_EVENT)` 與 `dev.testing` 沙盒框架。
  - 完整遵循 `dev-mod-core`、`manual-yscb-dev`、`standards-testing` 與 `standards-docs` 專案規範，並嚴格對齊 `R01` 審批項 `A-01~A-05` 與 `R02` 審批項 `B-01~B-04`。
- **明確排除邊界 (Out-of-Scope)**：
  - 保持 [2026_12_26_1335_vscode_support_v2_migration](../2026_12_26_1335_vscode_support_v2_migration/plan.md) 處於 `PAUSED` 狀態，本批次絕不更動該計畫或 `vscode-support` 模組。
  - 不實作 `gcp-support` Phase 2+ 認證模式（Service Account / WIF / ADC）；不實作 `plans/roadmap/gdrive_git_bundle_and_patch_workflow.md`（維持 `Deferred`）。
  - 不引入任何 `dev check` 規則豁免；不執行 Track B `[GATED]` 正式發布（`dev release`），本批次內統一採 Track A `@build` 本地驗證。

---

## 2. 子計畫拆解與依賴拓撲 (Sub-Plans & Dependency Topology)

| 順序 | 子計畫 Slug | 預定工作流 | 交付目標摘要 | 前置依賴 |
| :---: | :--- | :--- | :--- | :--- |
| 01 | `core_sdk_primitives` | `code.full` | 於 `yscb/source/core/` 補齊審批授權之 4 項公開原語：`A-01` `ScopedVfs` 原子串流寫入（支援實體/記憶體 VFS、防穿越與 `VfsEchoGuard`）、`A-02` `TaskContext` 受控 TTY 互動 I/O（非 TTY 拋 `TTY_REQUIRED`）、`A-04` `config.local://` / `owner_only` POSIX `0o600` 原子建檔權限、`B-03`/`A-03` 公開 `CORE_CONFIG_SET_REF` 與 `JsonObject` SDK 匯出；同步 `docs/core/`、`README.md`，全量回歸 `core` 並熱部署 `core@build` | 無 |
| 02 | `gcp_support_v2` | `code.full` | 依 `R01` 建立 `yscb/source/gcp-support/`（`L0->L4` 分層、單一 `GcpSupportConfig` 含 `secret_field()`、`ExtensionPointSpec("oauth_scopes")`、`sdk.py` 公開 DTO / `GcpResumableSessionExpiredError` / 3 `TaskRef` / 無狀態 `GcpTransport`、單執行緒 Loopback PKCE 與沙盒三途徑憑證匯入、`auth login\|status\|revoke`、`contributes/`、`assets/`、`docs/gcp-support/`）；0 豁免過 `dev check` + 全測試集（0 `ResourceWarning`）+ 部署 `gcp-support@build` | `core_sdk_primitives` |
| 03 | `gdrive_workspace_v2` | `code.full` | 依 `R02` 建立 `yscb/source/gdrive-workspace/`（`L0->L4` 分層、`contributes/core.json` 關閉 `.gitignore` 過濾［`B-01`］、3 表 SQLite WAL + 換綁柵欄、`_workspace_state.json` `{s,q}` 寫後核驗＋最佳努力版本救援、Shared Drive 與 `canTrash` 降級、Model B+ 分批防截斷路由與大檔版控雙態告警、五階三方/單向對帳、Resumable 咬合、動態失效 `ancestry_cache`、5 支 CLI 與 `sdk.py`、生態貢獻與 `docs/gdrive-workspace/`）；0 豁免過 `dev check` + 11 大劇本（A～K）+ 部署 `gdrive-workspace@build` 暨 `aw release` | `gcp_support_v2` |

---

## 3. 批次授權與雙軌熔斷協議 (Batch Waiver & Triage Policy)

- **中繼子計畫停靠授權**：經本藍圖簽核後，授權於連續巡航期間豁免各中繼 `aw.sub-plan` 之逐站人工簽核停靠（各子計畫內部所有必要交付、靜態門禁、單元／整合測試與文檔對齊均不得略過），統一收斂至母計畫 `aw.batch-review` 總驗收。
- **阻斷性異常（Blocking）紅線**：
  - `core` 原語變動破壞既有六域單向 DAG、SDK 互斥不變量、`dev check` 規則或造成任何既有模組（`core`/`dev`/`ast`/`kdb`/`aw`/`aw-coding`/`vscode-support`）回歸失敗；
  - `gcp-support` 公開契約（`GcpTransport` / `GCP_ENSURE_TOKEN_REF` / `GcpResumableSessionExpiredError`）偏離 `R01` 致使下游 `gdrive-workspace` 無法對接；
  - 單一問題連續嘗試 2 次失敗（Two-Strike）或觸及未授權之跨模組破壞性變更。
  - 上述任一情形觸發時 **立即停手**，轉入 `/discuss` 進行根因分析並請示開發者裁決。
- **非阻斷性異常（Non-Blocking）緩決規則**：
  - 不影響下游契約與正確性之局部議題（例如 Windows 並行下純執行耗時微調、既有 `plans/roadmap/gdrive_git_bundle_and_patch_workflow.md` 歷史文檔字眼清理、次要 TTY 排版美觀微調），登記至母計畫 `deferred_issues.md`（編號 `DI-01` 起）並詳載來源、非阻斷依據與建議處置，跳過該項續推剩餘子計畫，統一留待 `aw.batch-review` 裁決。

---

## 4. 批次藍圖簽核 (Blueprint Approval)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 子計畫清單、依賴順序與雙軌熔斷協議給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [x] 確認子計畫拆解清單、依賴拓撲、批次中繼停靠豁免授權與阻斷／非阻斷雙軌熔斷協議
