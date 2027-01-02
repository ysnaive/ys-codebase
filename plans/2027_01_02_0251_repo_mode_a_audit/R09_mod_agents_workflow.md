# 專題調研與分析報告：Shard R09 — agents-workflow 與 agents-workflow-coding 全量靜態代碼與測試審計

> **調研主題**：YS-Codebase 2.0 `agents-workflow` 微核心與 `agents-workflow-coding` 軟體工程擴充包全量 `Mode A` 唯讀代碼審計（`/code-audit`）與測試套件審計（`/test-audit`）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  - 本報告負責全倉 `Mode A` 唯讀品質審計之 **Shard R09**，針對第一方 Tier 0 工作流微核心模組 `yscb/source/agents-workflow/` 與軟體工程能力擴充包 `yscb/source/agents-workflow-coding/` 進行 100% 檔案覆蓋之微觀（Micro）與中觀（Meso）五維度靜態代碼診斷（`D1`–`D5`）、六大無損重構處方（`S1`–`S6`）與測試套件六大異味審計（`T-01`–`T-06`）。
  - 核心檢驗命題聚焦於四項架構不變量：① **純 SDK 隔離邊界**（僅允許匯入 `core.surface.sdk`、`core.surface.sdk.advanced` 與同儕公開 `yscb.<mod>.sdk`，嚴禁私有 `core.*` 或宿主 OS 路徑／環境變數逃逸）；② **微核心領域中立性**（`agents-workflow` 基底引擎須保持 100% 領域無關，零硬編碼 `code.p01`–`code.p07` 或軟體需求追溯規則）；③ **正交變更軸與「三不拆門禁」**（以變更原因正交性而非行數裁決拆分，保護共用狀態機與單一交易清單）；④ **測試 1:1 子系統歸屬與負向邊界完整性**。
- **調研範疇與約束條件**：
  - **生命週期模式**：鎖定 **`Mode A`（允許破壞性收斂與死碼／相容殼層清除）**。所有 `D2` 刪除項、公開 `sdk.py` 符號遷移與內部轉發殼層移除均須通過 `python yscb.py ast refs` 與 `python yscb.py ast grep` 全倉雙重檢證，並列出精確至 `file:line` 之同步更新清單（Callers to Update in Sync）。
  - **生產代碼審計範疇（共 37 支 `.py` 檔，實體總行數 18,064L / 有效代碼 ~16,164 LOC，另含 15 支契約與語系檔）**：
    - `yscb/source/agents-workflow/`：全數 **31** 支生產 `.py` 檔（實體 16,251L / ~14,531 LOC）、`manifest.json`、`README.md`、`contributes/{agents-workflow,ast,core,dev,knowledge-db,vscode-support}.json`（6 支）與 `locales/{definition,nouns-antigravity,nouns-claude,nouns-codex,nouns-opencode,zh}.json`（6 支）；經盤點無 `configurable/*` 範本目錄。
    - `yscb/source/agents-workflow-coding/`：全數 **6** 支生產 `.py` 檔（實體 1,813L / ~1,633 LOC）、`manifest.json`、`README.md` 與 `contributes/{agents-workflow,knowledge-db}.json`（2 支）；經盤點無 `configurable/*` 範本目錄。
  - **測試代碼審計範疇（共 8 支 `.py` 檔，實體總行數 7,897L / ~7,095 LOC，共 91 支 `test_*` 方法）**：
    - `yscb/source/agents-workflow/tests/`：全數 **7** 支測試 `.py` 檔（實體 6,133L，77 支 `test_*` 方法）。
    - `yscb/source/agents-workflow-coding/tests/`：全數 **1** 支測試 `.py` 檔（`test_aw_coding_gates_and_e2e.py`，實體 1,764L，14 支 `test_*` 方法）。
  - **非目標邊界與硬性約束**：`assets/skills/` 與 `assets/templates/` 下之純 Markdown 提示詞文案屬正交之 `/skill-audit` 範疇（本報告僅審計其與 Python 編譯器／門禁正規表示式及 `contributes/agents-workflow.json` 之耦合契約）；全程 100% 唯讀，零源碼、零組態與零測試修改。
  - **嚴重度判準**：`P0`（跨層領域污染、資源洩漏、循環依賴、繞過核心抽象或單檔混雜正交變更軸）、`P1`（SLAP 違規、1 行轉發相容殼、重複控制流骨架、巢狀 `> 3` 層、長參數列資料團塊或雙重檢證 0 引用死碼）、`P2`（局部異常吞沒日誌缺失、探針慣例不一致、裸元組索引與殘留工單編號註解）。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 中觀架構拓撲、純 SDK 邊界與「三不拆門禁」評估 (Meso Architecture & Three No-Split Gates)

1. **全量檔案盤點與純 SDK 隔離合規性實證**：
   - 經逐檔檢視全數 37 支生產 `.py` 檔與 8 支測試 `.py` 檔，並以 `python yscb.py ast grep` 全量掃描 `from core.`、`import core.`、`from yscb.`、`pathlib`、`os.path`、`posixpath`、`ntpath`、`os.environ` 與 `shutil`：
     - **純 SDK 匯入邊界 100% 合規（零私有 `core.*` 穿透）**：兩模組生產代碼與測試代碼僅匯入 `core.surface.sdk`、`core.surface.sdk.advanced`、`yscb.agents_workflow.sdk`、`yscb.agents_workflow_coding.sdk`、`yscb.ast.sdk`、`yscb.knowledge_db.sdk` 及選配 `try/except ImportError` 防護之 `yscb.vscode_support.sdk`（`vscode_dtos.py:L142-167`）。
     - **零宿主 OS 路徑與環境變數逃逸**：生產代碼 0 處匯入 `pathlib`、`os.path`、`posixpath`、`ntpath` 或 `os.environ`；跨磁碟機／UNC／POSIX 相對路徑解析（`builtins_macros.py:L513-549`）與 `related_docs` 正規化（`doc_checkers.py:L50-73`）均採純字串區段演算法並透過 `ctx.vfs` 與 `SemanticUri` 存取，模型名稱亦嚴格經由 `ctx.caller_env` 讀取（`plan_engine.py:L109`）。
     - **選配模組零硬依賴鏡像**：`dev_validator.py` 與 `_cli_dtos.py:L25-50` 維持本地線性相容之 `DevCheck*` DTO 鏡像而不頂層匯入 `yscb.dev.*`；`agents-workflow-coding/module_entry.py:L97` 於 `check_coding_docs` 正確宣告 `lock=None`，避免 `kdb docs check` 同步呼叫時自死鎖。

2. **模組內部依賴拓撲（ADP 單向無環圖驗證）**：
   - `agents-workflow` 內部形成清晰之五層單向 DAG，**0 循環依賴**：
     - **L0 純契約與基礎原語層**：`sdk.py`、`_cli_dtos.py`、`_prof.py`、`affix.py`、`frontmatter.py`、`vscode_dtos.py`、`_config_inspect.py`、`i18n.py`（註：`i18n.py:L88` 存在 1 處無循環必要之函式內延遲匯入 `_config_inspect`，詳 `[P1-01]`）。
     - **L1 快取與語法適配層**：`_vfs_cache.py` $\to$ `ast_adapter.py`、`macro_parser.py`、`autonum.py`、`_validation_cache.py`、`workflow_dag.py`、`plan_ledger.py`。
     - **L2 領域巨集、門禁驗證與狀態組裝層**：`markdown_verifier.py`、`builtins_macros.py`、`builtins_plan_hooks.py`、`compiler_state.py`。
     - **L3 編譯／物化／計畫查詢與引擎層**：`compiler_stages.py` $\to$ `compiler.py` $\to$ `releaser.py` / `dev_validator.py` / `packaging_cli.py`；計畫側為 `plan_queries.py` $\to$ `vscode_providers.py` $\to$ `plan_engine.py` $\to$ `backlog.py`（藉 `plan_queries.py` 抽離唯讀門禁查詢，成功切斷 `plan_engine` $\leftrightarrow$ `vscode_providers` 潛在雙向依賴）。
     - **L4 任務入口層**：`plan_groups.py`、`module_entry.py`。
   - `agents-workflow-coding` 內部同樣維持嚴格單向 DAG：`sdk.py` / `_prof.py` $\to$ `doc_checkers.py` / `gates.py` $\to$ `module_entry.py`，**0 循環依賴**且 **0 反向匯入** `agents_workflow.*` 或 `knowledge_db.*` 私有套件。

3. **「三不拆門禁」（`S6` Three No-Split Gates）顯式保護裁決**：
   - 依 `CodeQualityStandards.md` §3 `S6`，高行數僅作為探索線索，以下 4 組高行數檔案受「三不拆門禁」保護，**嚴禁跨檔強拆**：

| 檔案路徑（實體行數） | 命中之不拆門禁 | 架構實證與審計裁決 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/agents_workflow/plan_engine.py` (`1,552L`) | **門禁 #1**（共用單一前沿帳本狀態機與封存回滾交易） | 全檔圍繞 `plan.md` 單一活躍前沿狀態轉換、JIT 子計畫建置、防偽重驗回退與 `aw.archived://` 原子回滾，屬高內聚狀態機；**禁止跨檔拆分狀態轉換**，僅於檔內執行 `S1`/`S4` 階段分解（`[P1-07]`）。 |
| `yscb/source/agents-workflow/agents_workflow/releaser.py` (`1,098L`) | **門禁 #1 & #2**（共用 `RELEASE_LOCK`、`MANIFEST_URI` 帳本與 `/readonly` 動態空間通道） | 短迴路新鮮度探針、三層物化與自我卸載清理緊密共享 `_MANIFEST_SCHEMA_VERSION`、`_RACILY_CLEAN_WINDOW_NS` 與 `_sync_dynamic_spaces`；**禁止跨檔拆分**，僅執行檔內 `S1` 分解（`[P1-06]`）。 |
| `yscb/source/agents-workflow/agents_workflow/compiler*.py` + `_*_cache.py` (`3,669L` / 5 檔) | **門禁 #1 & #2**（已按正交職責完成五檔分層之線性編譯與三層快取管線） | 現有 `compiler_state`、`compiler_stages`、`compiler`、`_vfs_cache`、`_validation_cache` 已精確對齊正交邊界；**禁止再碎片化拆檔**，僅清除 `compiler.py` 殘留相容轉發匯出（`[P1-01]`）並封裝參數團塊（`[P1-05]`）。 |
| `yscb/source/agents-workflow/sdk.py` (`620L`) | **門禁 #3**（Core 2.0 `yscb.agents_workflow.sdk` 單一公開命名空間契約） | 須維持單一 `sdk.py` 公開介面檔以確保跨模組型別身分一致；僅將誤置之軟體工程專屬 `extract_active_requirement_ids` 遷回 `agents-workflow-coding`（`[P0-01]`）。 |


---

### 2.2 公開契約與跨模組擴充邊界盤點 (Public Contracts & Contributes Wiring)

1. **`yscb.agents_workflow.sdk` 公開微核心契約（`yscb/source/agents-workflow/sdk.py`，`620L`）**：
   - **十點 Contributes 2.0 擴充面**：完整宣告並匯出 `targets`、`skills`、`standards`、`templates`、`entries`、`macros`、`slots`、`steps`、`workflows` 與 `locales` 共 10 個擴充點常數與 frozen dataclass 規格（`sdk.py:L27-418`），與 `contributes/agents-workflow.json`、`contributes/core.json`、`contributes/dev.json`、`contributes/ast.json`、`contributes/knowledge-db.json`、`contributes/vscode-support.json` 100% 雙向閉合。
   - **RPC 任務與生命週期事件契約**：公開 `AW_VERIFY_MARKDOWN_REF`（`agents-workflow:verify_markdown`）、`AW_PREPARE_REVISION_REF`（`agents-workflow:prepare_revision`）、`AW_GATE_REVISION_REF`（`agents-workflow:gate_revision`）三組跨模組 `TaskRef` 及 `AW_STEP_PASSED_EVENT`、`AW_PLAN_COMPLETED_EVENT`、`AW_PLAN_ARCHIVED_EVENT` 三組公開事件載荷（`sdk.py:L420-496`），另提供 CommonMark 圍欄遮罩原語 `mask_fenced_code_lines` 與 `strip_fenced_code_blocks`（`sdk.py:L519-561`）。
   - **契約越界瑕疵**：`sdk.py:L506, L564-570, L617` 夾帶軟體工程專屬正規表示式 `(?:FR|EC|NFR)-\d{2,}` 與 `extract_active_requirement_ids`，違反微核心領域中立不變量（列為 `[P0-01]`）。
2. **`yscb.agents_workflow_coding.sdk` 軟體工程擴充契約（`yscb/source/agents-workflow-coding/sdk.py`，`68L`）**：
   - 公開 `SUBAGENTS_MODES`、`TESTING_MODES`、`AwCodingWorkflowConfig` 與 12 組 `AW_CODING_*_REF` 門禁／文檔檢查 `TaskRef`，與 `yscb/source/agents-workflow-coding/contributes/agents-workflow.json`（宣告 `code.full`、`code.iterate`、`code.perf-loop` 工作流及 `code.p01`–`code.p07`、`code.iterate-dev`、`code.perf-*` 步驟）及 `contributes/knowledge-db.json`（掛載 `check_coding_docs`）1:1 對齊，零懸空 Task ID。

---

### 2.3 五維度靜態診斷總表 (D1–D5 Tiered Findings Matrix)

本節彙整兩模組全量 37 支生產 `.py` 檔與 15 支契約檔之靜態審計結果，共計 **`P0: 1`、`P1: 9`、`P2: 4`**（合計 14 項）：

| 編號 | 檔案與行號 (`file:line`) | 維度 | 級別 | 核心問題摘要 (Smell & Root Cause) | 對應處方 (`S1`–`S6`) |
| :---: | :--- | :---: | :---: | :--- | :---: |
| `[P0-01]` | `agents-workflow/agents_workflow/plan_engine.py:L342-344, L1024`；`sdk.py:L506, L564-570, L617`；`markdown_verifier.py:L8, L70-89`；`contributes/vscode-support.json:L14, L98` | `D5 / D1` | `[P0]` | 微核心領域中立性遭 5 處軟體工程規則穿透：硬編碼 `P07_walkthrough.md`、`P01` 前綴、`FR/EC/NFR` 提取器、`P06` 測試結論詞彙與 `P[0-9]*.md` 監聽遮罩 | `S6 / S5` |
| `[P1-01]` | `agents-workflow/agents_workflow/compiler.py:L18, L41-74, L821-859`；`releaser.py:L38-47`；`plan_engine.py:L418-420`；`i18n.py:L88`；`ast_adapter.py:L85-87`；`vscode_dtos.py:L144, L155` | `D2` | `[P1]` | `Mode A` 雙重檢證確認之 27 項 `compiler.py` 相容轉發匯出（21 項零引用、6 項內部穿透）、3 處 1 行轉發殼層、1 處無循環延遲匯入與 3 項零引用死欄位／常數 | `S2 / S6` |
| `[P1-02]` | `agents-workflow/agents_workflow/_config_inspect.py:L31-56` vs `dev_validator.py:L40-65`；`plan_ledger.py:L19` vs `_cli_dtos.py:L21`；`autonum.py:L96-118` vs `sdk.py:L519`；`builtins_plan_hooks.py` vs `gates.py` | `D3` | `[P1]` | 跨檔／跨模組重複定義 `_CoreCompileContracts*` IPC 線路 DTO、`PlanState` 字面量、CommonMark 圍欄掃描器與 Markdown 區段／欄位檢驗輔助函式 | `S3` |
| `[P1-03]` | `agents-workflow/agents_workflow/builtins_plan_hooks.py:L1-1357`（尤指 `L212-267`、`L723-817`、`L1178-1221`） | `D1 / D3` | `[P1]` | 單檔 `1,357L` 混雜 4 組無共享狀態之正交計畫鉤子家族，且 3 處重複實作「範本存在走 `verify_markdown`、否則降級掃描」骨架（其中 `run_check_discuss:L253` 漏遮罩圍欄程式碼區塊） | `S6 / S3` |
| `[P1-04]` | `agents-workflow/agents_workflow/macro_parser.py:L279-585` | `D3` | `[P1]` | `parse_macro_invocations` 單一函式長達 `307L`、巢狀達 5 層，將行／位元組游標推進、外層不透明區間跳躍、內層反引號遮罩與區段解析混於單一迴圈 | `S1 / S4` |
| `[P1-05]` | `agents-workflow/agents_workflow/compiler_stages.py:L307-506, L612-1067` | `D3 / D4` | `[P1]` | `_compile_all_tiers`（19 參數、`256L`）與 `_compile_skill_companions_and_other_tiers`（18 參數、`198L`）形成嚴重長參數團塊；`_run_stage_batch`（`200L`、5 層巢狀）混雜多階段批次協調 | `S5 / S1` |
| `[P1-06]` | `agents-workflow/agents_workflow/releaser.py:L172-274, L838-1076` | `D3 / D1` | `[P1]` | `materialize_workspace_bundle`（`239L`、5 層巢狀）與 `_collect_source_uris`（`103L`、5 層巢狀）於單一函式內混雜退役清理、四模式寫入、`.gitignore` 同步與帳本落盤 | `S1` |
| `[P1-07]` | `agents-workflow/agents_workflow/plan_engine.py:L125-150, L674-879, L1401-1498`；`plan_queries.py:L83-118`；`compiler_stages.py:L235-304` | `D3 / D1` | `[P1]` | `_run_plan_check_scoped`（`206L`）混雜防偽重驗與前沿推進；`run_plan_search`（`98L`）內嵌 4 個具狀態閉包（5 層巢狀）；3 處鉤子／巨集分派採用線性 `if/elif` 字串鏈 | `S1 / S4` |
| `[P1-08]` | `agents-workflow/agents_workflow/vscode_providers.py:L169-221, L341-501, L504-701` | `D3` | `[P1]` | `_scan_plans_with_files` 重複實作 `plan_ledger.list_active_plan_dirs` 目錄掃描；`build_plans_view_response`（`198L`）與 `_build_backlog_section`（`161L`）違反 SLAP | `S3 / S1` |
| `[P1-09]` | `agents-workflow-coding/agents_workflow_coding/gates.py:L1-1543`（尤指 `L492-561`、`L564-721`、`L1381-1437`） | `D1 / D3` | `[P1]` | 單檔 `1,543L` 混雜 `code.full`（`P01`–`P07`）、`code.iterate` 與 `code.perf-loop` 三條無共享狀態之正交工作流門禁，且 `run_gate_p06`（`158L`）與 GFM 表格列掃描重複 | `S6 / S1 / S3` |
| `[P2-01]` | `agents-workflow/agents_workflow/plan_engine.py:L576, L1269, L1381, L1386`；`backlog.py:L178, L183` | `D4` | `[P2]` | 失敗回滾清理路徑以寬泛 `except Exception: pass` / `return False` 靜默吞沒二次 I/O 異常，欠缺結構化警告日誌 | `S4` |
| `[P2-02]` | `agents-workflow/agents_workflow/vscode_providers.py:L506-517, L666, L707-708, L736, L747, L863`；兩模組 `_prof.py` | `D5` | `[P2]` | `vscode_providers.py` 9 處直接呼叫 `ctx.profiler.scope_relative(...)` 而非模組統一防護包裝 `prof_scope(ctx, ...)` | `S3` |
| `[P2-03]` | `agents-workflow/agents_workflow/_validation_cache.py:L22, L87`；`_vfs_cache.py:L62`；`compiler.py:L361`；`releaser.py:L34` | `D4 / D5` | `[P2]` | 12 處函式簽章傳遞裸四元組 `tuple[bool, bool, int, int]` 並以 `[2]`/`[3]` 位置索引存取；2 秒 racy-clean 視窗常數於兩檔重複定義 | `S5 / S3` |
| `[P2-04]` | `agents-workflow/tests/test_releaser_and_locale.py:L117`；`tests/test_base_assets_e2e.py:L40` | `D5` | `[P2]` | 測試 docstring 殘留歷史追蹤工單編號 `W12-P1:`，且 E2E 方法名稱硬編碼過時技能數量 `test_all_16_skills_...`（實為 `>=17`） | `S2` |

---

### 2.4 深度實證剖析、雙重檢證與無損重構處方 (Detailed Prescriptions & Dual-Verified Blast Radius)

#### 1. `[P0-01]` 微核心領域中立性穿透修復（`D5 / D1` $\to$ `S6 / S5`）

`agents-workflow` 作為領域無關之工作流微核心，不得內建任何 `agents-workflow-coding` 專屬階段檔名、需求編號或測試詞彙。經全量掃描，共檢出 **5 處跨層領域洩漏**：

1. **結案摘要路徑硬編碼 `P07_walkthrough.md`**（`yscb/source/agents-workflow/agents_workflow/plan_engine.py:L342-344`）：
   - **實證**：`_resolve_closed_plan_summary_rel` 於第 `342-344` 行寫死 `p07_u = top_u.join("P07_walkthrough.md")`，若存在即優先回傳；然而緊接其後第 `345-355` 行之通用逆向步驟產物迴圈（`for step in reversed(ledger.steps): ...`）本就會自動命中 `code.p07` 所宣告之 `outputs=("P07_walkthrough.md",)`（或 `aw.research` 之 `R{NN}_{topic}.md`、`code.perf-loop` 之 `perf_review.md`）。
   - **無損處方**：直接刪除 `plan_engine.py:L342-344` 之 `p07_u` 特判分支，完全委由既有逆向 `step.outputs` 通用解析，行為對 `code.full` 100% 等價且消除硬編碼。
2. **復原膠囊 `DR-XX` 掃描硬編碼 `P01` 前綴**（`yscb/source/agents-workflow/agents_workflow/plan_engine.py:L1024`）：
   - **實證**：`_build_recovery_capsule` 以 `if ent.is_file and (ent.name.startswith("discuss") or ent.name.startswith("P01")):` 過濾決策紀錄來源檔，使非 `P01` 命名之領域規格檔無法納入復原膠囊，同時將 `P01` 編碼進基底引擎。
   - **無損處方**：改為掃描計畫目錄下 `discuss*.md` 與帳本各 `step.outputs` 所綁定之現存 `.md` 產物（排除 `plan.md` 與 `handoff.md`），兼具領域中立性與完整決策覆蓋。
3. **公開微核心 SDK 夾帶軟體工程需求提取器 `extract_active_requirement_ids`**（`yscb/source/agents-workflow/sdk.py:L506, L564-570, L617`）：
   - **雙重檢證（`ast refs` + `ast grep`）**：`agents-workflow` 生產代碼 **0 處呼叫**此函式；全倉僅 `agents-workflow-coding` 門禁、1 支基底單元測試與 3 處文檔引用。
   - **無損處方**：自 `yscb.agents_workflow.sdk` 移除 `_REQ_ID_RE` 與 `extract_active_requirement_ids`，遷入 `yscb/source/agents-workflow-coding/sdk.py`（或 `agents_workflow_coding/gates.py` 並由 `yscb.agents_workflow_coding.sdk` 匯出）。
   - **同步更新清單（Callers to Update in Sync）**：
     - `yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py:L22, L350, L449, L648`（改由套件內或 `yscb.agents_workflow_coding.sdk` 匯入）；
     - `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py:L41, L103-116`（將 `test_extract_active_requirement_ids_strips_noise` 遷入 `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py`）；
     - `yscb/source/agents-workflow/README.md:L65`、`docs/agents-workflow/coding_pack.md:L58`、`docs/agents-workflow/reference.md:L165`（同步更新 SDK 歸屬說明）。
4. **通用 Markdown 驗證器硬編碼 `P06` 結論詞彙與 `(P01)` 括號規則**（`yscb/source/agents-workflow/agents_workflow/markdown_verifier.py:L8, L70-82, L89, L231, L245`）：
   - **實證**：`_KNOWN_VERDICT_TOKENS` 寫死 `"[測試通過]"`、`"[跳過/免測]"`、`"[SKIPPED/WAIVED]"` 等軟體測試結論標籤，`_PHASE_PAREN_RE = re.compile(r"^p\d+(?:-\d+)?$")` 亦專為 `(P01)`–`(P05)` 尾註設計。
   - **無損處方**：於 `VerifyMarkdownInput`（`sdk.py:L443-453`）新增選配欄位 `allowed_bracket_tokens: tuple[str, ...] = ()`，由 `agents-workflow-coding` 呼叫 `AW_VERIFY_MARKDOWN_REF` 時傳入測試結論白名單（基底僅保留通用 `"[x]"`/`"[ ]"` GFM 核取方塊語法），並將 `_strip_trailing_annotations` 泛化為剝除任意括號附註或交由範本語義錨點比對。
5. **VS Code 監聽遮罩硬編碼 `**/P[0-9]*.md`**（`yscb/source/agents-workflow/contributes/vscode-support.json:L14, L98`）：
   - **無損處方**：將 `watch_globs` 中之 `"**/P[0-9]*.md"` 泛化為計畫空間通用 Markdown 遮罩（或移交 `agents-workflow-coding` 之 `vscode-support` contributes 擴充），確保非 `P01` 命名之工作流產物變更同樣觸發即時視圖刷新。


#### 2. `[P1-01]` `Mode A` 相容轉發匯出、1 行殼層、無循環延遲匯入與死碼全量清除（`D2` $\to$ `S2 / S6`）

經 `python yscb.py ast refs` 與 `python yscb.py ast grep` 全倉雙重檢證，`agents-workflow` 存在 **34 項**可於 `Mode A` 直接清除或收斂至真實定義源之冗餘符號與殼層：

| 類別 | 所在位置 (`file:line`) | 涉及符號清單 | 雙重檢證結果與同步更新清單 (Callers to Update in Sync) |
| :--- | :--- | :--- | :--- |
| **零引用相容轉發匯出（共 21 項）** | `agents-workflow/agents_workflow/compiler.py:L18, L41-74, L821-859` | `CompiledFileArtifact`、`_DocCompileInput`、`_MAX_LIVENESS_PASSES`、`_MAX_SKILL_DESCRIPTION_CHARS`、`_MAX_STAGE_PASSES`、`_apply_char_edits`、`_canonical_json`、`_classify_enclosing_region`、`_compile_all_tiers`、`_compile_skill_companions_and_other_tiers`、`_decode_uri`、`_dispatch_macro_batch`、`_group_entry_projections`、`_group_skills_dirs`、`_merge_target_values`、`_read_dir_children`、`_read_dir_children_bytes`、`_read_dir_children_text`、`_remap_donor_uri`、`_run_stage_batch`、`_validate_macro_registry` | 全倉 377 支 `.py` 檔 **0 處**經由 `compiler` 匯入，且 `compiler.py` 自身 **0 處呼叫**；自 `compiler.py` 匯入區與 `__all__` **直接刪除**（保留於真實定義源 `compiler_state.py` / `compiler_stages.py`）。 |
| **內部穿透轉發匯出（共 6 項）** | `agents-workflow/agents_workflow/compiler.py:L42, L52, L54-55, L63-64, L822-858` | `DonorCompileOverlay`、`_LoadedPackagingState`、`_load_locale_key_sets`、`_load_packaging_state`、`_standard_output_name`、`_template_output_name` | **0 跨模組引用**；將內部與測試匯入直接改指 `compiler_state` / `compiler_stages` 並自 `compiler.__all__` 移除：`dev_validator.py:L23`（`DonorCompileOverlay`）、`packaging_cli.py:L41-44`（`_load_locale_key_sets`、`_load_packaging_state`、`_standard_output_name`、`_template_output_name`）、`plan_engine.py:L72`（`_load_packaging_state`）、`tests/test_compiler_and_releaser.py:L141, L214, L509, L573, L590`。 |
| **1 行延遲匯入轉發殼（共 2 項）** | `agents-workflow/agents_workflow/releaser.py:L38-47` | `_load_packaging_state(ctx)`（`L38-41`）、`compile_workspace_bundle(ctx)`（`L44-47`） | `releaser` $\to$ `compiler` / `compiler_state` **0 循環依賴**；刪除 2 個 1 行包裝函式，改為 `releaser.py` 頂層直接匯入（`releaser.py:L807, L853, L861` 呼叫端與 `tests/test_compiler_and_releaser.py:L842-843, L874-875` 之 `mock.patch("agents_workflow.releaser.*")` 命名空間保持相容）。 |
| **1 行別名轉發殼（1 項）** | `agents-workflow/agents_workflow/plan_engine.py:L418-420` | `_sync_vscode_plans_snapshot(ctx)` | 僅 1 行轉呼叫 `refresh_vscode_plans_snapshot(ctx)`；刪除殼層並於 `plan_engine.py:L428, L436, L585, L640, L670, L927, L948, L1101, L1318` 直接呼叫 `refresh_vscode_plans_snapshot(ctx)`；同步更新 `tests/test_foundation_and_markdown.py:L1561` 之 `mock.patch` 目標字串。 |
| **無循環函式內延遲匯入（1 項）** | `agents-workflow/agents_workflow/i18n.py:L88` | `from ._config_inspect import inspect_module_config_live` | `_config_inspect.py` 僅依賴 `core.surface.sdk`（**0 反向依賴 `i18n`**）；提升至 `i18n.py` 頂層匯入。 |
| **零引用死欄位與常數（共 3 項）** | `ast_adapter.py:L85-87`；`vscode_dtos.py:L144, L155, L157-158, L170-171` | `RegionCacheState.hydrated_engine_fp`、`HAS_VSCODE_SUPPORT_SDK`、`VIEW_PROTOCOL_VERSION` | `ast refs` + `ast grep` 雙重確認全倉 **0 讀取／0 外部匯入**；直接刪除死欄位與未使用匯出常數。 |

#### 3. `[P1-02]` 跨檔與跨模組重複邏輯收斂（`D3` $\to$ `S3`）

1. **Core 契約編譯 IPC 線路 DTO 逐字重複**：`_config_inspect.py:L31-44, L52-56` 與 `dev_validator.py:L40-53, L61-65` 重複定義完全相同之 `_CoreCompileContractsReq`、`_CoreCompileContractsResp` 與 `TaskRef("core.compile_contracts")`。應統一收斂至 `_config_inspect.py`（與既有 `_CoreSystemViewWire` 並列）並供 `dev_validator.py` 複用。
2. **`PlanState` 型別字面量雙重定義**：`_cli_dtos.py:L21` 與 `plan_ledger.py:L19` 各自宣告 `Literal["ACTIVE", "PAUSED", "IDLE", "CLOSED"]`；應由 `_cli_dtos.py`（L0 契約層）單一匯出供 `plan_ledger.py` 引用。
3. **CommonMark 圍欄掃描狀態機重複**：`autonum.py:L36, L96-118`（`_scan_heading_levels_by_line`）重新手寫 CommonMark 圍欄開關迴圈；應直接複用 `sdk.py:L519-539` 之 `mask_fenced_code_lines(lines)`，再於非圍欄行匹配 `_ATX_HEADING_RE`，縮減狀態分支並保證縮排／反引號長度規則一致。
4. **Markdown 區段有效行與子欄位檢驗跨模組重複**：`builtins_plan_hooks.py:L1044-1053` 之 `_meaningful_body_lines` 與 `agents-workflow-coding/agents_workflow_coding/gates.py:L989-997` 之 `_meaningful_section_lines`、`builtins_plan_hooks.py:L383-423` 之 `_check_revision_section_fields` 與 `gates.py:L881-911` 之 `_verify_iterate_rev_sections` 空欄位掃描、以及 `markdown_verifier.py:L148-156` 之 `_display_uri_rel_to_project` 與 `gates.py:L367-380` 之 `_format_template_ref` 高度同構。建議將純文字「圍欄遮罩後有效內容行過濾」與「清單鍵值子欄位非空掃描」提升為 `yscb.agents_workflow.sdk` 通用純函式原語，消除跨模組複製貼上。

#### 4. `[P1-03]` `builtins_plan_hooks.py`（`1,357L`）正交職責拆分與範本降級骨架統一（`D1 / D3` $\to$ `S6 / S3`）

- **正交軸診斷**：`builtins_plan_hooks.py` 匯聚四組完全無共享狀態、無共用鎖且分屬不同工作流演進軸之無狀態鉤子：① 基礎通用產物／討論／交接／封存／待辦（`L123-325`、`L848-878`）；② 修訂與專題調研（`REV-NN` `L328-627`、`R{NN}` `L630-845`）；③ 動態子計畫（`sub-plan` `L881-1028`）；④ 自主批次工作流（`aw.batch` 與 `DI-XX` 處置矩陣 `L1031-1357`）。
- **重複骨架與真實邊界瑕疵**：`run_check_discuss`（`L212-267`）、`_check_research_section`（`L723-817`）與 `_verify_batch_carrier_sections`（`L1178-1221`）重複實作「若 `aw.template://...` 存在則呼叫 `verify_markdown_document`，否則執行字串降級檢查」。更關鍵的是，`run_check_discuss` 降級分支第 `253` 行直接對全文執行 `_PLACEHOLDER_RE.search(text)` 而**未先遮罩圍欄程式碼區塊**（與 `_scan_placeholders_and_comments` 不一致），導致 `discuss.md` 程式碼範例內含 `[...]` 時在無範本環境誤判失敗。
- **無損處方**：① 依 `S6` 按正交工作流家族拆分為 `hooks_core.py`、`hooks_research_revision.py` 與 `hooks_batch_subplan.py`（由 `module_entry.py` 與 `plan_queries.py` 直接綁定）；② 抽離統一之 `_verify_against_optional_template(...)` 輔助函式，降級分支統一呼叫經圍欄遮罩之 `_scan_placeholders_and_comments`。


#### 5. `[P1-04]`–`[P1-09]` 高複雜度管線分解、參數團塊封裝與擴充包門禁正交化（`D1 / D3 / D4` $\to$ `S1 / S3 / S4 / S5 / S6`）

1. **`[P1-04]` `macro_parser.py::parse_macro_invocations`（`L279-585`，`307L`，5 層巢狀 $\to$ `S1 / S4`）**：
   - 單一外層 `while pos < n:` 迴圈同時維護字元索引、UTF-8 位元組偏移、行號推進、AST 外層不透明區間跳躍、內層單行反引號遮罩與 `@{fn}(...)` 調用解析。應抽離具名游標 `_LineAndByteCursor` 與三個單一職責步驟函式 `_consume_opaque_span_step`、`_consume_inner_backtick_shield_step`、`_consume_parseable_span_step`，將主迴圈壓縮至 `<=40L`、巢狀降至 `<=3` 層，100% 保留獨立巨集行換行吞噬與錯誤行列座標語義。
2. **`[P1-05]` `compiler_stages.py` 18–19 參數資料團塊與多階段批次函式（`L307-506, L612-1067` $\to$ `S5 / S1`）**：
   - `_compile_all_tiers`（`L612-867`，19 個參數、`256L`）與 `_compile_skill_companions_and_other_tiers`（`L870-1067`，18 個參數、`198L`）重複傳遞 `pkg`、`active_targets`、`skills_by_dir`、`entry_groups`、`macro_reg`、`locale_key_sets`、`std_names`、`tmpl_names` 等整組編譯環境。應封裝為不可變 `@dataclass(frozen=True) class _TierCompilePlan`（`S5`，將兩函式簽章收斂至 `<=4` 個參數），並將 `_run_stage_batch`（`L307-506`，`200L`，5 層巢狀）按「區域分類查詢 $\to$ 巨集批次求值 $\to$ 字元編輯套用 $\to$ 收斂上限診斷」拆為 4 個單一抽象層級輔助函式（`S1`）。
3. **`[P1-06]` `releaser.py` 物化主流程與來源指紋收集分解（`L172-274, L838-1076` $\to$ `S1`）**：
   - 嚴守「三不拆門禁」保留單一 `releaser.py` 檔案；於檔內將 `materialize_workspace_bundle`（`L838-1076`，`239L`，5 層巢狀）分解為 `_retire_obsolete_artifacts`、`_write_desired_artifacts` 與 `_persist_release_manifest` 三階段，並將 `_collect_source_uris`（`L172-274`，`103L`，5 層巢狀）拆出 `_collect_skill_source_uris` 與 `_collect_installed_module_contract_uris`，使主幹成為一目了然之交易協調序列。
4. **`[P1-07]` `plan_engine.py` 前沿檢查迴圈、搜尋閉包與常數分派表收斂（`L125-150, L674-879, L1401-1498` $\to$ `S1 / S4`）**：
   - 嚴守「三不拆門禁」保留單一 `plan_engine.py` 狀態機；於檔內將 `_run_plan_check_scoped`（`L674-879`，`206L`）拆分為 `_reverify_passed_steps_anti_tamper`（防偽回退階段）與 `_advance_frontier_loop`（前沿自動推進階段）；將 `run_plan_search`（`L1401-1498`）內嵌之 4 個具狀態閉包（`_push`、`_scan_text`、`_walk_plan_dir`、`_scan_backlog_md`，巢狀達 5 層）搭配顯式 `_SearchAccumulator` 提升為模組級純輔助函式；並將 `plan_engine.py:L125-150`（`_invoke_prepare`）、`plan_queries.py:L83-118`（`invoke_gate`）與 `compiler_stages.py:L235-304`（`_dispatch_macro_batch`）之線性 `if tid == ...:` 鏈改為 `Final` 字典常數分派表（`S4`）。
5. **`[P1-08]` `vscode_providers.py` 計畫目錄掃描去重與視圖組裝 SLAP 分解（`L169-221, L341-501, L504-701` $\to$ `S3 / S1`）**：
   - `_scan_plans_with_files`（`L169-221`）與 `plan_ledger.list_active_plan_dirs`（`plan_ledger.py:L293-317`）重複實作 `aw.plans://` 目錄列舉與排除規則（可合併為共用帶快取檔案集選項之單一掃描器）；`build_plans_view_response`（`L504-701`，`198L`）應拆出 `_build_active_top_plan_card`、`_build_active_subplan_card` 與 `_build_inactive_plan_row`；`_build_backlog_section`（`L341-501`，`161L`）應按 `QUEUE.md`、`TODO.md`、`plans/roadmap` 拆為三個獨立建構函式。
6. **`[P1-09]` `agents-workflow-coding/agents_workflow_coding/gates.py`（`1,543L`）正交工作流拆分與表格掃描統一（`D1 / D3` $\to$ `S6 / S1 / S3`）**：
   - `gates.py` 中 11 個門禁與 1 個準備鉤子均為**純無狀態檢查函式**（0 模組級可變狀態、0 共用鎖），卻將三條獨立演進之工作流綁於單一 `1,543L` 巨型檔案。應依 `S6` 按正交工作流軸拆分為：
     - `gates_full.py`（`code.full` 之 `_resolve_phase_carrier` 與 `run_gate_p01`–`run_gate_p07`，原 `L131-735`），並將 `run_gate_p06`（`L564-721`，`158L`）分解為載體結構驗證、合併／獨立模式追蹤對帳與 `§2` 實測紀錄表驗證三段；
     - `gates_iterate.py`（`code.iterate` 之 `run_prepare_iterate_dev` 與 `run_gate_iterate_dev`，原 `L738-982`）；
     - `gates_perf.py`（`code.perf-loop` 之 `run_gate_perf_preflight`、`run_gate_perf_run`、`run_gate_perf_review`，原 `L985-1543`）；
     - `_gate_helpers.py`（共用 RPC 驗證呼叫、區段切分及統一之 GFM 表格資料列解析器，收斂 `_verify_p06_sec2_execution_log:L492-561` 與 `_verify_perf_review_sec1:L1381-1437` 之重複表格管線掃描）。

#### 6. `[P2-01]`–`[P2-04]` 局部防禦收斂與工程衛生清理（`D4 / D5` $\to$ `S2 / S3 / S4 / S5`）

- **`[P2-01]` 回滾異常窄化與日誌記錄**：將 `plan_engine.py:L576, L1269, L1381, L1386` 與 `backlog.py:L178, L183` 回滾清理中靜默吞沒之 `except Exception:` 收斂為 `except (OSError, ValueError, YscbError) as cleanup_err:`，並透過 `ctx.logger.warning(...)` 留下可觀測軌跡（不掩蓋原始主異常）。
- **`[P2-02]` 探針包裝一致性**：將 `vscode_providers.py:L506, L507, L517, L666, L707, L708, L736, L747, L863` 共 9 處直接呼叫 `ctx.profiler.scope_relative(...)` 統一改用 `prof_scope(ctx, ...)`，與兩模組其餘檔案及單元測試輕量 `_Ctx` 替身保持一致。
- **`[P2-03]` 結構化 `VfsStatTuple` 與常數去重**：於 `_vfs_cache.py` 定義 `class VfsStatTuple(NamedTuple): exists: bool; is_file: bool; size: int; mtime_ns: int`，取代 `_validation_cache.py`、`_vfs_cache.py` 與 `compiler.py` 共 12 處裸 `tuple[bool, bool, int, int]` 及 `[2]`/`[3]` 魔術索引；同時將 `_validation_cache.py:L22` 之 `_RACY_CLEAN_NS` 與 `releaser.py:L34` 之 `_RACILY_CLEAN_WINDOW_NS`（均為 `2_000_000_000`）收斂至 `_vfs_cache.py` 單一常數。
- **`[P2-04]` 測試歷史工單標籤與過時技能數命名清理**：移除 `yscb/source/agents-workflow/tests/test_releaser_and_locale.py:L117` docstring 中之 `W12-P1:` 工單前綴，並於合併 `test_base_assets_e2e.py:L40` 時將過時之 `16_skills` 命名改為領域中立之 `test_base_skills_4_hosts_release_e2e`。

---

### 2.5 反向反詰與偽陽性排除紀錄 (Adversarial Falsification & False-Positive Exclusions)

為嚴守 `CodeQualityStandards.md` 四大防過度設計護欄，以下 5 項初篩候選經跨空間反向查證後**確認為合法設計並予以排除**：

1. **`scaffold_outputs` 與 `check_outputs` 內建鉤子**（`builtins_plan_hooks.py:L123-187`、`module_entry.py:L374-383`）：雖未出現於第一方預設 `contributes/agents-workflow.json`，但經 `ast grep` 查證為 `assets/skills/skill-creator/references/extension-guide.md:L88-89` 與 `docs/agents-workflow/plan_engine.md:L50, L65` 明文承諾供第三方／專案自訂步驟綁定之公開通用鉤子，**嚴禁誤刪**（惟須補齊直接單元測試，詳 `ET-03`）。
2. **三組生命週期事件常數與載荷**（`sdk.py:L420-428`：`AW_STEP_PASSED_EVENT`、`AW_PLAN_COMPLETED_EVENT`、`AW_PLAN_ARCHIVED_EVENT`）：均由 `plan_engine.py:L745, L842, L1103, L1395` 實際發射並宣告於 `manifest.json` 公開事件契約，供下游擴充訂閱，**非死碼**。
3. **`vscode_providers.py` 直接存取 `ctx.profiler.scope_relative` 之嚴重度降級**：經 `ast slice` 查驗 `core/execution/runtime/contracts.py::TaskContext.profiler`（`L876-878`），正式執行期若未注入探針會回傳 `NullProfiler()` 而非 `None`，故正式環境不會觸發 `AttributeError`，因此由 `P0/P1` 降級為 `[P2-02]` 慣例一致性收斂。
4. **`module_entry.py` 與 `plan_groups.py` 任務處理器內局部匯入**：Core 2.0 於冷啟動載入 `module_entry.py` 掃描 `@task` 裝飾器與 `compile_contracts` 時，延遲匯入重型 `compiler`/`releaser`/`plan_engine` 可避免無關 CLI 指令承受全量模組載入開銷，且經查證 0 循環依賴掩蓋，屬合法架構慣例。
5. **`vscode_dtos.py:L43-139` 之 `_Fallback*` 鏡像資料類別**：當輕量環境未安裝選配模組 `vscode-support` 時（`manifest.json:L15-18` 為 `optional_dependencies`），此鏡像確保無頭模式與離線快照寫入 100% 正常運作，屬必要選配隔離設計。


---

### 2.6 測試套件六大異味審計 (T-01–T-06)

針對 `yscb/source/agents-workflow/tests/`（7 支 `.py` 檔，含 `__init__.py` 與 6 支測試模組共 77 支 `test_*` 方法）與 `yscb/source/agents-workflow-coding/tests/`（1 支 `.py` 檔共 14 支 `test_*` 方法，合計 **8 檔 / 91 方法 / 7,897L**）逐行審計結果如下：

1. **`[T-01]` 空洞／寬鬆斷言與內聯替身氾濫（Lenient Assertions & Mock Over-Proliferation）**：
   - **布林真值與 `or` 寬鬆斷言**：`test_plan_engine_and_backlog.py:L1608` 僅斷言 `self.assertTrue(bool(add_out.frontier_guides))` 而未驗證具體指引錨點；`L1860` 僅斷言 `self.assertTrue(bool(c_tamper.frontier_outputs) or bool(c_tamper.frontier_skills))`；`test_compiler_and_releaser.py:L1214` 僅以 `any(...)` 模糊比對孤兒目標列印。應收緊為精確欄位值與錯誤碼斷言。
   - **30 個方法內手寫 `_Vfs`／`_Ctx` 替身類別與簡化版 RPC 模擬**：`test_compiler_and_releaser.py`（10 個）、`test_foundation_and_markdown.py`（9 個）與 `test_plan_engine_and_backlog.py`（11 個）於測試方法內部重複宣告區域 `_Vfs`/`_FakeVfs`/`_MemVfs`/`_Ctx` 類別；`test_aw_coding_gates_and_e2e.py:L1032-1068` 之 `_UnitGateCtx.call` 更以簡化正規表示式模擬 `AW_VERIFY_MARKDOWN_REF`（跳過真實 AST 區域遮罩與雙語標題語義比對）。應抽離共用輕量記憶體測試輔助模組 `_aw_test_doubles.py`，並讓 `TestAwCodingGateUnit` 直接委派真實純邏輯驗證函式或標準結構夾具。
2. **`[T-02]` 檔案碎片化、類別錯置、重型沙箱浪費與超長測試（Fragmentation, Misplacement & Mega-Tests）**：
   - **2 支碎片檔待合併**：`test_compiler_cache_and_frontmatter.py`（`685L`，混放 3 支 frontmatter 測試、2 支零磁碟 I/O 卻繼承重型 `WorkspaceTestFixture` 之記憶體快取單元測試 `L167-280, L567-605`、1 支重複 `shutil.copytree` 之 `dev_validator` 測試與 3 支 `releaser` 短迴路測試）與 `test_base_assets_e2e.py`（`226L`，單一方法重複執行 4 宿主 `release_cmd` 與 `aw.research` 流程）應 1:1 併入對應子系統主測試檔。
   - **保留檔內跨子系統錯置**：`TestAstRegionDiskCacheFingerprintUnit`（`test_foundation_and_markdown.py:L1150-1573`）塞入 `backlog`（`L1215`）、`dev_validator`（`L1302`）、`revision`（`L1331`）與 `promote/plan_new`（`L1457`）共 4 支非 AST 測試；`TestAwVerifyMarkdownService` 混入 `compile_cmd`（`L861`）與 `dev_validator`（`L885`）；`TestMacroParserLogic`（`test_compiler_and_releaser.py`）混入 `plan_engine._resolve_model_label`（`L306`）與 `releaser` 測試（`L570, L798`）；`TestWorkflowDagAndLedgerLogic`（`test_plan_engine_and_backlog.py:L274`）混入 `ast_adapter` 區域快取測試，且 `L182, L247, L1617` 透過 `plan_engine` 間接匯入 `plan_queries` 符號。
   - **超長巨型測試與重複全量 `release_cmd` 啟動**：`test_aw_coding_gates_and_e2e.py` 中 4 支 E2E 方法長達 `134–230L`（`L137-271`、`L276-465` 內含 `L281-311` 重複測基底 `aw.research@ipc`、`L590-819` 單方法 `230L` 串聯全部 `perf-loop` 正負案例、`L1631-1764`），每支皆重新觸發完整多宿主編譯物化；`test_plan_engine_and_backlog.py` 中 `L924-1107`（`184L`）與 `L1401-1571`（`171L`）亦串聯過多獨立生命週期情境。
3. **`[T-03]` 歷史墓碑斷言（Historical Tombstones）**：
   - `test_base_assets_e2e.py:L67-69` 針對早已移除之舊版巨集前綴 `("__@{", "__${", "__#{", "__%{")` 執行墓碑式 `assertNotIn`；`test_foundation_and_markdown.py:L941` 針對舊版已廢棄標題字串 `"標準工作流"` 執行負向墓碑斷言。應改為斷言現行巨集零殘留與現行欄位契約。
4. **`[T-04]` 反向跨層耦合與脆弱文案字串掃描（Upward Coupling & Fragile Prose Grep）**：
   - **基底測試反向耦合選配與下游模組**：`test_base_assets_e2e.py:L116, L119` 於 `agents-workflow` 基底測試中硬性斷言選配模組 `dev` 貢獻之 `"manual-yscb-dev"` 技能存在；`test_foundation_and_markdown.py:L103-116` 於基底測試驗證軟體工程需求 ID 提取器 `extract_active_requirement_ids`。
   - **編譯產物英文散文句型耦合**：`test_aw_coding_gates_and_e2e.py:L175-269` 以硬編碼英文長句（如 `"defaults to main-agent sequential inline"`、`"Profiling instrumentation"`）掃描技能 Markdown，一旦潤飾提示詞文案即無故斷裂；應改為驗證結構化 frontmatter、巨集條件剪枝標記與檔案存在性矩陣。
5. **`[T-05]` 工作區污染檢查（Workspace Pollution）**：**100% 通過（0 違規）**。全數 8 支測試檔均嚴格運行於 `LogicalTestFixture` 或隔離沙箱 `WorkspaceTestFixture`，零寫入真實倉庫目錄、零殘留背景執行緒或檔案鎖。
6. **`[T-06]` 負向與錯誤邊界覆蓋缺口（Missing Negative & Boundary Cases，`ET-01`–`ET-08`）**：

| 缺口編號 | 目標生產模組與行號 | 待補齊之負向／邊界測試場景 | 目標歸屬測試檔 |
| :---: | :--- | :--- | :--- |
| `[ET-01]` | `compiler_stages.py:L483-490, L916-940` | `@{include}`／`@{slot}` 遞迴展開觸及 `_MAX_STAGE_PASSES=8` 上限之明確失敗診斷，以及伴隨檔活性不動點 `_MAX_LIVENESS_PASSES=4` 收斂邊界 | `test_compiler_and_releaser.py` |
| `[ET-02]` | `module_entry.py:L188-204, L207-230` | `_rematerialize_on_event` 於 `auto_sync=True` 編譯失敗時拋出 `BUSINESS_FAILURE`、`auto_sync=False` 靜默跳過，以及 `on_module_removing` 排除目標模組映射過濾 | `test_releaser_and_locale.py` |
| `[ET-03]` | `builtins_plan_hooks.py:L123-187` | 公開通用鉤子 `run_scaffold_outputs`（缺 `outputs` 回 `MISSING_PARAM`、無範本回退最小標題）與 `run_check_outputs`（缺檔回 `NOT_STARTED`、含佔位符回 `IN_PROGRESS`、空檔回 `FAIL`）直接單元測試 | `test_plan_engine_and_backlog.py` |
| `[ET-04]` | `builtins_macros.py:L217-250` | `eval_macro_slot` 同時出現兩個 `mode="replace"` 貢獻衝突、非法 `InsertSpec`（`uri` 與 `const` 同時設定或全空）與缺失插入檔 URI 之錯誤診斷 | `test_compiler_and_releaser.py` |
| `[ET-05]` | `compiler_state.py:L550-562`；`releaser.py:L970-1020` | `_group_entry_projections` 跨活躍 target 同一 `output_path` 投影規格衝突失敗，以及 `mode="copy"`（`entry_copy`）物化／唯讀權限／`.gitignore` 退役閉環 | `test_compiler_and_releaser.py` / `test_releaser_and_locale.py` |
| `[ET-06]` | `markdown_verifier.py:L302-348, L488` | `verify_markdown_document` 針對 `MISSING_FILE`、`MISSING_TEMPLATE`、缺失頂層 `# ` 標題（`HEADER`）及缺失 H2 `<50%` 時 `QUICK_PATCH` 分級提示 | `test_foundation_and_markdown.py` |
| `[ET-07]` | `plan_engine.py:L1063-1079, L1404-1408` | `run_plan_resume` 攔截含未替換佔位符之未完成 `handoff.md`（`BUSINESS_FAILURE`），以及 `run_plan_search` 拒絕空白查詢或 `limit < 1`（`CONFIG_INVALID`） | `test_plan_engine_and_backlog.py` |
| `[ET-08]` | `agents-workflow-coding/gates.py:L211-215, L389-403` | `_call_verify_md` 於 `AW_VERIFY_MARKDOWN_REF` 回傳 `ok=False` 時轉譯 `[VERIFY_ERROR]`，以及獨立模式 `run_gate_p02` 缺失伴隨檔 `P06_test_plan.md` 時回傳 `FAIL [COMPANION]` | `test_aw_coding_gates_and_e2e.py` |

---

### 2.7 測試檔案級與方法級 1:1 收斂映射總表 (1:1 File & Method-Level Consolidation Map)

#### 1. 檔案級 1:1 收斂決策表（全數 8 支測試 `.py` 檔：`Keep: 6`、`Merge: 2`、`Delete: 0`）

| 現有測試檔案路徑 | 行數 / 方法數 | 命中異味 | 處置決策 | 目標 canonical 歸屬與收斂動作 |
| :--- | :---: | :---: | :---: | :--- |
| `yscb/source/agents-workflow/tests/__init__.py` | `3L` / `0` | 無 | `[Keep]` | 保留套件初始化標記檔（未來可增補非 `test_*` 之共用記憶體替身模組 `_aw_test_doubles.py`）。 |
| `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` | `1,573L` / `19` | `T-01, T-02, T-03, T-04, T-06` | `[Keep]` | 保留為 L0/L1 原語、`markdown_verifier` 與 `ast_adapter` 主測試檔；移出 8 支錯置方法，接收 1 支 `ast_adapter` 測試並補齊 `ET-06`。 |
| `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py` | `1,374L` / `20` | `T-01, T-02, T-06` | `[Keep]` | 收斂為編譯管線、巨集解析、快取與 `dev_validator` 主測試檔；移出 3 支計畫／物化方法，吸收 `test_compiler_cache_and_frontmatter.py` 6 支與 `test_foundation_and_markdown.py` 3 支方法並補齊 `ET-01, ET-04, ET-05a`。 |
| `yscb/source/agents-workflow/tests/test_compiler_cache_and_frontmatter.py` | `685L` / `9` | `T-02` | `[Merge]` | 全數 9 支方法 1:1 併入 `test_compiler_and_releaser.py`（6 支，其中 2 支改掛輕量 `LogicalTestFixture`）與 `test_releaser_and_locale.py`（3 支），合併後移除此碎片檔。 |
| `yscb/source/agents-workflow/tests/test_releaser_and_locale.py` | `406L` / `6` | `T-02, T-06` | `[Keep]` | 擴充為物化發布、新鮮度短迴路、語系與自動編號主測試檔；吸收 6 支物化／4 宿主發布方法，移除 `W12-P1` 標籤並補齊 `ET-02, ET-05b`。 |
| `yscb/source/agents-workflow/tests/test_base_assets_e2e.py` | `226L` / `1` | `T-02, T-03, T-04` | `[Merge]` | 剝除舊版 `__@{` 墓碑與選配 `manual-yscb-dev` 反向耦合後，將 4 宿主基底物化驗證併入 `test_releaser_and_locale.py`，編譯範本 `aw.research` 驗證併入 `test_plan_engine_and_backlog.py`，移除此單方法碎片檔。 |
| `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py` | `1,866L` / `22` | `T-01, T-02, T-06` | `[Keep]` | 保留為計畫 DAG、帳本狀態機、鉤子、待辦儲備與 VS Code 視圖主測試檔；移出 1 支 `ast_adapter` 測試，吸收 5 支計畫／儲備方法，拆解超長 E2E 並補齊 `ET-03, ET-07`。 |
| `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` | `1,764L` / `14` | `T-01, T-02, T-04, T-06` | `[Keep]` | 保留為擴充包唯一主測試檔；吸收 `extract_active_requirement_ids` 單元測試，移除散文句型 grep 與重複 `aw.research@ipc` 區塊，接通真實 Markdown 驗證邏輯並補齊 `ET-08`。 |

#### 2. 方法級 1:1 完整收斂映射表（涵蓋全數 91 支 `test_*` 方法）

| 來源檔案與測試類別 | 現有測試方法（行號） | 異味標記 | 1:1 處置動作與目標檔案 (`target_file :: Action`) |
| :--- | :--- | :---: | :--- |
| `test_base_assets_e2e :: TestBaseAssetsAndMultiHostE2E` | `test_all_16_skills_4_hosts_and_compiled_template_plan_e2e` (`L40-226`) | `T-02, T-03, T-04` | **Split & Merge** $\to$ 刪除 `__@{` 墓碑與 `"manual-yscb-dev"` 耦合；4 宿主發布斷言併入 `test_releaser_and_locale.py::test_base_skills_4_hosts_release_e2e`，`aw.research` 範本流程併入 `test_plan_engine_and_backlog.py`。 |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_stage2_quoted_description_and_if_guard_pass` (`L34-79`) | `T-02` | **Move** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_unquoted_colon_in_description_fails_compile` (`L82-110`) | `T-02` | **Move** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_description_angle_brackets_and_length_cap_rejected` (`L113-165`) | `T-02` | **Move** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_donor_source_hash_cache_racy_clean_and_clear` (`L167-280`) | `T-01, T-02` | **Move & Rebase** $\to$ `test_compiler_and_releaser.py`（改繼承 `LogicalTestFixture` + 共用 `_aw_test_doubles`，免除無謂沙箱啟動） |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_validate_module_contributes_donor_isolation_and_local_config_invalidation` (`L284-357`) | `T-02` | **Merge** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator`（共用 donor 夾具建置輔助） |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_fast_short_circuit_freshness_catches_mutations_deletions_and_new_files` (`L361-460`) | `T-02` | **Move** $\to$ `test_releaser_and_locale.py::TestReleaserAndLocaleIntegration` |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_target_mutate_invalidates_warm_vfs_gen_cache_after_aging_config` (`L464-565`) | `T-02` | **Move** $\to$ `test_releaser_and_locale.py::TestReleaserAndLocaleIntegration` |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_compile_cache_vfs_gen_invalidation_and_aw_cfg_change_guard` (`L567-605`) | `T-02` | **Move & Rebase** $\to$ `test_compiler_and_releaser.py`（純記憶體 `LogicalTestFixture` 快取單元類別） |
| `test_compiler_cache_and_frontmatter :: TestCompilerStrictFrontmatter` | `test_fast_short_circuit_rejects_mismatched_manifest_active_targets` (`L608-685`) | `T-01, T-02` | **Move** $\to$ `test_releaser_and_locale.py::TestReleaserAndLocaleIntegration` |
| `test_releaser_and_locale :: TestReleaserAndLocaleIntegration` | `test_release_source_fingerprint_short_circuit_and_self_heal` (`L35-113`) | 無 | **Keep** $\to$ `test_releaser_and_locale.py` |
| `test_releaser_and_locale :: TestReleaserAndLocaleIntegration` | `test_diagnostics_only_validation_disk_cache_and_isolation` (`L116-175`) | `P2-04` | **Keep & Clean** $\to$ `test_releaser_and_locale.py`（清除 docstring `W12-P1:` 工單標籤） |
| `test_releaser_and_locale :: TestReleaserAndLocaleIntegration` | `test_auto_sync_freshness_health_check_and_mismatched_markers` (`L178-210`) | 無 | **Keep** $\to$ `test_releaser_and_locale.py` |
| `test_releaser_and_locale :: TestReleaserAndLocaleIntegration` | `test_auto_locale_templates_fallback_agents_lang_and_cache_invalidation` (`L214-282`) | 無 | **Keep** $\to$ `test_releaser_and_locale.py` |
| `test_releaser_and_locale :: TestReleaserAndLocaleIntegration` | `test_autonum_post_if_pruning_per_target_literal_and_invalid_style` (`L285-355`) | 無 | **Keep** $\to$ `test_releaser_and_locale.py` |
| `test_releaser_and_locale :: TestReleaserAndLocaleIntegration` | `test_disable_model_invocation_projection_and_shared_dir_guard` (`L359-406`) | 無 | **Keep** $\to$ `test_releaser_and_locale.py` |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_nested_literal_ignore_and_if_branches` (`L71-115`) | 無 | **Keep** $\to$ `test_compiler_and_releaser.py::TestMacroParserLogic` |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_parser_rejects_missing_parens_unclosed_and_type_mismatch` (`L117-134`) | 無 | **Keep** $\to$ `test_compiler_and_releaser.py::TestMacroParserLogic` |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_donor_overlay_equivalence_verifier` (`L136-252`) | `T-01, T-02` | **Keep & Retarget** $\to$ `test_compiler_and_releaser.py::TestCompilerOverlayAndCacheUnit`（改直連 `compiler_state` + `_aw_test_doubles`） |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_validate_donor_workflow_strips_sole_owned_steps_preserves_merged_workflows` (`L254-304`) | `T-02` | **Keep & Reclass** $\to$ `test_compiler_and_releaser.py::TestCompilerOverlayAndCacheUnit` |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_model_env_label_and_macro_path_donor_remap` (`L306-405`) | `T-01, T-02` | **Split** $\to$ `_resolve_model_label` 斷言（`L306-320`）移入 `test_plan_engine_and_backlog.py`；`macro_path` donor 重映射保留於 `test_compiler_and_releaser.py` |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_dev_validator_multi_contrib_chain_and_include_guard` (`L407-501`) | `T-01, T-02` | **Keep & Reclass** $\to$ `test_compiler_and_releaser.py::TestCompilerOverlayAndCacheUnit` |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_standalone_macro_affix_and_list_output_names` (`L503-568`) | `T-01` | **Keep & Retarget** $\to$ `test_compiler_and_releaser.py::TestMacroParserLogic`（改自 `compiler_state` 匯入 `_LoadedPackagingState`） |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_non_cacheable_release_bypasses_short_circuit` (`L570-586`) | `T-02` | **Move** $\to$ `test_releaser_and_locale.py::TestReleaserUnit`（`LogicalTestFixture`） |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_load_locale_key_sets_respects_donor_overlay` (`L588-619`) | `T-01, T-02` | **Keep & Retarget** $\to$ `test_compiler_and_releaser.py::TestCompilerOverlayAndCacheUnit`（改直連 `compiler_state`） |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_merge_donor_overlay_strips_deleted_assets_by_provenance` (`L621-673`) | `T-02` | **Keep & Reclass** $\to$ `test_compiler_and_releaser.py::TestCompilerOverlayAndCacheUnit` |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_vfs_json_cache_records_deps_and_validation_cache_racy_clean_hashes` (`L675-796`) | `T-01, T-02` | **Keep & Reclass** $\to$ `test_compiler_and_releaser.py::TestCompilerOverlayAndCacheUnit`（共用 `_aw_test_doubles`） |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_releaser_restores_readonly_on_delete_error_and_self_uninstall_cleanup` (`L798-923`) | `T-01, T-02` | **Move** $\to$ `test_releaser_and_locale.py::TestReleaserUnit`（`LogicalTestFixture`） |
| `test_compiler_and_releaser :: TestMacroParserLogic` | `test_module_three_tier_cache_invalidation` (`L925-950`) | `T-02` | **Keep & Reclass** $\to$ `test_compiler_and_releaser.py::TestCompilerOverlayAndCacheUnit` |
| `test_compiler_and_releaser :: TestCompilerReleaserAndValidator` | `test_multi_target_release_affix_soft_unmerge_and_gitignore` (`L959-1054`) | 無 | **Keep** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_compiler_and_releaser :: TestCompilerReleaserAndValidator` | `test_compile_gates_reject_bad_config_and_warn_orphan_ref` (`L1057-1076`) | 無 | **Keep** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_compiler_and_releaser :: TestCompilerReleaserAndValidator` | `test_dev_validator_reports_warn_orphan_and_fail_unknown_task` (`L1079-1127`) | 無 | **Keep** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_compiler_and_releaser :: TestCompilerReleaserAndValidator` | `test_entry_inject_self_heal_and_pruned_skill_exclusion` (`L1132-1193`) | 無 | **Keep** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_compiler_and_releaser :: TestCompilerReleaserAndValidator` | `test_target_project_isolation_and_target_list_orphans` (`L1198-1219`) | `T-01` | **Keep & Tighten** $\to$ `test_compiler_and_releaser.py`（收緊 `L1214` 孤兒目標精確欄位斷言） |
| `test_compiler_and_releaser :: TestCompilerReleaserAndValidator` | `test_dev_validator_catches_invalid_macro_task_and_workflow_cycles` (`L1222-1300`) | 無 | **Keep** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_compiler_and_releaser :: TestCompilerReleaserAndValidator` | `test_uninstalled_donor_reference_task_macro_and_custom_macro_dry_run` (`L1303-1374`) | 無 | **Keep** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_frontmatter_parse_duplicate_reject_and_rewrite` (`L43-83`) | 無 | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwFoundationPrimitives` |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_affix_five_step_normalization_and_collision` (`L85-101`) | 無 | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwFoundationPrimitives` |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_extract_active_requirement_ids_strips_noise` (`L103-116`) | `T-04` | **Move** $\to$ `agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit`（隨 `[P0-01]` SDK 遷移解除跨層耦合） |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_heading_semantic_match_cjk_negation_nested_literal_and_slot_join` (`L118-214`) | 無 | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwFoundationPrimitives` |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_macro_task_four_details_cli_prefix_and_static_guards` (`L216-362`) | `T-02` | **Move** $\to$ `test_compiler_and_releaser.py::TestMacroParserLogic` |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_i18n_bcp47_fallback_directives_template_candidates_and_lang_macro` (`L364-505`) | `T-01` | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwFoundationPrimitives`（共用 `_aw_test_doubles`） |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_autonum_styles_heading_hierarchy_groups_and_invalid_style` (`L507-567`) | 無 | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwFoundationPrimitives` |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_frontmatter_strict_quoting_escapes_and_comments` (`L569-622`) | 無 | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwFoundationPrimitives` |
| `test_foundation_and_markdown :: TestAwFoundationPrimitives` | `test_line_byte_starts_cr_u2028_and_windows_unc_rel_paths` (`L624-641`) | 無 | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwFoundationPrimitives` |
| `test_foundation_and_markdown :: TestAwVerifyMarkdownService` | `test_verify_markdown_sections_unchecked_and_portability` (`L648-747`) | 無 | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwVerifyMarkdownService` |
| `test_foundation_and_markdown :: TestAwVerifyMarkdownService` | `test_verify_markdown_section_scoping_dynamic_placeholders_h3_negation_and_portability` (`L750-858`) | 無 | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwVerifyMarkdownService` |
| `test_foundation_and_markdown :: TestAwVerifyMarkdownService` | `test_compile_rejects_dead_skill_subpath` (`L861-881`) | `T-02` | **Move** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator` |
| `test_foundation_and_markdown :: TestAwVerifyMarkdownService` | `test_workflows_catalog_macro_and_skill_kind_trigger_validation` (`L885-1007`) | `T-02, T-03` | **Move & Clean** $\to$ `test_compiler_and_releaser.py::TestCompilerReleaserAndValidator`（刪除 `L941` `"標準工作流"` 墓碑斷言） |
| `test_foundation_and_markdown :: TestAwVerifyMarkdownService` | `test_english_template_markdown_verifier_and_revision_prepare` (`L1010-1147`) | `T-02` | **Keep** $\to$ `test_foundation_and_markdown.py::TestAwVerifyMarkdownService` |
| `test_foundation_and_markdown :: TestAstRegionDiskCacheFingerprintUnit` | `test_disk_region_cache_invalidates_on_ast_engine_fp_change` (`L1153-1213`) | `T-01` | **Keep** $\to$ `test_foundation_and_markdown.py::TestAstRegionDiskCacheFingerprintUnit`（共用 `_aw_test_doubles`） |
| `test_foundation_and_markdown :: TestAstRegionDiskCacheFingerprintUnit` | `test_commonmark_fence_stripping_and_backlog_newline_sanitization` (`L1215-1300`) | `T-01, T-02` | **Split** $\to$ `mask_fenced_code_lines` 保留於 `TestAwFoundationPrimitives`；`backlog` 換行清洗移入 `test_plan_engine_and_backlog.py` |
| `test_foundation_and_markdown :: TestAstRegionDiskCacheFingerprintUnit` | `test_dev_validator_reuses_precompiled_tasks_index` (`L1302-1329`) | `T-02` | **Move** $\to$ `test_compiler_and_releaser.py::TestCompilerOverlayAndCacheUnit` |
| `test_foundation_and_markdown :: TestAstRegionDiskCacheFingerprintUnit` | `test_revision_nway_shared_numbering_sec1_insert_and_ignore_extra_sections` (`L1331-1455`) | `T-01, T-02` | **Move** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_foundation_and_markdown :: TestAstRegionDiskCacheFingerprintUnit` | `test_promote_no_active_and_plan_new_focus_switch_note` (`L1457-1573`) | `T-01, T-02` | **Move & Update** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic`（隨 `[P1-01]` 更新 `L1561` `refresh_vscode_plans_snapshot` patch 路徑） |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_workflow_broadcast_wiring_cycle_kebab_and_dup_guard` (`L80-135`) | 無 | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_plan_ledger_round_trip_links_states_and_single_frontier` (`L137-179`) | 無 | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_gate_status_label_and_prior_progress_rendering` (`L181-272`) | `T-02` | **Keep & Retarget** $\to$ `test_plan_engine_and_backlog.py`（改直接自 `plan_queries` 匯入 `PlanCheckOutput` 與 `_evaluate_step_gates`） |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_region_cache_scope_deduplicates_ast_queries` (`L274-340`) | `T-01, T-02` | **Move** $\to$ `test_foundation_and_markdown.py::TestAstRegionDiskCacheFingerprintUnit` |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_archive_ym_bucket_and_atomic_rollback_on_source_delete_failure` (`L342-410`) | `T-01` | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic`（共用 `_aw_test_doubles`） |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_archive_partial_source_delete_restores_missing_files_or_preserves_backup` (`L412-522`) | `T-01` | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic`（共用 `_aw_test_doubles`） |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_vscode_dtos_headless_fallback_and_safe_plan_file_uri` (`L524-558`) | 無 | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_vscode_plan_dir_context_actions_and_encoding` (`L560-617`) | 無 | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_plan_check_output_renders_passed_notes_and_omits_when_empty` (`L619-647`) | 無 | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_plan_status_subplan_tree_format_omits_parent_prefix` (`L649-687`) | `T-01` | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_anti_tamper_and_archive_skip_consumed_on_resume_step` (`L689-742`) | `T-01` | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_archive_preserves_handoff_on_copy_error_and_roadmap_promote_rollback` (`L744-861`) | `T-01` | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic`（共用 `_aw_test_doubles`） |
| `test_plan_engine_and_backlog :: TestWorkflowDagAndLedgerLogic` | `test_plan_override_negatives_and_queue_pop_remove_boundaries` (`L863-911`) | `T-01` | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic` |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_plan_lifecycle_anti_tamper_override_handoff_and_archive` (`L924-1107`) | `T-02` | **Keep & Split** $\to$ `test_plan_engine_and_backlog.py`（拆為前沿防偽／override 與 handoff／archive 兩支聚焦 E2E） |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_roadmap_todo_and_zero_footprint_queue` (`L1110-1185`) | 無 | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestPlanEngineAndBacklogE2E` |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_parameterless_research_revision_gate_and_status_diagnostics` (`L1190-1284`) | 無 | **Keep & Absorb** $\to$ `test_plan_engine_and_backlog.py`（吸收 `test_base_assets_e2e` 之編譯範本 `aw.research` 斷言） |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_sub_plan_jit_scaffolding_parent_link_and_close_lifecycle` (`L1289-1396`) | 無 | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestPlanEngineAndBacklogE2E` |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_aw_batch_workflow_gates_deferred_issues_and_full_lifecycle` (`L1401-1571`) | `T-02` | **Keep & Split** $\to$ `test_plan_engine_and_backlog.py`（將 `DI-XX` 表格驗證負向案例下沉至 `LogicalTestFixture` 單元測試） |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_plan_mutation_emits_frontier_guidance_and_skill_paths` (`L1576-1609`) | `T-01` | **Keep & Tighten** $\to$ `test_plan_engine_and_backlog.py`（收緊 `L1608` 具體 `frontier_guides` 內容斷言） |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_plan_auto_flag_passthrough_and_fallback` (`L1614-1700`) | `T-02` | **Keep & Retarget** $\to$ `test_plan_engine_and_backlog.py`（改直接自 `plan_queries` 匯入 `_evaluate_step_gates`） |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_vscode_plans_view_diagnostics_readonly_and_offline_snapshot` (`L1705-1831`) | 無 | **Keep** $\to$ `test_plan_engine_and_backlog.py::TestPlanEngineAndBacklogE2E` |
| `test_plan_engine_and_backlog :: TestPlanEngineAndBacklogE2E` | `test_sole_open_plan_auto_resolve_and_anti_tamper_guidance` (`L1834-1866`) | `T-01` | **Keep & Tighten** $\to$ `test_plan_engine_and_backlog.py`（拆開收緊 `L1860` `frontier_outputs` 與 `frontier_skills` 精確斷言） |
| `test_aw_coding_gates_and_e2e :: TestAwCodingPackagingAndGatesE2E` | `test_subagents_modes_prune_delegation_keep_blind_subagent_and_4_hosts_zero_warnings` (`L137-271`) | `T-02, T-04` | **Keep & Harden** $\to$ `test_aw_coding_gates_and_e2e.py`（以結構化 frontmatter／檔案剪枝契約取代 `L175-269` 脆弱英文散文句型 grep） |
| `test_aw_coding_gates_and_e2e :: TestAwCodingPackagingAndGatesE2E` | `test_code_full_merged_split_conflict_backprop_p06_and_research` (`L276-465`) | `T-02` | **Keep & Trim** $\to$ `test_aw_coding_gates_and_e2e.py`（移除 `L281-311` 重複測基底 `aw.research@ipc` 之冗餘段落，聚焦 `code.full`） |
| `test_aw_coding_gates_and_e2e :: TestAwCodingPackagingAndGatesE2E` | `test_code_iterate_workflow_e2e_and_duplicate_guard` (`L470-585`) | 無 | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingPackagingAndGatesE2E` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingPackagingAndGatesE2E` | `test_code_perf_loop_workflow_and_gates_e2e` (`L590-819`) | `T-02` | **Keep & Split** $\to$ `test_aw_coding_gates_and_e2e.py`（E2E 僅保留完整正向閉環，將逐欄位負向拒絕案例下沉至 `TestAwCodingGateUnit`） |
| `test_aw_coding_gates_and_e2e :: TestAwCodingPackagingAndGatesE2E` | `test_testing_off_prunes_skills_across_4_hosts_and_relaxes_p06_blocks_perf_loop` (`L824-909`) | 無 | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingPackagingAndGatesE2E` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingPackagingAndGatesE2E` | `test_code_full_auto_flag_switches_frontier_to_fastpath` (`L914-937`) | 無 | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingPackagingAndGatesE2E` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingGateUnit` | `test_commonmark_nested_fences_and_perf_review_notes_not_false_positive` (`L1074-1135`) | `T-01` | **Keep & Harden** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit`（將 `_UnitGateCtx` 接通真實 `verify_markdown_document` 驗證器） |
| `test_aw_coding_gates_and_e2e :: TestAwCodingGateUnit` | `test_check_coding_docs_companion_spec_rules_and_boundaries` (`L1137-1234`) | 無 | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingGateUnit` | `test_perf_review_w_flag_scrub_and_fenced_backprop_ignore` (`L1236-1278`) | `T-01` | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingGateUnit` | `test_iterate_dev_painless_upgrade_and_nway_single_rev_exclusion` (`L1280-1396`) | `T-01` | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingGateUnit` | `test_bilingual_en_templates_gates_and_prepare_iterate_dev` (`L1398-1487`) | `T-01` | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingGateUnit` | `test_fenced_signoff_bypass_blocked_in_p06_and_iterate_dev` (`L1489-1563`) | `T-01` | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingGateUnit` | `test_zh_tw_failure_terms_and_p06_sec2_all_rows_must_pass` (`L1565-1629`) | `T-01` | **Keep** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit` |
| `test_aw_coding_gates_and_e2e :: TestAwCodingGateUnit` | `test_carrier_invalid_range_p04_split_traceability_and_perf_boundaries` (`L1631-1764`) | `T-01, T-02` | **Keep & Split** $\to$ `test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit`（拆分為 `code.full` 載體／`P04` 追溯與 `perf` 邊界兩支獨立單元測試） |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **架構隔離與三不拆門禁總評**：`agents-workflow`（31 支生產 `.py` 檔 + 13 支清單／契約／語系 JSON 檔）與 `agents-workflow-coding`（6 支生產 `.py` 檔 + 3 支清單／契約 JSON 檔）100% 遵守 Core 2.0 純 SDK 隔離邊界與零宿主 OS 路徑逃逸，模組內呈現無環單向 DAG；`plan_engine.py`、`releaser.py`、`compiler*.py` 與 `sdk.py` 四組核心狀態機／交易／公開契約面均確認受 `S6`「三不拆門禁」保護，不得按行數強拆。
  2. **靜態代碼審計量化統計（`P0: 1`、`P1: 9`、`P2: 4`）**：
     - **唯一 `P0` 架構越界（`[P0-01]`）**：`agents-workflow` 微核心存在 5 處軟體工程領域穿透（`plan_engine.py` 硬編碼 `P07_walkthrough.md` 與 `P01` 前綴、`sdk.py` 匯出 `FR/EC/NFR` 提取器 `extract_active_requirement_ids`、`markdown_verifier.py` 硬編碼 `P06` 結論標籤、`contributes/vscode-support.json` 硬編碼 `**/P[0-9]*.md`），均可透過泛化與遷回 `agents-workflow-coding` 達成 100% 領域中立。
     - **`P1` 結構與重複收斂（`[P1-01]`–`[P1-09]`）**：經 `ast refs` + `ast grep` 全倉雙重檢證，可安全清除 `compiler.py` 27 項相容轉發匯出、3 處 1 行轉發殼層、1 處無循環延遲匯入與 3 項零引用死欄位／常數；將無共享狀態之 `builtins_plan_hooks.py`（`1,357L`，含 `run_check_discuss:L253` 未遮罩圍欄瑕疵）與 `agents-workflow-coding/gates.py`（`1,543L`）按正交工作流軸拆分；並對 `macro_parser`、`compiler_stages`（`_TierCompilePlan` 參數封裝）、`releaser`、`plan_engine` 與 `vscode_providers` 實施無損 SLAP 分解。
  3. **測試套件審計量化統計（全數 8 支測試檔：`Keep: 6`、`Merge: 2`、`Delete: 0`；全數 91 支方法 1:1 映射）**：
     - 100% 通過 `T-05` 沙箱隔離；透過將 `test_compiler_cache_and_frontmatter.py` 與 `test_base_assets_e2e.py` 兩支碎片檔 1:1 併入對應子系統主測試檔、拔除 `"manual-yscb-dev"` 與 `extract_active_requirement_ids` 跨層反向耦合及散文句型 grep、抽離 `_aw_test_doubles.py` 收斂 30 個手寫內聯替身，並補齊 `[ET-01]`–`[ET-08]` 負向邊界案例，可顯著降低重複 `WorkspaceTestFixture` 啟動成本並強化回歸防護力。

- **後續建議（選填）**：
  - 建議於全倉審計彙總拍板後，採用 **`aw.batch`（分 3 個有序子計畫）** 或單一跨兩模組協同之 **`code.full`** 交付軌道推進（執行階段直接載入 `CodeQualityStandards.md`、`refactoring-playbook.md` 與 `/standards-testing`，**無須重跑本審計**）：
    1. **子階段 A（跨模組契約淨化與原子熱部署）**：執行 `[P0-01]`（將 `extract_active_requirement_ids` 遷入 `agents-workflow-coding`、擴充 `VerifyMarkdownInput.allowed_bracket_tokens`、移除 `plan_engine` 內 `P07`/`P01` 特判）與 `[P1-01]`/`[P1-02]`，依 `/dev-mod-guardrails` 先建置熱部署 `agents-workflow@build` 再同步建置熱部署 `agents-workflow-coding@build` 與 `python yscb.py aw release`，確保中間態零斷裂。
    2. **子階段 B（正交鉤子／門禁拆分與核心管線 SLAP 重構）**：執行 `[P1-03]`–`[P1-09]` 與 `[P2-01]`–`[P2-03]`，附前後行為等價對照表。
    3. **子階段 C（測試套件 1:1 收斂與 `ET-01`–`ET-08` 負向補齊）**：依 `§2.7` 映射表完成 8 $\to$ 6 支測試檔收斂、墓碑與反向耦合清除（`[P2-04]`），並通過 `python yscb.py dev test agents-workflow agents-workflow-coding -j 2` 全綠門禁驗收。

- [x] 確認開發者對調研結論與後續方向之拍板
