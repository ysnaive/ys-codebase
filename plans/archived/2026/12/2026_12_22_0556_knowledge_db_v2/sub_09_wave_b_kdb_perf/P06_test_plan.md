# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_09_wave_b_kdb_perf  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 效能基準 | 38k 向量 `rank_normalized_matrix` 精度、平手確定性、遮罩過濾、`<200ms` 延遲與純 Python 降級 | FR-01, NFR-01 | `test_embedding_and_retrieval.py::TestEmbeddingSelectorRrfAndFormatter` |
| **FT-02** | 單元/倉儲 | SQLite Schema v2 遷移（`idx_vectors_model`、`file_ext`）、`read_watermarks()`、真 $O(1)$ `read_summary()`、`executemany`、`tx.mark_generation_bumped()` 世代遞增、SARGable BM25 與 `read_all_space_counts` | FR-02, FR-05, EC-01 | `test_embedding_and_retrieval.py::TestEmbeddingSelectorRrfAndFormatter`（8/8） |
| **FT-03** | 單元/治理 | 12 份託管文檔 / 12 檔 / 12 型別批次 `docs check` 驗證僅觸發 2 次 `AST_QUERY_NODES_REF`、1 次 `AST_TRAVERSE_EDGES_REF` 與快取 `vfs.exists` | FR-03 | `test_governance_and_e2e.py::TestGovernanceUnit` |
| **FT-04** | 單元/詞法 | 分詞器實例快取與 `isascii()` 速度/等價、`LexiconIndex` 快取展開、BM25 常數外提與 32 檔行快取 | FR-05, NFR-01 | `test_lexical_and_lexicon.py` + `test_embedding_and_retrieval.py` |
| **ET-01** | 邊界測試 | `sync_workspace` 水位一致零 RPC 快路徑、Stage 2 讓位續跑、輕量 `limit=11` 冷探針與 `threading.Event` 單飛載入 | FR-01, FR-04, EC-02, EC-03 | `test_store_and_sync.py` + `test_embedding_and_retrieval.py` |
| **RT-01** | 憲法與實機 | `dev check knowledge-db --strict`、`TestKdbConstitutionalAudit` 與 `core_v2/` 熱派發 `kdb search`/`docs check`/`status` 實機冒煙 | NFR-02 | `dev check` + `dev test knowledge-db` + `core_v2/yscb.py kdb ...` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `TestEmbeddingSelectorRrfAndFormatter` 8/8 PASS（含 38k 向量 `<200ms` 與純 Python 降級），0 ResourceWarning | 2026-12-22 11:54 |
| **FT-02** | `Passed` | `:memory:` v2 遷移、`tx.mark_generation_bumped()` 世代遞增與 SARGable BM25 驗證 PASS（6.1s） | 2026-12-22 11:54 |
| **FT-03** | `Passed` | `TestGovernanceUnit` 1/1 PASS（12 檔 + 12 型別收斂為 2 + 1 次批次 AST RPC） | 2026-12-22 11:13 |
| **FT-04** | `Passed` | `TestLexicalAndBM25` 2/2 PASS、`TestDualSourceLexicon` 1/1 PASS | 2026-12-22 11:13 |
| **ET-01** | `Passed` | `sync_workspace` 快路徑與 `TestKdbConstitutionalAudit` 2/2 PASS；Pre-UX 盲審補齊 `mark_generation_bumped` 後重驗全綠 | 2026-12-22 11:54 |
| **RT-01** | `Passed` | `dev check knowledge-db --strict` 0/0；`core_v2/` 熱派發 `kdb search` `482ms`、`docs check` `532ms`、`status` `474ms` | 2026-12-22 11:54 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 隨 `sub_10 P06` 統一於 Windows 原生 NTFS 環境執行 `knowledge-db --all-scopes` 全量回歸（含 SQLite WAL 與 E2E） | `[測試通過]` | Windows 首輪 `20/21`（50.7s，4.8× 提速）抓出冷態前景漏 `scan_spaces=True` 缺陷；修補並安裝 `@build` (`snap_0055`) 後精準重測 `test_compiled_tasks_index_and_s01_s04_s05_e2e` 1/1 PASS（87.2s），21/21 全綠 |
