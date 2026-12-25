# 修訂紀錄書 (Revision Log)

> 功能名稱：sub_02_v2_hardening_and_perf_loop  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.0  

---

## 1. 修訂紀錄清單 (Revision Entries)

### [REV-01] 階段 1：首輪量化實測確定性 Bug 修復與 `ast` CLI 選項擴充
- **修訂類別**：Bugfix / CLI UX
- **涉及檔案**：
  - `core_v2/yscb/source/core/core/filesystem/storage/database.py`
  - `core_v2/yscb/source/core/core/execution/runtime/worker_pool.py`
  - `core_v2/yscb/source/ast/{sdk.py,ast_engine/slicer.py,ast_engine/engine.py,assets/usage_guide.md}`
  - `core_v2/yscb/source/knowledge-db/knowledge_db/sync/coordinator.py`
  - `core_v2/yscb/source/agents-workflow-coding/assets/skills/manual-ast/SKILL.md`
  - `/workspace/_yscb_ABTest/harness/scripts/snapshot_and_reset.py`
- **修訂摘要**：
  - **`core` `database.py`（根治 `virtiofs` SQLite WAL `SIGBUS`）**：新增 `_stg_unlink_stale_shm_before_open`（受 `fcntl.lockf(LOCK_EX|LOCK_NB)` 跨進程鎖與 `_STG_OPEN_DB_PATHS` 同進程參考計數雙重保護）＋ `_stg_checkpoint_residual_wal_on_open` ＋ `did_migrate`/`did_residual_cp` 後重開 `write_conn` 與 `close()` 清理無主 `-shm`，徹底消除 `virtiofs` 上新建/遷移/還原 WAL 庫之確定性 `SIGBUS (rc=-7)`。
  - **`core` `worker_pool.py`**：新增 `_annotate_transport_lost_outcome`，於子進程崩潰導致 `transport_lost` 時輪詢 `proc_tree.poll()` 並附帶具體退出碼與 POSIX 訊號名（如 `worker exited with code -7 / SIGBUS`）。
  - **`ast` + `knowledge-db`（防平行搶佔 + `on_close()` 洩漏修復 + CLI 選項擴充）**：`ast/sdk.py` 匯出 `AST_CATCH_UP_SYNC_REF`（`SERIALIZE`）；`knowledge-db` `coordinator.py` 讀路徑改呼 `AST_CATCH_UP_SYNC_REF` 根治平行 `kdb search` 自相搶佔；補齊 `KnowledgeDbModule.on_close()` 釋放 `ModuleDatabase`；擴充 `ast outline -k` 支援 `properties` 與逗號多值（`methods,properties`），擴充 `ast find` `-k`/`-l` 支援逗號多值，同步更新 `usage_guide.md` 與 `manual-ast/SKILL.md`。
  - **`harness` `snapshot_and_reset.py`**：`save-db-baselines`/`reset` 先停 daemon、清除無主 `-shm` 後執行 `PRAGMA wal_checkpoint(TRUNCATE)` 並排除 `*-wal`/`*-shm`，同步納入 `core/space` 確保 0 dirty files 乾淨基準。
- **驗證結果**：**PASSED** — `dev check --all --strict` 6/6 PASS (0 warns)、`verify_repo_meta.py` PASS、`aw compile` PASS (91 artifacts / 27 skills / 0 warns)；新增回歸測試全數通過（`core` WAL checkpoint + signal annotation、`ast` `properties`/csv kinds、`knowledge-db` `ast.catch_up_sync`），並於 `/workspace/_yscb_ABTest/v2` 實測 0 `SIGBUS`、`kdb status` 100% 向量就緒與 `ast outline -k properties` / `ast find -k class,interface` 通過。

### [REV-02] 階段 2–4：全專案 6 模組＋入口檔 `code.perf-loop` 效能閉環（R1–R48）與地毯式確定性 Bug 掃蕩
- **修訂類別**：Perf Loop / Bugfix
- **涉及檔案**：`core_v2/yscb.py` 與 `core_v2/yscb/source/{core,dev,ast,knowledge-db,agents-workflow,agents-workflow-coding}/`（詳見 [`experiment_log.md`](./experiment_log.md) 與 [`perf_summary.md`](./perf_summary.md)）
- **修訂摘要**：
  - 完成 48 輪實驗（47 輪 `KEEP`、1 輪 `REVERT` R22），涵蓋 Hotspot #1（增量同步與寫入零擾動）、Hotspot #2（前景檢索與治理破秒）、Hotspot #3（CLI 啟動與 `CreateKernel` 瘦身）及全 6 模組地毯式掃蕩。
  - 同步修復 3 項於地毯掃蕩揪出之 `_meta` 明定確定性缺陷（`space_sync` 過期 RPC 封裝欄位、`ast` 空邊無謂刪除、`OneShotVenvHost` 冷回合遺失磁碟指紋熱更）；另登記 4 項涉及 Public API 或未定語意之項目於 [`deferred_audit.md`](./deferred_audit.md)（`EXIT-B-01`～`04`）。
- **驗證結果**：**PASSED** — `dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` PASS、`aw compile` PASS (91 artifacts / 27 skills / 0 warns)；全 6 模組回歸全綠（`aw` 35/35、`aw-coding` 9/9、`dev` 75/75、`ast` 41/41、`kdb` 30/30、`core` 23/23 + tmpfs symlink 2/2）；`dev check` **21.5×**、`kdb_docs_check_dirty1_md` **10.46×**、`kdb_docs_check_clean` **7.86×**、`kdb_search_dirty1_cs` **6.94×**、`aw compile` **6.08×**；沙盒與 `_db_baselines/v2` WAL-free 乾淨還原。

---

## 2. 結案與合規檢核 (Completion & Compliance Checklist)

- [x] **修訂與驗證完畢**：階段 1 與階段 2 所有保留項目皆通過 `dev check --all --strict`、`verify_repo_meta.py` 與受影響模組全量回歸。
- [x] **日誌與文檔同步**：已同步更新 `changelog.md`、`experiment_log.md`、`deferred_audit.md` 與 `perf_summary.md`（零觸碰 1.x `docs/` 與根目錄 `CHANGELOG.md`）。
- [x] **標頭狀態更新**：完成上述檢核並將其餘項勾選 `[x]` 後，將頂部標頭 `> 狀態：` 更新為 `Completed`。
- [x] **結構合規檢核（最終守門）**：實機執行 `python3 yscb.py agents-workflow plan verify 2026_12_23_1716_yscb_v2_quant_eval_platform/sub_02_v2_hardening_and_perf_loop` 驗證 100% Passed。
