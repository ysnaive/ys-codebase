# 批次總驗收與延後項裁決報告 (Batch Summary)

> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 子計畫交付總覽 (Sub-Plan Deliverables Summary)

| 子計畫 | 採用工作流 | 最終狀態 | 交付摘要與驗證證據 |
| :--- | :--- | :---: | :--- |
| `sub_01_core_sdk_primitives` | `code.full` | `CLOSED` | 補齊 Core 2.0 四項公開原語：`ScopedVfs.write_stream` 原子串流寫入（`atomic_write_stream` + 實體／記憶體 VFS 雙支援）、`owner_only` POSIX `0o600` 原子建檔、`TaskContext.tty_write/tty_read_line/tty_read_secret` 受控終端 I/O、`core.surface.sdk`（`CORE_CONFIG_SET_REF`/`ConfigSetInput`/`ConfigSetOutput`，60 符號）與 `core.surface.sdk.advanced`（`JsonObject`，45 符號）；`dev check core --strict` 0 fails、全量 `168/168 PASS`（0 `ResourceWarning`）、`docs/core` 11/11 PASS，已部署 `core@build` |
| `sub_02_gcp_support_v2` | `code.full` | `CLOSED` | 全新實作 Tier 0 純標準庫模組 `yscb/source/gcp-support/`（別名 `gcp`）：`oauth_scopes` 擴充點、單一 `GcpSupportConfig`（含 `secret_field()`）、`config.local://@/` 雙向隔離憑證、單執行緒 `127.0.0.1` S256 PKCE Loopback + `--no-browser` + 三途徑沙盒匯入、`GCP_ENSURE_TOKEN_REF` 單飛刷票與無狀態 `GcpTransport`；`dev check gcp-support --strict` 0 豁免通過、`9/9 PASS`（0 `ResourceWarning`）、`docs/gcp-support` 2/2 PASS，已部署 `gcp-support@build`（並於全倉實機 CLI 冒煙修正 `auth` 子群組 `cli=("auth", ...)` 路由） |
| `sub_03_gdrive_workspace_v2` | `code.full` | `CLOSED` | 全新實作 Tier 0 純標準庫模組 `yscb/source/gdrive-workspace/`（別名 `gdws`）：無 `!gitignore` 之 `gdrive-workspace/sync` 空間基底、3 表 SQLite WAL + 換綁柵欄、`_workspace_state.json` `{s,q}` 無 `If-Match` 三段寫後核驗＋分頁版本救援、Shared Drive + `canTrash=False` 降級、Model B+ 分批防截斷路由 + 大檔版控雙態告警、五階三方/單向對帳、Resumable 410 咬合、`AncestryNoiseFilter` 動態失效、5 支 CLI 與生態詞條／技能／速查卡；`dev check gdrive-workspace --strict` 0 豁免通過、11 大回歸劇本（A～K）`13/13 PASS`（0 `ResourceWarning`）、`docs/gdrive-workspace` 2/2 PASS，已部署 `gdrive-workspace@build` |

---

## 2. 延後議題裁決清單 (Deferred Issues Disposition)

詳見 [deferred_issues.md](./deferred_issues.md)，本批次共紀錄 **1 筆**非阻斷延後議題：

- **`DI-01`**（來源：`sub_02_gcp_support_v2`，位置：`yscb/source/dev/dev/checker.py:1338` `_schema_content_sig`）：
  - **實證事實**：當「尚未安裝」且宣告 `extension_points` 之源碼模組同時帶有 `contributes/<self>.json` 時，`_resolve_host_contributes_schema` 呼叫 `core.compile_contracts` 回傳之凍結 `MappingProxyType` 直接送入 `json.dumps(schema)` 會拋 `TypeError: Object of type mappingproxy is not JSON serializable`。
  - **影響評估**：僅發生於未安裝模組之自我貢獻檔；`gcp-support` 移除冗餘空自貢獻並安裝 `@build` 後，下游模組（含 `gdrive-workspace`）貢獻 `contributes/gcp-support.json` 完全不受影響。
  - **建議處置（請裁決）**：
    1. **推薦 — 追加小型 `aw.revision@dev_schema_sig`**（約 5 行）：將 `_schema_content_sig` 內遞迴解凍 `Mapping` 轉普通 `dict` 後再 `json.dumps` 並補 1 筆單測。
    2. **轉記 `/todo`**：記錄至 `plans/roadmap/TODO.md` 後續統一修補。
    3. **維持現狀 / Drop**：不處理。

---

## 3. 整體總結與後續建議 (Overall Summary & Follow-Up)

- **全局達成狀況與跨子計畫驗證**：
  - 全倉靜態憲法檢核 `python yscb.py dev check --all --strict`：**10/10 模組 PASS（301 files, 0 fails, 0 warns）**，新增模組零豁免通過全部 46 條規則。
  - 全倉知識庫檢核 `python yscb.py kdb docs check --strict`：**48/48 託管文檔 PASS（0 errors, 0 warns）**。
  - 工作流投影同步 `python yscb.py aw release`：**0 warnings**，已將 `gdrive-workspace` 技能與 `gcp-support`/`gdrive-workspace` 速查卡同步投影至 `antigravity` 宿主。
  - 實機 CLI 冒煙驗證：`yscb gcp auth -h`、`yscb gcp auth status --json`、`yscb gdws -h`、`yscb gdws sync -h` 均正常回應且自動聚合 `https://www.googleapis.com/auth/drive` Scope。
  - 維持原 [2026_12_26_1335_vscode_support_v2_migration](../2026_12_26_1335_vscode_support_v2_migration/plan.md) 為 `PAUSED` 未受影響。
- **備註（Minor CLI 旗標對齊）**：因 Core 2.0 保留全域旗標 `--yes`，`gdws sync` 放行大量上傳之 CLI 旗標定名為 `--confirm-large`（SDK `SyncInput.yes` 契約不變）。
- **後續建議**：請審閱上述交付與 `DI-01` 處置；確認驗收後可選擇是否立即追加 `DI-01` 小修或直接 `aw.close` 封口並開始實機 `yscb gcp auth login` / `yscb gdws init` 測試，接著再恢復 `vscode-support` 最終對接。

---

## 4. 批次總驗收簽核 (Batch Acceptance Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 交付成果與延後議題處置清單給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [ ] 確認全體子計畫交付成果與延後議題處置建議，准予完成批次總驗收
