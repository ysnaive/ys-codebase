# 效能優化閉環總驗收報告 (Performance Loop Summary)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：`python yscb.py aw plan check` 將嚴格核驗 ① 宿主入口檔零殘留 `YSCB_TEMP_LOOP_GOAL` 暫態錨點 ② §1 最終全量回歸驗收證據完備且無未解決之阻塞狀態 ③ §2 具累計量化成果與 KEEP Commit 清單 ④ §4 獲開發者確認後勾選單一二元裁決（`[驗收通過]` 或 `[退回重修]`）。

---

## 1. 最終全量回歸驗收證據 (Final Regression Verification)

- **長任務暫態目標錨點清理**：依 [perf_charter.md](./perf_charter.md) 契約本輪未啟用 `YSCB_TEMP_LOOP_GOAL`；經 `grep -n YSCB_TEMP_LOOP_GOAL AGENTS.md` 與 `git diff bf7c583b..HEAD -- AGENTS.md` 實證為零變更、零殘留（`ZERO_TEMP_GOAL`）。
- **全量回歸指令與結果**：
  - `python yscb.py dev check --all --strict`：**10/10 模組全部 PASS**（`gdrive-workspace` 19 files, `contract=ok`, 0 fails, 0 warns；全倉 303 files 0 fails, 0 warns）。
  - `python yscb.py dev test gdrive-workspace --all-scopes -j 2`：**PASS 25/25**（0 失敗、0 異常、0 略過、0 `ResourceWarning`，耗時 `6148.1 ms`，日誌 `cache://dev/test-logs/gdrive-workspace_latest.log`）。
  - 本機 `@build` 熱部署與實機 `--profile` 驗證通過（`yscb.config.json` 維持乾淨）。
- **測試不變性核查**：依契約授權之 `tests-strengthen-only` 模式，掃描 `git diff -U0 bf7c583b..HEAD -- 'yscb/source/gdrive-workspace/tests/*'` 實證**既有測試刪除／放寬行數為 0**（`ZERO_DELETED_TEST_LINES`）；純新增 9 組回歸測試（`+596` 行，覆蓋單路徑剪枝、BFS 批次列舉、狀態檔 SHA 快取、本機目錄拓撲快取、墓碑生命週期與蒸發、Step 0 刪除恢復、同名檔夾與重複夾阻斷、Watcher 託管夾搬移偵測與分類器萬用字元）。Public SDK（`sdk.py`）、SQLite Schema v1 與外部語意零破壞。
- **隔離分支與差異摘要**：
  - 隔離分支：`perf/gdrive-workspace-loop`（基準 `core_v2` commit `bf7c583b`）。
  - 範疇合規：`git diff --stat bf7c583b..HEAD` 計 19 檔（`+2926 / -864`），100% 收斂於 `yscb/source/gdrive-workspace/`（15 檔）與本計畫目錄（4 檔）；無跨模組改動、無殘留暫存檔；`.vscode/settings.json` 依開發者指示維持未暫存。

---

## 2. 累計量化成果總覽 (Cumulative Quantitative Results)

- **迭代與收斂統計**：
  - 共執行 **4 波**（Wave 1 零開銷埋點＋實機體感波不計上限，加上 3/3 優化審計波次 Wave 2–4，全採 `no-ast-kdb` 三路盲眼探索＋獨立盲眼反方 `Devil's Advocate` 複審）。
  - 裁決統計：**KEEP 4 / REVERT 0**；盲眼反方駁回 1 筆假陽性（`ScopedVfs.move` 已於 Core 內建父目錄自動建立）；分流 **5 筆 Exit B** 至 [deferred_audit.md](./deferred_audit.md)（`DA-01`~`DA-05`）。
  - 停機原因：已達契約核定 3/3 優化波次上限，核心熱點與實證 P0/P1 缺陷皆已收斂。
- **核心指標前後對比（實機 `item_count=611` / 80 目錄；合成基準 `items=611, dirs=80` P50）**：

| 量測維度 | Step 0 基線 | Wave 4 最終實測 | 淨增益 |
| :--- | ---: | ---: | :--- |
| **實機全倉 `sync --dry-run --profile`**（611 檔 / 80 夾） | `60,738.11 ms` | **`6,617.59 ms`** | **-89.1%（9.2× 加速）**；`Task Self` `60,393 -> 2.63 ms` |
| **實機單路徑 `sync docs/README.md --dry-run --profile`** | `60,149.95 ms` | **`2,103.54 ms`** | **-96.5%（28.6× 加速）** |
| **實機離線 `status` Daemon Task**（611 檔） | `209.37 ms` | **`77.56 ms`** | **-63.0%**（`Classify` `46.65 -> 2.52 ms`, `-94.6%`；`Task Self` `85.26 -> 1.95 ms`, `-97.7%`） |
| **實機離線 `status` CLI 端到端**（暖機 P50 / `--profile`） | `312.0 ms` | **`234.4 ms`（W3 P50）／`149.1 ms`（W4 profile）** | **-24.9% ~ -52.2%**（含離線 `git check-ignore` 短路） |
| **合成基準 `status_offline_p50`**（`611 items, 80 dirs`） | `105.91 ms` | **`45.88 ms`** | **-56.7%** |
| **合成基準 `full_dry_run_p50`**（`611 items, 80 dirs`） | `140.87 ms` | **`53.56 ms`** | **-62.0%**（`net_calls`: `95 -> 93`；實機 `DriveClient` 批次列舉 + 拓撲快取可再扁平化至 4 批） |
| **合成基準 `single_path_dry_run_p50`**（`611 items, 80 dirs`） | `142.52 ms` | **`47.10 ms`** | **-67.0%**（`net_calls`: `95 -> 5`, **-94.7%**） |

- **新增零開銷 Profiling 埋點清單**：
  - 新增 `gdrive_workspace/_prof.py`（走 Core `NullProfiler` 零開銷短路），建立單根階層化剖面樹：`Gdws/ScanLocal/*`（`SpaceFiles`/`Normalize`/`HashCacheLoad`/`Classify`/`HashMiss`/`HashCacheSave`）、`Gdws/ScanRemote/*`（`PrefetchTopLevels`/`ListRoot`/`ListRepo`/`BaseSubtree`/`OverlaySubtree`）、`Gdws/RemoteState/*`（`Load`/`Commit/{Load,Upload,Rescue,Settle,Verify}`）、`Gdws/GitProbe/*`（`Head`/`BranchKeys`/`LargeWarnings`/`FastForwardGitignore`）、`Gdws/Reconcile/*`（`InitDriveId`/`StartPageToken`/`EnsureRepoDir`/`Step0Pending`/`BaselinesLoad`/`BaselineUnion`/`Precheck`/`PlanPass`/`Upload`/`Download`/`PreferUpload`/`PreferDownload`/`QuarantineLocal`/`QuarantineRemote`/`Evaporate`）、`Gdws/Status/*`、`Gdws/Watcher/PollChanges`、`Gdws/Init`、`Gdws/Clean` 與子節點 `Drive/*`（`GetFile`/`ListChildren`/`ListChildrenBatch`/`DownloadSmall`/`PaceWrite`/`StartPageToken`/`ListChanges`）。黑盒 Self 由 99.6% 降至 <0.1%。
- **保留之 KEEP Commit 清單（共 4 筆）**：
  1. `7b263c50` — **Wave 1 (`KEEP`)**：零開銷 `_prof.py` 剖析埋點、單路徑遠端掃描剪枝（19.1×）與 `ProgressEvent` 進度回報。
  2. `28365c8c` — **Wave 2 (`KEEP`)**：`DriveClient.list_children_batch` BFS 批次列舉（全倉 8.6×）、預編譯分類器、SQLite/狀態短路，並修復 5 項 P0 與 11 項 P1 缺陷。
  3. `1b03223f` — **Wave 3 (`KEEP`)**：`.yscb_workspace_state.json` `(file_id, sha256)` 本機原始快取與記憶體預檢、三層頂部預取（`WM_BASE_FOLDER_ID`）、`--prefer remote` 墓碑解鎖、重複夾子孫阻斷、非法名／冒號防護、Step 0 刪除修復與 Watcher 託管夾搬移偵測。
  4. `f6ddf074` — **Wave 4 (`KEEP`)**：本機目錄拓撲快取（`remote_folders.cache`）扁平預取與 Watcher 冷啟動播種、`Drive/*` 單根剖析樹修復、離線 `status` `git check-ignore` 短路、分類器 C 級快路徑與萬用字元修復、Drive 同名檔夾碰撞防崩潰、`clean`/`status --remote` 重綁與 Shared Drive 補齊及重複狀態檔合併修正。

---

## 3. Deferred Audit (Exit B) 審計處置清單 (Exit B Disposition)

詳見 [deferred_audit.md](./deferred_audit.md)，共 5 筆待開發者裁決後續去向：

| 編號 | 類別 | 摘要 | 建議處置選項 |
| :--- | :---: | :--- | :--- |
| **DA-01** | 測試調整 | 調高 `GIT_BATCH_MAX_PATHS`（500 -> 2000 或依 128 KiB stdin 上限）省 1 次 `git check-ignore`（~17ms），觸及既測單批 `<=500` 斷言 | ① 返回 `sub_04` `code.iterate-dev` 同步調整常數與單測；② 記入 `TODO.md`；③ 暫不處理 |
| **DA-02** | API 擴展 | 統一 `GDWS_SYNC_REF`（`SyncInput`）與 `sync_cli`（`SyncCliInput`）修復跨模組 `ctx.call` 失敗 | ① **建議**：返回 `sub_04` `code.iterate-dev` 優先修補並補跨模組呼叫整合測試；② 另立計畫 |
| **DA-03** | 語意變更 | 無 `.git` 工作區（`has_git=False`）快轉覆寫是否預設本地隔離備份（觸及既測 `quarantined_count == 0` 斷言） | ① 維持現況不備份免隔離區膨脹；② 另立需求調整語意 |
| **DA-04** | API 擴展 | 釐清公開參數 `CleanInput.delete`（目前實作未讀取該欄位） | ① **建議**：返回 `sub_04` `code.iterate-dev` 決定移除或賦予明確語意（如預設 dry-run / 永久刪除）；② 記入 `TODO.md` |
| **DA-05** | 架構擴展 | 基於 `changes.list` 之遠端目錄樹增量快取（需 SQLite Schema v2 與雙游標不變量） | ① **建議**：存入 `plans/roadmap/` 作為未來超大型倉庫（數千目錄以上）擴充儲備；② 暫不處理 |

---

## 4. 開發者驗收簽核 (Developer Acceptance Sign-Off)

> **嚴禁代理自行簽核**：請呈現 §1~§3 回歸證據、量化成果與 Exit B 清單給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [ ] `[驗收通過]`：確認全量回歸全綠、不變性未破、暫態錨點已清除且量化成果達標，通過 `code.perf-review` 驗收（不含自動合併實驗分支或 `aw.close` 授權）。
- [ ] `[退回重修]`：驗收未通過，退回補齊回歸證據或修正效能／合規缺口。
