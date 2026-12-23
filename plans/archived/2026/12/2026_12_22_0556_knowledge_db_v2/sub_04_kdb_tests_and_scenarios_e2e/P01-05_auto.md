# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_04_kdb_tests_and_scenarios_e2e  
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
| **FR-01** | 詞彙與詞典單元／負向測試 | `test_lexical_and_lexicon.py`：分詞（中英混切、停用詞）、四欄獨立 `avgdl` BM25、`last_segment` 2.0x、`has_exact` 豁免、雙源詞典、雙向 `synonyms` 0ms 展開與 `DN/DR-XX` 拒絕 | P0 | [P00:DR-01] |
| **FR-02** | SQLite 倉儲、多空間與同步測試 | `test_store_and_sync.py`：六表 WAL、多空間引用計數 `clean <space>`、`fqn` 同檔同名方法零碰撞向量繼承、空符號檔清零、零號公理刪庫重建與心跳 TTL 容差 | P0 | [P00:DR-01] |
| **FR-03** | 嵌入、RRF、渲染與 `DN-32` 測試 | `test_embedding_and_retrieval.py`：`_preprocess_text()`、壞 `.onnx` 負快取、10 符號探針熔斷、Selector 防誤觸、0.5/0.5 RRF、`>=0.70` 底噪、`max+0.2*sum`、`[GUARD]`、`DN-32` 降級、雙重去重與 8000 字元衰減 | P0 | [P00:DR-02] |
| **FR-04** | 文檔治理、`S01`~`S06` 與無 `aw` E2E | `test_governance_and_e2e.py`：BOM/CRLF 雙表分流、`SKILL.md` 未託管、GFM Slug、`D1`~`D4`（含 `file:///` 與 `AST_TRAVERSE_EDGES_REF` 繼承鏈）、`@{kdb.spaces_table}()`、`kdb.sync_docs` 停駐＋簽章＋防偽重驗零死鎖、無 `aw` 孤立載入與靜態不變量 | P0 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 首次打包尚未安裝 `knowledge-db` 時 `dev check` 觸發 `aw` 自宏 Dry-run | 先 `dev build knowledge-db --skip-check` + `install knowledge-db@build` 後重跑 `dev check --all --strict` 驗證 6/6 全綠 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 測試品質 | 100% 遵循 `testing-sop` 六大鐵律（0 碎片檔、0 假斷言、正負雙向、沙盒零殘留） |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `core_v2` 的 `dev test` 採用 `dev.testing.YSCBTestCase` + `@scope(...)` + `@track(...)`（與 1.x `mark_passed` 不同），須先查閱 `ast/tests/` 既有範式確保完全合規。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core_v2/yscb/source/knowledge-db/tests/
├── test_lexical_and_lexicon.py
├── test_store_and_sync.py
├── test_embedding_and_retrieval.py
└── test_governance_and_e2e.py
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/knowledge-db/tests/test_lexical_and_lexicon.py` | New | L1 詞彙分詞、四欄 BM25 與雙源雙向詞典測試 |
| `core_v2/yscb/source/knowledge-db/tests/test_store_and_sync.py` | New | L2 SQLite 六表、`fqn` 繼承、多空間清理與 L3 同步測試 |
| `core_v2/yscb/source/knowledge-db/tests/test_embedding_and_retrieval.py` | New | 嵌入前處理／探針、RRF、`[GUARD]`、`DN-32` 與三級渲染測試 |
| `core_v2/yscb/source/knowledge-db/tests/test_governance_and_e2e.py` | New | `D1`~`D4` 文檔雙表、`S01`~`S06` CLI/SDK 與 `aw` 整合 E2E |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 單元測試直接載入 `knowledge_db.*` 驗證純函式與 `KdbRepository`，端到端測試透過 `dev.testing` `isolated_workspace` 沙盒實機調用 `core`/`ast`/`agents-workflow`/`knowledge-db`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- 依 `dev.testing` 公開測試夾具契約（`YSCBTestCase`、`@scope`、`@track`、`isolated_workspace`、`assert_outcome_ok`、`assert_outcome_error`）編寫測試，不更動生產 API。
- **階段決策紀錄**：`[P03:DR-01]` 測試中為 `isolated_workspace` 注入 `knowledge-db` 測試空間權重與模擬檔案，100% 不污染宿主目錄。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 覆蓋 `kdb.md` §7 全部 7 條驗收紅線與 `S01`~`S06`
- [x] **邊界防護**：涵蓋全部負向攔截案例（`DN/DR`、缺模型、`D1`~`D4`、越界路徑、無 `aw`）
- [x] **依賴純淨**：測試不依賴外網下載 ONNX 權重
- **決策定稿**：**[P04:DR-01]** 依 4 支子系統測試檔落地並執行全量驗證與盲眼審查。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- **宏觀 (`CHANGELOG.md`)**：免更（`core_v2` 隔離艙零觸碰 1.x 主線）。
- **中觀 (`core_v2/_meta/sub_module_design/knowledge-db/{kdb,kdb_scenarios}.md` & `README.md`)**：已同步 v2.2 設計稿與情境稿；`verify_repo_meta.py` 活規格轉正歸入 `sub_05`。
- **微觀 (測試檔 Docstring)**：各測試檔清楚標註對應測試覆蓋維度與不變量。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：編寫 `test_lexical_and_lexicon.py` 與 `test_store_and_sync.py`
- [x] **TASK-02**：編寫 `test_embedding_and_retrieval.py` 與 `test_governance_and_e2e.py`
- [x] **TASK-03**：本機 `dev build` + `install knowledge-db@build`、`dev check --all --strict` 與 Linux 沙盒全量跑測
- [x] **TASK-04**：執行 Pre-UX 盲眼審查（Round 2 `REVIEW_STATUS: PASSED`）並停靠 `P06` 呈交 Windows 原生驗收

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
