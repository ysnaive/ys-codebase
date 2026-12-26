---
name: dev-mod-aw-coding
description: 修改 yscb/source/agents-workflow-coding/ 前必讀：subagents 三態與 testing 雙態條件編譯、純 SDK 隔離、check_coding_docs 無鎖與無 posixpath、PXX-YY_auto 載體與 YSCB_TEMP_LOOP_GOAL 門禁紅線。觸發情境：修改、新增或除錯 yscb/source/agents-workflow-coding/ 門禁、檢測器、技能、參考手冊、模板或 contributes 前。
---

# `agents-workflow-coding` 模組開發防呆攔截手冊 (`dev-mod-aw-coding`)

修改 `yscb/source/agents-workflow-coding/` 前先核對下列六大維度紅線；完整規格與設計查閱 `@{path}("kdb.docs://agents-workflow/coding_pack_spec.md")`、`@{path}("kdb.docs://agents-workflow/coding_pack.md")`、`@{path}("kdb.docs://agents-workflow/reference.md")` 與 `@{path}("kdb.docs://agents-workflow/DESIGN_NOTES.md")`。

## 1. 組態雙開關、雙模載體與四宿主紅線（最高優先）

- **`subagents` 三態開關（`"auto"` / `"manual"` / `"off"`）防漏分支**：凡編輯任何提及子代理或盲眼審查之技能、參考手冊或模板（如 `code_auto_fastpath.md`、`workflow-code-perf-loop`、`code_perf_*`、`code-audit`、`test-audit`、`exploration-and-delegation.md`、`PLAN_SELECTION_HINTS`），**嚴禁假設子代理恆常啟用**，必以三態條件編譯正確分流：
  ```markdown
  @{literal.begin}()@{if.begin}(config="agents-workflow-coding:subagents", value="auto")...自動委派條文...
  @{if.elif}(config="agents-workflow-coding:subagents", value="manual")...主代理內聯＋按需委派條文...
  @{if.else}()...純主視窗內聯條文...
  @{if.end}()@{literal.end}()
  ```
  *(純委派附屬章節或整檔裁剪用 @{literal.begin}()@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)...@{if.end}()@{literal.end}()；切勿誤裁剪基座常駐技能 `blind-subagent`)*。
- **`testing` 雙態開關（`"on"` / `"off"`）編譯與門禁聯動**：凡修改測試技能（`standards-testing`、`test-audit`、`workflow-code-perf-loop`）、`code.p04`/`code.p06`、`aw.revision`、`code.perf-loop` 或 `PLAN_SELECTION_HINTS`/`HOW_TO_YSCB_MODULES`，必保留 @{literal.begin}()@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)...@{if.end}()@{literal.end}() 裁剪與 `gates.py` 對應降級：
  - `testing="off"` 僅略過 `P01 <-> P06` 追溯、`FT/ET/RT` 與 `P06 §2` 自動化日誌，**絕不豁免 `P06 §3` 開發者簽核**；
  - `gate_perf_preflight` 於 `testing="off"` 必硬阻斷回傳 `FAIL [TESTING_DISABLED]`；
  - **`kdb.sync-docs` 與 `check_coding_docs` 於 `testing="off"` 維持 100% 啟用**，切勿受 `testing` 開關誤關。
- **跨宿主零硬編碼**：所有工具名、技能觸發、路徑與指令一律用 @{literal.begin}()@{locale}(...) / @{skill}(...) / @{path}(...) / @{task}(...)@{literal.end}()，示範未展開巨集必包 @{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()。

## 2. 模板正則耦合與文件共演化

- **模板與 `gates.py` 強耦合**：修改 `assets/templates/*.tmpl.md` H2 標題、核對框或關鍵字前必對照 `gates.py` 正則：`P01` 活躍 `FR`/`EC`/`NFR`、`P05` `Major`/`Critical` + `已回寫`、`P06` `FT`/`ET`/`RT` + `§2` 實測 + `§3` `[測試通過]`/`[跳過/免測]`、`iterate_revision_log` `### [REV-XX]` + `§2`、`perf_charter` `§1`/`§3`/`§4` `[授權啟動]`/`[自檢未過／中止]`、`perf_experiment_log` `§0`/`§1`/`§3`、`perf_summary` `§1`/`§2`/`§4` `[驗收通過]`/`[退回重修]`。
- **`PXX-YY_auto.tmpl.md` H2 前綴鎖定**：`gates._verify_phase_carrier` 依 `section_heading_prefix=f"{phase_num}."` 呼叫 `AW_VERIFY_MARKDOWN_REF` 切檢單階段，嚴禁破壞 `## 1.`–`## 5.` 標題編號格式。
- **規格與打包文檔同步**：異動門禁裁決、插槽、技能或組態時，同步更新 `coding_pack_spec.md`、`coding_pack.md`、`reference.md`、`DESIGN_NOTES.md` 與打包 `README.md`。

## 3. 純 SDK 隔離與依賴紅線

- **嚴禁跨模組內部匯入**：`module_entry.py`、`gates.py`、`doc_checkers.py` **嚴禁 `import agents_workflow.*` 或 `knowledge_db.*`**，僅允許 `core.surface.sdk`、`yscb.agents_workflow.sdk`、`yscb.agents_workflow_coding.sdk` 與 `yscb.knowledge_db.sdk`。
- **禁用宿主路徑／環境 API**：嚴禁匯入 `posixpath`、`ntpath`、`os.path`、`pathlib.Path` 或 `os.environ`（由 `dev check` 攔截）；`doc_checkers.py` 必維持純字串 `_norm_posix_segments` 路徑正規化。
- **必選依賴對齊**：`manifest.json` 強制宣告 `knowledge-db >= 2.0.0.0`，`contributes/knowledge-db.json` 為 7 類 `coding.*` 與 `coding.spec_companion` 唯一註冊處。

## 4. 鎖、純唯讀門禁與執行約束

- **`check_coding_docs` 必宣告 `lock=None`**：`module_entry.py` 不可移除 `lock=None`，否則於 `kdb docs check` 持鎖期間同步喚起將觸發自鎖死結。
- **門禁純唯讀無副作用**：11 支 `gate_*` 皆為 `[SAFE]` 純唯讀檢核，嚴禁於門禁內修改工作區或帳本檔案。

## 5. 靜默契約與安全不變量

- **`P{XX}-{YY}_auto.md` 防裂腦不變量**：`_resolve_phase_carrier` 強制 `01 <= XX < YY <= 05`，反轉／越界回 `FAIL [INVALID_CARRIER]`，分檔與合併檔覆蓋同階段回 `FAIL [CONFLICT]`；`P06`/`P07` 永不合併。
- **`gate_perf_review` `YSCB_TEMP_LOOP_GOAL` 守門**：必保留宿主入口檔（`AGENTS.md`/`CLAUDE.md`/`GEMINI.md`）殘留掃描（`FAIL [TEMP_GOAL_RESIDUAL]`）及 `_PERF_ZERO_FAIL_RE` 對 `0 failed` 合法通過輸出之精準辨識。
- **`code.p06` 雙軌追溯與 `check_coding_docs` 排除範圍**：帳本無 `code.p01` 且含 `code.iterate-dev` 時自動改對帳 `REV-XX`；`check_coding_docs` 必排除根目錄 `README.md` 與 `_project/` 子樹（預設 `WARN`，`--strict` 升級 `ERROR`）。

## 6. 建置、測試與發布先後紀律

- **先 `@build` 熱部署再 `aw compile/release`**：改完源碼、模板或技能後必依序執行 `@{task}("dev.check") agents-workflow-coding --strict` → `@{task}("dev.test") agents-workflow-coding -j 2` → `@{task}("dev.build") agents-workflow-coding` → `@{task}("core.install") agents-workflow-coding@build --force`，**最後**才跑 `@{task}("agents-workflow.compile_cmd")` 與 `@{task}("agents-workflow.release_cmd")`（詳見 @{skill}("manual-yscb-dev")）。
- **上游同步順序**：若同步修改 `agents-workflow` 或 `knowledge-db` SDK，必先建置並安裝上游 `@build` 再測本模組。

## 常見踩坑指南 (Gotchas)

- **改了 `code_auto_fastpath.md` 或 `code_perf_*` 卻忘記測試 `subagents` 三態（`auto`/`manual`/`off`）與 `testing="off"` 組合**：必於 `test_aw_coding_gates_and_e2e.py` 驗證條件編譯輸出，防誤把子代理或測試要求漏進關閉分支。
- **在 `doc_checkers.py` 隨手 `import posixpath` 或刪掉 `lock=None`**：前者立刻觸發 `dev check` 隔離失敗，後者導致 `kdb docs check` 鎖死結。
- **改動 `perf_summary.tmpl.md` 或 `PXX-YY_auto.tmpl.md` 標題卻未跑 `dev test`**：`AW_VERIFY_MARKDOWN_REF` 的 `section_heading_prefix` 或雙重簽核正則會靜默失配。
