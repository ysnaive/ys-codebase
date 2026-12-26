---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/agents-workflow-coding/manifest.json"
  - "yscb/source/agents-workflow-coding/module_entry.py"
  - "yscb/source/agents-workflow-coding/sdk.py"
  - "yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py"
  - "yscb/source/agents-workflow-coding/agents_workflow_coding/doc_checkers.py"
  - "yscb/source/agents-workflow-coding/contributes/agents-workflow.json"
  - "yscb/source/agents-workflow-coding/contributes/knowledge-db.json"
related_docs:
  - "./README.md"
  - "./compiler.md"
  - "./plan_engine.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-26"
---

# 軟體工程能力包：`agents-workflow-coding` (`coding_pack`)

`agents-workflow-coding` 是建構於 `agents-workflow` 2.0 微內核與 `knowledge-db` 2.0 之上（必選相依 `knowledge-db >= 2.0.0.0`）的軟體研發領域擴充包。本模組**無獨立頂層 CLI**，且嚴格恪守純 SDK 跨模組隔離（僅匯入 `yscb.agents_workflow.sdk` 與 `yscb.knowledge_db.sdk`），透過 `contributes/agents-workflow.json` 向基座注入 3 條工作流、11 支純唯讀門禁 `@task`、1 份中央規範、13 份模板、7 顆技能、跨模組 `references/` 掛載、14 個專案插槽與 10 筆基座注入；並透過 `contributes/knowledge-db.json` 註冊 7 類典範 `coding.*` 文檔分類與 `check_coding_docs` 伴生規格檢測器。

## 1. 組態雙開關（`AwCodingConfig`）與條件編譯／門禁連動

`AwCodingConfig` 定義兩個可於團隊層（`config.project.json`）與個人層（`config.local.json`）覆寫之開關：

| 組態鍵 | 合法值與預設 | 編譯期（`@{if}`）影響 | 執行期門禁（`gates.py`）影響 |
| :--- | :---: | :--- | :--- |
| **`subagents`** | `"off" \| "manual" \| "auto"`<br>（預設 `"auto"`） | 控制研發 SOP、審計手冊與 `workflow-code-perf-loop`（`wave-subagent` / 按需委派 / `wave-inline`）之子代理委派條文及 `exploration-and-delegation.md` 編譯取捨（基座 `/blind-subagent` 恆常可用）。 | 無直接阻斷影響（僅引導執行編排模式）。 |
| **`testing`** | `"on" \| "off"`<br>（預設 `"on"`） | 設為 `"off"` 時自動裁剪 `standards-testing`、`test-audit`、`workflow-code-perf-loop` 等自動化測試依賴技能，並將 `aw.revision` / `code.full` 指引切換為建置／靜態與手測模式。 | `gate_p04` 略過 `P01 <-> P06` 追溯；`gate_p06` 略過 `FT/ET/RT` 編號、`§2` 自動化實測日誌與追溯但**保留 §3 開發者簽核**；`gate_perf_preflight` 硬阻斷回傳 `FAIL [TESTING_DISABLED]`。 |

## 2. 三大軟體研發工作流拓撲與跨模組協同

```mermaid
flowchart TD
    subgraph Full["code.full (標準正式研發)"]
        P01["code.p01 (需求)"] --> P02["code.p02 (架構)"]
        P02 --> P03["code.p03 (介面)"]
        P03 --> P04["code.p04 (實作規劃)"]
        P04 --> P05["code.p05 (實作任務)"]
        P05 --> P06["code.p06 (測試驗收)"]
        P06 -. "wires (安裝 knowledge-db 時)" .-> KDB1["kdb.sync-docs"]
        KDB1 -.-> P07["code.p07 (結案總結)"]
        P06 --> P07
    end

    subgraph Iter["code.iterate (特別授權高頻短循環)"]
        IDev["code.iterate-dev (revision_log.md)"] --> IP06["code.p06 (對帳 REV-XX)"]
        IP06 -. "wires (安裝 knowledge-db 時)" .-> KDB2["kdb.sync-docs"]
        KDB2 -.-> IP07["code.p07 (結案總結)"]
        IP06 --> IP07
    end

    subgraph Perf["code.perf-loop (不變性效能優化閉環，限 testing=on)"]
        PF1["code.perf-preflight (perf_charter.md)"] --> PF2["code.perf-run (experiment_log.md + deferred_audit.md)"]
        PF2 --> PF3["code.perf-review (perf_summary.md)"]
    end
```

- **尺度選型分界**：百行內零公開 API 變更走基座 `aw.revision`（由 `WORKFLOW_REVISION_GUIDES` 注入四門禁紅線）；經開發者顯式授權跳過前置規格進行多輪短循環走 `code.iterate`；外部語意、Public API 與測試三不變下做可量化效能實驗走 `code.perf-loop`；中大型正式研發或公開 API／跨模組重構走 `code.full`。
- **軟體調研分工**：本包不另立獨立調研工作流，而是透過 `RESEARCH_DOMAIN_GUIDES` 插槽向基座 3 步 `aw.research` 注入 `manual-ast` 源碼取證與 `ast impact`/`refs` 反向核實規範；存量源碼與測試體檢則由獨立技能 `/code-audit` 與 `/test-audit` 承接。

## 3. 雙模載體定位與 `P{XX}-{YY}_auto.md` 區段合併規則

`code.p01`–`code.p05` 共用純唯讀載體解析器 `_resolve_phase_carrier(ctx, plan_dir, phase_num)`，天然支援**分步獨立檔**與 **`/auto` 連續合併檔**混用：

- **合法載體匹配**：單一階段 `N`（`1..5`）同時掃描獨立檔 `^P0{N}_.+\.md$`（排除 `_auto.md`）與一般化區段合併檔 `^P(\d{2})-(\d{2})_auto\.md$`（強制 `01 <= XX < YY <= 05` 且 `XX <= N <= YY`；反轉或越界檔名直接回報 `FAIL [INVALID_CARRIER]`）。
- **防裂腦裁決**：命中 0 檔回傳 `NOT_STARTED`；命中 $\ge 2$ 檔（例如同時存在 `P02_architecture_plan.md` 與 `P01-05_auto.md`）回傳 `FAIL [CONFLICT]`；命中唯一合併檔時，自動將 `AW_VERIFY_MARKDOWN_REF` 切換至 `aw.template://PXX-YY_auto.tmpl.md` 並以 `section_heading_prefix="{N}."` 精準切檢單一 H2 子樹。
- **與 `--auto` 旗標協同**：`code.p01`–`code.p04` 於 `StepSpec` 宣告 `auto_outputs`（`P0{N}-05_auto.md` + `aw.template://PXX-YY_auto.tmpl.md`）與 `auto_refs`（`auto` + `standards-testing` + `skill://auto/references/code_auto_fastpath.md`），帶 `--auto` 時自動切換輸出指引。

## 4. 11 支純 SDK 門禁 `@task` 檢核矩陣（`gates.py`）

| 門禁 `@task` | 對應步階與載體 | 核驗規則與停駐／阻斷判定 |
| :--- | :--- | :--- |
| **`gate_p01`** | `code.p01`<br>`P01_*.md` 或 `_auto.md` §1 | 須提取出至少 1 筆活躍 `FR-XX` / `EC-XX` / `NFR-XX` ID（剝除 code block、HTML 註解、刪除線與行內反引號）；缺漏回 `FAIL [ID_MATRIX]`。 |
| **`gate_p02`** | `code.p02`<br>`P02_*.md` 或 `_auto.md` §2 | 獨立分檔模式強制要求目錄同步存在 `P06_test_plan.md` 草案（缺檔回 `FAIL [COMPANION]`，過關回報雙檔）；`_auto.md` 合併模式免預建空白 `P06`。 |
| **`gate_p03`** | `code.p03`<br>`P03_*.md` 或 `_auto.md` §3 | 透過 `AW_VERIFY_MARKDOWN_REF` 驗證公開介面與例外契約模板結構與零佔位符。 |
| **`gate_p04`** | `code.p04`<br>`P04_*.md` 或 `_auto.md` §4 | 獨立分檔模式強制存在 `P06_test_plan.md` 並於 `testing="on"` 下左移核對 `P01 <-> P06` 需求 ID 差集（缺項回 `FAIL [TRACEABILITY]`）；未勾選核對項回 `IN_PROGRESS`。 |
| **`gate_p05`** | `code.p05`<br>`P05_*.md` 或 `_auto.md` §5 | 任務清單尚有 `- [ ]` 回 `IN_PROGRESS`；全數勾選後檢核偏差表凡含 `Major`/`Critical` 列必須明文標註 `已回寫`，缺漏回 `FAIL [BACKPROP]`。 |
| **`gate_p06`** | `code.p06`<br>`P06_test_plan.md` | `testing="on"` 時強制：① 至少 1 筆 `FT-XX`/`ET-XX`/`RT-XX` 案例；② §2 實測表／日誌具 `Passed`/`PASS`/`通過` 且零 `Pending`/`Failed`/`Error`；③ 1:1 追溯對帳（帳本無 `code.p01` 且含 `code.iterate-dev` 時自動改對帳 `revision_log.md` 之 `REV-XX`，否則對帳 `P01` 需求 ID）。§1/§2 有未勾選回 `FAIL`；§3 未勾選停駐 `IN_PROGRESS [WAITING_APPROVAL]`；§3 已勾選行須明示 `[測試通過]` 或 `[跳過/免測]` 始轉 `PASS`。 |
| **`gate_p07`** | `code.p07`<br>`P07_walkthrough.md` | 驗證完工總結與雙層文檔（`docs/` + Docstrings）交付檢核表全數 `- [x]`（未勾選回 `IN_PROGRESS`，不檢查根目錄 `CHANGELOG.md`）。 |
| **`gate_iterate_dev`** | `code.iterate-dev`<br>`revision_log.md` | §1 須含至少 1 節 `### [REV-XX]` 且不可有空白欄位（`EMPTY_FIELD`）；§2 結束確認未勾選時平穩停駐 `IN_PROGRESS [WAITING_APPROVAL]`，勾選後轉 `PASS` 交棒 `code.p06`。 |
| **`gate_perf_preflight`** | `code.perf-preflight`<br>`perf_charter.md` | 要求 `testing="on"`（否則 `FAIL [TESTING_DISABLED]`）；§1 須全數勾選且 $\ge 3$ 項前置自檢；§3 須至少勾選 1 項停機條件；§4 互斥簽核 `[授權啟動]` / `[自檢未過／中止]`（未勾選停駐 `WAITING_APPROVAL`，勾選中止回 `FAIL [PREFLIGHT_ABORTED]`）。 |
| **`gate_perf_run`** | `code.perf-run`<br>`experiment_log.md` + `deferred_audit.md` | 強制雙載體同時存在（缺任一檔回 `FAIL [COMPANION]`）；§0 基線非空、§1 至少 1 列 `KEEP`/`REVERT`/`Exit B`（或全數分流說明）；§3 停機原因仍為空／Pending／佔位符時回 `IN_PROGRESS` 保持迴圈開啟，填妥後轉 `PASS`。 |
| **`gate_perf_review`** | `code.perf-review`<br>`perf_summary.md` | 優先掃描宿主入口檔（`AGENTS.md`/`CLAUDE.md`/`GEMINI.md`）不得殘留 `YSCB_TEMP_LOOP_GOAL` 暫態錨點（殘留回 `FAIL [TEMP_GOAL_RESIDUAL]`）；§1 最終全量回歸實證非空且無未解決 `Pending`/`Failed`/`Error` 標記（正確辨識 `0 failed`）；§2 累計量化成果非空；§4 互斥簽核 `[驗收通過]` / `[退回重修]`（未勾選停駐 `WAITING_APPROVAL`，退回重修回 `FAIL [REVIEW_REJECTED]`）。 |

## 5. 資產清單、7 類 `coding.*` 文檔治理與 14 個專案插槽

- **中央規範與模板**：貢獻 `aw.standard://CodeQualityStandards.md` 及 13 份模板（`P01`–`P07`、`PXX-YY_auto`、`iterate_revision_log`、`perf_charter`、`perf_experiment_log`、`perf_deferred_audit`、`perf_summary`）。
- **7 類典範 `coding.*` 與 `check_coding_docs`（`contributes/knowledge-db.json`）**：向 `knowledge-db` 註冊 `coding.overview`、`coding.architecture`、`coding.spec`、`coding.design`、`coding.reference`、`coding.guide`、`coding.adr` 及 `coding.spec_companion` 檢測器（`agents-workflow-coding.check_coding_docs`，`lock=None`，不受 `testing="off"` 影響）：凡正式模組入口 `<docs_root>/<subpath>/README.md`（排除根目錄與 `_project/`，具 `coding.overview` + 非空 `source_paths`）缺漏同目錄或 `related_docs` 伴生之 `active`/`draft` `coding.spec` 時發出 `WARN`（`CUSTOM_RULE:coding.missing_spec`，`--strict` 升級 `ERROR`）。
- **7 顆自有技能與跨模組掛載**：
  - 自有技能：`manual-ast`（被動手冊）、`standards-testing`（被動測試規範）、`code-audit`（顯式存量代碼五維度審計）、`test-audit`（顯式存量測試六大病灶審計）、`workflow-code-full`、`workflow-code-iterate`、`workflow-code-perf-loop`。
  - 跨模組掛載：向基座 `plan` 掛載 12 份單階段／委派參考手冊、向 `auto` 掛載 `code_auto_fastpath.md`、向 `standards-docs` 掛載 `coding-docs.md`。
- **14 個專案特化擴充插槽（`tokens`）**：
  - 階段客製指引：`CODE_P01_GUIDES`、`CODE_P02_GUIDES`、`CODE_P03_GUIDES`、`CODE_P04_GUIDES`、`CODE_P05_GUIDES`、`CODE_P06_GUIDES`、`CODE_P07_GUIDES`、`CODE_ITERATE_GUIDES`、`CODE_PERF_LOOP_GUIDES`。
  - 工具與品質標準擴充：`MANUAL_AST_TOOLS`、`MANUAL_AST_GUIDES`、`STANDARDS_TESTING_GUIDES`、`CODE_AUDIT_STANDARDS`、`TEST_AUDIT_STANDARDS`。
