# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_01_kdb_contracts_lexical_and_store  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 `core_v2/yscb/source/knowledge-db/` 建立 `knowledge-db` 2.0 模組地基，包含模組清單與擴充貢獻、公開 SDK 與組態契約、純標準庫四欄 BM25 詞彙原語、雙源雙向領域詞典引擎，以及 SQLite WAL 六表倉儲與 `fqn` 向量繼承層。
- **核心目標**：建立零耦合、零 `dev check` 違規、100% 符合 `kdb.md` v2.2 與零號公理之 L0~L2 基石，為 `sub_02`（嵌入／同步／檢索／渲染）與 `sub_03`（文檔治理／門面／AW 資產）提供穩定強型別契約。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `core.surface.sdk`（`ModuleDatabase`、`ScopedVfs`、`ExtensionPointSpec`、`Arg`/`Option`、`HumanRenderable`、`ExitCodeProvider`、`TaskRef`）與 `yscb.ast.sdk`；不重複實作鎖檔、語法樹或快取序列化殼。
- **邊界排除 (Explicitly Excluded)**：本子計畫不實作 FastEmbed ONNX 推論、同步管線、RRF 檢索、文檔 D1~D4 檢核、`module_entry.py` 及外部 `agents-workflow`/`core_v2/yscb/config/` 修改。
- **架構影響範圍**：僅新建 `core_v2/yscb/source/knowledge-db/` 內 L0~L2 檔案（100% 單模組隔離）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 採零硬編碼業務空間原則，`contributes/knowledge-db.json` 宣告 `"space_weights": {}`，僅自貢預設 `doc_types` 與核心範例詞條。
- **[P00:DR-02]** `SearchOutput.render_text()` 頂部直接輸出 `guard_notice` 與 `degraded_notice`（人類模式渲染、`--json` 模式由 Core CLI 跳過並純淨序列化 DTO）。
- **[P00:DR-03]** 詞彙原語完整保留 v1 `DEFAULT_STOPWORDS`、連續中英混切、`last_segment` Exact Match 與 `has_exact` 複合子詞覆蓋率豁免。
- **[P00:DR-04]** `store/` 採 `ModuleDatabase` SQLite WAL 六表（`symbols`, `file_spaces`, `postings`, `symbol_vectors`, `managed_docs`, `unmanaged_docs`）＋ `_yscb_watermarks` API（含 `stage2_started_at_ms`、`stage2_heartbeat_ms`、`stage2_phase`），以 `(file_path, fqn, kind, text_hash, model_name)` 支援 $O(1)$ 向量繼承與多空間引用計數防誤刪。

---

## 3. 開放議題與確認紀錄

- 全數設計決策已於 `kdb.md` v2.2 審計與開發者確認中拍板，核准連續推進。
