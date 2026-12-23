# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_03_kdb_governance_entry_and_aw_assets  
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
| **FR-01** | 零目錄假設文檔雙表與 `D1`~`D4` | `knowledge_db/governance/`：BOM/CRLF 安全 Frontmatter 解析、託管簽章鍵分流、確定性 GFM Slug 與 `D1`~`D4` 零誤報檢核器 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-02** | 宣告式模組入口與 13 CLI 指令 | `module_entry.py`：實作 13 支 CLI `@task`、`group_summaries`、兩段防活鎖 `bg_sync -> bg_sync_exec`、`macro_spaces_table`、`gate_sync_docs` 與無 `aw` 防護匯入 | P0 | [P00:DR-03] |
| **FR-03** | 正交 AW 2.0 資產與模組文檔 | 建立 `contributes/agents-workflow.json`、`assets/skills/knowledge-db/`（含 `references/registered-spaces.md`）、`doc_governance_guide.md`、`usage_guide.md`、`config_guide.md`、`README.md` | P0 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | UTF-8 BOM + CRLF 損壞託管標頭 | 剝離 BOM 與正規化 `\r\n`，留於 `managed_docs` 報 `D1_HEADER_SCHEMA`，絕不滑入 `unmanaged_docs` |
| **EC-02** | `SKILL.md` (`name`/`description`) 或無 Frontmatter `.md` | 歸入 `unmanaged_docs` (`other` / `none`)，零報錯 |
| **EC-03** | 未安裝 `agents-workflow` 之工作區 | `module_entry.py` 透過 Fallback DTO 乾淨載入並通過 `core.compile_contracts` |
| **EC-04** | `kdb.sync_docs` 已 `[x]` 後兄弟子案增長 `ast_generation` | 若 `error_count == 0` 且 `self_step.state == "passed"` 直接回 `PASS`（防偽重驗零死鎖）；若實際破鏈則回 `FAIL` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 靜態合規 | 100% 通過 `dev check knowledge-db --strict`（0 fails, 0 warns） |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `aw plan check` 在 `IN_PROGRESS` 態僅呈現 `status_label` 與 `issues`，不印 `summary`；`ast.refine_markdown` 會自 `target_expr` 剝除 `file:///` 且不跳過 Frontmatter。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
governance/ (frontmatter.py -> gfm.py -> checker.py)
module_entry.py (KnowledgeDbModule -> 13 CLI @task + bg_sync/bg_sync_exec + macro_spaces_table + gate_sync_docs)
contributes/agents-workflow.json + assets/ (orthogonal knowledge-db skill + CODE_EXPLORATION_TOOLS + top-level wires)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/knowledge-db/knowledge_db/governance/*` | New | BOM/CRLF Frontmatter 解析、GFM Slug 與 `D1`~`D4` 檢核器 |
| `core_v2/yscb/source/knowledge-db/module_entry.py` | New | `KnowledgeDbModule` 宣告式入口與 13 CLI / 內部任務 / 門禁 |
| `core_v2/yscb/source/knowledge-db/contributes/agents-workflow.json` | New | 正交技能、插槽、巨集、Action 與頂層 `wires` 宣告 |
| `core_v2/yscb/source/knowledge-db/assets/**` & `README.md` | New | 技能手冊、文檔治理指引、使用與組態速查卡、模組說明 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `module_entry.py` 拆出 `knowledge_db/entry_dtos.py` 存放 7 支運維 CLI DTO（`clean`, `model status/download`, `lexicon list/add/set/remove`）與選配 `agents-workflow` Fallback DTO，維持單檔精簡可讀。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- `KnowledgeDbModule`（`id="knowledge-db"`, `aliases=("kdb",)`）：13 支 CLI `@task`、`bg_sync` + `bg_sync_exec`、`macro_spaces_table`、`gate_sync_docs`。
- **階段決策紀錄**：`[P03:DR-01]` `lexicon add/set/remove` 共用 `lock="kdb:lexicon", concurrency=ConcurrencyMode.SERIALIZE`，與 `index/bg_sync_exec/clean` 之 `lock="kdb:db"` 完全正交不互鎖。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-03 完整對齊 `kdb.md` v2.2 §4、§5.5、§6
- [x] **邊界防護**：EC-01 ~ EC-04 全數覆蓋
- [x] **依賴純淨**：零硬編碼 `yscb kdb ...` 於 AW 注入與技能中
- **靈魂拷問與防護解法**：若 `agents-workflow` 未安裝，`module_entry.py` 不可於類別定義期崩潰 $\to$ 以 `entry_dtos.py` 提供與 `yscb.agents_workflow.sdk` 欄位完全相容之 `@dataclass` Fallback DTO。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/yscb/source/knowledge-db/README.md` | New | 模組定位、CLI 與組態速查 |
| **資產手冊** | `core_v2/yscb/source/knowledge-db/assets/**` | New | 正交技能手冊與三張速查卡 |

- **決策定稿**：**[P04:DR-01]** 鎖定 `governance/`、`entry_dtos.py`、`module_entry.py` 與正交資產佈局，進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `knowledge_db/governance/`（`frontmatter.py`、`gfm.py`、`checker.py`）
- [x] **TASK-02**：實作 `knowledge_db/entry_dtos.py` 與 `module_entry.py`
- [x] **TASK-03**：建立 `contributes/agents-workflow.json`、`assets/**` 與 `README.md`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
