# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_02_kdb_embedding_sync_and_retrieval  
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
| **FR-01** | FastEmbed ONNX 嵌入層 | `knowledge_db/embedding/`：`<1ms` 離線探針、壞 `.onnx` `(mtime_ns, size)` 負快取、短名別名正規化、`_preprocess_text()`、`docstring[:400]`、顯式 L2 正規化、`COLD_ONLY` 下載與 10 符號計時探針 | P0 | [P00:DR-01] |
| **FR-02** | L1+L0 兩段增量同步與容差 | `knowledge_db/sync/`：`SpaceId` 補 `/` 規範化、`ctx.spaces.diff` + L1 `kinds=("file",)` 聯集、分塊 `<=256` L0 `AST_PARSE_FILES_REF(include_parts=True)`、Markdown `parts["body"]`/`doc_section`/Frontmatter 濾邊、Stage 1 提交 + Stage 2 心跳 15s TTL & `has_foreground_waiters()` 讓位 | P0 | [P00:DR-02] |
| **FR-03** | 混合檢索與 `DN-32` 降級 | `knowledge_db/retrieval/`：Selector 防誤觸推導、`0.5/0.5` RRF（`k=60`）、純向量 Cosine `>=0.70`、`max + 0.2 * sum`（`m<=3`）檔案聚合、缺模型 `[GUARD]`、跨進程剩餘容差等待與 `DN-32` 未滿覆蓋純 BM25 降級 | P0 | [P00:DR-02] |
| **FR-04** | 三級視圖與雙重去重渲染 | `knowledge_db/formatter/`：`Simple/Preview/Detail` 三級視圖、`limit="auto"` 斷崖截斷 + `3500/6000/7000/8000` 階梯衰減（5 筆保底）與雙重 `UniversalRedundancyFilter` | P0 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 本地缺 ONNX 模型但 `enable_vector_search=True` | 零網路連線、立即降級 `lexical_bm25_degraded` 並填入 `guard_notice` |
| **EC-02** | 多詞自然語言查詢（如 `"model download"`） | 不誤觸 `parse_selector` `kind_filter` 剝離前綴 |
| **EC-03** | 背景 Stage 2 進行中或中途讓位（`missing_count > 0`） | 剩餘預算等待（`elapsed >= timeout` 等 `0ms`）並依 `DN-32` 整體降級純 BM25 |
| **EC-04** | 符號被刪空之純註解檔案或 `ast clean --rebuild` | `ctx.spaces.diff` 與 `current_ast_gen < acked_ast_gen` 確保舊符號 100% 清零 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 合規與可測性 | 零 `os.environ` / `pathlib` / `os.kill` / `threading.Lock` / `Any` / `getattr`；向量推論器介面可注入假嵌入器供純單元與整合測試驗證 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `AST_PARSE_FILES_REF` 單批上限 256；`parts["doc"]` 為 `Span` 需 `slice_text`；Markdown 內文在 `parts["body"]` 且無標題檔為 `doc_section`；`ast.refine_markdown` 不跳過 Frontmatter 且自 `target_expr` 剝除 `file:///`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
embedding/ (service.py: offline probe + FastEmbed ONNX + preprocess + 10-sym probe)
sync/      (spaces.py + coordinator.py: SpaceId norm + L1/L0 <=256 chunking + Stage 1/2 + tolerance)
retrieval/ (selector.py + rrf.py + engine.py: guarded selector + 4-field BM25 + cosine + RRF + DN-32)
formatter/ (redundancy.py + renderer.py: dual redundancy filter + score-drop + 8000-char stepped decay)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/knowledge-db/knowledge_db/embedding/*` | New | FastEmbed ONNX 封裝、離線探針、負快取、前處理與下載 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/sync/*` | New | 空間規範化、L1+L0 兩段同步、Stage 2 心跳與冷熱容差狀態機 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/retrieval/*` | New | Selector 防誤觸、RRF 融合、檔案群組聚合與混合檢索引擎 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/formatter/*` | New | 雙重 `UniversalRedundancyFilter`、斷崖截斷與 8,000 字元階梯渲染 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `EmbeddingBackend` 以 `Protocol` 抽象化（`embed_texts`、`has_local_model`、`download_model`、`embedding_dim`），正式執行期接 `FastEmbedBackend`，單元／整合測試可注入確定性向量提供器而不依賴網路下載權重。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- `EmbeddingService`：`has_local_model()`, `probe_status()`, `download_model(force=False)`, `embed_query(text)`, `embed_symbols(symbols)`, `preprocess_embedding_text(text)`。
- `SyncCoordinator`：`resolve_effective_spaces(ctx, raw_weights)`, `sync_workspace(ctx, ...)`, `run_stage2_catchup(ctx, ...)`, `check_tolerance_and_wait(repo, cfg, ...)`。
- `HybridRetrievalEngine`：`search(ctx, req, ...)` -> `SearchOutput`。
- `SearchResultFormatter`：`format_results(vfs, groups, ...)` -> `tuple[FileSearchGroup, ...]`。
- **階段決策紀錄**：`[P03:DR-01]` `sync/coordinator.py` 接受可選 `doc_classifier` 回呼，避免 L3 `sync/` 提前反向依賴尚未落地的 `governance/` 細節。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 全數對齊 `kdb.md` v2.2 §4.2、§5.2、§5.3
- [x] **邊界防護**：EC-01 ~ EC-04 具具體防護與降級策略
- [x] **依賴純淨**：100% 符合 `dev check` 與單向 DAG
- **靈魂拷問與防護解法**：冷啟動 10 符號探針熔斷後若已落庫前 10 筆向量，查詢時因 `missing_count > 0` 會經 `DN-32` 降級純 BM25，既不浪費算力又不產生 RRF 偏斜。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | `knowledge_db/{embedding,sync,retrieval,formatter}/*.py` | New | 完整 Docstrings 與核心不變量註解 |

- **決策定稿**：**[P04:DR-01]** 鎖定四子系統模組邊界與可注入嵌入協議，開始實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `knowledge_db/embedding/`（`service.py`）
- [x] **TASK-02**：實作 `knowledge_db/sync/`（`spaces.py`、`coordinator.py`）
- [x] **TASK-03**：實作 `knowledge_db/retrieval/`（`selector.py`、`rrf.py`、`engine.py`）
- [x] **TASK-04**：實作 `knowledge_db/formatter/`（`redundancy.py`、`renderer.py`）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
