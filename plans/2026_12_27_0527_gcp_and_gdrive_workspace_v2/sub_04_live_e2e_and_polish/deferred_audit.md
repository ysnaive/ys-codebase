# 延後審計清單 (Deferred Audit — Exit B)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

> **Exit B 分流紀律**：凡於 `code.perf-run` 剖析中發現之高收益優化機會，若其作法會觸及底層業務邏輯、語意契約、Public API 或既有測試斷言，**嚴禁於閉環內修改代碼**，須立即登記於本文件並轉往下一個合規熱點；留待 `code.perf-review` 統一由開發者裁決後續去向。若全程無 Exit B 項目，請於下方明載「無待審計項目」。

---

## 1. 待審計總覽表 (Deferred Audit Summary)

| 編號 | 類別 | 目標模組 / 符號 | 實測熱點摘要 | 觸及不變性原因 | 預估效益 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| DA-01 | 測試調整 | `gdrive_workspace/config.py::GIT_BATCH_MAX_PATHS` | 611 檔（stdin ~22 KiB）因單批上限 500 拆為 2 次 `git check-ignore` 子行程（多 ~17ms） | `tests/test_classifier_git_and_state.py:116-119` 顯式斷言 `len(batches) >= 80` 且單批 `<= 500` | `status` / `sync` 各省 ~17ms（減少 1 次子行程） |
| DA-02 | API 擴展 | `sdk.py::GDWS_SYNC_REF` 與 `module_entry.py::sync_cli` | `GDWS_SYNC_REF` 宣告 `SyncInput`（`direction`/`yes`），但註冊任務 `gdrive-workspace.sync` 接收 `SyncCliInput`（`pull`/`push`/`confirm_large`），跨模組 SDK 呼叫會 `CODEC_VALIDATION_FAILED` | 統一 `SyncInput` 需變更公開 SDK DTO 欄位與 CLI `--help` 介面（新增可選 `pull`/`push` 與 `--direction`） | 修復跨模組 `ctx.call(GDWS_SYNC_REF, ...)` 公開契約可用性 |
| DA-03 | 語意變更 | `gdrive_workspace/reconciler.py`（無 Git 工作區 `fast_forward` 備份） | 無 `.git` 工作區（`has_git=False`）下遠端快轉覆寫不會自動將舊版備份至本地隔離區 | `tests/test_remote_state_and_reconciler.py:46,78` 於無 `.git` 下明確斷言 `out_b.quarantined_count == 0` | 強化無版控工作區快轉覆寫之本地可回滾保護 |
| DA-04 | API 擴展 | `sdk.py::CleanInput.delete` 與 `module_entry.py::clean` | `CleanInput` 與 CLI 公開宣告 `--delete`，但 `clean()` 全函式未讀取 `req.delete` | 決定改為永久硬刪（須增 `DELETE /files/{id}` 並評估安全等級）、預設 dry-run 或移除欄位皆屬公開契約變更 | 消除公開契約無效參數並對齊文檔與實作語意 |
| DA-05 | 架構擴展 | `reconciler.py::scan_remote_tree` 與 `state_store.py` | 穩態全量 `sync --dry-run` 之 `ListChildrenBatch` 仍佔 ~5.0s（~80 個遠端目錄 BFS 分層掃描） | 引入 `changes.list` 增量遠端樹快取須新增 SQLite Schema v2 資料表、雙游標不變量與目錄跨父節點搬移遞迴失效保護，超出不變性優化閉環範圍 | 穩態全量掃描網路呼叫可由 ~10 批降至 1 次 `changes.list`（估省 4–5s） |

---

## 2. 詳細條目 (Detailed Entries)

### DA-01：調高 `GIT_BATCH_MAX_PATHS` 減少 `git check-ignore` 子行程次數
- **目標模組 / 符號**：`yscb/source/gdrive-workspace/gdrive_workspace/config.py::GIT_BATCH_MAX_PATHS`
- **實測瓶頸證據**：實機 611 檔（NUL 編碼僅 ~22 KiB，遠低於 128 KiB stdin 上限）因 `GIT_BATCH_MAX_PATHS = 500` 被迫啟動 2 次 `git check-ignore`（`Proc/Run` 34.2–42.5ms，單次約 17–21ms）。
- **為何觸及不變性（Exit B 依據）**：`tests/test_classifier_git_and_state.py:116-119` 顯式斷言 40,000 筆路徑經 `iter_nul_path_batches` 須至少切分為 80 批且每批 `<= 500`。
- **建議後續處置**：開發者確認後透過 `aw.revision` 或 `code.iterate` 放寬為以 `GIT_BATCH_MAX_STDIN_BYTES` 為主（或調至 `2000`）並同步更新該單測斷言。

### DA-02：統一 `GDWS_SYNC_REF`（`SyncInput`）與 `gdrive-workspace.sync` CLI 輸入契約
- **目標模組 / 符號**：`yscb/source/gdrive-workspace/sdk.py::SyncInput`, `GDWS_SYNC_REF`；`module_entry.py::sync_cli`
- **實測瓶頸證據**：`GDWS_SYNC_REF = TaskRef("gdrive-workspace.sync", SyncInput, SyncOutput)`，但 `sync_cli` 宣告 `req: SyncCliInput`（欄位 `pull`/`push`/`confirm_large`），Core `DataclassCodec.decode` 拒收 `SyncInput` 欄位 `direction`/`yes` 致跨模組 SDK 調用必失敗。
- **為何觸及不變性（Exit B 依據）**：統一令 `gdrive-workspace.sync` 接收 `sdk.SyncInput`（附 `Option(long_name="confirm-large")` 與可選 `pull`/`push` 旗標）會更動公開 `SyncInput` 欄位與 CLI `--help`。
- **建議後續處置**：於 `code.perf-review` 後返回 `sub_04` `code.iterate-dev` 落地統一 `SyncInput` 並補跨模組 `ctx.call(GDWS_SYNC_REF, ...)` 整合測試。

### DA-03：無 Git 工作區（`has_git=False`）快轉覆寫是否預設本地隔離備份
- **目標模組 / 符號**：`yscb/source/gdrive-workspace/gdrive_workspace/reconciler.py::run_reconcile`
- **實測瓶頸證據**：`has_git=True` 在 `main` 分支之 `.gitignore` 檔已於 Exit A 補齊延遲備份；惟 `has_git=False` 純非版控專案快轉覆寫仍維持直接覆寫不備份。
- **為何觸及不變性（Exit B 依據）**：`tests/test_remote_state_and_reconciler.py:46,78` 顯式斷言無 `.git` 時 `out_b.quarantined_count == 0`。
- **建議後續處置**：評估無 Git 專案是否維持不備份（免本地隔離區膨脹）或另立需求調整語意。

### DA-04：釐清並落地或移除 `CleanInput.delete` 公開參數
- **目標模組 / 符號**：`yscb/source/gdrive-workspace/sdk.py::CleanInput`、`module_entry.py::GdriveWorkspaceModule.clean`
- **實測瓶頸證據**：`clean()` 無論傳入 `--delete` 與否均執行相同本地刪除與遠端 `trash_file` 行為。
- **為何觸及不變性（Exit B 依據）**：調整 `--delete` 語意（或移除欄位）屬 Public SDK 與 CLI 契約變更。
- **建議後續處置**：於 `sub_04` `code.iterate-dev` 確認是要移除 `--delete`、或讓無 `--delete` 時為 dry-run 預覽、或以 `--delete` 執行永久刪除。

### DA-05：基於 `changes.list` 之遠端目錄樹增量快取
- **目標模組 / 符號**：`yscb/source/gdrive-workspace/gdrive_workspace/reconciler.py::scan_remote_tree`、`state_store.py`
- **實測瓶頸證據**：Wave 2 批次分層掃描將全倉 611 檔 / 80 目錄自 60.7s 降至 7.06s 後，`ListChildrenBatch`（10 批共 5,003ms）成為剩餘最大網路耗時。
- **為何觸及不變性（Exit B 依據）**：以 `changes.list` 增量維護遠端樹快取需新增 SQLite Schema v2 資料表、維護與既有 `changes_page_token` 同步之雙游標邊界，並處理 Drive API 目錄搬移／更名不向子孫廣播變更與 `Scenario H` 游標倒推等一致性風險。
- **建議後續處置**：若未來同步規模成長至數千目錄以上，另立正式 `code.full` 設計案引入受控 Schema v2 遠端樹快取與定期全量校驗。
