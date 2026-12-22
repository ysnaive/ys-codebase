# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_09_wave_b_kdb_perf  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 穩態搜尋 $O(1)$ 快路徑與向量矩陣快取 | `sync_workspace` 水位一致時 `<2ms` 短路返回（0 `list_files` / 0 `resolve_uri` / 0 `ast.sync`）；僅對實際髒檔解析 URI 且 `AST_QUERY_NODES_REF(sync=False)`；依 `(committed_gen, model_name)` 快取連續 L2-normalized `np.float32` 矩陣 + `np.argpartition` Top-K + 勝出後水合；延後 `file_uri_map` 至截斷後（$\le 15$ 檔，略過 `simple`） | P0 | [P00:DR-01] |
| **FR-02** | 真 $O(1)$ `read_watermarks`／`read_summary` 與批次寫入 | 新增 `read_watermarks()` 取代輪詢與內部 4~60× `read_summary()`；新增 `idx_vectors_model` 與水位計數器（`total_symbols`/`total_terms`/`embedded_symbols`）；`apply_stage1_delta` 與 `upsert_vectors_batch` 全面改用 `tx.executemany()`、全量重建跳過逐檔 purge 與單次預載重用表；串流 256 檔塊釋放 `live_texts` | P0 | [P00:DR-01] |
| **FR-03** | `kdb docs check` 批次化與 `gate_sync_docs` 快路徑 | `governance/checker.py` 預先彙整全倉引用檔案與型別，以 256 檔塊批次呼叫 `AST_QUERY_NODES_REF` 與批次 `AST_TRAVERSE_EDGES_REF`（取代 500~2,000+ N+1 RPC），快取 `_vfs_exists_safe`；`gate_sync_docs` 支援 `last_docs_check_gen == ast_gen` 快路徑 | P0 | [P00:DR-01] |
| **FR-04** | Stage 2 讓位續跑、輕量冷探針與併發安全 | Stage 2 因前景讓位中斷時不再永久卡死（短鎖讓步後自動續跑或排程續接）；冷探針改精簡欄位查詢 `limit=11`；`embed_texts` 改 numpy 向量化正規化與 4~8 批彙總提交；`EmbeddingService._ensure_loaded_offline` 加 `RLock` 防並發重複載入 150MB ONNX | P1 | [P00:DR-01] |
| **FR-05** | SARGable BM25 與高 ROI P2 衛生 | `symbols` 正規化小寫 `language`/`kind` 與 `file_ext` 索引，BM25 先僅查計分欄並外提常數、Top-K 後水合；`tokenizer.py` `@lru_cache(16384)` + `isascii()`；`LexiconIndex` mtime 快取與單次 `GROUP BY` 空間計數；`SearchResultFormatter` 32 檔 mtime 快取 | P1 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `index -f` 或空間異動導致 DB `committed_gen` 變更 | 向量矩陣快取與 `LexiconIndex` 快取依 `committed_gen` / `mtime_ns` 自動失效重建，零舊資料殘留 |
| **EC-02** | 兩條併發搜尋同時命中冷 ONNX 模型 | `EmbeddingService` `RLock` 保證至多載入單一 ONNX Session，推論異常依既有降級退回純 BM25 |
| **EC-03** | Stage 2 寫入中途遇 `ctx.has_foreground_waiters()` | 短暫釋放或讓步後確保繼續推進至完成（不遺留 `phase="yielded_to_foreground"` 死停態） |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 檢索與建置效率 | 38k 向量 `cosine_similarity_batch`（已正規化 + `argpartition`）單次 `< 50ms`；`tokenizer` 10k 次重複識別符分詞 `< 50ms` |
| **NFR-02** | 合規守門 | `dev check knowledge-db --strict` 0 fails / 0 warns；既有與新增邏輯測試 100% PASS |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `dev check` 禁止未豁免之 `threading.Lock`（`FORBIDDEN_UNMANAGED_THREAD` / lock 規則）——動刀前須先確認 `dev/dev/ast_rules.py` 對 `RLock` 之規則，遵守 `Honest-but-Buggy` 與靜態憲法零違規！

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
search() -> sync_workspace O(1) watermark fast-path (<2ms) -> read_watermarks()
  -> BM25 score-only SQL + hoisted constants -> Top-K hydration
  -> Vector cache (committed_gen, model_name) -> np.dot + np.argpartition -> Top-K hydration
  -> RRF -> truncate (<=15) -> deferred resolve_uri + 32-file mtime snippet cache
docs_check() -> collect all refs -> batched AST_QUERY_NODES (256) + batched AST_TRAVERSE_EDGES -> D1~D4
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/knowledge-db/knowledge_db/store/{schema,repository}.py` | Modify | Migration 新增 `idx_vectors_model` / `file_ext`、`read_watermarks`、真 $O(1)$ `read_summary`、`tx.executemany`、score-only BM25、單次 `GROUP BY` 空間計數、`list_missing_vector_inputs(limit)` |
| `core_v2/yscb/source/knowledge-db/knowledge_db/embedding/service.py` | Modify | numpy 向量化 `embed_texts`、預正規化 `cosine_similarity_matrix` (`np.dot` + `np.argpartition`)、受控單例載入 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/sync/coordinator.py` | Modify | $O(1)$ 水位短路、僅髒檔 `resolve_uri`、`sync=False`、串流讀檔塊、輕量 `limit=11` 冷探針、Stage 2 讓位續跑與多批彙總提交、`read_watermarks` 輪詢 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/retrieval/engine.py` | Modify | 串接 `committed_gen` 向量矩陣快取、勝出後水合、延後 `file_uri_map` 解析 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/lexical/{tokenizer,bm25}.py` | Modify | `@lru_cache(16384)` + `isascii()`、BM25 常數外提 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/lexicon/engine.py` | Modify | 預編譯正則與查詢展開快取 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/governance/checker.py` | Modify | 256 檔塊批次 `AST_QUERY_NODES_REF`、批次 `AST_TRAVERSE_EDGES_REF`、`_vfs_exists_safe` 快取 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/formatter/renderer.py` | Modify | 32 檔 `(uri, mtime_ns, size)` 行快取 |
| `core_v2/yscb/source/knowledge-db/module_entry.py` | Modify | 快取 `LexiconIndex` 與向量矩陣快取、`gate_sync_docs` `last_docs_check_gen` 快路徑 |
| `core_v2/yscb/source/knowledge-db/tests/test_embedding_and_retrieval.py` | Modify | 新增 38k 向量 `argpartition` 基準、tokenizer LRU、矩陣快取與 `docs check` 批次化驗證測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 向量矩陣快取僅儲存 `(symbol_ids, file_paths, langs, kinds, mat_f32)` 並以 `(committed_gen, model_name)` 為鍵，當寫入發生世代推進時自動失效，無需複雜增量修補且查詢零 SQLite BLOB 讀取。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# store/repository.py
def read_watermarks(self) -> dict[str, str]: ...
def list_missing_vector_inputs(self, model_name: str, *, limit: int = 0) -> tuple[VectorInputRow, ...]: ...
def read_all_space_counts(self, space_ids: Sequence[str]) -> dict[str, tuple[int, int]]: ...

# embedding/service.py
def rank_normalized_matrix(
    query_vec: Sequence[float],
    symbol_ids: tuple[str, ...],
    matrix_f32: object,
    *,
    top_k: int,
    mask: object = None,
) -> tuple[tuple[str, float], ...]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：公開 `sdk.py` DTO 與 13 支 CLI 簽名 100% 零變更。
- **階段決策紀錄**：`[P03:DR-01]` 維持 `sdk.py` 契約零破壞。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 完整覆蓋 `R01` 全部 `KDB-P0-1..6`、`P1-1..5` 與 `P2-1..5`
- [x] **邊界防護**：EC-01 ~ EC-03 涵蓋世代失效、併發載入與讓位續跑
- [x] **依賴純淨**：0 新增外部依賴，100% 符合 `dev check knowledge-db --strict`
- **靈魂拷問與防護解法**：若 `numpy` 在極端無套件環境不可用（純 Python fallback），`rank_normalized_matrix` 仍保留純 Python 降級路徑確保零 crash；`dev check` 若禁 `threading.RLock`，先查 `dev/dev/ast_rules.py` 確認規則並採合規單例防護。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `docs/` | N/A | 1.x 主線零觸碰紅線 |
| **微觀註解** | `knowledge-db` 異動源碼 Docstrings | Modify | 同步記錄快取鍵、索引覆蓋與批次 RPC 契約 |

- **決策定稿**：**[P04:DR-01]** 全面驗證 `dev check knowledge-db --strict` 與既有／新增測試集。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `store/{schema,repository}.py` 索引、`read_watermarks`、真 $O(1)$ `read_summary`、`executemany` 與 score-only BM25
- [x] **TASK-02**：實作 `embedding/service.py`、`retrieval/engine.py`、`lexical/`、`lexicon/`、`formatter/` 快取與矩陣檢索加速
- [x] **TASK-03**：實作 `sync/coordinator.py` $O(1)$ 短路／Stage 2 續跑與 `governance/checker.py` 批次 AST RPC + `module_entry.py` 整合
- [x] **TASK-04**：補齊單元與大倉效能基準測試並通過 `dev check knowledge-db --strict` 與回歸驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | `dev/ast_rules.py` 禁止 `threading.RLock` 與 `functools.lru_cache`（`FORBIDDEN_THREADING_LOCK` / `FORBIDDEN_PROCESS_CACHE`），改以合規之 `threading.Event` 單飛載入與 16,384 上限實例快取實作 | 已實機通過 `dev check knowledge-db --strict` 0 fails / 0 warns |
| TASK-01 | Minor | Pre-UX 盲審檢出 `KdbRepository` 寫入事務漏呼 `tx.mark_generation_bumped()` 導致真實 `ModuleDatabase` 下向量矩陣快取不失效，已於全部 5 個寫入事務補齊並校正 `_MemDb` 測試語意 | 已重跑驗證 8/8 PASS |
