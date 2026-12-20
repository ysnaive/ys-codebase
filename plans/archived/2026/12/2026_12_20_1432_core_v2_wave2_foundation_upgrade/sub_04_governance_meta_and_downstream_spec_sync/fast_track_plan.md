# Fast Track 敏捷開發計畫 (Fast Track Plan)

> 功能名稱：治理元檢核登記、下游規格漂移校準與 Wave-2 傘計畫全回歸結案  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade  
> 狀態：Completed  
> 模型：Unknown  

> 計畫類型：Fast Track  
> 模板版本：v1.2  

---

## 1. 敏捷需求與實作計畫 (FP-01 Specification & Plan)

### 1.1 4 大剛性守門合規檢核 (Mandatory 4-Gate Check)
- [x] **修改行數守門**：代碼修改行數預估 $\le 100$ 行（僅調整 `core_v2/verify_repo_meta.py` 約 10 行，其餘為規格與日誌文檔校準）。
- [x] **API 契約守門**：Public API 簽名契約 0 變更（無破壞性與新增導出）。
- [x] **依賴邊界守門**：零跨模組新依賴引入。
- [x] **既有測試守門**：既有 `verify_repo_meta.py`、`core` 與 `dev` 測試套件 100% 覆蓋守門。

### 1.2 核心需求與邊界
- **需求描述**：收尾 `2026_12_20_1432_core_v2_wave2_foundation_upgrade` 傘計畫：將 6 份新增下游前置規格（`ast/ast_scenarios.md` 及 5 份 `agents-workflow/aw_*.md`）正式登記至 `core_v2/verify_repo_meta.py` `_DRAFT_SPECS` 並相容中文 `定案版` 狀態標記；校準 `core_v2_wave2_addendum.md`、`ast.md`、`aw_packaging_mechanism.md` 與 `aw_plan_mechanism.md` 之 4 處簽名／契約漂移；執行無 monkeypatch 之全量 `verify_repo_meta.py` 與 `core`/`dev` 測試回歸；更新根目錄 `CHANGELOG.md` 並完成子計畫與傘計畫結案。
- **影響範圍**：`core_v2/verify_repo_meta.py`、`core_v2/core_v2_wave2_addendum.md`、`core_v2/sub_module_design/ast/ast.md`、`core_v2/sub_module_design/agents-workflow/{aw_packaging_mechanism,aw_plan_mechanism}.md`、`CHANGELOG.md` 與本傘計畫目錄。**1.x 主線 (`ys_codebase/source/**`、`docs/**`、根 `yscb.py`、`AGENTS.md`、`.agents/**`) 零觸碰**。

### 1.3 實作任務與測試規劃
- [x] **TASK-01**：於 `core_v2/verify_repo_meta.py` 登記 6 份新增草稿／定案前規格至 `_DRAFT_SPECS` 並相容 `"Draft"` / `"定案版"` 狀態檢查
- [x] **TASK-02**：校準 `core_v2_wave2_addendum.md`（`2A` `ACCESS_DENIED`、`init=False`、`_resolve_alias_chain`）、`ast.md`（`ExtensionPointSpec(name=, payload_type=)`）、`aw_packaging_mechanism.md`（`on_init(ModuleEnv)` 無 `ctx.call()`）與 `aw_plan_mechanism.md`（`compile_dag`/`DagCycleError` 與 `core.tasks.list`）
- [x] **TASK-03**：執行全量無補丁 `verify_repo_meta.py`、`dev test core --no-check`、`dev check dev` 與 `dev test dev --all-scopes` 回歸守門
- [x] **TASK-04**：更新根目錄 `CHANGELOG.md`，同步完成 `sub_04` 與父傘計畫 `Completed` 結案及 `plan verify`
- **測試案例清冊**：
  - [x] **FT-01**：無補丁實機執行 `python3 -O -B -W error::ResourceWarning core_v2/verify_repo_meta.py`（`--launcher` + `--living-specs`）100% 通過
  - [x] **RT-01**：全量 `dev test core --no-check`、`dev check dev` 與 `dev test dev --all-scopes` 100% 回歸通過

---

## 2. 實作與驗證成果 (FP-02 Execution & Test Log)

- **實作結果**：
  - `core_v2/verify_repo_meta.py`（+10/-1 行，遠低於 100 行守門）：`_DRAFT_SPECS` 補登 `ast/ast_scenarios.md` 及 5 份 `agents-workflow/aw_*.md`，並讓狀態標記檢查同時接受 `"Draft"` 與 `"定案版"`。
  - 4 份規格校準：`core_v2_wave2_addendum.md`（§2.3/§5.2 `2A` `ErrorCode.ACCESS_DENIED`、§3.2 `CompiledDag` `init=False`、§3.4 `_resolve_alias_chain`）、`ast.md:233-237`（`ExtensionPointSpec(name="ast", payload_type=AstContributesSpec)`）、`aw_packaging_mechanism.md:83`（釐清 `Module.on_init(self, env: ModuleEnv)` 不發起 `ctx.call()`）、`aw_plan_mechanism.md:523-524`（對齊 `core.foundation.dag.compile_dag`/`DagCycleError` 與 `core.tasks.list` `TaskExposure.SDK_ONLY`）。
- **實機測試日誌**（`-O -B -W error::ResourceWarning -W error::SyntaxWarning`）：
  - `python3 -O -B -W error::ResourceWarning core_v2/verify_repo_meta.py`：`[PASS] launcher pure-stdlib, globals & Python 3.11 f-string compatibility audit` + `[PASS] living-spec 1:1 parity audit`
  - `dev test core --no-check`：`70/70 PASS`（20.3s，含 `test_core_architecture` `8/8 PASS`）
  - `dev check dev`：`PASS`（`files=27, contract=ok, fails=0, warns=0`）
  - `dev test dev --all-scopes`：`55/55 PASS`（58.5s）
  - 承繼 `sub_03` 無源碼異動之 `dev test core --no-check --e2e -k test_surface_cli`：`14/14 PASS`（107.7s）

---

## 3. SOP Review 審查與結案交付 (Review & FP-03 Closure)

- [x] **SOP Review 品質矩陣**：三層文檔對齊（根目錄 `CHANGELOG.md` 彙整 `sub_01`~`sub_04`、18 份 Core 活規格與 4 份下游/增補規格校準、1.x `docs/` 零異動）、全量測試 100% 通過。
- [x] **日誌與發布交付**：已追加根目錄 `CHANGELOG.md` 發布摘要並同步更新父傘計畫 `umbrella_overview.md` 為 `Completed`。
- [x] **標頭狀態更新**：已完成審查、全數勾選 `[x]` 並將頂部標頭 `> 狀態：` 更新為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：實機執行 `python yscb.py agents-workflow plan verify 2026_12_20_1432_core_v2_wave2_foundation_upgrade/sub_04_governance_meta_and_downstream_spec_sync` 驗證 100% Passed。
