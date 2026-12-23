# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> 功能名稱：sub_06_aw_engine_gates_hardening  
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
| **FR-01** | DR-02 | `verify_markdown_document` 在 `section_heading_prefix` 下限縮 HTML 註解／佔位符／可攜性掃描於目標章節 |
| **FR-02** | DR-02 | 多次 `aw.handoff` 與前置回滾不重置或誤殺已消費之 `handoff` 步階 |
| **FR-03** | DR-02 | 無參 `aw.research` / `code.research` 下游正確定位 `R01_topic.md` |
| **FR-04** | DR-02 | Markdown 語意標題、中文否定詞、H3、動態佔位符、可攜性與 H2 前 checkbox 五項補強 |
| **FR-05** | DR-02 | `aw.revision`/`aw.r05_conclude`/`aw.handoff`/`code.P04`/`code.P06` 五大門禁堵漏 |
| **FR-06** | DR-02 | `releaser` `entry_inject` 磁碟自癒、`live_skills`/`entry_copy` 動態空間對齊與空目錄清理 |
| **FR-07** | DR-02 | `target --project` 隔離、`DonorCompileOverlay` & `dev_validator`、巢狀 `@{literal}`、`skill://` 子檔、帳本 `\|` 跳脫、`roadmap promote` 保留檔保護 |
| **FR-08** | DR-02 | P2 全量 DX：`plan resume` 膠囊、`plan status`、`plan archive`、`plan search`、`roadmap`/`todo`、`target list`、`slot`/`locale` |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

- **EC-01**：多宿主共享 `AGENTS.md`/`.agents/skills/` 屬 2.0 設計本意，不可產生假警告。
- **EC-02**：`roadmap promote TODO` / `QUEUE.md` 必須攔截拒絕，禁止搬移帳本檔。

### 1.3 非功能需求 (Non-Functional Requirements)

- **NFR-01**：零 1.x 主線觸碰、`dev check --all --strict` 5/5 0 錯 0 警告、`0 ResourceWarning`。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- `compile_dag` 排序鍵限純 `int`/`str`（禁 `float`）；`YscbError` 訊息位於 `exc.detail.message`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

維持 `markdown_verifier` → `builtins_plan_hooks`/`gates` → `plan_engine`/`plan_ledger`/`backlog` 與 `macro_parser` → `builtins_macros` → `compiler` → `releaser`/`packaging_cli`/`dev_validator` 單向 DAG。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 變更類型 | 職責說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/agents_workflow/{markdown_verifier,macro_parser,builtins_macros}.py` | Modify | FR-01, FR-04, FR-07, FR-08 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/{compiler,releaser,packaging_cli,dev_validator}.py` | Modify | FR-06, FR-07, FR-08 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/{plan_ledger,builtins_plan_hooks,plan_engine,backlog}.py` | Modify | FR-02, FR-03, FR-05, FR-07, FR-08 |
| `core_v2/yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | Modify | FR-03, FR-05 |
| `core_v2/yscb/source/{agents-workflow,agents-workflow-coding}/tests/*.py` | Modify | 全量回歸測試補齊 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **ADR-01**：已消費 `on_resume` 步階由 `state == "passed" and not files` 判別並於回滾正規化中豁免重置，徹底避免永久卡死。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- 既有公開 `yscb.agents_workflow.sdk` 保持 100% 向下相容；新增選配 CLI 選項（`plan search --dr/--limit`、`roadmap promote --plan`、`todo list --tag`）皆具安全預設值。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] FR-01～FR-08 與軸 A 審計清單 100% 1:1 對齊，無破壞既有公開契約與 1.x 主線。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- 2.0 艙內開發；不更動 1.x `docs/` 與根目錄 `CHANGELOG.md`，公開函式與門禁 Docstring 隨碼同步。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `markdown_verifier.py`、`macro_parser.py`、`builtins_macros.py` 加固
- [x] **TASK-02**：實作 `compiler.py`、`releaser.py`、`packaging_cli.py`、`dev_validator.py` 加固
- [x] **TASK-03**：實作 `plan_ledger.py`、`builtins_plan_hooks.py`、`plan_engine.py`、`backlog.py` 與 `aw-coding/gates.py` 加固
- [x] **TASK-04**：補齊回歸測試並通過 5/5 `dev check --all --strict`、`agents-workflow` 26/26、`agents-workflow-coding` 6/6 與 `verify_repo_meta.py`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 多宿主共享 `AGENTS.md`/`.agents/skills/` 屬設計本意，取消無謂 `shared_path` 警告改僅保留真正內容衝突警告 | 已同步回歸測試 |
