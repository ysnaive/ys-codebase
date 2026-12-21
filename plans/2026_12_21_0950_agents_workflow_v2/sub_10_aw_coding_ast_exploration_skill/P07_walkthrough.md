# 成果展示與結案報告 (Walkthrough)

> 功能名稱：AW-Coding `code-exploration` 程式碼結構探索技能、研發節點織入與 `ast` 使用指引 `@{task}` 遷移  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  1. 於 `agents-workflow-coding` 新增 [code-exploration/SKILL.md](../../../core_v2/yscb/source/agents-workflow-coding/assets/skills/code-exploration/SKILL.md)（41 行精實漏斗與確定性符號圖譜導引），全數透過 `@{task}("ast.*")` 引用 `ast` 2.0 12 支 CLI 指令，並預留 `CODE_EXPLORATION_TOOLS` 與 `CODE_EXPLORATION_GUIDES` 兩支插槽供未來 `knowledge-db` 2.0 選配疊加全文／語意檢索。
  2. 透過 [agents-workflow.json](../../../core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json) 形成三層觸發閉環：`AGENTS_SKILL_ROUTING` 原生讀檔前攔截、`code.P02` / `code.r_verify_api` / `code.r_impact` 之 `refs.skills` 掛載、以及 5 份研發參考手冊與 `code-optimizer` 技能織入；`ast` 維持不注入 `AGENTS_SKILL_ROUTING`，零污染非軟體專案。
  3. 順手將 `core_v2/yscb/source/ast/assets/usage_guide.md` 6 處硬寫 `yscb ast ...` 全數遷移至 `@{task}("ast.*")`，消除 `how-to-yscb` 入口漂移。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/code-exploration/SKILL.md` | New | 新增 `code-exploration` 技能（L0/L1 三段漏斗、選擇器與踩坑指南、2 支 `knowledge-db` 預留插槽） |
| `core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | Modify | 註冊 `code-exploration`、2 支新插槽、`AGENTS_SKILL_ROUTING` 路由、`code.P02`/`code.r_verify_api`/`code.r_impact` `refs.skills` 與 `WORKFLOW_DISCUSS_GUIDES`/`NEW_PLAN_PREFLIGHT_CHECKS`/`HOW_TO_YSCB_MODULES` 強化 |
| `core_v2/yscb/source/agents-workflow-coding/assets/references/workflow-sop/code_p02_architecture.md` | Modify | 破壞性簽名影響面盤點織入 `code-exploration` 與 `ast.impact`/`callers`/`refs` |
| `core_v2/yscb/source/agents-workflow-coding/assets/references/research/code_research_guides.md` | Modify | `code.r_verify_api` 與 `code.r_impact` 織入 `ast.query_nodes`/`outline`/`slice_parts`/`impact`/`hierarchy`/`refs` |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/code-optimizer/SKILL.md` | Modify | 步驟 2 診斷與死碼雙重查證織入 `code-exploration` 與 `ast.*` |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/code-optimizer/references/diagnostic-matrix.md` | Modify | `D1`/`D2` 補入 `ast.query_nodes --min-lines` / `--orphans-only`、`ast.outline -m` 與 `ast.refs` |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/code-optimizer/references/exploration-and-delegation.md` | Modify | Mode A/B 調用收集與死碼雙重查證守門明確串接 `ast.query_nodes`/`callers`/`refs` |
| `core_v2/yscb/source/ast/assets/usage_guide.md` | Modify | 遷移 6 處硬編碼 `yscb ast ...` 至 `@{task}("ast.*")` |
| `core_v2/yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` | Modify | 擴充 4 宿主物化、`@{task}` 展開、`AGENTS.md` 路由、`how-to-yscb` 與 `code.P02` `frontier_skills` E2E 斷言 |
| `core_v2/AGENTS.md`, `core_v2/.gitignore`, `core_v2/yscb.config.json` | Modify | `core_v2` 艙內重編安裝 `ast@build` & `agents-workflow-coding@build` 與 `aw release --force` 同步產物 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：
  - `dev check --all --strict`：**5/5 PASS**（`agents-workflow`, `agents-workflow-coding`, `ast`, `core`, `dev` — `fails=0, warns=0`）
  - `dev test agents-workflow-coding --all-scopes --no-build --no-check -j 1`（`-W error::ResourceWarning`）：**6/6 PASS**（`210544.2ms`）
  - `aw compile` / `aw release --force`：`targets=antigravity, artifacts=70, skills=22, warnings=0`
  - `verify_repo_meta.py`：**2/2 PASS**；`core_v2` 艙內 `Daemon: offline`
  - 支柱三 Pre-UX 盲眼靜態審查：**`REVIEW_STATUS: PASSED`**
- **實機 UX / 人工驗證**：`UX-01` 標記為 **`[跳過/免測]`**（開發者指示免測結案，留待 Round 3 A/B 實測統一驗證）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 免更（零觸碰 1.x 主線） | 遵守 `agents_workflow_v2` 零觸碰 1.x 主線契約 |
| **中觀 (Meso)** | `docs/**` | 免更（零觸碰 1.x 主線） | 2.0 知識庫文檔將於正式切換期統一升版 |
| **中觀 (Meso)** | `core_v2/yscb/source/{agents-workflow-coding,ast}/assets/**` | 已交付 | 新增 `code-exploration/SKILL.md`、更新 5 份研發手冊與 `ast/assets/usage_guide.md` |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 無反直覺妥協項目 |
| **微觀 (Micro)** | 源碼 Public API / 函式註解 | 免更 | 本案無變更業務 Python 公開 API |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack、零 `yscb.ast.sdk` 匯入耦合。
- [x] **測試完整覆蓋**：所有單元與 E2E 測試 6/6 通過，`dev check --all --strict` 5/5 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(agents-workflow-coding): add code-exploration skill wiring ast 2.0 and migrate ast usage_guide to @{task}
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、資產實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：已實機執行 `python3 yscb.py agents-workflow plan verify 2026_12_21_0950_agents_workflow_v2/sub_10_aw_coding_ast_exploration_skill` 驗證 100% Passed。
