# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> 功能名稱：sub_07_aw_assets_content_hydration  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.3  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 對應 DR | 規格與驗收條件 |
| :--- | :---: | :--- |
| **FR-01** | DR-02 | 完整回填 6 份規範（`AgentsStandards`、`SubagentStandards`、`BlindSubagentStandards`、`SkillDesignStandards`、`YscbSkillDesignToolStandards`、`CodeQualityStandards` 正典 `D1~D5`/`S1~S6`） |
| **FR-02** | DR-02 | 新增 `umbrella_overview.tmpl.md` 並充實 15 份既有 `*.tmpl.md` 核心子節（零殘留 HTML 註解、保留既有門禁 H2 契約） |
| **FR-03** | DR-01 | 完整回填 10 顆生命週期基座技能（`workflow-sop`/`new-plan`/`auto`/`discuss`/`pause`/`continue`/`queue`/`research`/`roadmap`/`todo`）與參考手冊 |
| **FR-04** | DR-01 | 完整回填 8 顆通用輔助與元技能（`documentation`/`blind-subagent`/`context-init`/`yscb-cli-guide`/`how-to-yscb`/`how-to-config-yscb`/`skill-creator`/`skill-optimizer`）及缺失參考手冊（含 `ab-eval-guide.md`），修正 `context-init` 深讀退化 |
| **FR-05** | DR-02 | 完整回填 `agents-workflow-coding` 3 顆技能（`code-optimizer`/`testing-sop`/`test-optimizer`）、10 份跨模組參考手冊（含 `code_p01..07`、`exploration-and-delegation`、`code_research_guides`、`auto/code_auto_fastpath.md`）與 `code-optimizer`/`test-optimizer` 深度手冊 |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

- **EC-01**：所有教學性巨集範例必須以 `@{literal.begin}()...@{literal.end}()` 保護，且所有 `references/*.md` 皆須有合法連結，確保 `AW_ORPHAN_REFERENCE` 0 警告。
- **EC-02**：`agents-workflow-coding` 關閉 `subagents="off"` 時，仍可自動裁枝委派參考檔同時保留基座 `blind-subagent`，4 宿主編譯維持 0 錯 0 警告。

### 1.3 非功能需求 (Non-Functional Requirements)

- **NFR-01**：全數 21 顆 `SKILL.md` 維持漸進式揭露上限（`<= 120` 行），零 1.x 舊 CLI／`server`／全域 `CHANGELOG.md` 雜質；5 模組 `dev check --all --strict` 0 fail / 0 warn。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- 3 個 Markdown 表格插槽（`AGENTS_SKILL_ROUTING`、`WORKFLOW_PLAN_TYPES`、`RESEARCH_TYPES`）之注入片段必須為合法表格列；`locales/definition.json` 鍵名為 `agent_tool.run_command`（非 1.x `shell_exec`）。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

嚴格維持第一層源碼 `agents-workflow/assets/`（去領域化通用）與 `agents-workflow-coding/assets/`（軟體工程擴充 + 跨模組掛載）正交分離，透過 `contributes/agents-workflow.json` 註冊並在 4 宿主（`antigravity`/`claude`/`opencode`/`codex`）並聯編譯發布。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 變更類型 | 職責說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/assets/standards/*.md` | Modify | FR-01 5 份通用規範血肉回填 |
| `core_v2/yscb/source/agents-workflow/assets/templates/*.tmpl.md` | New / Modify | FR-02 7 份通用模板充實 + 新增 `umbrella_overview.tmpl.md` |
| `core_v2/yscb/source/agents-workflow/assets/skills/**` | New / Modify | FR-03, FR-04 18 顆通用技能與完整參考手冊 |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 註冊 `umbrella_overview` 模板與新增之技能參考檔 |
| `core_v2/yscb/source/agents-workflow-coding/assets/{standards,templates,skills,references}/**` | New / Modify | FR-01, FR-02, FR-05 `CodeQualityStandards`、8 研發模板、3 研發技能與全數參考手冊 |
| `core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | Modify | 註冊新增之參考手冊、`CODE_RESEARCH_GUIDES` 插槽與充實領域注入片段 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **ADR-01**：`auto` 技能的軟體研發雙階段快軌規則以跨模組掛載 `auto/references/code_auto_fastpath.md`（由 `AUTO_DOMAIN_RULES` 連結）承載，保持基座 `auto/SKILL.md` 零領域偏見且 `<= 70` 行。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- 無 Python Public API 簽名異動；`agents-workflow` 新增 1 份模板註冊（`umbrella_overview`），`agents-workflow-coding` 新增 `CODE_RESEARCH_GUIDES` 公開插槽與 `references/` 掛載項目。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] FR-01～FR-05 與軸 B/C 審計報告 100% 對齊；所有新參考檔皆確認連結歸屬，避免觸發 `AW_ORPHAN_REFERENCE` 或 H3 模板驗證回歸。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- 2.0 艙內資產回填；不觸碰 1.x `docs/` 與根目錄 `CHANGELOG.md`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：回填 6 份規範與 16 份模板（含新增 `umbrella_overview.tmpl.md`）
- [x] **TASK-02**：回填 10 顆生命週期基座技能與參考手冊
- [x] **TASK-03**：回填 8 顆通用輔助與元技能、參考手冊及 `agents-workflow/contributes/agents-workflow.json`
- [x] **TASK-04**：回填 `agents-workflow-coding` 3 顆技能、全部參考手冊及 `agents-workflow-coding/contributes/agents-workflow.json`
- [x] **TASK-05**：執行 5 模組 `dev check --all --strict`、打包安裝、全量測試與 `verify_repo_meta.py`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| - | Minor | 無偏差 | - |
