---
doc_type: "coding.spec"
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
  - "./spec.md"
  - "./coding_pack.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-28"
---

# `agents-workflow-coding` 下游使用端行為規格書 (`coding_pack_spec`)

本文件為 `agents-workflow-coding` 軟體工程能力包之**外部可觀測行為唯一真理（SSOT）**，定義雙組態開關（`subagents` / `testing`）、三條研發工作流、合併載體規則、11 支門禁裁決與 7 類 `coding.*` 文檔治理守門之預期行為。精確註冊表請查 [reference.md](./reference.md)。

## 1. 套件定位與啟用契約

- **無獨立頂層 CLI**：安裝 `agents-workflow-coding`（必選相依 `core`、`agents-workflow`、`ast`、`knowledge-db`）後不新增頂層 CLI 指令；所有能力透過 `python yscb.py aw release` 投影至宿主技能與規範，並由 `aw plan check` 與 `kdb docs check` 自動執行。
- **零侵入式專案擴充**：下游專案可透過 `config://agents-workflow/contribute.json` 填充本包宣告之 14 個專案插槽（如 `STANDARDS_TESTING_GUIDES`、`CODE_P01_GUIDES` 等），無須修改模組源碼。

## 2. 雙組態開關可觀測行為契約（`AwCodingConfig`）

### 2.1 `subagents` 三態開關（`"auto"` \| `"manual"` \| `"off"`，預設 `"auto"`）

本開關支援個人層覆寫（`config set agents-workflow-coding subagents <val> --local`），精準控制軟體研發技能與手冊中之子代理調度行為（基座顯式技能 `/blind-subagent` 恆常可用，不受本開關裁剪）：

| 模式 | 預期外部可觀測行為 |
| :--- | :--- |
| **`"auto"`**（預設） | `exploration-and-delegation.md` 完整物化；`code.full`（`P04`/`P05`/`P06`/`P07`）與 `code_auto_fastpath.md` 對跨模組或新功能主動啟用盲眼審查／正交實作拆派；`code.perf-loop` 預設提供 `wave-subagent` 多路盲眼探路與反方反詰；`code-audit` / `test-audit` 提供多軌盲審選項。 |
| **`"manual"`** | `exploration-and-delegation.md` 保留；各階段與 `code.perf-loop` 預設改由主代理內聯執行與自檢（`wave-inline`），僅於開發者顯式指定或呼叫 `/blind-subagent` 時才委派子代理。 |
| **`"off"`** | `plan/references/exploration-and-delegation.md` 與 `code-audit` 多軌委派區段由編譯器自動裁剪不落盤；`code_auto_fastpath.md` 與 `code.perf-loop` 完全切換為純主視窗內聯自檢與 `wave-inline` 流程，不再建議自動派發子代理。 |

### 2.2 `testing` 雙態開關（`"on"` \| `"off"`，預設 `"on"`）

本開關屬團隊層專案性質設定（`config.project.json`），反映專案是否具備自動化測試基礎設施：

- **`testing: "on"`（預設）**：全部 7 顆技能與 3 條工作流完整物化；`gate_p04` 強制 `P01 <-> P06` 左移追溯；`gate_p06` 強制 `FT/ET/RT` 案例、`§2` 全綠實測日誌與 1:1 追溯對帳；`code.perf-loop` 可正常啟動。
- **`testing: "off"`**：
  1. **技能與工作流自動裁剪**：`standards-testing`、`test-audit`、`workflow-code-perf-loop` 編譯後內容為空並自動不落盤；`PLAN_SELECTION_HINTS`、`HOW_TO_YSCB_MODULES`、`aw.revision` 與 `code_auto_fastpath.md` 同步切換為建置／靜態檢查與手測指引。
  2. **門禁精準降級但不豁免開發者簽核**：`gate_p04` 略過 `P01 <-> P06` 追溯；`gate_p06` 略過 `FT/ET/RT`、`§2` 自動化日誌與追溯，但**依然強制 `§3` 開發者 `[測試通過]` 或 `[跳過/免測]` 簽核**。
  3. **效能閉環硬阻斷**：嘗試檢核 `code.perf-preflight` 一律回傳 `FAIL [TESTING_DISABLED]`（無自動化回歸防護網禁止自治效能改碼）。
  4. **文檔治理不受影響**：`kdb.sync-docs` 跨模組織入與 `check_coding_docs` 檢測器在 `testing: "off"` 下**維持 100% 啟用**。

## 3. 三條研發工作流與存量審計邊界

- **`code.full`**（`code.p01` $\to$ `code.p07`，安裝 `knowledge-db` 時於 `code.p06` 與 `code.p07` 間自動織入 `kdb.sync-docs`）：適用於新功能、Public API 變更或跨模組重構；支援 `P01`–`P05` 獨立分檔或 `/auto` 合併載體。
- **`code.iterate`**（`code.iterate-dev` $\to$ `code.p06` $\to$ `[kdb.sync-docs]` $\to$ `code.p07`）：僅於開發者顯式授權跳過前置規格時啟用，以 `revision_log.md` 進行多輪短循環迭代，最終由 `code.p06` 自動改對帳 `REV-XX` 並經 `code.p07` 結案。
- **`code.perf-loop`**（`code.perf-preflight` $\to$ `code.perf-run` $\to$ `code.perf-review`，限 `testing="on"`）：嚴守外部業務行為、Public API 與既有測試斷言三不變；合規加速走 Exit A（`experiment_log.md`），觸及不變量紅線者零改碼走 Exit B（`deferred_audit.md`）。
- **純唯讀存量審計**：`/code-audit`（五維度 `D1`–`D5` 與 `S1`–`S6`）與 `/test-audit`（六病灶 `T-01`–`T-06` 與子系統 1:1 歸戶）均建立於 `aw.research` 之上，僅產出報告絕不修改生產或測試源碼。

## 4. `P{XX}-{YY}_auto.md` 合併載體與防裂腦契約

- `code.p01`–`code.p05` 支援獨立分檔（`P0N_*.md`）或連續區間合併檔（`P{XX}-{YY}_auto.md`，須滿足 `01 <= XX < YY <= 05`）。
- 凡區間反轉或越界（如 `P04-02_auto.md`、`P01-06_auto.md`）必須回報 `FAIL [INVALID_CARRIER]`；同一階段同時存在分檔與覆蓋該階段之合併檔必須回報 `FAIL [CONFLICT]`。
- `P06_test_plan.md` 與 `P07_walkthrough.md` **始終獨立落檔**，不併入 `_auto.md`。

## 5. 11 支門禁可觀測裁決規格

| 門禁 | 通過 (`PASS`) 必備條件 | 停駐 (`IN_PROGRESS`) 與阻斷 (`FAIL`) 判準 |
| :--- | :--- | :--- |
| **`gate_p01`** | 結構合規且含 $\ge 1$ 筆活躍 `FR-XX`/`EC-XX`/`NFR-XX` ID（排除程式碼區塊、註解、刪除線與行內碼）。 | 缺活躍需求 ID $\to$ `FAIL [ID_MATRIX]`。 |
| **`gate_p02`** | 獨立分檔須同步存在 `P06_test_plan.md` 草案；合併載體免預建 `P06`。 | 分檔缺 `P06` $\to$ `FAIL [COMPANION]`。 |
| **`gate_p03`** | 公開介面與例外契約模板結構完整、零佔位符。 | 結構或佔位符違規 $\to$ `FAIL`。 |
| **`gate_p04`** | `testing="on"` 下分檔需通過 `P01 <-> P06` 需求 ID 全覆蓋且核對項全勾選。 | 缺追溯 ID $\to$ `FAIL [TRACEABILITY]`；未勾選 $\to$ `IN_PROGRESS`。 |
| **`gate_p05`** | 任務清單全數 `[x]` 且偏差表所有 `Major`/`Critical` 列皆明標 `已回寫`。 | 未勾選 $\to$ `IN_PROGRESS`；漏回寫 $\to$ `FAIL [BACKPROP]`。 |
| **`gate_p06`** | `testing="on"` 須具 `FT`/`ET`/`RT`、§2 全通過零 `Pending`/`Failed`/`Error`、1:1 對帳 `P01`（或 `code.iterate` 之 `REV-XX`）；§3 勾選行明示 `[測試通過]` 或 `[跳過/免測]`。 | §1/§2 未勾選或漏對帳 $\to$ `FAIL`；§3 未勾選 $\to$ `IN_PROGRESS [WAITING_APPROVAL]`。 |
| **`gate_p07`** | 完工總結與雙層文檔核對表全數 `[x]`（不檢查根目錄 `CHANGELOG.md`）。 | 未勾選 $\to$ `IN_PROGRESS`。 |
| **`gate_iterate_dev`** | `revision_log.md`（經 `prepare_iterate_dev` 建立或自既有檔原地無痛升級補齊 `§0`/`§2`）§1 含 $\ge 1$ 節非空迭代自有 `### [REV-XX]`（自動排除帳本其他單筆 `#XX` 步階並忽略額外 H2 區段），且 §2 結束確認已勾選。 | 空欄位或僅含他步編號 $\to$ `FAIL`；§2 未勾選 $\to$ `IN_PROGRESS [WAITING_APPROVAL]`。 |
| **`gate_perf_preflight`** | `testing="on"`、§1 全勾且 $\ge 3$ 項自檢、§3 勾選 $\ge 1$ 項停機條件、§4 勾選 `[授權啟動]`。 | `testing="off"` $\to$ `FAIL [TESTING_DISABLED]`；未簽核 $\to$ `WAITING_APPROVAL`；勾中止 $\to$ `FAIL [PREFLIGHT_ABORTED]`。 |
| **`gate_perf_run`** | 雙檔 `experiment_log.md` + `deferred_audit.md` 均存在、§0 基線非空、§1 具實證列、§3 已填停機原因。 | 缺任一檔 $\to$ `FAIL [COMPANION]`；§3 仍空／Pending $\to$ `IN_PROGRESS`。 |
| **`gate_perf_review`** | 宿主入口檔零殘留 `<!-- === YSCB_TEMP_LOOP_GOAL` 暫態註解錨點（一般說明提及詞彙不誤報）、§1 最終全量回歸全綠（正確區分 `0 failed` 與非零失敗）、§2 量化成果非空、§4 勾選 `[驗收通過]`。 | 殘留暫態錨點 $\to$ `FAIL [TEMP_GOAL_RESIDUAL]`；未簽核 $\to$ `WAITING_APPROVAL`；勾退回 $\to$ `FAIL [REVIEW_REJECTED]`。 |

## 6. 7 類 `coding.*` 文檔分類與 `coding.missing_spec` 規則

本包向 `knowledge-db` 註冊 7 類典範文檔分類：`coding.overview`、`coding.architecture`、`coding.spec`、`coding.design`、`coding.reference`、`coding.guide`、`coding.adr`，並註冊 `coding.spec_companion` 檢測器（`agents-workflow-coding.check_coding_docs`）：

- **適用對象**：位於知識庫根目錄下之 `<Category>/README.md`（支援多層 `<Category>`，**排除**根目錄 `README.md` 與 `_project/` 子樹），且 Frontmatter 符合 `doc_type: "coding.overview"`、`status` 為 `active` 或 `draft`、並宣告非空 `source_paths`。
- **合格條件**：同 `<Category>/` 目錄子樹內存在至少 1 份 `active`/`draft` 之 `coding.spec` 文檔，或於 `related_docs` 連結既有 `active`/`draft` 之 `coding.spec` 文檔。
- **違規等級**：缺漏時發出 `CUSTOM_RULE`（`rule_id: "coding.missing_spec"`），預設為 `WARN`，於 `kdb docs check --strict` 升級為 `ERROR`。
