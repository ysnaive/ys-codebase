# 批次總驗收與延後項裁決報告 (Batch Summary)

> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 子計畫交付總覽 (Sub-Plan Deliverables Summary)

| 子計畫 | 採用工作流 | 最終狀態 | 交付摘要與驗證證據 |
| :--- | :--- | :---: | :--- |
| `sub_01_core_sdk_primitives` | `code.full` | `CLOSED` | 補齊 Core 2.0 四項公開原語：`ScopedVfs.write_stream` 原子串流寫入（`atomic_write_stream` + 實體／記憶體 VFS 雙支援）、`owner_only` POSIX `0o600` 原子建檔、`TaskContext.tty_write/tty_read_line/tty_read_secret` 受控終端 I/O、`core.surface.sdk`（`CORE_CONFIG_SET_REF`/`ConfigSetInput`/`ConfigSetOutput`，60 符號）與 `core.surface.sdk.advanced`（`JsonObject`，45 符號）；`dev check core --strict` 0 fails、全量 `168/168 PASS`（0 `ResourceWarning`）、`docs/core` 11/11 PASS，已部署 `core@build` |
| `sub_02_gcp_support_v2` | `code.full` | `CLOSED` | 全新實作 Tier 0 純標準庫模組 `yscb/source/gcp-support/`（別名 `gcp`）：`oauth_scopes` 擴充點、單一 `GcpSupportConfig`（含 `secret_field()`）、`config.local://@/` 雙向隔離憑證、單執行緒 `127.0.0.1` S256 PKCE Loopback + `--no-browser` + 三途徑沙盒匯入、`GCP_ENSURE_TOKEN_REF` 單飛刷票與無狀態 `GcpTransport`；`dev check gcp-support --strict` 0 豁免通過、`9/9 PASS`（0 `ResourceWarning`）、`docs/gcp-support` 2/2 PASS，已部署 `gcp-support@build`（並於全倉實機 CLI 冒煙修正 `auth` 子群組 `cli=("auth", ...)` 路由） |
| `sub_03_gdrive_workspace_v2` | `code.full` | `CLOSED` | 全新實作 Tier 0 純標準庫模組 `yscb/source/gdrive-workspace/`：3 表 SQLite WAL + 換綁柵欄、無 `If-Match` 三段寫後核驗＋分頁版本救援、Shared Drive + `canTrash=False` 降級、Model B+ 分批防截斷路由 + 大檔版控雙態告警、五階三方/單向對帳、Resumable 410 咬合、`AncestryNoiseFilter` 動態失效、5 支 CLI 與生態詞條／技能／速查卡；`dev check gdrive-workspace --strict` 0 豁免通過、11 大回歸劇本（A～K）`13/13 PASS`，已部署 `gdrive-workspace@build` |
| `sub_04_live_e2e_and_polish` | `code.iterate` + `code.perf-loop` | `CLOSED` | 完成實機 Google OAuth / 611 檔 6 階段 Google Drive 端到端閉環驗證、`GcpTransport` 凍結 `MappingProxyType` 解凍（`[REV-01]`）、純分支雲端拓撲 `<repo_dir>/<default_branch>/` + `<root>/.trash/` + `<root>/.yscb_workspace_state.json` + 統一 `<root>/README.md`（`[REV-02]`~`[REV-03]`）、零預設顯式 Opt-in `/gdws_sync` 與移除 `gdws` 別名（`[REV-04]`）、4 波不變性效能優化與 Profiling 埋點閉環（全倉 9.2×、單路徑 28.6×、離線核心 -63.0%，根除 5 P0 / 20+ P1-P2）、Exit B 收尾落地 `DA-01`/`DA-02`/`DA-04`（`[REV-05]`）及雙層文檔同步；`gcp-support` `10/10 PASS`、`gdrive-workspace` `26/26 PASS`、`kdb docs check --strict` `48/48 PASS` |

---

## 2. 延後議題裁決清單 (Deferred Issues Disposition)

詳見 [deferred_issues.md](./deferred_issues.md)，本批次共紀錄 **1 筆**非阻斷延後議題：

- **`DI-01`**（來源：`sub_02_gcp_support_v2`，位置：`yscb/source/dev/dev/checker.py:1338` `_schema_content_sig`）：
  - **實證事實**：未安裝且自帶 `contributes/<self>.json` 之模組呼叫 `json.dumps(schema)` 遇凍結 `MappingProxyType` 拋 `TypeError`。
  - **最終處置（已結案）**：已於母計畫 `aw.revision@dev_schema_sig#01` 修復遞迴解凍並通過 `dev` 單測回歸與 `dev@build` 熱部署。
- **效能閉環 Exit B（`DA-01`~`DA-05`，見 `sub_04_live_e2e_and_polish/deferred_audit.md`）**：已逐項由開發者裁決並結清——`DA-01`（`GIT_BATCH_MAX_PATHS = 2000`）、`DA-02`（`sync_cli`／`GDWS_SYNC_REF` 雙任務分離）、`DA-04`（`clean --dry-run`）已於 `sub_04` `[REV-05]` 落地驗證；`DA-03` 與 `DA-05` 確認 Drop。

---

## 3. 整體總結與後續建議 (Overall Summary & Follow-Up)

- **全局達成狀況與跨子計畫驗證**：
  - 全倉靜態憲法檢核 `python yscb.py dev check --all --strict`：**10/10 模組 PASS（303 files, 0 fails, 0 warns）**。
  - 核心受影響模組全量沙盒回歸：`gcp-support` **`10/10 PASS`**、`gdrive-workspace` **`26/26 PASS`**（0 `ResourceWarning`）。
  - 全倉知識庫檢核 `python yscb.py kdb docs check --strict`：**48/48 託管文檔 PASS（0 errors, 0 warns）**，已同步 [docs/README.md](../../docs/README.md)、[docs/gcp-support/spec.md](../../docs/gcp-support/spec.md) 與 [docs/gdrive-workspace/{README,spec}.md](../../docs/gdrive-workspace/README.md)。
  - 工作流投影同步 `python yscb.py aw release`：**0 warnings**，最新 `gdrive-workspace` 技能與速查卡已部署生效。
  - 實機端到端閉環已完成 Google OAuth 認證、611 檔全量推送、遠端改檔拉回、衝突與 `--prefer local` 隔離、刪除與 `clean --days 0 --dry-run` / 實清及 `watch on/off`。
  - 原 [2026_12_26_1335_vscode_support_v2_migration](../2026_12_26_1335_vscode_support_v2_migration/plan.md) 維持 `PAUSED` 未受影響。

---

## 4. 批次總驗收簽核 (Batch Acceptance Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 交付成果與延後議題處置清單給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [x] 確認全體子計畫交付成果與延後議題處置建議，准予完成批次總驗收
