# 修訂紀錄書 (Revision Log)

> 功能名稱：sub_06_full_stack_ab_regression_benchmark  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：In Progress  
> 模型：Unknown  

> 模板版本：v1.0  

---

## 1. 修訂紀錄清單 (Revision Entries)

### [REV-01] 全棧雙模 A/B 沙盒佈建與 YSCB 預熱準備（`yslib.net @ 7a7e6611`）
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_ab_yslib_v1/`（Control：v1 完整 5 模組棧 `core` + `server` + `ast` + `knowledge-db` + `agents-workflow`）
  - `/workspace/_ab_yslib_v2/`（Treatment：v2 完整 5 模組棧 `core` + `ast` + `agents-workflow` + `agents-workflow-coding` + `knowledge-db`）
  - `plans/2026_12_22_0556_knowledge_db_v2/umbrella_overview.md`
- **修訂摘要**：
  - 鎖定 `yslib.net @ 7a7e6611`（2026-12-09，172/172 份真實 Frontmatter 文檔）為單一乾淨基準，佈建對等全棧雙沙盒（同步本地 `BAAI/bge-small-zh-v1.5` ONNX 模型快取、對等 6 空間 `src/docs/tests/samples/sandbox/plans` 與 `yslib.net` 真實 `doc_types`），並完成雙邊 `aw release`、`ast` / `kdb` 全量索引預熱（含向量嵌入）與乾淨基線提交。
  - 後續 Layer A（`SYS-1`/`SYS-2`）與 Layer B 真實歸檔案例重演（`FS-1` `input_system`、`FS-2` `perf_monitor_hierarchy_and_window_stats`、`FS-3` `text_shape_and_skia_perf`，延續輕量低耗模型）將以此預熱沙盒為起點執行。
- **驗證結果**：進行中（佈建與預熱執行後回填實測指標）。

---

## 2. 結案與合規檢核 (Completion & Compliance Checklist)

- [ ] **修訂與驗證完畢**：所有修訂項目均已實作並通過測試或驗證，無殘留死代碼或除錯資訊。
- [ ] **日誌與文檔同步**：已同步更新計畫內 `changelog.md` 與相關 `docs/` 知識庫文檔；若包含使用者可感知之重要變更，依比例原則追加至專案根目錄 `CHANGELOG.md`。
- [ ] **標頭狀態更新**：完成上述檢核並將本清單其餘項勾選 `[x]` 後，將頂部標頭 `> 狀態：` 更新為 `Completed`。
- [ ] **結構合規檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_22_0556_knowledge_db_v2/sub_06_full_stack_ab_regression_benchmark` 驗證 100% Passed（若檢出未通過項則原地修正重驗）。
