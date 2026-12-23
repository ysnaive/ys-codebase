# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_01_kdb_contracts_lexical_and_store  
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
| **FR-01** | 模組清單與組態契約 | 建立 `manifest.json`（Tier 1 `pip_dependencies`、`optional: agents-workflow`）、`contributes/knowledge-db.json`（`space_weights={}`）、`knowledge_db/config.py`（`KnowledgeDBConfig`、`LexiconContribSpec`、`KDB_EXTENSION_POINTS`） | P0 | [P00:DR-01] |
| **FR-02** | 公開 SDK 契約 | 建立 `sdk.py`，匯出全部不可變 DTO、6 支 `TaskRef`、`HumanRenderable`（含頂部 `guard_notice`/`degraded_notice`）與 `ExitCodeProvider` | P0 | [P00:DR-02] |
| **FR-03** | 雙語分詞與四欄 BM25 | 建立 `knowledge_db/lexical/`，實作中英混切、`DEFAULT_STOPWORDS`、四欄獨立 `avgdl` BM25（`k1=1.5, b=0.75`）、`last_segment` 2.0x 精確加成與 `has_exact` 複合子詞覆蓋過濾 | P0 | [P00:DR-03] |
| **FR-04** | 雙源雙向領域詞典 | 建立 `knowledge_db/lexicon/`，合併 `Contributes` 基底與 `storage://knowledge-db/lexicon.json`，建構雙向 `synonyms` 反向索引、單向 `aliases`、`related`（Max-Weight `1.0/0.6/0.25`）並拒絕 `DN-XX`/`DR-XX` | P0 | [P00:DR-01] |
| **FR-05** | SQLite WAL 六表倉儲 | 建立 `knowledge_db/store/`，管理 6 表 Schema、`_yscb_watermarks` 讀寫、`file_spaces` 多對多引用計數清理、`(file_path, fqn, kind, text_hash, model_name)` 向量繼承與 `float32 BLOB` 編解碼 | P0 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `lexicon add/set` 輸入 `DN-12` 或 `DR-03` | 拒絕並拋 `YscbError(ErrorCode.BUSINESS_FAILURE)` 提示改寫入 Docstring 或 `DESIGN_NOTES.md` |
| **EC-02** | `lexicon remove` 僅存在於唯讀 `contributes` 的詞條 | 拒絕刪除並提示該詞條屬模組貢獻基底 |
| **EC-03** | 單空間清理含共享檔 | 僅移除 `file_spaces` 對應列，僅當檔案零空間參照時才清理 `symbols/postings/symbol_vectors/docs` |
| **EC-04** | 同檔並列兩類別同名方法行號平移 | 憑 `(file_path, fqn, kind, text_hash, model_name)` 精準各自繼承舊 `vector_blob` 零碰撞 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 純淨度與隔離 | `sdk.py`、`config.py`、`lexical/`、`lexicon/`、`store/` 零匯入第三方套件、零 `pathlib`/`os.environ`/`pickle`/`Any`/`threading.Lock` |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `ModuleDatabase` 禁止自建 `watermarks` 表與同執行緒 `read_snapshot -> write_transaction` 重入；所有水位值必為純 `str`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
sdk.py + knowledge_db/config.py (L0 Pure Contracts)
  <- lexical/ (tokenizer.py, bm25.py)
  <- lexicon/ (store.py, engine.py)
  <- store/   (schema.py, repository.py)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/knowledge-db/manifest.json` | New | Tier 1 模組清單（含 `optional: agents-workflow`、`pip_dependencies`） |
| `core_v2/yscb/source/knowledge-db/contributes/knowledge-db.json` | New | 零預設業務空間、`doc_types` 與核心範例詞條 |
| `core_v2/yscb/source/knowledge-db/sdk.py` | New | 公開契約 DTO 與 6 支 `TaskRef` |
| `core_v2/yscb/source/knowledge-db/knowledge_db/config.py` | New | `KnowledgeDBConfig`、`LexiconContribSpec`、`KDB_EXTENSION_POINTS` |
| `core_v2/yscb/source/knowledge-db/knowledge_db/lexical/*` | New | `MultilingualTokenizer` 與四欄獨立 `avgdl` BM25 評分器 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/lexicon/*` | New | 雙源合併、雙向同義詞展開與 `storage://@/lexicon.json` CRUD |
| `core_v2/yscb/source/knowledge-db/knowledge_db/store/*` | New | SQLite WAL 六表遷移、水位常數、多空間清理與 `fqn` 向量繼承倉儲 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `symbol_vectors.vector_blob` 使用標準庫 `array('f')` / `struct` 轉為 little-endian `float32` bytes，使 `store/` 在未觸發 `numpy` 時維持 100% 純標準庫可讀寫。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- 公開契約 100% 對齊 `core_v2/_meta/sub_module_design/knowledge-db/kdb.md` §2 與 §3（`KnowledgeDBConfig`、`LexiconContribSpec`、`KDB_EXTENSION_POINTS`、`SearchInput/Output`、`MeansInput/Output`、`DocsListInput/Output`、`DocsCheckInput/Output`、`KdbStatusInput/Output`、`KdbIndexInput/Output` 及 6 支 `KDB_*_REF`）。
- **錯誤與例外契約**：統一透過 `core.surface.sdk.YscbError` 與 `ErrorCode.BUSINESS_FAILURE` / `CODEC_VALIDATION_FAILED` 回報。
- **階段決策紀錄**：`[P03:DR-01]` `store/repository.py` 以不可變資料行 DTO 與純 `SnapshotReader` / `WriteTransaction` 函式組裝，徹底避免鎖重入。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 完整對應 `kdb.md` v2.2 §2、§3、§5.1、§5.3、§5.4
- [x] **邊界防護**：EC-01 ~ EC-04 具確定性攔截與引用計數保護
- [x] **依賴純淨**：100% 符合 `dev check` AST 規則
- **靈魂拷問與防護解法**：同檔並列兩類別同名方法若僅按 `(file_path, name)` 繼承會跨類別錯配向量 $\to$ 強制納入 `fqn` 於複合索引 `(file_path, fqn, kind, text_hash, model_name)`。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/_meta/sub_module_design/knowledge-db/kdb.md` | N/A | 已於開工前對齊至 v2.2 |
| **微觀註解** | `core_v2/yscb/source/knowledge-db/**/*.py` | New | 全模組公開介面與核心不變量 Docstrings |

- **決策定稿**：**[P04:DR-01]** 鎖定 L0~L2 檔案切分與純標準庫倉儲介面，進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：建立模組骨架（`manifest.json`、`contributes/knowledge-db.json`、`sdk.py`、`knowledge_db/config.py`）
- [x] **TASK-02**：實作 `knowledge_db/lexical/`（`tokenizer.py`、`bm25.py`）
- [x] **TASK-03**：實作 `knowledge_db/lexicon/`（`store.py`、`engine.py`）
- [x] **TASK-04**：實作 `knowledge_db/store/`（`schema.py`、`repository.py`）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
