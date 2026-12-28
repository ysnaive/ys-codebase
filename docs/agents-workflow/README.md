---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/manifest.json"
  - "yscb/source/agents-workflow/module_entry.py"
  - "yscb/source/agents-workflow/sdk.py"
  - "yscb/source/agents-workflow/contributes/agents-workflow.json"
  - "yscb/source/agents-workflow/contributes/core.json"
  - "yscb/source/agents-workflow/contributes/vscode-support.json"
  - "yscb/source/agents-workflow-coding/manifest.json"
  - "yscb/source/agents-workflow-coding/module_entry.py"
  - "yscb/source/agents-workflow-coding/sdk.py"
  - "yscb/source/agents-workflow-coding/contributes/agents-workflow.json"
  - "yscb/source/agents-workflow-coding/contributes/knowledge-db.json"
related_docs:
  - "../_project/OVERVIEW.md"
  - "./spec.md"
  - "./coding_pack_spec.md"
  - "./compiler.md"
  - "./plan_engine.md"
  - "./coding_pack.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-28"
---

# `agents-workflow` 2.0 與 `agents-workflow-coding` 總覽

`agents-workflow`（短別名 `aw`）與 `agents-workflow-coding` 共同構成 YS-Codebase 2.0 的雙套件 AI Agent 工作流體系：前者為零領域偏見之純標準庫微內核，提供**雙階段巨集編譯與三層多宿主物化**及 **Axiom-0 計畫狀態機與儲備排程引擎**；後者為建構其上之純 SDK 軟體工程領域能力包，提供正式研發、高頻迭代、效能優化閉環與 7 類軟體文檔治理。

> [!NOTE]
> 本目錄同時涵蓋 `agents-workflow` 與 `agents-workflow-coding` 雙套件之完整知識庫文檔。摩擦審計與評測模組（`agents-workflow-session-audit`）在 2.0 明確歸入長期路線圖儲備，不納入主線雙套件職責（見 [DESIGN_NOTES.md](./DESIGN_NOTES.md) `DN-02`）。

## 1. 雙套件邊界與依賴拓撲

```mermaid
flowchart TD
    Core["core >= 2.0.0.0 (VFS / Config / Locale / Contributes / DAG)"]
    Ast["ast >= 2.0.0.0 (L0 唯讀 Markdown 區段解析)"]
    Dev["dev >= 2.0.0.0 (optional: check_validators)"]
    Vsc["vscode-support >= 2.0.0.0 (optional: views / diagnostics)"]
    AW["agents-workflow (別名 aw)\n零領域偏見微內核：編譯發布 + Plan DAG"]
    KDB["knowledge-db\n文檔治理引擎 (kdb.docs:// + standards-docs)"]
    AWC["agents-workflow-coding\n純 SDK 軟體工程能力包 (無頂層 CLI)"]

    AW --> Core
    AW --> Ast
    AW -. optional .-> Dev
    AW -. optional .-> Vsc
    KDB --> Core
    KDB --> Ast
    KDB -. optional wires / skills .-> AW
    AWC --> Core
    AWC --> AW
    AWC --> Ast
    AWC --> KDB
```

| 維度 | `agents-workflow`（通用微內核） | `agents-workflow-coding`（軟體工程能力包） |
| :--- | :--- | :--- |
| **相依邊界** | 必選 `core`、`ast`；選配 `dev`、`vscode-support`；**零依賴 `knowledge-db`** | 必選 `core`、`agents-workflow`、`ast`、**`knowledge-db`**；純 SDK 零內部匯入 |
| **CLI 入口** | `python yscb.py aw ...`（編譯發布、目標、計畫、儲備、工作流檢視） | 無獨立頂層 CLI（全數掛載為 `steps`、`workflows`、`gates`、`checkers` 與技能） |
| **組態契約** | `AwConfig`（多宿主目標、語系、前後綴、入口投影、`cli_prefix`、路徑映射） | `AwCodingConfig`（`subagents: "auto"\|"manual"\|"off"`、`testing: "on"\|"off"`） |
| **語意 URI** | `aw.standard://`、`aw.template://`、`aw.plans://`、`aw.archived://`、`aw.roadmap://` | 復用 `aw.*` 與 `kdb.docs://`（無自訂 URI Scheme） |
| **核心資產** | 10 擴充點、12 自貢獻巨集、15 基座插槽、4 內建宿主、5 規範、10 模板、17 技能、11 步階、2 工作流 | 3 工作流、11 純 SDK 門禁、1 規範、13 模板、7 技能、14 專案插槽、7 類 `coding.*` 與 `check_coding_docs` |

## 2. 7 類文檔導航地圖

| 文檔 | `doc_type` | 讀者視角與涵蓋主題 |
| :--- | :--- | :--- |
| **[spec.md](./spec.md)** | `coding.spec` | `agents-workflow` 下游使用端規格書 SSOT（編譯與多宿主投影契約、巨集求值與報錯預期、Axiom-0 狀態機與裁決語意、`--auto`、內建流與儲備引擎） |
| **[coding_pack_spec.md](./coding_pack_spec.md)** | `coding.spec` | `agents-workflow-coding` 下游使用端規格書 SSOT（`subagents` 三態與 `testing` 雙態可觀測行為、3 條研發流、11 支門禁裁決、合併載體與 `coding.missing_spec` 規則） |
| **[compiler.md](./compiler.md)** | `coding.design` | 雙階段無狀態巨集編譯器、AST 區段快取、兩階段 Frontmatter 與不動點裁剪、多宿主並聯與三層差量物化內部設計 |
| **[plan_engine.md](./plan_engine.md)** | `coding.design` | Axiom-0 帳本解析、DAG 展平、防偽重驗與貪婪推進迴圈、三鉤子派發與 `markdown_verifier` 內部設計 |
| **[coding_pack.md](./coding_pack.md)** | `coding.design` | 純 SDK 隔離、雙模載體定位、11 支門禁內部實作機制與 `check_coding_docs` 檢測器設計 |
| **[reference.md](./reference.md)** | `coding.reference` | 精確查表手冊：CLI 指令矩陣、`AwConfig`/`AwCodingConfig`、10 擴充點、10 巨集、15+14 插槽、11 門禁與公開 SDK 契約 |
| **[DESIGN_NOTES.md](./DESIGN_NOTES.md)** | `coding.adr` | 架構決策紀錄與不可打破之防坑不變量（`DN-01`–`DN-08`） |

> 專案全域模組拓撲請參閱 [專案全域總覽](../_project/OVERVIEW.md)。
