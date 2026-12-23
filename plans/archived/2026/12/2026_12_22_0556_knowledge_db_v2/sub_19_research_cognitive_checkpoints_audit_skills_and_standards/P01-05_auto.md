# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_19_research_cognitive_checkpoints_audit_skills_and_standards  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 |
| :--- | :--- | :--- | :---: |
| **FR-01** | `PlanGateRequest.prior_state` 與 `kdb.sync-docs` 狀態解耦 | `PlanGateRequest` 新增 `prior_state: Literal["pending", "active", "passed"] = "active"` 由 `plan_engine` 注入；`knowledge-db` 移除 `sync_docs_briefed` SQLite 私有水位鍵並改由 `req.prior_state` 驅動 `pending -> active -> passed`。 | P0 |
| **FR-02** | `workflows_catalog` 巨集表格瘦身 | `eval_macro_workflows_catalog` 移除 `展開步階（含自動織入 Wire）` 欄，保留 3 欄（`Workflow` / `參數` / `適用情境`）。 | P1 |
| **FR-03** | `aw.research` 認知斷點與移除 `code.research` | `RXX_research_report.tmpl.md` 回歸 3 節自由正文；`aw.research` 採 `frame -> scout -> dive -> verify -> conclude` 認知斷點；移除 `code.research` 與假門禁，改由 `RESEARCH_DOMAIN_GUIDES` 插槽注入選配領域提示。 | P0 |
| **FR-04** | 三大審計技能改名與純唯讀預設化 | `code-optimizer` → `code-audit`、`test-optimizer` → `test-audit`、`skill-optimizer` → `skill-audit`，改為基於 `aw.research` 之純唯讀審計預設（`skill-audit` 保留單支免建 `plans/` 快審雙軌）。 | P0 |
| **FR-05** | 漸進式討論與依賴定案紅線 | 於 `AgentsStandards.md` §1.1 與 `discuss/SKILL.md` 納入未確認細節禁提前設計與相依議題循序定案紅線。 | P1 |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 既有單測建構 `PlanGateRequest` 未顯式傳入 `prior_state` | 預設 `"active"`，維持 100% 向下相容。 |
| **EC-02** | 防竄改重驗與歸檔重驗對已過站步階執行門禁 | 傳入 `prior_state="passed"`，絕不觸發 1st-entry 停靠；若回滾重回 `[ ]` 則下輪自然重啟提示。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 隔離與回歸 | 嚴守零觸碰 1.x 主線；`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warning、3 模組隔離 ext4 全量測試 71/71 Passed。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- 嚴守零觸碰 1.x 主線、`AGENTS.md §4` 單次寫檔 `<= 150` 行與 `Honest-but-Buggy` 基準。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

`plan_engine` 讀取 `plan.md` 起始狀態填入 `PlanGateRequest.prior_state` → 各下游門禁（`kdb.sync-docs`、`aw.research-*`）無狀態分流 1st-entry 停靠與 2nd+ 正式檢核；審計技能全面改名並收斂至 `aw.research` 純唯讀調研底座。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/` | Modify | `PlanGateRequest.prior_state`、`plan_engine`、`aw.research` 5 步與 3 節模板、`skill-audit`、`AgentsStandards.md`、`workflows_catalog` 3 欄 |
| `core_v2/yscb/source/agents-workflow-coding/` | Modify | 移除 `code.research` 改注 `RESEARCH_DOMAIN_GUIDES`、`code-audit` / `test-audit` 改名純化 |
| `core_v2/yscb/source/knowledge-db/` | Modify | 移除 `sync_docs_briefed` SQLite 水位改由 `req.prior_state` 驅動、`RESEARCH_DOMAIN_GUIDES` 注入 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 以 `PlanGateRequest.prior_state` 引擎原語取代下游模組各自維護私有 DB 水位，消除狀態雙寫。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(frozen=True)
class PlanGateRequest:
    # ... existing fields ...
    prior_state: Literal["pending", "active", "passed"] = "active"
```

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] FR-01~FR-05、EC-01~EC-02、NFR-01 全數對齊並鎖定零觸碰 1.x 邊界。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀與資產** | `core_v2/yscb/source/{agents-workflow,agents-workflow-coding,knowledge-db}/assets/` | Modify | 同步技能、參考手冊與標準檔；1.x `docs/` 與 `CHANGELOG.md` 零觸碰。 |

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：新增 `PlanGateRequest.prior_state` 與移除 `kdb` `sync_docs_briefed` SQLite 水位
- [x] **TASK-02**：`workflows_catalog` 3 欄瘦身、重構 `aw.research` 與移除 `code.research`
- [x] **TASK-03**：改名並純化 `code-audit` / `test-audit` / `skill-audit` 與補入漸進式討論紅線
- [x] **TASK-04**：更新 3 模組測試與 4-host 零告警編譯驗證
- [x] **TASK-05**：隔離 ext4 全量回歸（`dev check` 6/6、`verify_repo_meta` 2/2、`aw compile` 0 warn、71/71 Passed）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | None | 無實作偏差 | 已全量回歸通過 |
