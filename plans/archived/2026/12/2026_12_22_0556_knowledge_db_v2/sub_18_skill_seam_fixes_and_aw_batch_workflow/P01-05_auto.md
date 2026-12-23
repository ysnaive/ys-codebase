# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_18_skill_seam_fixes_and_aw_batch_workflow  
> 建立日期：2026-12-23  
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
| **FR-01** | 檢索入口與研究漏斗接縫對齊 | `AGENTS.md §2` `/manual-kdb` 具對等原生探索攔截句（`find`/`grep`/未知文檔前強制 `kdb search --ftype=md`）；`/manual-ast` 攔截括號明列終端 `find`/`grep` 且漏斗頂部接回 `kdb search`；`workflow-research` 與 `code_research_guides.md` 補 `kdb search` 起手引導。 | P0 | [P00:DR-01] |
| **FR-02** | `auto` 底座強制載入領域手冊 | `auto/SKILL.md` §3 強制要求先讀 §4 已註冊之當前工作流領域手冊（如 `code_auto_fastpath.md`），底座維持 100% 領域無關。 | P0 | [P00:DR-01] |
| **FR-03** | `P07_walkthrough` 模板 v2 語意對齊 | 移除 `P07_walkthrough.tmpl.md` 殘留 v1「結案報告／準備歸檔」語意，對齊 `code.p07`→`IDLE` 與 `aw.close`→`CLOSED`；§3 頂部明訂填「免更」前必實讀 `kdb.sync-docs` `Note:` 列出之受波及 `docs/` 正文。 | P0 | [P00:DR-01] |
| **FR-04** | `aw.batch` 底座長任務批處理工作流 | `agents-workflow` 註冊 `aw.batch`（`chain=["aw.batch-plan","aw.batch-review"]`）、步驟 `aw.batch-plan`/`aw.batch-review`、門禁 `gate_batch_plan`/`gate_batch_review`、模板 `batch_blueprint.tmpl.md`/`batch_summary.tmpl.md`/`deferred_issues.tmpl.md`、指南 `batch_plan.md`/`batch_review.md` 與薄殼技能 `workflow-batch`（`kind=workflow, trigger=hybrid`）；更新 `auto/SKILL.md` §2.4 納入批次豁免條款。 | P0 | [P00:DR-02], [P00:DR-03], [P00:DR-04] |
| **FR-05** | `dev` 模組貢獻 `manual-yscb-dev` 技能 | `core_v2/yscb/source/dev/` 新增 `assets/skills/manual-yscb-dev/SKILL.md` 並於 `contributes/agents-workflow.json` 宣告註冊（`kind=manual, trigger=passive`），完整覆蓋 `dev create` 骨架、2.0 契約檔、Track A（`check`/`test`/`build`/`install @build --force`＋修改 `aw` 資產先裝 `@build` 再 `aw compile`/`release`）與 Track B（`[GATED]` 發布守門）。 | P0 | [P00:DR-05] |
| **FR-06** | `AGENTS.md §2` 加回 `/manual-yscb-cli` | `agents-workflow` 預設路由表 `AGENTS_SKILL_ROUTING` 增補第 4 條「透過終端工具執行任何 `yscb` CLI 指令前 → `/manual-yscb-cli`」，不動 `AGENTS.md §1`。 | P0 | [P00:DR-06] |
| **FR-07** | `test-optimizer` / `code-optimizer` 對接 `aw.batch` | 僅於 `agents-workflow-coding` 兩份 `SKILL.md` 將出口 ① 升級為三級規模分流（`aw.revision`／`code.full`／`aw.batch`），並於 §1 註明上游審計或 `aw.batch` 藍圖已核定清單時子計畫僅引用規則表、不重複嵌套 `code.research`。 | P1 | [P00:DR-07] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `aw.batch-plan` 產物缺少必備章節、殘留佔位符、未列子計畫或核准方塊仍為 `- [ ]` | `gate_batch_plan` 缺章節/佔位符回 `IN_PROGRESS` 並附 Fix Hint；內容完整但核准方塊未勾回 `WAITING_APPROVAL` 停靠等開發者簽核。 |
| **EC-02** | `aw.batch-review` 執行時 `plan.md` 尚未插隊任何 `aw.sub-plan` 實例，或仍有未完結之前置步階 | `gate_batch_review` 核驗帳本至少含 1 個 `aw.sub-plan`，否則回 `IN_PROGRESS` 阻斷空批總驗收；`batch_summary.md` 未勾最終簽核方塊則回 `WAITING_APPROVAL`。 |
| **EC-03** | 批次過程中產生 `deferred_issues.md`（非阻斷延後項），但 `batch_summary.md` 漏未彙整處置表 | `gate_batch_review` 偵測 `deferred_issues.md` 存在且含未清零條目時，核驗 `batch_summary.md` 須有對應延後項裁決段落與零佔位符。 |
| **EC-04** | `aw.batch` 內子計畫欲再掛載 `aw.sub-plan`（三層嵌套） | 既有 `aw.sub-plan` 雙層嵌套守門直接拒絕，維持最多兩層不變量。 |
| **EC-05** | `aw compile` 編譯 27 份技能（含 `workflow-batch` 與 `manual-yscb-dev`）時出現未解算巨集、死鏈或空插槽 | 強制 0 Error、0 Warning 通過 `aw compile` 與 `dev check --all --strict`。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 架構純淨度 | `agents-workflow` 底座零軟體領域硬編碼（無 `code.batch`、無 `kdb.sync-docs` 主線 wire）；`dev` 與 `agents-workflow-coding` 各自透過宣告式 `contributes/agents-workflow.json` 貢獻。 |
| **NFR-02** | 品質與測試守門 | `dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` 2/2 PASS、`aw compile` 0 warnings、受影響模組（`agents-workflow`、`agents-workflow-coding`、`dev`、`ast`、`knowledge-db`）全量測試 100% PASS 且 0 `ResourceWarning`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `agents-workflow` 編譯期對 `@{task}(...)`、相對連結與模板路徑有嚴格靜態檢查；新增技能與插槽片段必須使用 2.0 巨集與正確發布路徑，並在編譯與多宿主（4 hosts）投影測試中驗證 0 warnings。
- **`[!NOTE]`** `core_v2/yscb/source/dev/manifest.json` 打包時須確保 `assets/skills/` 目錄納入發布資產且通過 `dev check dev --strict`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[agents-workflow (Tier 0 底座)]
  ├─ contributes/agents-workflow.json -> workflow: aw.batch, steps: aw.batch-plan / aw.batch-review, skill: workflow-batch
  ├─ agents_workflow/gates.py         -> gate_batch_plan(), gate_batch_review()
  ├─ assets/standards/AgentsStandards.md -> AGENTS_SKILL_ROUTING (補 /manual-yscb-cli 第 4 條)
  ├─ assets/skills/{auto,workflow-research,workflow-batch}/SKILL.md + plan/references/{batch_plan,batch_review}.md
  └─ assets/templates/{batch_blueprint,batch_summary,deferred_issues}.tmpl.md

[dev (Tier 0 工具鏈)]
  ├─ contributes/agents-workflow.json -> skill: manual-yscb-dev (kind=manual, trigger=passive)
  └─ assets/skills/manual-yscb-dev/SKILL.md

[ast / knowledge-db (Tier 1 檢索)]
  ├─ ast/contributes/agents-workflow.json + assets/skills/manual-ast/SKILL.md -> 攔截括號補 find/grep + 漏斗頂部接 kdb search
  └─ knowledge-db/contributes/agents-workflow.json -> AGENTS_SKILL_ROUTING /manual-kdb 補對等原生探索攔截句

[agents-workflow-coding (Tier 0 領域擴充)]
  ├─ assets/templates/P07_walkthrough.tmpl.md -> 對齊 IDLE vs aw.close + kdb.sync-docs 實讀區分
  ├─ assets/references/code_research_guides.md -> 補 kdb search 起手引導
  └─ assets/skills/{test-optimizer,code-optimizer}/SKILL.md -> 出口 ① 對接 aw.batch + 防子計畫重複嵌套
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/agents_workflow/gates.py` | Modify | 新增 `gate_batch_plan`、`gate_batch_review` 並匯出供 `contributes/agents-workflow.json` 綁定 |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 宣告 `aw.batch`、`aw.batch-plan`、`aw.batch-review`、`workflow-batch` 技能與 3 份模板 |
| `core_v2/yscb/source/agents-workflow/assets/standards/AgentsStandards.md` | Modify | `AGENTS_SKILL_ROUTING` 增補 `/manual-yscb-cli` 第 4 條路由 |
| `core_v2/yscb/source/agents-workflow/assets/skills/auto/SKILL.md` | Modify | §2.4 補 `aw.batch` 批次豁免中繼停靠條款；§3 補強制先讀 §4 領域手冊 |
| `core_v2/yscb/source/agents-workflow/assets/skills/workflow-research/SKILL.md` | Modify | 補 `kdb search` 跨空間語意檢索起手引導 |
| `core_v2/yscb/source/agents-workflow/assets/skills/workflow-batch/SKILL.md` | New | `aw.batch` 薄殼工作流入口技能 |
| `core_v2/yscb/source/agents-workflow/assets/skills/plan/references/{batch_plan,batch_review}.md` | New | `aw.batch-plan` 與 `aw.batch-review` 步階操作手冊（含阻斷/非阻斷雙軌熔斷協議） |
| `core_v2/yscb/source/agents-workflow/assets/templates/{batch_blueprint,batch_summary,deferred_issues}.tmpl.md` | New | 批次藍圖、批次總驗收與非阻斷延後項清單模板 |
| `core_v2/yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md` | New | Core 2.0 模組開發手冊（`dev create`/契約/Track A `@build`/Track B `[GATED]`/文檔隔離） |
| `core_v2/yscb/source/dev/contributes/agents-workflow.json` | Modify | 註冊 `manual-yscb-dev` 技能（`kind=manual, trigger=passive`） |
| `core_v2/yscb/source/ast/contributes/agents-workflow.json` & `assets/skills/manual-ast/SKILL.md` | Modify | `AGENTS_SKILL_ROUTING` 括號明列 `find`/`grep`；漏斗頂部接回 `kdb search` |
| `core_v2/yscb/source/knowledge-db/contributes/agents-workflow.json` | Modify | `AGENTS_SKILL_ROUTING` `/manual-kdb` 補齊對等原生探索攔截句 |
| `core_v2/yscb/source/agents-workflow-coding/assets/templates/P07_walkthrough.tmpl.md` | Modify | 對齊 v2 `IDLE`/`aw.close` 語意與 `kdb.sync-docs` 實讀區分 |
| `core_v2/yscb/source/agents-workflow-coding/assets/references/code_research_guides.md` | Modify | 補 `kdb search` 起手引導 |
| `core_v2/yscb/source/agents-workflow-coding/assets/skills/{test-optimizer,code-optimizer}/SKILL.md` | Modify | 出口 ① 對接 `aw.batch` 三級分流；§1 註明防子計畫重複嵌套 |
| `core_v2/yscb/source/{agents-workflow,agents-workflow-coding,dev}/tests/test_*.py` | Modify | 歸戶補齊 `aw.batch` 門禁/E2E、`manual-yscb-dev` 編譯投影、`AGENTS.md` 4 條路由與接縫測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `aw.batch` 採「雙錨點靜態骨架（`aw.batch-plan` → `aw.batch-review`）＋簽核後動態 `plan insert aw.sub-plan@...`」設計，100% 復用既有一等公民 `aw.sub-plan` 與雙層嵌套守門，零新增平行子計畫資料結構。
- **[P02:DR-02]** `manual-yscb-dev` 由 `dev` 模組以宣告式 `contributes/agents-workflow.json` 貢獻，不寫死於 `agents-workflow` 底座，確保未安裝 `dev` 模組之純下游用戶環境零汙染。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core_v2/yscb/source/agents-workflow/agents_workflow/gates.py
def gate_batch_plan(ctx: GateContext) -> GateResult: ...
def gate_batch_review(ctx: GateContext) -> GateResult: ...
```

```json
// core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json (節錄契約)
// steps:
//   "aw.batch-plan":   {"title": "批次子計畫藍圖與授權契約", "artifact": "batch_blueprint.md", "template": "batch_blueprint.tmpl.md", "guide": "plan/references/batch_plan.md", "gate": "agents_workflow.gates:gate_batch_plan", "allow_multiple": false}
//   "aw.batch-review": {"title": "批次總驗收與延後項裁決", "artifact": "batch_summary.md",   "template": "batch_summary.tmpl.md",   "guide": "plan/references/batch_review.md", "gate": "agents_workflow.gates:gate_batch_review", "allow_multiple": false}
// workflows:
//   "aw.batch": {"title": "長任務批次自治工作流", "chain": ["aw.batch-plan", "aw.batch-review"]}
// skills:
//   "workflow-batch": {"kind": "workflow", "trigger": "hybrid", "source": "module://agents-workflow/assets/skills/workflow-batch/SKILL.md"}

// core_v2/yscb/source/dev/contributes/agents-workflow.json (節錄契約)
// skills:
//   "manual-yscb-dev": {"kind": "manual", "trigger": "passive", "source": "module://dev/assets/skills/manual-yscb-dev/SKILL.md"}
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - `gate_batch_plan`：缺檔／空檔／殘留佔位符或 HTML 註解／缺必備章節或未列出至少 1 個計畫拆分項 → 回 `GateResult(status="IN_PROGRESS", fix_hint=...)`；內容完整且核准方塊仍為 `- [ ]` → 回 `GateResult(status="WAITING_APPROVAL", ...)`；核准方塊勾選 `- [x]` → 回 `GateResult(status="PASSED", ...)`。
  - `gate_batch_review`：缺檔／殘留佔位符／帳本 `plan.md` 尚未插隊任何 `aw.sub-plan` 實例／若同目錄存在非空 `deferred_issues.md` 且未於 `batch_summary.md` 呈現裁決紀錄 → 回 `GateResult(status="IN_PROGRESS", fix_hint=...)`；結構完整但最終簽核方塊仍為 `- [ ]` → 回 `GateResult(status="WAITING_APPROVAL", ...)`；簽核勾選 `- [x]` → 回 `GateResult(status="PASSED", ...)`。
- **階段決策紀錄**：`[P03:DR-01]` 兩道新門禁皆透過既有 `GateContext`（讀取 `artifact_path`、`plan_dir` 與 `plan.md` 步階清單）實作，不修改 `plan_engine.py` 核心執行協議，維持 100% 向後相容。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-07 皆已於介面簽名、貢獻宣告與受影響檔案清冊完整對齊
- [x] **邊界防護**：EC-01 ~ EC-05 皆有具體門禁阻斷、編譯零警告與雙層嵌套保護
- [x] **依賴純淨**：100% 符合 NFR-01（`agents-workflow` 底座零軟體耦合、`dev`/`aw-coding` 宣告式貢獻）與 NFR-02
- **靈魂拷問與防護解法**：
  1. 若 `aw.batch` 主計畫在 `aw.batch-plan` 過關後忘記 `insert aw.sub-plan` 就直接推 `aw.batch-review` 怎麼辦？→ `gate_batch_review` 直接掃描 `ctx.plan_dir / "plan.md"`（或 `ctx.ledger`）驗證至少存在 1 個已通過之 `aw.sub-plan` 節點，否則退件 `IN_PROGRESS`。
  2. 若 `dev` 模組新增 `assets/skills/manual-yscb-dev/SKILL.md` 但 `dev/manifest.json` 或打包清冊未涵蓋怎麼辦？→ 實作前核對 `dev/manifest.json` 與 `dev check dev --strict` 打包契約並於 `dev` 測試中驗證編譯產出。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/_meta/sub_module_design/`（living-spec） | N/A / Check | 執行 `verify_repo_meta.py` 驗證 living-spec parity 零偏差 |
| **技能資產** | `core_v2/yscb/source/{agents-workflow,dev,ast,knowledge-db,agents-workflow-coding}/assets/**` | Modify / New | 落實 `DR-01`～`DR-07` 所有工作流手冊、模板與路由片段 |
| **微觀註解** | `agents_workflow/gates.py` 公開函式 Docstrings | Modify | 補齊 `gate_batch_plan`、`gate_batch_review` 契約說明 |
| **發布日誌** | 1.x 根目錄 `CHANGELOG.md` | N/A | 嚴守零觸碰 1.x 主線鐵律 |

- **決策定稿**：**[P04:DR-01]** 全部改動 100% 收斂於 `core_v2/yscb/source/` 五個模組與 `sub_18` 計畫目錄，零觸碰 1.x 主線與 `.vscode/settings.json`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `agents-workflow` 底座變更（`aw.batch` 工作流、`run_prepare_batch_plan` / `run_check_batch_plan` / `run_check_batch_review`、`workflow-batch` 技能、3 份模板、2 份指南、`AGENTS_SKILL_ROUTING` 加回 `/manual-yscb-cli`、`auto/SKILL.md` §2.4 & §3、`workflow-research/SKILL.md`）
- [x] **TASK-02**：實作 `dev` 模組 `manual-yscb-dev` 技能與 `contributes/agents-workflow.json` 註冊
- [x] **TASK-03**：實作 `knowledge-db` 與 `agents-workflow-coding` 變更（搜尋漏斗接縫、`P07_walkthrough.tmpl.md`、`code_research_guides.md`、`test-optimizer`/`code-optimizer` 對接 `aw.batch` 與防嵌套）
- [x] **TASK-04**：於 `agents-workflow`、`agents-workflow-coding`、`dev` 與 `knowledge-db` 既有子系統測試檔歸戶補齊正負向單元與 E2E 測試，於隔離 Linux ext4 環境跑通 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile` 與受影響模組全量測試
- [x] **TASK-DOC**：核驗 `builtins_plan_hooks.py` Docstrings、編譯產出 0 warnings 與 Pre-UX 盲審通過（`REVIEW_STATUS: PASSED`）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | Core 2.0 `agents-workflow` 內建步階 Hook 原生集中於 `builtins_plan_hooks.py` + `module_entry.py` + `plan_engine.py`，改依原生路徑實作 `run_prepare_batch_plan` / `run_check_batch_plan` / `run_check_batch_review` 而非新建 `gates.py`。 | 已於 `P05` 紀錄，100% 相容原生契約 |
| TASK-03 | Minor | `manual-ast`（`SKILL.md` 與路由表）歸屬 `agents-workflow-coding` 而非 `source/ast`，故所有 `manual-ast` 變更落於 `agents-workflow-coding`、`source/ast` 零異動；並補齊 `test_aw_coding_gates_and_e2e.py` 本地 `_PlanCheckOut` 鏡像遺漏之 `passed_notes` 欄位。 | 已於 `P05` 紀錄並由全量 E2E 驗證通過 |
