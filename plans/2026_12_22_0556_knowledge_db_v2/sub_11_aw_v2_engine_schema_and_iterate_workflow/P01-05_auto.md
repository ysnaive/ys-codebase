# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_11_aw_v2_engine_schema_and_iterate_workflow  
> 建立日期：2026-12-22  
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
| **FR-01** | 全棧 `steps`/`workflows`/`wires` Schema 與 `kebab-case` 統一 | `AW_WORKFLOW_EXTENSION_POINTS` 改宣告 `steps`（`StepSpec`）、`workflows`（`WorkflowSpec`）、`wires`（`WireSpec.step`）；所有註冊 ID 強制全小寫 `kebab-case`（`^[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9-]*$`），同步遷移 `aw.*`、`code.p01`~`p07`、`code.r-verify-api`、`code.r-impact`、`kdb.sync-docs` | P0 | [P00:DR-01] |
| **FR-02** | `<step-id>[@<param>][#<key>]` 實例契約 | 支援外部語義 `@param` 與下游 `prepare` task 配發之 `#key`（`PlanPrepareResult.instance_key`、`LedgerStepSnapshot.instance_key`）；引擎守 `instance_id` 唯一鍵不變量；`aw.revision` 必配連續遞增 `#01/#02`、`aw.todo` 配 `#TODO-XX`、`aw.handoff` 與 `aw.sub-plan` 配 `#01/#02`、`aw.close` 首次無 `#` 二次起 `#02`、`code.full`/`code.iterate` 不配 `#key` 天然拒重複 | P0 | [P00:DR-02] |
| **FR-03** | `plan.md` 帳本與雙區正交格式 | 帳本檔名統一為 `plan.md`（退役 `changelog.md` 與 `umbrella_overview.tmpl.md`）；`## 1. Timeline` 僅留勾選狀態、Step 實例與 `0..N` 個 `[檔名](./相對路徑)` 相對連結（零文字敘述）；`## 2. Changelog` 僅記日期時間、事件、模型與摘要 | P0 | [P00:DR-03] |
| **FR-04** | `aw.sub-plan@<slug>#<NN>` 與父子雙向聯動 | `plan add aw.sub-plan@<slug>` 支援 JIT 延遲建子目錄（進入前沿自動建 `sub_XX_<slug>/plan.md` 並綁連結）；`plan new <slug> --parent <parent> -s ...` 預規劃建子目錄並自動綁定/補掛父 `plan.md`；子計畫內禁止再掛 `aw.sub-plan`（2 層硬上限）；父 Gate 驗子計畫達 `CLOSED` 方過站 | P0 | [P00:DR-04] |
| **FR-05** | `aw.close` 與 `ACTIVE`/`IDLE`/`CLOSED` 三態 | 新增 0 檔案純收關門禁 `aw.close`（需至少 1 筆實質前置步階通過且無殘留 `handoff.md`）；帳本區分 `ACTIVE`/`PAUSED`（有前沿）、`IDLE`（已排步階皆過但末尾非 `[x] aw.close`）、`CLOSED`（末尾為 `[x] aw.close`）；`plan archive` 與 `aw.sub-plan` 過站皆要求 `CLOSED` | P0 | [P00:DR-04] |
| **FR-06** | `code.iterate` 高頻迭代工作流與 `kdb.sync-docs` 雙範圍 Wire | `agents-workflow-coding` 新增 `code.iterate-dev`（單一 `revision_log.md` 支援多輪 `[REV-XX]` 累積與結束確認項停靠）與 `code.iterate`（`code.iterate-dev → code.p06 → code.p07`）；`gate_p06` 無 `code.p01` 且有 `code.iterate-dev` 時自動驗證 `REV-XX` 追溯；`kdb.sync-docs` Wire `scope` 同時覆蓋 `["code.full", "code.iterate"]` | P0 | [P00:DR-05] |
| **FR-07** | Skill `kind`/`trigger` 元資料與 `@{aw.workflows_catalog}()` 巨集 | `SkillSpec` 新增 `kind`（7 類）與 `trigger`（`explicit`/`passive`/`hybrid`）；`aw list skills` 顯示元資料；新增 Stage-2 巨集 `@{aw.workflows_catalog}()` 依註冊之 `workflows`、獨立 `steps`（`standalone=True`）與 `wires` 自動渲染目錄表 | P0 | [P00:DR-06] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 同 Plan 重複加入 `code.full` 或 `code.iterate` | 因 `code.p01` / `code.iterate-dev` 不配 `#key`，引擎直接拋 `BUSINESS_FAILURE`（`Duplicate step instance`）拒絕重複 |
| **EC-02** | 子計畫嘗試再掛 `aw.sub-plan@x` | `prepare_sub_plan` 檢查 `req.parent_plan is not None` 直接回報 `FAIL` 阻斷第三層嵌套 |
| **EC-03** | JIT 計畫僅跑完 `aw.discuss@init` 即嘗試 `plan archive` 或父計畫驗收子計畫 | 計畫處於 `IDLE`（非 `CLOSED`），`plan archive` 與 `check_sub_plan` 皆明確阻斷並提示補加後續步階或 `aw.close` |
| **EC-04** | 收關後（未歸檔前）再 `plan add aw.revision@fix` 並再次 `plan add aw.close` | 首筆為 `aw.close`、第二筆由 `prepare_close` 配發 `aw.close#02`；計畫由 `CLOSED` 回到 `ACTIVE` 再收為 `CLOSED`，歷史 `[x]` 零竄改 |
| **EC-05** | `code.iterate-dev` 尚未勾選結束確認項時執行 `plan check` | 回報 `IN_PROGRESS` + `status_label="WAITING_APPROVAL"` 保持停駐，允許持續追加 `[REV-02..NN]` |
| **EC-06** | 模組註冊含大寫或底線之非法 Step/Workflow ID（如 `code.P01`、`kdb.sync_docs`） | `validate_workflow_registries` 與 `dev check --strict` 直接以 `CONFIG_INVALID` / `FAIL` 攔截 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 零跨層耦合與純 STDLIB | `agents-workflow` 不反向匯入 `agents-workflow-coding` / `knowledge-db`；`knowledge-db` 無 `agents-workflow` 時可獨立載入 |
| **NFR-02** | 全棧品質與 Py3.11 相容 | `dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` 2/2 PASS、`aw compile` 0 warnings、無 `ResourceWarning` |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `core_v2/_meta/verify_repo_meta.py` 嚴格檢查 `core_v2/_meta/sub_module_design/` 檔案清冊，不新增/刪除未登記規格檔。
- **`[!NOTE]`** `knowledge-db/knowledge_db/entry_dtos.py` 有結構化 fallback DTO（供未安裝 `agents-workflow` 時載入），更新 `LedgerStepSnapshot`/`PlanGateRequest` 時必須同步更新。
- **`[!NOTE]`** Linux 容器 `/workspace` 屬 `virtiofs`，SQLite WAL `-shm` mmap 須於 `/tmp` 本地 ext4 隔離複製沙盒實跑回歸驗證，且嚴禁留下殘留檔案。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
contributes/agents-workflow.json (steps / workflows / wires / skills[kind,trigger])
   │
   ├──► workflow_dag.py (validate kebab-case, flatten workflows + scoped wires)
   ├──► builtins_macros.py (@{aw.workflows_catalog}() -> Markdown Workflows & Standalone Steps)
   ├──► dev_validator.py (strict schema + kebab-case + dry-run compile)
   └──► plan_engine.py + plan_ledger.py + builtins_plan_hooks.py
          ├── instance_id = <step-id>[@<param>][#<key>] (prepare assigns #key)
          ├── plan.md (## 1. Timeline [status + id + relative links] + ## 2. Changelog)
          ├── plan_state = ACTIVE | PAUSED | IDLE | CLOSED (via trailing [x] aw.close)
          ├── aw.sub-plan@<slug>#<NN> <-> sub_NN_<slug>/plan.md (JIT + pre-plan sync)
          └── agents-workflow-coding: code.iterate (code.iterate-dev -> code.p06 -> [kdb.sync-docs] -> code.p07)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/sdk.py` | Modify | `SkillSpec(kind,trigger)`、`StepSpec`、`WorkflowSpec`、`WireSpec(step)`、`LedgerStepSnapshot(step_id,instance_key)`、`PlanPrepareRequest(parent_plan)`、`PlanPrepareResult(instance_key)`、`AW_WORKFLOW_EXTENSION_POINTS(steps,workflows,wires)` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/workflow_dag.py` | Modify | 遷移 `steps`/`workflows`/`wires`、全小寫 `kebab-case` 校驗、`parse_step_instance_id` / `format_step_instance_id` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/plan_ledger.py` | Modify | 遷移 `plan.md`、`## 1. Timeline` 相對 Markdown 連結渲染與解析、`## 2. Changelog`、`classify_plan_state` (`ACTIVE`/`PAUSED`/`IDLE`/`CLOSED`) |
| `core_v2/yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py` | Modify | 更新 `revision`（必配 `#01/#02`）、`todo`（`#TODO-XX`）、`handoff`（`#01/#02`）、`research-*`（kebab-case）、新增 `prepare/check_sub_plan` 與 `prepare/check_close` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/plan_engine.py` | Modify | 遷移 `plan.md`、`steps`/`workflows`/`wires`、`#key` 實例組裝、三態 `plan_state`、`aw.sub-plan` JIT+`--parent` 雙向聯動、`plan archive` 要求 `CLOSED`、`workflow list/show` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/{builtins_macros,compiler,packaging_cli,dev_validator,backlog}.py` | Modify | 新增 `eval_macro_workflows_catalog`、`aw list skills` 顯示 `kind`/`trigger`、`dev_validator` 遷移 `steps`/`workflows`/`wires`、`backlog` 適配 `aw.todo` |
| `core_v2/yscb/source/agents-workflow/module_entry.py` & `contributes/agents-workflow.json` | Modify | 註冊 `macro_workflows_catalog`、`prepare/check_sub_plan`、`prepare/check_close`；遷移 `steps`/`workflows`、移除 `umbrella_overview`、新增 `plan.tmpl.md`（退役 `changelog.tmpl.md`） |
| `core_v2/yscb/source/agents-workflow/assets/templates/{plan,iterate_revision_log}.tmpl.md` | Create / Delete | 新增 `plan.tmpl.md`；移除 `changelog.tmpl.md` 與 `umbrella_overview.tmpl.md` |
| `core_v2/yscb/source/agents-workflow-coding/{module_entry.py,agents_workflow_coding/gates.py,contributes/agents-workflow.json}` | Modify | 遷移 `steps`/`workflows`/`wires` 與 `code.p01`..`p07`/`code.r-*`；新增 `code.iterate-dev`、`gate_iterate_dev`、`code.iterate` 與 `iterate_revision_log.tmpl.md`；`gate_p06` 支援 `[REV-XX]` 追溯 |
| `core_v2/yscb/source/knowledge-db/{module_entry.py,knowledge_db/entry_dtos.py,contributes/agents-workflow.json}` | Modify | 遷移 `steps`/`wires`、`kdb.sync-docs`、`scope=["code.full","code.iterate"]`、同步 fallback DTO `step_id`/`instance_key` |
| `core_v2/yscb/source/{agents-workflow,agents-workflow-coding,knowledge-db}/tests/*.py` | Modify | 更新既有測試至新 Schema/`plan.md`/`kebab-case`，並補齊 `aw.sub-plan`、`aw.close`、`@param#key`、`code.iterate`、`@{aw.workflows_catalog}()` 正負向回歸案例 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `plan.md` Timeline 連結解析採標準 Markdown 連結 `[label](./rel)`，其中子計畫帳本 `sub_XX_<slug>/plan.md` 渲染為 `[sub_XX_<slug>/](./sub_XX_<slug>/plan.md)`，一般檔案渲染為 `[filename](./filename)`，解析器統一還原為相對路徑存入 `LedgerStepSnapshot.files`。
- **[P02:DR-02]** `aw.sub-plan` JIT 與 `--parent` 預規劃採統一綁定鍵 `(step_id="aw.sub-plan", param=slug, instance_key=NN)`：`plan new <slug> --parent <p> -s ...` 若偵測父計畫已有同 `slug` 之未綁定步階則原地綁定其 `files`，否則自動附加至父 `plan.md` Timeline 並留 `SUB_PLAN_LINK` 審計紀錄。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
def format_step_instance_id(step_id: str, param: Optional[str] = None, instance_key: Optional[str] = None) -> str: ...
def parse_step_instance_id(instance_id: str) -> tuple[str, Optional[str], Optional[str]]: ...
def classify_plan_state(steps: Sequence[LedgerStepSnapshot], *, paused: bool = False) -> Literal["ACTIVE", "PAUSED", "IDLE", "CLOSED"]: ...
def run_prepare_sub_plan(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult: ...
def run_check_sub_plan(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult: ...
def run_prepare_close(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult: ...
def run_check_close(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult: ...
def eval_macro_workflows_catalog(ctx: TaskContext, req: MacroEvalRequest) -> MacroEvalResult: ...
def run_gate_iterate_dev(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult: ...
```

- **錯誤與例外契約**：`CONFIG_INVALID`（非 `kebab-case` ID、未知 `step`/`workflow`、無效 wire）、`BUSINESS_FAILURE`（重複 `instance_id`、三層子計畫、未達 `CLOSED` 即歸檔、缺少必填 `@param`）。
- **階段決策紀錄**：`[P03:DR-01]` 維持 SDK 純 dataclass + 零跨層反向依賴，不留舊 `ActionNodeSpec`/`CompositeNodeSpec` 墓碑別名。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-07 全數對應至介面簽名與檔案變更清單
- [x] **邊界防護**：EC-01 ~ EC-06 全數具明確攔截條件與測試覆蓋
- [x] **依賴純淨**：嚴守零跨層反向耦合與 `knowledge-db` 獨立無 `aw` 載入
- **靈魂拷問與防護解法**：`sub_11` 遷移 Schema/ID 後，既有 Skill 檔案（尚未在 `sub_12` 重寫）若有引用舊 `template://changelog.tmpl.md`、`template://umbrella_overview.tmpl.md` 或舊 `code.P01` 必須於 `sub_11` 先補齊最小相容修正，確保 `sub_11` 結束時 `dev check --all --strict` 與 `aw compile` 即為 100% 綠燈 0 warnings。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | 受異動 Python 模組 Docstrings | Modify | 同步更新 `StepSpec`/`WorkflowSpec`/`plan.md`/`aw.sub-plan`/`aw.close`/`code.iterate` 契約註解 |
| **活規格檢查** | `core_v2/_meta/verify_repo_meta.py` | N/A | 不觸碰受監控清冊外之檔案，確保 2/2 PASS |

- **決策定稿**：**[P04:DR-01]** 委派模組工程子代理平行實作 `agents-workflow` 核心引擎、`agents-workflow-coding`（`code.iterate` 與小寫遷移）及 `knowledge-db`（`kdb.sync-docs` 雙範圍 Wire 與 DTO 同步），再於本地 ext4 沙盒統一跑測驗收。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：升級 `agents-workflow` SDK、DAG、Ledger (`plan.md`)、Hooks (`sub-plan`/`close`/`#key`)、Plan Engine、`@{aw.workflows_catalog}()`、`dev_validator`、模板與 `contributes`
- [x] **TASK-02**：升級 `agents-workflow-coding`（`steps`/`workflows`/`wires`、小寫 `code.p01`~`p07`/`r-*`、`code.iterate` + `code.iterate-dev` + `gate_p06` `REV-XX` 追溯）
- [x] **TASK-03**：升級 `knowledge-db`（`steps`/`wires`、`kdb.sync-docs`、`scope=["code.full","code.iterate"]`、fallback DTO 同步）
- [x] **TASK-04**：更新受影響測試並新增 `aw.sub-plan`、`aw.close`、`@param#key`、`code.iterate`、`@{aw.workflows_catalog}()` 測試，通過 `dev check --all --strict`、`aw compile`、`verify_repo_meta.py` 與本地 ext4 全量回歸

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `aw.research` 維持 `param="optional"` 以保留既有無參兜底回歸，同時於 `plan_engine._prepare_steps_for_plan` 強制落實 `param="required"`（對 `code.research`、`aw.sub-plan`、`aw.todo` 生效）；歷史已過站之 `aw.close` 於計畫重開後不因後續階段暫時 `handoff.md` 觸發假性反篡改退回 | 已實作並以單元/E2E 測試鎖定 |
