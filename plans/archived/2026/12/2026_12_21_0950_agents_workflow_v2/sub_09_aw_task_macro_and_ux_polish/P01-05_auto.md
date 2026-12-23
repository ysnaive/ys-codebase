# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：AW 2.0 編譯巨集 `@{task}`、`cli_prefix: "auto"` 入口自動推算與 Round 2 UX 微打磨  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `AwConfig.cli_prefix` 自動入口推算 | 新增 `cli_prefix: str = "auto"`；為 `"auto"` 時依 `yscb.host://` 相對 `project://` POSIX `relpath` 解算為 `python yscb.py` / `python <rel>/yscb.py`（如 `python core_v2/yscb.py`、`python ../yscb.py`）；非 `"auto"` 則原樣使用覆寫字串；絕不碰 `yscb.host://yscb.py` 控制面保護亦不外洩本機絕對路徑。 | P0 | [P00:DR-02] |
| **FR-02** | Stage 2 內建巨集 `@{task}` 與四檔渲染 | 註冊第 9 顆內建巨集 `@{task}("<module.task_id>", detail="cmd\|usage\|brief\|full", alias=True)`（預設 `detail="cmd"`、`alias=True` 優先 `module_aliases[0]`，`core.*` 無群組前綴）；單次編譯快取各模組 `module://<mod>/tasks.index.json`（及 `dev check` `donor_tasks_index`），四檔純文字輸出（不自動包反引號）。 | P0 | [P00:DR-01] |
| **FR-03** | 編譯期靜態防斷鏈與條件剪枝相容 | `@{task}` 於 Stage 2 執行：不存在模組、不存在 `task_id`、`exposure == "sdk_only"`、`command_path` 為空或非法 `detail` 值，於 `aw compile` 與 `dev check` 一律報 `ERROR`；包於 Stage 1 `@{if.begin}(module=...)` 剪枝分支內的選配模組呼叫不誤報。 | P0 | [P00:DR-03] |
| **FR-04** | 核心技能、標準與模板遷移及 Round 2 UX 打磨 | 將 `agents-workflow` 與 `agents-workflow-coding` 核心技能與模板關鍵指令遷移至 `@{task}`（寫入/過站指令採 `detail="usage"` 自動呈現 `[plan]` 與 `--model`，常規指令採 `detail="cmd"`）；更新 `YscbSkillDesignToolStandards.md`（9 巨集規格）；補齊 `workflow-sop` 漸進腳手架提示減少無謂 `ls published/templates/`。 | P1 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `task_id` 格式非法（缺 `.` 或空字串）或 `detail` 非 `cmd\|usage\|brief\|full` | 回報明確 `MacroDiagnostic(severity="ERROR")` 與 Fix Hint，中止發布 |
| **EC-02** | 目標模組未安裝、`tasks.index.json` 缺失或損毀、目標 Task 為 `sdk_only` 或無 `command_path`（如 `core.watcher`） | 回報 `ERROR` 並提示安裝模組或以 `@{if.begin}(module=...)` 保護 |
| **EC-03** | `yscb.host://` 與 `project://` 無法解析或跨磁碟機代號（Windows `C:` vs `H:`） | 安全回退 `"python yscb.py"`，絕不產出無效跨碟相對路徑或洩漏絕對路徑 |
| **EC-04** | `dev check` 驗證尚未安裝之 donor 模組於自家 Skill 引用自家 `@{task}` | `DonorCompileOverlay` 傳入 `core.compile_contracts` 產出之 `donor_tasks_index`，免預先安裝即可靜態通過 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴與快取 | 零新增跨模組依賴（不匯入 `core` 內部 `HelpRenderer`）；單次 `compile_workspace_bundle` 每個模組僅讀解析 `tasks.index.json` 一次 |
| **NFR-02** | 品質與合規 | 5 模組 `dev check --all --strict` 0 fails / 0 warns；`aw compile` 0 warnings；`verify_repo_meta.py` PASS；零觸碰 1.x 主線 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `core/filesystem/vfs/scoped.py` 保護 `yscb.host://yscb.py` 控制面，推算入口路徑一律解析目錄 URI `yscb.host://` 與 `project://`，嚴禁嘗試讀取 `yscb.host://yscb.py`。
- **`[!NOTE]`** `core` 模組之事件/常駐任務（如 `core.watcher`）可能標為 `cli_and_sdk` 但 `command_path == []`，必須同時檢查 `exposure != "sdk_only"` 與 `bool(command_path)`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
AwConfig.cli_prefix ("auto" | custom)
  └─> _resolve_cli_prefix(mctx) [yscb.host:// relpath to project:// -> "python [<rel>/]yscb.py"]
module://<mod>/tasks.index.json (cached in BuiltinMacroContext.tasks_index_cache + donor_tasks_index)
  └─> eval_macro_task(mctx, req) [Stage 2]
        ├─ validate task_id / installed / exposure / command_path / detail
        └─ render: cmd | usage | brief | full (plain text, zero auto-backticks)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/sdk.py` | Modify | `AwConfig` 新增 `cli_prefix: str = "auto"` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/builtins_macros.py` | Modify | 擴充 `BuiltinMacroContext` 快取並實作 `_resolve_cli_prefix`、`_load_module_tasks_index`、`eval_macro_task` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/compiler.py` | Modify | `DonorCompileOverlay` 增 `donor_tasks_index`、`_dispatch_macro_batch` 接入 `agents-workflow.macro_task` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/dev_validator.py` | Modify | 收集 donor `tasks_index` 透傳至 `DonorCompileOverlay` |
| `core_v2/yscb/source/agents-workflow/module_entry.py` | Modify | 註冊 `@task(name="macro_task")` |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 宣告 `macros.task` 契約（Stage 2, `id`, `detail="cmd"`, `alias=True`） |
| `core_v2/yscb/source/agents-workflow/assets/**` & `agents-workflow-coding/assets/**` | Modify | 遷移核心技能、標準（9 巨集）與模板至 `@{task}` 並補 Round 2 UX 提示 |
| `core_v2/yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` & `test_compiler_and_releaser.py` | Modify | 補齊 `@{task}` 四檔、`cli_prefix` 三地形、防斷鏈與 donor 測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `tasks.index.json` 僅透過 `ctx.vfs.read_text(SemanticUri("module", f"{mod}/tasks.index.json"))` 讀取並快取於 `BuiltinMacroContext`，對 `core` 保持 100% 公開資料契約解耦。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(frozen=True, slots=True)
class AwConfig:
    release_targets: tuple[str, ...] = ("antigravity",)
    language: str = "zh"
    skill_prefix: str = ""
    skill_postfix: str = ""
    enable_entry_projection: bool = True
    cli_prefix: str = "auto"
    paths: AwPathsConfig = field(default_factory=AwPathsConfig)

def eval_macro_task(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult: ...
```

- **錯誤與例外契約**：所有靜態缺失（未知模組/Task、`sdk_only`、空 `command_path`、非法 `detail`）一律輸出 `MacroDiagnostic(severity="ERROR")` 並附 `fix_hint`，不拋未捕捉例外。
- **階段決策紀錄**：`[P03:DR-01]` `usage` 格式採 `<cmd> <arg>... [--opt <TYPE>]`（僅收錄必要位置參數與核心非隱藏選項，`full` 則渲染含 Security 等級、摘要、Arguments 與 Options 完整清單之 Markdown 區塊）。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 全數對應至 `AwConfig`、`eval_macro_task`、`DonorCompileOverlay` 與核心技能遷移
- [x] **邊界防護**：EC-01 ~ EC-04 具確定性診斷與跨碟安全回退
- [x] **依賴純淨**：零 `core` 私有匯入、單次編譯快取 `tasks.index.json`
- **靈魂拷問與防護解法**：若 `agents-workflow` 自身在 `dev check` 新增 `macro_task` 尚未安裝時編譯自身資產，`donor_tasks_index` 即可直接涵蓋新任務不誤報。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **內建規範** | `core_v2/yscb/source/agents-workflow/assets/standards/YscbSkillDesignToolStandards.md` | Modify | 8 巨集升級為 9 巨集並載明 `@{task}` 四檔用法與 `cli_prefix` |
| **技能手冊** | `agents-workflow` / `agents-workflow-coding` 核心 `SKILL.md` 與 `references/` | Modify | 核心指令遷移 `@{task}`、補 `workflow-sop` 漸進腳手架提示 |
| **微觀註解** | `sdk.py`、`builtins_macros.py`、`compiler.py`、`module_entry.py` | Modify | 同步新增公開欄位與函式 Docstrings |
| **1.x 知識庫與日誌** | `docs/`、`CHANGELOG.md` | N/A | 嚴守零觸碰 1.x 主線邊界 |

- **決策定稿**：**[P04:DR-01]** 全面落實 `@{task}` 編譯巨集與 `cli_prefix: "auto"`，同步收斂 Round 2 UX 微摩擦。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `AwConfig.cli_prefix`、`eval_macro_task`、`DonorCompileOverlay.donor_tasks_index`、`module_entry.macro_task` 與 `contributes/agents-workflow.json` 註冊
- [x] **TASK-02**：遷移 `agents-workflow` 與 `agents-workflow-coding` 核心技能、標準（9 巨集）與模板至 `@{task}` 並補齊 Round 2 UX 提示
- [x] **TASK-03**：補齊單元與編譯/防斷鏈/三地形 `cli_prefix` 測試，執行 `dev check --all --strict`、`dev build`、`install @build` 與 `aw compile` 實機驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
