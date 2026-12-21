# 計畫變更紀錄 (Changelog)

> 功能名稱：L1 SQLite WAL 五表持久化、4-Pass 確定性連結與兩段式增量重連 (`sub_04_l1_sqlite_store_and_4pass_linker`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.1  

---

> 按時間倒序排列。每條記錄包含日期時間、類型標籤、模型、摘要；「模型」欄記錄該事件當輪平台宣告之模型（原樣照抄，無法確認填 `Unknown`）。

## 變更紀錄

| 日期時間 | 類型 | 模型 | 摘要 |
| :--- | :---: | :--- | :--- |
| 2026-12-21 03:17 | `PHASE` | Unknown | sub_04 P06-P07 completed with authorized Core 2.0 SpacePath.rel_path fix |
| 2026-12-21 03:15 | `PHASE` | Unknown | 開發者授權選項 A 修復 Core 2.0 `system_module.py:2889`（`rel_sp.rel_path`）並補刪檔回歸測試；`dev test ast` 19/19 與 `core` 相關回歸全綠，完成 P06/P07 結案（人工 UX 延後至 sub_06 P06） |
| 2026-12-20 18:56 | `BLOCKED` | Unknown | 觸發熔斷紅線 #2：sub_04 S06 檔案刪除測試 (T2) 揭露 Core 2.0 內核 `core/surface/bootstrap/system_module.py:2889` 在 `_filter_caller_diff_batch` 過濾 `batch.deleted` 時誤取 `rel_sp.value`（`SpacePath` 實為 `rel_path`），導致所有觀測到刪檔之 `core.space.scan` / `core.space.diff` 皆拋 `AttributeError`。已暫停並呈報使用者授權 1 行內核修復。 |
| 2026-12-20 18:43 | `PHASE` | Unknown | 開立 sub_04 計畫目錄，伴隨建立 P00_discuss.md 與本變更日誌 |
