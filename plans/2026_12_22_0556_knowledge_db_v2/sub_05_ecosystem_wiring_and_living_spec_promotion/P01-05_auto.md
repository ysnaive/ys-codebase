# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_05_ecosystem_wiring_and_living_spec_promotion  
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
| **FR-01** | `kdb.sync_docs` 前置插槽與工作流對齊 | `knowledge-db/contributes/agents-workflow.json` 將 `kdb.sync_docs` 改為 `after: ["code.P06"], before: ["code.P07"], scope: ["code.full"]`；補接 `CODE_RESEARCH_GUIDES`、`CODE_P04_GUIDES`；更新 `CODE_P07_GUIDES` 與 `kdb.md`/`kdb_scenarios.md` 規格一致 | P0 | [P00:DR-01] |
| **FR-02** | 零耦合雙源詞典與跨模組空間接線 | `knowledge-db/contributes/knowledge-db.json` 移除 `ScopedVfs` 改留自有詞條；`core`/`ast`/`agents-workflow` 各自新增 `contributes/knowledge-db.json`；`agents-workflow` 新增 `contributes/ast.json`（`/docs`、`/plans`）與 `/docs: 1.2`、`/plans: 0.85` 權重 | P0 | [P00:DR-02] |
| **FR-03** | P0 防退化修復、物化資產修復與空空間守衛 | 修復 `coordinator.py` `ast_tracked` 型別錯配；修復 `registered-spaces.md` `@{literal}` 與 `doc_governance_guide.md` 納編譯（移至技能 `references/`）；空空間查詢於 `engine.py` 填入 `guard_notice`；`config_guide.md` 補 `kdb status` / `kdb model status` | P0 | [P00:DR-03] |
| **FR-04** | `aw` 編譯器 Donor Dry-run 修復 | `compiler.py` `final_mctx` 補傳 `donor_tasks_index`/`tasks_index_cache`/`cli_prefix_cache`，`_dispatch_macro_batch` 對未安裝 donor 自訂巨集安全回傳佔位，消除首次 `dev check` 雞生蛋阻斷 | P0 | [P00:DR-03] |
| **FR-05** | 母倉 Dogfooding 與 `kdb.md` 活規格轉正 | 新增 `core_v2/yscb/config/knowledge-db/contribute.json`（`project/module_source: 1.0`），重編安裝異動模組並執行 `aw release --force` 與 `kdb` 實機指令驗證；將 `knowledge-db/kdb.md` 升格至 `verify_repo_meta.py` `_NON_CORE_ACTIVE_SPECS` | P0 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | AST 已完成增量同步且 `indexed_space_generation > 0` 時執行 `kdb search` | `ast_tracked` 正確命中 `SpaceIndexStats.space_id`，不再無條件呼叫 `AST_SYNC_REF` |
| **EC-02** | 專案未宣告任何有效 `space_weights` 時執行 `kdb search` | 回傳 `total=0` 並附帶清楚 `guard_notice` 指引設定 `config://knowledge-db/contribute.json` |
| **EC-03** | 未安裝之 donor 模組在 `references/` 使用 `@{task}` 或自訂 Stage 2 巨集執行 `dev check` | `compile_workspace_bundle` 透過 `donor_tasks_index` 乾淨驗證，0 假陽性報錯 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 全倉合規與零回歸 | `dev check --all --strict` 6/6 PASS（0 fails/0 warns）、`verify_repo_meta.py` 2/2 PASS、`aw compile` 0 warnings、1.x 主線 0 變更 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `core`、`ast` 與 `agents-workflow` 均須支援獨立無 `knowledge-db` 環境運作，新增 `contributes/knowledge-db.json` 採純宣告式零執行期依賴。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core/contributes/knowledge-db.json           (core lexicon)
ast/contributes/knowledge-db.json            (ast lexicon)
agents-workflow/contributes/{ast,knowledge-db}.json (/docs, /plans + AW lexicon)
config://knowledge-db/contribute.json        (project/module_source: 1.0)
  -> knowledge-db (SpaceWeights + Lexicon + code.P06 -> kdb.sync_docs -> code.P07)
  -> agents-workflow compiler (final_mctx + donor custom macro dry-run stub)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/contributes/knowledge-db.json` | New | `core` 領域詞條貢獻 |
| `core_v2/yscb/source/ast/contributes/knowledge-db.json` | New | `ast` 領域詞條貢獻 |
| `core_v2/yscb/source/agents-workflow/contributes/{ast,knowledge-db}.json` | New | `/docs`、`/plans` 空間與 AW 領域詞條貢獻 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/compiler.py` | Modify | `final_mctx` 與 donor 自訂巨集 dry-run 修復 |
| `core_v2/yscb/source/agents-workflow/tests/test_compiler_and_releaser.py` | Modify | 補齊 donor `references/` `@{task}` 與自訂巨集 dry-run 測試 |
| `core_v2/yscb/source/knowledge-db/...` | Modify | 修復 `ast_tracked`、空空間 `guard_notice`、`wires`/`inserts`、`registered-spaces.md`、`doc-governance-guide.md` 與測試 |
| `core_v2/yscb/config/knowledge-db/contribute.json` | New | 母倉 `project/module_source: 1.0` dogfooding 權重 |
| `core_v2/_meta/verify_repo_meta.py` & `core_v2/_meta/sub_module_design/knowledge-db/{kdb,kdb_scenarios}.md` | Modify | 規格同步與 `kdb.md` 轉正為 `_NON_CORE_ACTIVE_SPECS` |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `doc_governance_guide.md` 改置於 `assets/skills/knowledge-db/references/doc-governance-guide.md` 並於 `actions["kdb.sync_docs"].refs.docs` 以 `skill://knowledge-db/references/doc-governance-guide.md` 引用，確保經過 `aw compile` 完整展開 `@{task}` 且無裸巨集殘留。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- 所有既有公開 `TaskRef` 與 DTO 簽名 0 破壞變更；`SearchOutput.guard_notice` 擴充涵蓋空空間配置指引。
- **階段決策紀錄**：`[P03:DR-01]` `kdb.sync_docs` 於 `code.full` DAG 中精準插槽於 `code.P06` 與 `code.P07` 之間，`code.P07` 維持標準結案終點。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 與 EC-01 ~ EC-03 全數對齊鎖定決議與 3 支盲眼調研座標
- [x] **零耦合保證**：各模組 `contributes/knowledge-db.json` 僅宣告自身術語，無跨模組詞條寄宿
- [x] **Dogfooding 驗證**：異動模組全數 `@build` 重裝並於 `core_v2/` 實機跑通 `aw release --force` 與 `kdb` 指令

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- **宏觀 (`CHANGELOG.md`)**：免更（`core_v2` 隔離艙零觸碰 1.x 主線）。
- **中觀 (`kdb.md` / `kdb_scenarios.md` / 模組資產)**：更新 `kdb.sync_docs` 順序至 `P06 -> kdb.sync_docs -> P07`，並將 `kdb.md` 升格為 `Active Living Spec`。
- **微觀 (源碼註解與測試)**：補齊修復處 Docstring 與單元／整合回歸測試。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：新增 `core`、`ast`、`agents-workflow` 之 `contributes/{knowledge-db,ast}.json` 並淨化 `knowledge-db/contributes/knowledge-db.json`
- [x] **TASK-02**：修復 `coordinator.py` `ast_tracked` 與實機 dogfooding 檢出之 `ValueDetail.signature` `AttributeError`、`engine.py` 空空間 `guard_notice`、`agents-workflow.json`（`P06->sync_docs->P07` 與插槽）、`registered-spaces.md` 與 `doc-governance-guide.md`
- [x] **TASK-03**：修復 `agents-workflow/agents_workflow/compiler.py` `final_mctx` 與 donor 自訂巨集 dry-run，並補齊雙模組測試
- [x] **TASK-04**：新增母倉 `config/knowledge-db/contribute.json`、同步 `kdb.md`/`kdb_scenarios.md` 並於 `verify_repo_meta.py` 轉正 `kdb.md`
- [x] **TASK-05**：執行 `dev check --all --strict`、重編安裝異動 `@build` 模組、`aw release --force` 與 `core_v2/` 實機 `kdb` dogfooding 驗證 + Pre-UX 盲眼審查

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | `core_v2/` 實機 dogfooding 執行首次全倉索引（235 檔、3,647 符號）時檢出 `coordinator.py:_extract_signature` 對 `ValueDetail` 誤取 `.signature` 屬性（`ValueDetail` 僅具 `.type_expr`） | 原地以 `ValueDetail.type_expr` 正確處理並於 `test_store_and_sync.py` 補齊回歸斷言，重編安裝後實機驗證 3,647 符號全過 |
| TASK-05 | Minor | 3 支 v1-vs-v2 平行盲審檢出 P0+P1+P2 共 8 項對標缺口（RRF `sym_pool_cap` 截斷、`bg_sync` 合成空間事件、`source_paths` `./` 與 `project://` 正規化、跨模組中文詞條雙向 `synonyms`、`timeout=0`/`index -f`/ONNX 異常保護與 `huggingface-hub` 靜音、預覽行號／Markdown `idx==0` 標題淨化／8K 省略尾註、`RESEARCH_EVIDENCE_GUIDES`、`core_v2/` `agents-workflow/contribute.json`、`ast` `config_guide.md` 與 3 處技能路徑） | 獲開發者授權於 `sub_05` 原地一次閉環修補、補齊回歸測試、重編安裝 4 支模組並重跑 `aw release --force` 與實機驗證 |
