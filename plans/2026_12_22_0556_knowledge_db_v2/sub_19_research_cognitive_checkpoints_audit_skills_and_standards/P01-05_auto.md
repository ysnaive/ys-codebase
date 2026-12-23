# 精實規格與實作計畫 (P01-05 Auto)

> 功能名稱：sub_19_research_cognitive_checkpoints_audit_skills_and_standards  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 模型：Unknown  

---

## 1. 需求規格 (Requirements — FR / EC / NFR)

- **FR-01（`PlanGateRequest.prior_state` 引擎原語與 `kdb.sync-docs` 狀態解耦）**：
  - `yscb.agents_workflow.sdk.PlanGateRequest` 新增唯讀欄位 `prior_state: Literal["pending", "active", "passed"] = "active"`，由 `plan_engine` 依 `plan.md` 執行 `plan check` 前之持久化狀態填入（新進入前沿為 `"pending"`、進行中為 `"active"`、已過站防竄改／歸檔重驗為 `"passed"`）。
  - `knowledge-db` 移除 `sync_docs_briefed_watermark_key` 與 `set_sync_docs_briefed` SQLite 私有水位狀態；`gate_sync_docs` 直接依據 `req.prior_state` 實作 `pending`（1st 輕量同步＋受波及託管文檔提示 `NOT_STARTED`）→ `active`（2nd+ 正式 `run_docs_check()`）→ `passed`（O(1) 非計畫指紋快過）。
- **FR-02（`workflows_catalog` 巨集表格瘦身）**：
  - `eval_macro_workflows_catalog` 移除 `展開步階（含自動織入 Wire）` 欄，保留 3 欄（`Workflow` | `參數` | `適用情境`）。
- **FR-03（`aw.research` 領域無關 5 步認知斷點 × 3 節自由正文，並移除 `code.research`）**：
  - `RXX_research_report.tmpl.md` 回歸 v1.2 3 節自由正文（`## 1. 背景與調研目標`、`## 2. 核心分析與實證評估`、`## 3. 結論與後續建議` + `- [ ]` 確認簽核），移除寫死之 `方案 A/B` 表與固定風險表。
  - `aw.research` 步階改為：`aw.research-frame` → `aw.research-scout`（`prior_state == "pending"` 停靠提示廣域探索公認成熟方案與先例）→ `aw.research-dive`（`prior_state == "pending"` 停靠提示深度求索，`active` 驗證 `§2` 非空）→ `aw.research-verify`（`prior_state == "pending"` 停靠提示從結論反推適用性與假陽性反詰，視需要 `plan insert aw.discuss`）→ `aw.research-conclude`（驗證 `§3` 與 `- [ ]` 停靠 `WAITING_APPROVAL`，不綁死固定三出口）。
  - `plan/references/research.md` 原生支援「多面向／分批盲眼子代理」調研；移除 `code.research`（含 `code.r-verify-api`、`code.r-impact` 子字串假門禁與 `WORKFLOW_RESEARCH_SPECIALIZATIONS` / `CODE_RESEARCH_GUIDES`），改由 `agents-workflow-coding` 與 `knowledge-db` 透過 `RESEARCH_DOMAIN_GUIDES` 插槽注入選配領域取證與反詰指引。
- **FR-04（三大審計技能改名與純唯讀預設化）**：
  - `code-optimizer` → **`code-audit`**、`test-optimizer` → **`test-audit`**、`skill-optimizer` → **`skill-audit`**（對應插槽同步更名為 `CODE_AUDIT_STANDARDS`、`TEST_AUDIT_STANDARDS`、`SKILL_AUDIT_STANDARDS`）。
  - 統一重定義為建立於 `aw.research` 之上的純唯讀多面向審計預設，移除後半段硬寫死重構流程（結論拍板後由開發者自由串接 `aw.revision` / `code.full` / `aw.batch` 並按需讀靜態實施手冊）。
  - `skill-audit` 採雙軌：單支 Skill 允許免建 `plans/` 直接對話快審；多支／全倉審計走 `aw.research@skill-audit`。
- **FR-05（漸進式討論與依賴定案紅線納入 `AgentsStandards.md`）**：
  - 於 `AgentsStandards.md` §1.1「零臆測與漸進式討論」納入兩項紅線（未確認細節前禁提前設計並假想性提問；若 B 相依於 A 必先定案 A 再討論 B），並於 `discuss/SKILL.md` 模式 A 同步呼應。
- **EC-01**：既有單測未顯式傳 `prior_state` 建構 `PlanGateRequest` 時，預設 `"active"` 須 100% 向下相容。
- **EC-02**：`plan check` 防竄改重驗與 `plan archive` 重驗對已過站步階傳 `prior_state="passed"`，絕不觸發 1st-entry 停靠；若防竄改回滾令後續步階重回 `[ ] pending`，下輪重新進入前沿時自然自癒重新停靠提示。
- **NFR-01**：嚴守零觸碰 1.x 主線邊界；`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warning、所有受影響模組（`knowledge-db`、`agents-workflow`、`agents-workflow-coding`）於隔離 ext4 全量測試 100% Passed。

---

## 2. 影響範圍與實作任務 (Tasks)

- [x] **TASK-01**：`agents-workflow` 新增 `PlanGateRequest.prior_state` 並由 `plan_engine` 依起始帳本狀態注入；`knowledge-db` 移除 `sync_docs_briefed` SQLite 水位並改以 `req.prior_state` 實作 2-phase `gate_sync_docs`。
- [x] **TASK-02**：`eval_macro_workflows_catalog` 移除展開步階欄；重構 `aw.research` 5 步認知斷點（`frame`/`scout`/`dive`/`verify`/`conclude`）、3 節自由正文模板 `RXX_research_report.tmpl.md`、`research.md`、`workflow-research/SKILL.md`，並從 `agents-workflow-coding` 與 `knowledge-db` 移除 `code.research`／子字串假門禁改走 `RESEARCH_DOMAIN_GUIDES`。
- [x] **TASK-03**：改名並重寫 `code-audit`、`test-audit`、`skill-audit`（含參考檔連結與插槽清理），並於 `AgentsStandards.md` 與 `discuss/SKILL.md` 補入漸進式討論與依賴定案紅線。
- [x] **TASK-04**：更新 `knowledge-db`、`agents-workflow`、`agents-workflow-coding` 測試（含 `prior_state`、`aw.research` 認知斷點、`kdb.sync-docs` 零 SQLite 狀態驗證與 4-host 零告警編譯）並驗證 `verify_repo_meta.py`。
- [x] **TASK-05**：執行隔離 ext4 全量回歸（`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 91 產物 / 27 技能 / 0 告警、`knowledge-db` 28/28、`agents-workflow` 35/35、`agents-workflow-coding` 8/8），產出 P06 等待 Windows 原生部署與驗收。
