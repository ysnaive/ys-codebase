# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_05_aw_coding_module_and_e2e  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Passed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `agents-workflow-coding` 模組骨架與 `AwCodingConfig` | 建立 `manifest.json`（Tier 0，僅依賴 `core` + `agents-workflow`，無 `ast` 與第三方套件）與 `sdk.py`（`AwCodingConfig(subagents: Literal["off", "manual", "auto"] = "auto")`） | P0 | [P00:DR-01], [P00:DR-03] |
| **FR-02** | 9 支純 SDK 門禁 `@task` 與雙模載體定位器 | 實作 `gate_p01..gate_p07`、`gate_r_verify_api`、`gate_r_impact`，含一般化 `P{XX}-{YY}_auto.md` 與獨立分檔定位防裂腦、`P02` 伴隨 `P06`、`P04` 左移追溯、`P05` `BACKPROP` 顯式 `已回寫`、`P06` `§2`/`§3` 簽核與追溯、`P07` 雙層文檔（無 `CHANGELOG.md`） | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-03** | 規範、模板、技能與跨模組插槽貢獻 | 落地 `CodeQualityStandards.md`、8 份 `P*.tmpl.md`、3 顆技能（`testing-sop`/`code-optimizer`/`test-optimizer`）、跨模組參考檔（`code_p01..07`、`exploration-and-delegation.md`、`code_research_guides.md`）、10 研發插槽、11 基座注入與 `code.full`/`code.research` 複合流 | P0 | [P00:DR-02], [P00:DR-03] |
| **FR-04** | 全鏈路 `S01..S08` / `P03` / `P05` 自動化 E2E 驗證 | 建立 `tests/test_aw_coding_gates_and_e2e.py`，覆蓋分檔/合併/裂腦、`BACKPROP`、`P06` 四態簽核、`code.research` 7 步差量織入、`subagents` 三態編譯與空檔自動剔除，並完成五模組全量 `dev check --all --strict` | P0 | [P00:DR-01], [P00:DR-02], [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 同階段同時存在 `P02_*.md` 與 `P01-05_auto.md`，或反轉檔名 `P04-02_auto.md` | 載體定位器回報 `FAIL [CONFLICT]` / `FAIL [INVALID_CARRIER]` 阻斷裂腦 |
| **EC-02** | `P05` 含 `Major`/`Critical` 偏差但未標註 `已回寫`；`P06` 漏 `FR`、`§2` 含 `FAIL` 或 `§3` 勾選卻漏二元標籤 | 依對應類別（`BACKPROP`/`TRACEABILITY`/`TEST_EXECUTION`/`UX_VERDICT`）精準攔截回 `FAIL` |
| **EC-03** | `agents-workflow-coding:subagents="off"` 時條件編譯 | `exploration-and-delegation.md` 自動空檔剔除不落盤、0 孤兒警告，且基座 `blind-subagent` 維持常駐可用 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 五模組靜態純淨與隔離 | `core`、`dev`、`ast`、`agents-workflow`、`agents-workflow-coding` 五模組全通過 `dev check --all --strict`（0 fail / 0 warn）與 `verify_repo_meta.py` |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `agents-workflow-coding` 絕不可匯入 `agents_workflow.*` 內部路徑，所有跨模組型別與 `AW_VERIFY_MARKDOWN_REF` 一律經 `yscb.agents_workflow.sdk` 呼叫。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
agents-workflow-coding (Tier 0, depends: core + agents-workflow)
  ├── sdk.py (AwCodingConfig)
  ├── agents_workflow_coding/gates.py (9 pure-SDK gate @tasks -> AW_VERIFY_MARKDOWN_REF)
  ├── module_entry.py (AgentsWorkflowCodingModule)
  ├── contributes/agents-workflow.json (code.full, code.research, 1 std, 8 tmpls, 3 skills, 10 tokens, 11 inserts)
  └── assets/{standards,templates,skills,references,inserts}/
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow-coding/manifest.json` | New | 模組宣告（僅依賴 `core` + `agents-workflow`） |
| `core_v2/yscb/source/agents-workflow-coding/sdk.py` | New | `AwCodingConfig` 強型別組態契約 |
| `core_v2/yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | New | 雙模載體定位器與 9 支純 SDK 門禁實作 |
| `core_v2/yscb/source/agents-workflow-coding/module_entry.py` | New | 掛載 9 支門禁 `@task` 之 `AgentsWorkflowCodingModule` |
| `core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | New | 工作流、資產、插槽與基座注入完整貢獻表 |
| `core_v2/yscb/source/agents-workflow-coding/assets/**` | New | 1 規範、8 模板、3 技能、9 跨模組參考檔與注入片段 |
| `core_v2/yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` | New | `S01..S08` 與 `P03`/`P05` 全鏈路自動化 E2E 測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `exploration-and-delegation.md` 與其在 `WORKFLOW_PLAN_TYPES` 中之連結同步以 `@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)` 包覆，達成 `subagents="off"` 時空檔自動剔除與零死鏈／零孤兒警告。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(frozen=True, slots=True)
class AwCodingConfig:
    subagents: Literal["off", "manual", "auto"] = "auto"

# 9 @tasks on AgentsWorkflowCodingModule:
# gate_p01..gate_p07, gate_r_verify_api, gate_r_impact:
#   (self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult
```

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 與 EC-01 ~ EC-03 全數覆蓋。
- [x] **依賴純淨**：零 `ast` 直接依賴，100% 符合 NFR-01。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | `agents-workflow-coding` `sdk.py` / `gates.py` / `module_entry.py` | New | 完整模組與公開介面 Docstrings |

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：建立 `agents-workflow-coding` 模組骨架、`sdk.py`、`gates.py`（9 支純 SDK 門禁）與 `module_entry.py`
- [x] **TASK-02**：落地 1 規範、8 模板、3 技能、跨模組參考檔與 `contributes/agents-workflow.json`
- [x] **TASK-03**：撰寫 `tests/test_aw_coding_gates_and_e2e.py`，完成五模組全量 `dev check --all --strict`、建置安裝、沙盒測試與 `verify_repo_meta.py`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
