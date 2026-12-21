# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：AW-Coding `code-exploration` 程式碼結構探索技能、研發節點織入與 `ast` 使用指引 `@{task}` 遷移  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 新增 `code-exploration` 技能 | 於 `agents-workflow-coding/assets/skills/code-exploration/SKILL.md` 建立結構化探索技能：涵蓋 L0 零鎖即時漏斗（`ast.outline`、`ast.slice_parts`）、L1 全倉圖譜與死碼／巨型函式診斷（`ast.query_nodes`、`ast.callers`、`ast.callees`、`ast.impact`、`ast.hierarchy`、`ast.refs`、`ast.traverse_edges`、`ast.status`）、確定性選擇器語法與防踩坑提醒，並全數使用 `@{task}("ast.*")` 巨集（免包 `@{if.begin}(module="ast")`）。 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-02** | 預留 `knowledge-db` 2.0 疊加插槽 | 於 `agents-workflow-coding/contributes/agents-workflow.json` 宣告 `CODE_EXPLORATION_TOOLS` 與 `CODE_EXPLORATION_GUIDES` 兩支插槽並在 `code-exploration/SKILL.md` 掛載 `@{slot}(...)`，供未來 `knowledge-db` 2.0 選配疊加全文／語意檢索而不破壞技能名稱與路由。 | P0 | [P00:DR-03] |
| **FR-03** | 注入 `AGENTS_SKILL_ROUTING` 攔截路由 | 於 `agents-workflow-coding/contributes/agents-workflow.json` 新增 `AGENTS_SKILL_ROUTING` 路由列，於 Agent 調用原生搜尋／讀檔工具探索源碼結構、查閱大檔簽名行號、切取符號或追蹤呼叫／影響面之前強制路由至 `@{skill}("code-exploration")`；同時於 `HOW_TO_YSCB_MODULES` 補齊說明。 | P0 | [P00:DR-01] |
| **FR-04** | 織入研發節點與 `code-optimizer` 參考指引 | 1. 將 `"code-exploration"` 掛入 `code.P02`、`code.r_verify_api`、`code.r_impact` 之 `actions.*.refs.skills`。<br>2. 於 `code_p02_architecture.md`、`code_research_guides.md`、`code-optimizer/SKILL.md`、`code-optimizer/references/exploration-and-delegation.md`、`code-optimizer/references/diagnostic-matrix.md` 與 `WORKFLOW_DISCUSS_GUIDES` / `NEW_PLAN_PREFLIGHT_CHECKS` 織入 `@{skill}("code-exploration")` 與對應 `@{task}("ast.*")` 指引。 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-05** | `ast/assets/usage_guide.md` 遷移至 `@{task}` | 將 `core_v2/yscb/source/ast/assets/usage_guide.md` 內 6 處硬寫 `yscb ast ...` 遷移為 `@{task}("ast.*")`，同時維持 `ast/contributes/agents-workflow.json` 僅注入 `HOW_TO_YSCB_MODULES`（零 `AGENTS_SKILL_ROUTING`）。 | P1 | 確認 ② |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 僅安裝 `agents-workflow` + `ast`（未安裝 `agents-workflow-coding`）之非軟體專案 | `AGENTS.md` `AGENTS_SKILL_ROUTING` 絕不出現 `code-exploration` 或任何 `ast` 代碼路由，維持微內核零領域偏見。 |
| **EC-02** | 4 宿主（`antigravity`/`claude`/`opencode`/`codex`）與 `subagents="off"` 編譯發布 | `code-exploration/SKILL.md` 完整物化且 `aw compile` / `aw release` 與 `dev check --all --strict` 皆為 0 Errors / 0 Warnings，無裸 `yscb ast` 或未展開 `@{task}` 殘留。 |
| **EC-03** | 符號選擇器誤用單冒號 `<file>:<symbol>` 或 `callers==0` 誤刪 POCO/多型符號 | `code-exploration/SKILL.md` 明列 `<path>::<fqn>` 雙冒號規則、`--merged` 跨分部合併、與 `ast refs` + 原生全文檢索雙重查證防線。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 零執行期耦合 | `agents-workflow-coding` Python 源碼維持 0 `yscb.ast.sdk` 匯入、`manifest.json` 維持僅依賴 `core` + `agents-workflow`；`ast` 不依賴 `agents-workflow`。 |
| **NFR-02** | Token 精簡度 | `code-exploration/SKILL.md` 保持精煉（<= 90 行），主檔採 `detail="cmd"` 搭配必要參數提示，避免 `detail="full"` 膨脹物化後上下文。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `ast.slice_parts` 對應 CLI 子命令 `ast slice`、`ast.query_nodes` 對應 `ast find`、`ast.traverse_edges` 對應 `ast traverse`；一律以 `@{task}("<module.task_id>")` 填寫完整 `task_id`，不得誤寫 CLI 子命令名。
- **`[!NOTE]`** 依據 `sub_09` 實證，非 `code-exploration` 內之 `ast` 指令須使用 `ast.outline`、`ast.slice_parts`、`ast.query_nodes`、`ast.callers`、`ast.callees`、`ast.impact`、`ast.hierarchy`、`ast.refs`、`ast.traverse_edges`、`ast.status`、`ast.sync`、`ast.clean` 共 12 支已公開 CLI Task。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core_v2/yscb/source/agents-workflow-coding/
  ├── contributes/agents-workflow.json
  │     ├── skills.code-exploration -> assets/skills/code-exploration
  │     ├── tokens: CODE_EXPLORATION_TOOLS, CODE_EXPLORATION_GUIDES
  │     ├── inserts[AGENTS_SKILL_ROUTING] -> code-exploration
  │     └── actions[code.P02, code.r_verify_api, code.r_impact].refs.skills += ["code-exploration"]
  └── assets/{skills/code-exploration, references/**, skills/code-optimizer/**}
        └── @{task}("ast.*") --(Stage 2 compile)--> module://ast/tasks.index.json + cli_prefix("auto")

core_v2/yscb/source/ast/
  ├── contributes/agents-workflow.json   (UNCHANGED: HOW_TO_YSCB_MODULES only)
  └── assets/usage_guide.md              (migrated to @{task}("ast.*"))
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/code-exploration/SKILL.md` | New | 新增 `code-exploration` 技能：L0/L1 三段漏斗路由表、確定性選擇器與 `ast` 進階參數速查、未來 `knowledge-db` 2.0 疊加插槽與踩坑指引 |
| `core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | Modify | 註冊 `code-exploration` 技能、宣告 `CODE_EXPLORATION_{TOOLS,GUIDES}` 插槽、注入 `AGENTS_SKILL_ROUTING`、補強 `WORKFLOW_DISCUSS_GUIDES`/`NEW_PLAN_PREFLIGHT_CHECKS`/`HOW_TO_YSCB_MODULES`，並將 `code-exploration` 掛入 `code.P02`/`code.r_verify_api`/`code.r_impact` 之 `refs.skills` |
| `core_v2/yscb/source/agents-workflow-coding/assets/references/workflow-sop/code_p02_architecture.md` | Modify | 影響面盤點織入 `@{skill}("code-exploration")`、`@{task}("ast.impact")`、`@{task}("ast.callers")` 與 `@{task}("ast.refs")` |
| `core_v2/yscb/source/agents-workflow-coding/assets/references/research/code_research_guides.md` | Modify | `code.r_verify_api` 織入 `@{task}("ast.query_nodes")`/`@{task}("ast.outline")`/`@{task}("ast.slice_parts")`；`code.r_impact` 織入 `@{task}("ast.impact")`/`@{task}("ast.hierarchy")` |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/code-optimizer/SKILL.md` | Modify | 步驟 2 診斷與死碼查證織入 `@{skill}("code-exploration")` |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/code-optimizer/references/diagnostic-matrix.md` | Modify | `D1`/`D2` 補入 `@{task}("ast.query_nodes")`（`--min-lines`/`--orphans-only`）與 `@{task}("ast.refs")` 工具線索 |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/code-optimizer/references/exploration-and-delegation.md` | Modify | 死代碼雙重查證守門與 Mode A/B 調用收集明確引導 `@{task}("ast.query_nodes")`、`@{task}("ast.callers")`、`@{task}("ast.refs")` |
| `core_v2/yscb/source/ast/assets/usage_guide.md` | Modify | 遷移 6 處硬編碼 `yscb ast ...` 至 `@{task}("ast.*")` |
| `core_v2/yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` | Modify | 擴充既有 E2E 測試：驗證 `code-exploration/SKILL.md` 與 `AGENTS.md` 路由物化、`@{task}("ast.*")` 完整展開無殘留、`code.P02` `frontier_skills` 含 `code-exploration`、及 4 宿主 0 警告 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] 三層強化閉環**：同時以 (1) `AGENTS.md` `AGENTS_SKILL_ROUTING` 原生讀檔前攔截、(2) `plan status`/`plan check` 輸出 `frontier_skills`（`code.P02`、`code.r_verify_api`、`code.r_impact`）、(3) 各階段參考手冊精確指令範例，形成完整觸發閉環。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```json
// agents-workflow-coding/contributes/agents-workflow.json (delta)
{
  "skills": {
    "code-exploration": { "source": "module://agents-workflow-coding/assets/skills/code-exploration" }
  },
  "tokens": {
    "CODE_EXPLORATION_TOOLS": { "description": "Optional search engines stacked onto code-exploration (e.g. knowledge-db)" },
    "CODE_EXPLORATION_GUIDES": { "description": "Host project custom exploration and space-filtering guides" }
  },
  "inserts": [
    { "token": "AGENTS_SKILL_ROUTING", "mode": "below", "const": "| **探索源碼結構、查閱大檔類別簽名與行號、切取符號部位、追蹤呼叫／繼承／影響面或刪碼前引用審計** *(調用 `@{locale}(\"agent_tool.view_file\")` / `@{locale}(\"agent_tool.grep_search\")` 探索源碼前)* | `@{skill}(\"code-exploration\")` |" }
  ]
}
```

- **錯誤與例外契約 (Error & Exception Contracts)**：編譯期任何錯誤 `ast.*` task_id 或無效插槽將由 `aw compile` / `dev check --all --strict` 強制回報 `FAIL` 攔截；無新增 Python 公開 API。
- **階段決策紀錄**：`[P03:DR-01]` 維持 0 Python API 變動與 0 新依賴；所有資產契約透過 `contributes/agents-workflow.json` 與 Stage 2 `@{task}` 巨集靜態驗證。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 皆已完整對應新建／修改資產與測試案例
- [x] **邊界防護**：EC-01 ~ EC-03 涵蓋非軟體專案零污染、4 宿主編譯展開零警告與雙冒號／死碼雙重查證防線
- [x] **依賴純淨**：100% 符合 NFR-01（0 Python 匯入、0 `manifest.json` 新依賴）與 NFR-02（技能 <= 90 行精實設計）
- **靈魂拷問與防護解法**：若僅裝 `agents-workflow` + `ast`（不裝 `agents-workflow-coding`），`ast/assets/usage_guide.md` 仍會經 `HOW_TO_YSCB_MODULES` 進入 `how-to-yscb/SKILL.md`，因 `ast` 必已安裝故 `@{task}("ast.*")` 100% 合法展開，且不影響 `AGENTS_SKILL_ROUTING`。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `docs/**` | N/A | 1.x 主線知識庫零觸碰（2.0 正式文檔隨母倉切換統一升版） |
| **技能資產** | `core_v2/yscb/source/agents-workflow-coding/assets/**` | New / Modify | 新增 `code-exploration/SKILL.md` 並更新 5 份研發參考手冊與 `contributes` |
| **模組指引** | `core_v2/yscb/source/ast/assets/usage_guide.md` | Modify | 遷移 6 處 CLI 指令至 `@{task}("ast.*")` |
| **微觀註解** | 源碼檔案 Docstrings | N/A | 本案無變更業務 Python 實作碼（僅擴充 E2E 測試斷言） |

- **決策定稿**：**[P04:DR-01]** 採單一新增技能 `code-exploration` + 2 支未來擴充插槽 + 3 處 `refs.skills` 掛載 + 5 份研發手冊織入 + `ast/assets/usage_guide.md` 遷移。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：新增 `agents-workflow-coding/assets/skills/code-exploration/SKILL.md` 並更新 `agents-workflow-coding/contributes/agents-workflow.json`
- [x] **TASK-02**：更新 `code_p02_architecture.md`、`code_research_guides.md` 與 `code-optimizer` 3 份資產織入 `code-exploration` 與 `@{task}("ast.*")`
- [x] **TASK-03**：遷移 `ast/assets/usage_guide.md` 內硬編碼 `yscb ast ...` 至 `@{task}("ast.*")`
- [x] **TASK-04**：於 `test_aw_coding_gates_and_e2e.py` 擴充實機編譯與物化斷言，執行 `dev check --all --strict`、重編安裝 `@build`、跑測與 `aw compile`/`release` 驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
