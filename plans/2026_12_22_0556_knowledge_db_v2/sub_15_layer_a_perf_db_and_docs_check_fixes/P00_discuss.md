# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_15_layer_a_perf_db_and_docs_check_fixes  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Performance  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依 `sub_06` Layer A 實測（`yslib.net @ 7a7e6611` 2,709 檔 / 48,948 符號 / 172 份真實文檔），採方案 A 暫緩 Layer B，先徹底移除 2.0 核心契約中無獨立價值的 Frontmatter `target` 欄位，並一次根治 Layer A 檢出的三大硬傷（F1 熱搜尋延遲 10.6× 退化、F2 索引 DB 體積 11.8× 膨脹、F3 `kdb docs check` C# 假陽性與 `target` 摩擦），驗證 Layer A 全項超越 v1 後再回 `sub_06` 執行 Layer B 終測。
- **核心目標**：
  1. **F1（`core` 掃描與過濾熱路徑加速）**：修復 `system_access.py::filter_caller_diff_batch` 於 0 異動時仍重掃全倉 2,709 檔（耗 `1,865 ms`）與有異動時枚舉全倉之問題，並優化 `registry.py` `_walk_own_entries` / `spc_is_control_plane_reserved_path` / `neg_compose` 路徑比對，讓熱搜尋與 1 檔增量同步大幅降速。
  2. **F2（`knowledge-db` 與 `ast` 索引 DB 瘦身）**：`kdb` Schema v3 將 `postings` 改用整數 `sym_rowid INTEGER`（`478 MB` $\to$ `~45 MB`）、`symbol_vectors.vector_blob` 改存 L2 正規化 `float16`（`192 MB` $\to$ `~60 MB`，相容既有 `float32` 解碼），並評估壓縮 `ast/index.db` `edges` 冗餘索引體積。
  3. **F3（`docs check` 假陽性清零＋徹底退役 `target`）**：
     - 自 `knowledge-db`（`frontmatter.py`、`schema.py`、`models.py`、`repository.py`、`sdk.py`、`checker.py`）、`agents-workflow`（`standards-docs`）與活規格 `kdb.md`/`kdb_scenarios.md` 徹底退役 `target` 概念；託管簽章鍵收斂為 `{"doc_type", "source_paths", "related_docs"}`，`D1` 必填收斂為 `doc_type` + `status`（其餘專案自訂鍵如 `namespace:`、`target:` 原生放行）。
     - `ast/assets/queries/csharp.scm` 補齊 `enum_member_declaration` 抽取，使 C# `enum` 值具正確 `parent_id` 且於 `ast outline` / `kdb search` / `D4` 皆可正常辨識。
     - `knowledge-db/governance/checker.py` `D4_STALE_MEMBER_REF` 排除完整字面以常見檔名副檔名結尾之反引號（一次清零 `DagSolver.cs`、`AssetManagerModule.DirtySave.cs`、`README.md` 等 ~80% 檔名誤報）。
- **既有組件復用與查重 (Reuse Discovery)**：復用既有 `KDB_SCHEMA_MIGRATIONS`（新增 v3 遷移）、`ast` `csharp.scm` + `ts_extractor.py`、以及 `core` 既有 `test_core_architecture.py` 與空間可見性契約測試。
- **邊界排除 (Explicitly Excluded)**：零觸碰 1.x 主線與 `.vscode/settings.json`；不破壞任何空間隔離安全守門（保留對受限空間／保留路徑之存取拒絕檢查）；不執行 `git push` / `dev release` / `plan archive`。
- **架構影響範圍**：`core_v2/yscb/source/{core,ast,knowledge-db,agents-workflow}/` 與 `core_v2/_meta/sub_module_design/knowledge-db/{kdb,kdb_scenarios}.md`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 徹底退役 `target` 欄位**：`target` 資訊與 `file_path`/H1/`source_paths` 重複且零演算法消費，自 `knowledge-db` 2.0 核心契約與 `standards-docs` 移除；託管簽章鍵收斂為 `doc_type` / `source_paths` / `related_docs`，`D1` 必填收斂為 `doc_type` + `status`，容許各專案自由附掛 `namespace:` 等領域鍵。
- **[P00:DR-02] F1 維持 100% 即時 JIT 新鮮度不靠陳舊快取**：根治 `filter_caller_diff_batch` 零異動重掃與 `registry.py` 走訪開銷，不犧牲冷／熱即時偵測改檔能力。
- **[P00:DR-03] F2 `postings` 整數 `sym_rowid` + `float16` 向量（相容 `float32` 讀取）**：透過 `KDB_SCHEMA_MIGRATIONS` v3 無痛遷移，將 `kdb/index.db` 由 `741 MB` 壓至近 v1 水準（`~110–140 MB`）並降低冷讀 I/O。
- **[P00:DR-04] F3 雙管齊下清零 `D4` 假陽性**：檔名反引號以完整後綴副檔名集合攔截（涵蓋多點 partial 檔名）；C# `enum` 成員則透過 `csharp.scm` 正式補齊 AST 提取，從源頭解決。

---

## 3. 開放議題與確認紀錄

- 2026-12-22：開發者確認採方案 A、同意徹底移除 `target` 概念並立即開立 `sub_15` 一次處理 F1 + F2 + F3。
