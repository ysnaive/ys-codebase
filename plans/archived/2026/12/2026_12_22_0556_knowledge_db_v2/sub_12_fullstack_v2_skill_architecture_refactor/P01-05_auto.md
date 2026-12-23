# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_12_fullstack_v2_skill_architecture_refactor  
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
| **FR-01** | 五大正交系列 21 顆 Skill 命名遷移與合併退役 | 合併 `new-plan`+`workflow-sop` → `plan`；退役頂層 `research` Skill（手冊下沉至 `plan/references/research.md` 與 `code_research_guides.md`）；更名 `documentation` → `standards-docs`、`testing-sop` → `standards-testing`、`yscb-cli-guide` → `manual-yscb-cli`、`knowledge-db` → `manual-kdb`、`code-exploration` → `manual-ast`；維持 `how-to-yscb`/`how-to-config-yscb` 與 5 顆專項/元技能，全倉精準 21 顆 | P0 | [P00:DR-01] |
| **FR-02** | `plan` 單一總綱與編譯期動態目錄 | `plan/SKILL.md` 統一承載 `Plan × Step × Workflow × Wire` 心智、`plan.md`（`Timeline` + 相對連結 + `Changelog`）、`ACTIVE`/`IDLE`/`CLOSED` 三態、`aw.sub-plan` 兩層上限、內嵌 `@{aw.workflows_catalog}()` 自動渲染表與 `PLAN_PREFLIGHT_CHECKS`/`PLAN_SELECTION_HINTS` 插槽 | P0 | [P00:DR-01] |
| **FR-03** | `AGENTS.md` 極簡 3 條取代原生工具攔截 | `AgentsStandards.md` §2 預設僅含 `plan`，下游僅注入 `manual-ast`（`agents-workflow-coding`）與 `manual-kdb`（`knowledge-db`）；移除 `manual-yscb-cli`/`standards-docs`/`standards-testing`/`discuss` 路由列，並於 `skill-creator` 與插槽規範鎖定嚴格准入門檻 | P0 | [P00:DR-02] |
| **FR-04** | `agents-workflow` 底座 100% 領域無關純淨化 | `standards-docs` 與 `author_guide_and_checklist.md` 移除軟體 7 維度/Docstrings/`CLI_SPECIFICATION`，下沉至 `agents-workflow-coding` 之 `standards-docs/references/coding-docs.md`；清理 `auto`、`discuss.tmpl.md`（拔除「計畫類型」）、`revision_log.tmpl.md`、`how-to-yscb`、`context-init`、`roadmap`、`BlindSubagentStandards.md` 軟體詞滲漏 | P0 | [P00:DR-03] |
| **FR-05** | Phase 2 八項 v1 實戰不變量防線全補位與 `code.iterate` 手冊 | 落實寬泛反問+JIT 先定案後排程、晉升原地復用、`discuss` 雙場景分流+Two-Strike、`research` 零污染 vs `revision` 四門禁與 `code.iterate`（新增 `plan/references/code_iterate_dev.md`）、`/auto` 跨步/跨子計畫零偽停靠與測試前必讀 `standards-testing`、軟體追溯鏈、`code-optimizer`/`test-optimizer` 2.0 銜接、全域基線防呆五件套 | P0 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 任一 Skill 殘留指向已退役/更名技能（`new-plan`/`workflow-sop`/`research`/`documentation`/`testing-sop`/`yscb-cli-guide`/`code-exploration`/`knowledge-db`） | `@{skill}(...)` 與 `skill://` 經編譯器靜態連結驗證（`aw compile` / `dev check --strict`）0 errors / 0 warnings |
| **EC-02** | `subagents: off` 剪枝測試與多宿主（`antigravity`/`claude`/`opencode`/`codex`）發布 | 4 宿主 0 warnings；`subagents=off` 剪枝 `exploration-and-delegation.md` 並保留 `blind-subagent`，且 `auto` 技能不再洩漏已更名或領域內部詞條 |
| **EC-03** | `core_v2/yscb/config/agents-workflow/contribute.json` 專案組態插槽對齊 | 同步將 `TESTING_SOP_STANDARDS` 更新為 `STANDARDS_TESTING_GUIDES`，確保母倉 dogfooding `aw compile` 0 warnings |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 精簡與低耗模型抗干擾 | 每個 `SKILL.md` 控制精實篇幅（避免多頭重複），單次寫檔嚴守 `<= 150` 行 |
| **NFR-02** | 全棧品質 | `dev check --all --strict` 6/6 PASS、`aw compile` 21 skills / 0 warnings、`verify_repo_meta.py` 2/2 PASS、全模組測試 100% PASS |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `test_aw_coding_gates_and_e2e.py` 包含 `subagents=off` 與 4 宿主發布斷言，必須同步對齊新 Skill 名稱（`manual-ast`、`standards-testing`、`standards-docs`、`plan`）。
- **`[!NOTE]`** `agents-workflow/contributes/agents-workflow.json` 的 `steps.*.refs` 與 `agents-workflow-coding`/`knowledge-db` 的 `steps.*.refs` 必須全部同步至新 Skill 與新 `skill://plan/references/...` 路徑。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
T0 常駐底座: AGENTS.md (AgentsStandards.md: 空間邊界 + 3 公理 + Plan×Step×Workflow 定位 + 極簡 3 條攔截: plan / manual-ast / manual-kdb)
   │
T1 計畫總綱: plan/SKILL.md (合一 new-plan + workflow-sop, 內嵌 @{aw.workflows_catalog}() + PLAN_PREFLIGHT_CHECKS + PLAN_SELECTION_HINTS)
   │           + 節奏控制 (auto / pause / continue / context-init) + 認知協議 (discuss 雙模) + 計畫外儲備 (todo / roadmap / queue)
   │
T2 步階手冊: plan/references/{discuss,revision,handoff,research,code_p01..07,code_iterate_dev,code_research_guides}.md (JIT 按 plan check Guide: 載入)
   │
T3 橫切能力: standards-{docs(+coding-docs.md),testing} | manual-{yscb-cli,kdb,ast} | how-to-{yscb,config-yscb} | blind-subagent / {code,test}-optimizer / skill-{creator,optimizer}
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/assets/standards/{AgentsStandards,BlindSubagentStandards,SkillDesignStandards,YscbSkillDesignToolStandards}.md` | Modify | `AGENTS.md` 極簡路由與 2.0 定位；更新 5 系列命名與 `AGENTS_SKILL_ROUTING` 門檻；`BlindSubagentStandards` 通用化 |
| `core_v2/yscb/source/agents-workflow/assets/templates/{discuss,revision_log}.tmpl.md` | Modify | 拔除 `discuss.tmpl.md`「計畫類型」欄位與軟體詞；通用化 `revision_log.tmpl.md` |
| `core_v2/yscb/source/agents-workflow/assets/skills/{plan,auto,pause,continue,context-init,todo,roadmap,queue,discuss,standards-docs,manual-yscb-cli,how-to-yscb,how-to-config-yscb,blind-subagent,skill-creator,skill-optimizer}/` | Create / Modify / Delete | 建立 `plan`（合一 + 下沉 `research.md`）、`standards-docs`（純淨化）、`manual-yscb-cli`；刪除舊 `new-plan`/`workflow-sop`/`research`/`documentation`/`yscb-cli-guide`；全數對齊 2.0 心智與 Phase 2 八項防線 |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` & `tests/*.py` | Modify | 更新 16 顆 Skill、去重後 Token 插槽、`steps.*.refs` 與測試斷言 |
| `core_v2/yscb/source/agents-workflow-coding/assets/{skills,references}/**` & `contributes/agents-workflow.json` & `tests/*.py` | Create / Modify / Delete | 更名 `manual-ast`、`standards-testing`；新增 `standards-docs/references/coding-docs.md` 與 `plan/references/code_iterate_dev.md`；遷移 `code_research_guides.md` 與 `code_p01..07.md` 至 `plan` 掛載；更新 `code-optimizer`/`test-optimizer`/`code_auto_fastpath.md`；`AGENTS_SKILL_ROUTING` 僅留 `manual-ast` |
| `core_v2/yscb/source/knowledge-db/assets/skills/manual-kdb/**` & `contributes/agents-workflow.json` & `tests/*.py` | Create / Modify / Delete | 更名 `knowledge-db` → `manual-kdb`；同步 `MANUAL_AST_TOOLS`/`STANDARDS_DOCS_DOMAIN_GUIDES`/`PLAN_PREFLIGHT_CHECKS` 等插槽與測試 |
| `core_v2/yscb/config/agents-workflow/contribute.json` & `core_v2/yscb/source/{ast,dev}/assets/*.md` | Modify | 對齊 `STANDARDS_TESTING_GUIDES` 與模組速查卡 Skill 名稱 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 廢除 5 個過時 v1 插槽（`WORKFLOW_PLAN_TYPES`、`NEW_PLAN_ROUTING_RULES`、`NEW_PLAN_PREFLIGHT_CHECKS`、`RESEARCH_TYPES`、`DOCUMENTATION_DOMAIN_GUIDES`），以 `@{aw.workflows_catalog}()` + `PLAN_PREFLIGHT_CHECKS` + `PLAN_SELECTION_HINTS` + `STANDARDS_DOCS_DOMAIN_GUIDES` 取代，徹底消除多頭重複選型表。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- **Skill 名稱契約（全倉 21 顆）**：
  - `agents-workflow` (16)：`plan`、`auto`、`pause`、`continue`、`context-init`、`todo`、`roadmap`、`queue`、`discuss`、`standards-docs`、`manual-yscb-cli`、`how-to-yscb`、`how-to-config-yscb`、`blind-subagent`、`skill-creator`、`skill-optimizer`
  - `agents-workflow-coding` (4)：`manual-ast`、`standards-testing`、`code-optimizer`、`test-optimizer`
  - `knowledge-db` (1)：`manual-kdb`
- **Token 契約**：`PLAN_PREFLIGHT_CHECKS`、`PLAN_SELECTION_HINTS`、`STANDARDS_DOCS_DOMAIN_GUIDES`、`MANUAL_AST_TOOLS`、`MANUAL_AST_GUIDES`、`STANDARDS_TESTING_GUIDES`、`CODE_ITERATE_GUIDES`（加既有保留插槽）。
- **階段決策紀錄**：`[P03:DR-01]` `AGENTS.md §2` 嚴格收斂為 3 條原生工具攔截（`plan`、`manual-ast`、`manual-kdb`）。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 全數對齊 21 顆 Skill 與 5 大系列命名
- [x] **邊界防護**：EC-01 ~ EC-03 由 `aw compile` 靜態巨集與連結驗證全覆蓋
- [x] **依賴純淨**：`agents-workflow` 底座 100% 無軟體工程名詞滲漏
- **靈魂拷問與防護解法**：透過編譯期 `@{skill}(...)` 與 `skill://` 靜態連結校驗，任何殘留舊 Skill 名稱（`workflow-sop`/`new-plan`/`research`/`documentation`/`testing-sop`/`yscb-cli-guide`/`code-exploration`/`knowledge-db`）都會於 `aw compile` / `dev check --strict` 立即報錯攔截。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **Skill 資產與手冊** | 21 顆 Skill + 全部 `references/` | Modify | 完成 2.0 `Plan×Step×Workflow` 心智與 Phase 2 八項防線重構 |

- **決策定稿**：**[P04:DR-01]** 委派 3 路模組子代理平行完成 `agents-workflow`、`agents-workflow-coding` 與 `knowledge-db`(+`ast`/`dev`) 之 Skill 與測試重構，最後統一執行全棧靜態檢查、4 宿主編譯驗證、ext4 全量測試與支柱三 Pre-UX 盲審。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：重構 `agents-workflow` 16 顆 Skill、底座標準、範本、`contributes/agents-workflow.json` 與測試
- [x] **TASK-02**：重構 `agents-workflow-coding` 4 顆 Skill、新增 `coding-docs.md` 與 `code_iterate_dev.md`、遷移 `plan`/`auto` 參考手冊與測試
- [x] **TASK-03**：遷移 `knowledge-db` 至 `manual-kdb`、同步全部插槽與測試，並核查 `ast`/`dev` 速查卡無殘留舊名
- [x] **TASK-04**：執行 `dev check --all --strict`、`aw compile`（21 skills / 0 warnings）、`verify_repo_meta.py`、本地 ext4 全量回歸與 Pre-UX 盲審

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
