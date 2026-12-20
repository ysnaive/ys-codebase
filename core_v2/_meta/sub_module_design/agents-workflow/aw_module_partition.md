# `agents-workflow` 2.0 家族三模組職責與資產切分總表 (`aw_module_partition.md`)

> **涵蓋模組**：`agents-workflow`（通用微內核）、`agents-workflow-coding`（軟體研發能力包）、`agents-workflow-session-audit`（摩擦審計與迭代評測包）
> **配套規格**：`aw_plan_mechanism.md`、`aw_plan_scenarios.md`、`aw_packaging_mechanism.md`、`aw_packaging_scenarios.md`
> **狀態**：`v1.2 定案版 — 純職責與資產歸屬切分總表`

## 1. 執行期引擎、CLI 指令面與組態／底座貢獻切分表

| 維度項目 | `agents-workflow`（通用微內核） | `agents-workflow-coding`（軟體研發能力包） | `agents-workflow-session-audit`（摩擦審計與迭代評測包） |
| :--- | :--- | :--- | :--- |
| **Python 核心引擎** | Plan DAG 狀態機與 `changelog.md` 帳本引擎、雙階段 `aw-markdown` 巨集編譯器（含 8 顆基礎巨集 `@task`）、三層物化發布器、通用鷹架與檢核輔助（`scaffold_outputs` / `check_outputs` / `gates_lib`）及內部私有原位位元組替換器（`_byte_patch`） | 軟體工程 `P01~P07`（相容分檔與 `PXX-05_auto` 合併檔）及 `FP01~FP03` 門禁檢核 `@task` 實作 | `Core 2.0 FlightLog`（`cache://logs/`）與對話軌跡摩擦訊號提取引擎、技能迭代 A/B 評測統計引擎 |
| **CLI 指令面** | `plan`、`todo`、`roadmap`、`queue`、`workflow`、`compile`、`release`、`target`、`list`（原 1.x `init` 由 `target` + `release` 取代） | 無獨立頂層 CLI（全數掛載為 Plan 節點與門禁 `@task`） | `session-trace`（及迭代評測統計子命令） |
| **`Config` Schema** | `AwConfig`（`release_targets`、`language`、`skill_prefix`、`skill_postfix`、`enable_entry_projection`、`paths`） | `AwCodingConfig`（`subagents: off \| manual \| auto` 等研發流程參數） | `AwSessionAuditConfig`（摩擦門檻、宿主軌跡來源等審計評測參數） |
| **`Contributes` 契約** | 定義公開擴充點（`actions`、`composites`、`skills`、`standards`、`templates`、`tokens`、`inserts`、`macros`、`targets`）；向 `core` 貢獻 `workflow.*` / `standard` / `template` URI 與 `locales`；向 `ast` 貢獻 `aw-markdown` | 向 `agents-workflow` 貢獻研發節點、複合流程、規範、模板、技能與 `development-sop` 附屬檔案 | 向 `agents-workflow` 貢獻 `session-audit` 技能、路由列，以及掛載至 `skill-optimizer` / `skill-creator` 之進階迭代評測附屬檔案 |

## 2. Plan 工作流節點（`actions` / `composites`）切分表

| 節點類型 | `agents-workflow` | `agents-workflow-coding` | `agents-workflow-session-audit` |
| :--- | :--- | :--- | :--- |
| **功能節點 (`actions`)** | `aw.discuss`、`aw.research`、`aw.handoff`、`aw.revision`、`aw.todo` | `code.P01`、`code.P02`、`code.P03`、`code.P04`、`code.P05`、`code.P06`、`code.P07`、`code.FP01`、`code.FP02`、`code.FP03` | 無強制主幹節點（選配提供獨立評測／審計節點） |
| **複合流程 (`composites`)** | 無預設業務複合流程 | `code.full`、`code.fast` | 無 |

## 3. 中央工程規範（`Standards`）與計畫模板（`Templates`）切分表

| 資產類別 | `agents-workflow` | `agents-workflow-coding` | `agents-workflow-session-audit` |
| :--- | :--- | :--- | :--- |
| **`Standards`（共 6 份）** | `AgentsStandards.md`、`SubagentStandards.md`、`BlindSubagentStandards.md`、`SkillDesignStandards.md`、`YscbSkillDesignToolStandards.md` | `CodeQualityStandards.md` | 無（或選配評測基準規範） |
| **`Templates`（v1 共 18 份；`umbrella_overview.md` 退役）** | `changelog.tmpl.md`、`discuss.tmpl.md`（原 `P00_discuss`）、`research.tmpl.md`（原 `RXX_research_report`）、`handoff.tmpl.md`、`revision_log.tmpl.md`、`roadmap.tmpl.md`、`todo.tmpl.md`、標頭片段 `header.md` | `P01_requirements_spec.tmpl.md`、`P02_architecture_plan.tmpl.md`、`P03_api_spec.tmpl.md`、`P04_implementation_plan.tmpl.md`、`P05_task.tmpl.md`、`P06_test_plan.tmpl.md`、`P07_walkthrough.tmpl.md`、`PXX-05_auto.tmpl.md`、`fast_track_plan.tmpl.md` | 無（或選配 `session_audit.tmpl.md`） |

## 4. Agent 技能（`Skills` 主體與跨模組掛載伴隨檔）切分表

| 功能分組 | `agents-workflow`（共 15 顆基礎技能） | `agents-workflow-coding`（4 顆獨立技能 + 跨模組掛載） | `agents-workflow-session-audit`（1 顆獨立技能 + 跨模組掛載） |
| :--- | :--- | :--- | :--- |
| **計畫生命週期與通用協作** | `development-sop`（主體 `SKILL.md` ＋ `references/phase_00_discuss.md`、`revision_plan.md`、`umbrella_plan.md`）、`new-plan`、`discuss`、`research`、`pause`、`continue`、`roadmap`、`todo`、`blind-subagent` | 跨模組掛載至 `development-sop`：`references/phase_01_requirements.md` ～ `phase_07_walkthrough.md`、`fast_track_plan.md`；獨立技能：`auto` | 無 |
| **工程品質、測試與文檔** | 無 | `testing-sop`（含 `references/test_suite_audit_and_purification.md`）、`code-optimizer`（含 `references/diagnostic-matrix.md`、`exploration-and-delegation.md`、`refactoring-playbook.md`）、`documentation`（含 `references/author_guide_and_checklist.md`） | 無 |
| **環境上手與 CLI 導航** | `context-init`、`yscb-cli-guide`、`how-to-yscb`、`how-to-config-yscb` | 無（透過 `inserts` 注入模組速查片段） | 無（透過 `inserts` 注入模組速查片段） |
| **技能建置、調優與摩擦審計** | `skill-creator`（主體 `SKILL.md` ＋ `references/extension-guide.md`）、`skill-optimizer`（主體 `SKILL.md` ＋ 基礎靜態審查與重構 `references/audit-rubric.md`、`refactoring-patterns.md`） | 無 | 獨立技能：`session-audit`；跨模組掛載至 `skill-optimizer`（及 `skill-creator` 插槽）：`references/ab-eval-guide.md` 與完整摩擦數據驅動迭代評測體系 |

## 5. Stage 1 命名擴充插槽（`Tokens`，v1 共 23 個）歸屬切分表

| 插槽作用域 | `agents-workflow`（13 個） | `agents-workflow-coding`（9 個） | `agents-workflow-session-audit`（1 個） |
| :--- | :--- | :--- | :--- |
| **全域憲法與模板標頭** | `PROJECT_ROLE_AND_BOUNDARIES`、`AGENTS_SKILL_ROUTING`、`AGENTS_STANDARDS`、`PHASEXX_HEADER` | 無 | 無 |
| **通用流程、上手與基礎技能工具** | `WORKFLOW_SOP_STANDARDS`、`WORKFLOW_CONTEXTINIT`、`AGENTS_CLI_GUIDE`、`RESEARCH_AGENTS_GUIDE`、`PHASE00_AGENTS_GUIDE`、`HOW_TO_CONFIG_MODULES`、`HOW_TO_YSCB_MODULES`、`SKILL_CREATOR_STANDARDS`、`SKILL_OPTIMIZER_STANDARDS` | 無 | 無 |
| **領域專屬階段、品管與摩擦審計** | 無 | `PHASE01_AGENTS_GUIDE` ～ `PHASE07_AGENTS_GUIDE`（共 7 個）、`TESTING_SOP_STANDARDS`、`CODE_OPTIMIZER_STANDARDS` | `SESSION_AUDIT_STANDARDS` |
