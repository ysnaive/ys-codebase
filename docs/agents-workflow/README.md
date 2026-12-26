---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/manifest.json"
  - "yscb/source/agents-workflow/module_entry.py"
  - "yscb/source/agents-workflow/sdk.py"
  - "yscb/source/agents-workflow/contributes/agents-workflow.json"
  - "yscb/source/agents-workflow/contributes/core.json"
  - "yscb/source/agents-workflow-coding/manifest.json"
  - "yscb/source/agents-workflow-coding/module_entry.py"
  - "yscb/source/agents-workflow-coding/sdk.py"
  - "yscb/source/agents-workflow-coding/contributes/agents-workflow.json"
related_docs:
  - "../_project/OVERVIEW.md"
  - "./compiler.md"
  - "./plan_engine.md"
  - "./coding_pack.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-26"
---

# `agents-workflow` 2.0 與 `agents-workflow-coding` 架構總覽

`agents-workflow`（短別名 `aw`）與 `agents-workflow-coding` 構成 YS-Codebase 2.0 的雙套件 AI Agent 工作流體系：前者為零領域偏見之純標準庫微內核，負責**雙階段巨集編譯與三層多宿主物化**及 **Axiom-0 計畫狀態機與門禁引擎**；後者為建構其上之純 SDK 軟體工程領域能力包，提供正式研發、高頻迭代與效能閉環工作流。

> [!NOTE]
> 摩擦審計與評測模組（`agents-workflow-session-audit`）在 2.0 尚未納入主線實作，已明確歸入長期路線圖儲備；當前 2.0 雙套件不承擔對話軌跡遙測職責（詳見 [DESIGN_NOTES.md](./DESIGN_NOTES.md) `DN-02`）。

## 1. 雙套件邊界與依賴拓撲

```mermaid
flowchart TD
    Core["core >= 2.0.0.0 (VFS / ConfigStore / LocaleCatalog / Contributes / DAG)"]
    Ast["ast >= 2.0.0.0 (L0 唯讀 Markdown 區段解析)"]
    Dev["dev >= 2.0.0.0 (optional: check_validators)"]
    AW["agents-workflow (短別名 aw)\n通用微內核：編譯發布 + Plan DAG 引擎"]
    AWC["agents-workflow-coding\n純 SDK 軟體研發能力包（無頂層 CLI）"]
    KDB["knowledge-db\n文檔治理引擎（kdb.docs:// + standards-docs + kdb.sync-docs）"]

    AW --> Core
    AW --> Ast
    AW -. optional .-> Dev
    KDB --> Core
    KDB --> Ast
    KDB -. optional wires / skills .-> AW
    AWC --> Core
    AWC --> AW
    AWC --> Ast
    AWC --> KDB
```

| 維度 | `agents-workflow`（通用微內核） | `agents-workflow-coding`（軟體研發能力包） |
| :--- | :--- | :--- |
| **定位與依賴** | Tier 0 純標準庫微內核（`core` + `ast`，選配 `dev`，零依賴 `knowledge-db`） | Tier 0 純 SDK 能力包（`core` + `agents-workflow` + `ast` + `knowledge-db`，不匯入 `agents_workflow.*`） |
| **CLI 指令面** | `aw compile/release/target/list/plan/roadmap/todo/queue/workflow` | 無獨立頂層 CLI（全數掛載為 `steps` / `workflows` / `gates` / `checkers` `@task` 與技能） |
| **組態契約** | `AwConfig`（`release_targets`、`language`、`skill_prefix`、`skill_postfix`、`enable_entry_projection`、`cli_prefix`、`paths`） | `AwCodingConfig`（`subagents: "off"\|"manual"\|"auto"`、`testing: "on"\|"off"`） |
| **公開擴充點** | 定義 10 個擴充點：打包層 7 個（`skills`、`standards`、`templates`、`tokens`、`inserts`、`macros`、`targets`）與計畫層 3 個（`steps`、`workflows`、`wires`） | 向 `agents-workflow` 貢獻 3 條工作流、11 支純 SDK 門禁、1 份規範、13 份模板、7 顆技能、14 個專案插槽與 10 筆基座注入；向 `knowledge-db` 貢獻 7 類 `coding.*` 與 `check_coding_docs` |
| **內建資產規模** | 10 顆自貢獻巨集、15 個基座插槽、4 個內建宿主目標、5 份規範、10 份模板、17 顆通用技能、11 顆步階、2 條工作流（`aw.research`、`aw.batch`） | 3 條工作流（`code.full`、`code.iterate`、`code.perf-loop`）、11 顆步階與門禁（`gate_p01`–`gate_p07`、`gate_iterate_dev`、`gate_perf_*`）＋ 1 支文檔檢測器（`check_coding_docs`） |

## 2. 原生 URI 掛載與納管空間（`contributes/core.json`）

- **靜態單例 URI（跨模組 VFS 唯讀直通）**：`aw.standard://` $\to$ `storage.local://@/published/standards`、`aw.template://` $\to$ `storage.local://@/published/templates`。
- **組態綁定 URI（對應 `AwPathsConfig`）**：`aw.plans://`（預設 `project://plans`）、`aw.archived://`（`project://plans/archived`）、`aw.roadmap://`（`project://plans/roadmap`）。（系統知識庫 `kdb.docs://` 與 `/docs` 空間由 `knowledge-db` 獨立擁有。）
- **納管空間**：靜態註冊 `agents-workflow/plans`（同時納入 `ast` 與 `knowledge-db` 索引）；發布期動態同步 `agents-workflow/readonly`（保護 Tier 2/3 與已封存計畫）與 `agents-workflow/gitignore`（僅逐個忽略受管技能子目錄與 `entry_copy`）。

## 3. 核心 CLI 門面與安全分級速查

| 指令族群 (`python yscb.py aw ...`) | 安全分級 | 職責摘要 |
| :--- | :---: | :--- |
| `compile [--target]`、`release [--force] [--dry-run]`、`list [category]` | `SAFE` | 純記憶體編譯乾跑、三層差量物化發布（持 `agents-workflow:release` 鎖）與聚合資產檢視 |
| `target list` / `target add\|remove\|set [--project]` | `SAFE` / `CONDITIONAL` | 檢視或更新活躍投影宿主（預設寫入 `config.local.json`，`--project` 寫入團隊層）並觸發差量物化 |
| `plan status\|current\|set-active\|new\|add\|insert\|check\|resume\|search` | `SAFE` | Axiom-0 計畫看板、本機焦點切換、步階插點、防偽重驗與貪婪推進、交接消費與歷史檢索 |
| `plan archive <selector>` | `CONDITIONAL` | 終局驗證頂層計畫與全體 `sub_XX` 皆為 `CLOSED` 且通過防偽重驗後搬入 `aw.archived://` |
| `plan override (--skip\|--truncate) -m "<理由>"` | `GATED` | 人工強制豁免單步（`[-]`）或截斷後續未執行步階（強制附帶理由與 `--approve=<token>`） |
| `roadmap list\|promote`、`todo add\|list\|promote`、`queue list\|add\|insert\|pop\|remove`、`workflow list\|show` | `SAFE` | 路線圖提案晉升、單調 `TODO-XX` 待辦、零足跡選配佇列與工作流拓撲預覽 |

## 4. 專題手冊導航

- **[專案全域總覽](../_project/OVERVIEW.md)**：YS-Codebase 2.0 全域模組地圖與基礎概念。
- **[編譯與多宿主發布手冊 (`compiler.md`)](./compiler.md)**：雙層無狀態編譯模型、Stage 1/2 管線、10 顆巨集、15 個基座插槽、4 宿主投影與 `aw compile`/`release` 機制。
- **[計畫狀態機與儲備引擎 (`plan_engine.md`)](./plan_engine.md)**：Axiom-0 `plan.md` 單一前沿狀態機、防偽重驗、三鉤子契約、`--auto` 透傳、`aw.sub-plan`/`aw.batch`/`aw.research`/`aw.handoff`、`Recent closed` 指標與 `roadmap`/`todo`/`queue`。
- **[軟體研發能力包手冊 (`coding_pack.md`)](./coding_pack.md)**：`agents-workflow-coding` 雙開關（`testing`/`subagents`）、`code.full`/`code.iterate`/`code.perf-loop`、11 支門禁與 `P{XX}-{YY}_auto.md` 合併載體規則。
- **[設計備忘與防坑不變量 (`DESIGN_NOTES.md`)](./DESIGN_NOTES.md)**：雙層隔離紅線、`session-audit` 邊界、防偽退回與 `plan override` 取捨、`AGENTS_SKILL_ROUTING` 表格列拼接紀律等關鍵不變量（`DN-01`–`DN-07`）。
