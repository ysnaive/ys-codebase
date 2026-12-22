# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：agents_workflow_v2  
> 建立日期：2026-12-21  
> 計畫狀態：In Progress  
> Umbrella 模式：Pre-planned (預先規劃型)  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：於 `core_v2/` 艙內落地 `agents-workflow` (`aw 2.0`) 零領域偏見微內核與 `agents-workflow-coding` (`aw-coding 2.0`) 軟體研發能力包，建立「三層物化 + 雙階段巨集編譯 + 第零公理 Plan DAG 狀態機 + 純 SDK 雙模門禁」之 2.0 正式架構（`agents-workflow-session-audit` 留待後續獨立立項）。
- **架構邊界與鎖定決議**：
  - **零觸碰 1.x 主線**：嚴禁修改 `ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`、`AGENTS.md`、`.agents/**` 與 `.vscode/settings.json`；所有開發與實機驗證直接於 `core_v2/` 艙內執行。
  - **Markdown 解析**：直接復用 `ast` 內建 `language="markdown"`（`ast.query_regions` 分批 `<= 128` + `ast.parse_files`），在 `aw` 層由 `html_block`/`html_tag` 辨識 `<!--...-->`，取消冗餘 `aw-markdown`。
  - **純淨 2.0 與權限邊界**：零舊版標記相容層（純 `<!-- === YSCB_AGENTS BEGIN/END === -->`）；精實 4 內建宿主（`antigravity`、`claude`、`opencode`、`codex`）；三層統一按 `(output_uri -> active_targets)` 分組並聯；Post-Stage-2 純 stdlib YAML Frontmatter 檢核與 `name:` 同步改寫；`target add/remove/set` 為 `CONDITIONAL`；`dev` 補 `CheckFinding.severity`、`aw` 僅以 `optional` 宣告 `dev` 且雙源查任務（`core.compile_contracts` + `core.tasks.list`）。
  - **空間與保護策略**：`contributes/core.json` 註冊 `standard`、`template`、`workflow.{plans,archived,roadmap,docs}` 六條 URI、`docs`/`plans` 靜態空間、動態 `readonly`（含 `workflow.archived://**`，不含活躍計畫 `changelog.md`）與受管單一技能子目錄粒度 `/{skills_dir}/{eff_name}/` 之動態 `gitignore`（絕不整目錄忽略 `skills_dir`）。
  - **Plan 與 `aw-coding` 契約**：`plan override` 二元收斂為 `--skip`（`[-]`）與 `--truncate`（移除 `--pass`）；`Composite@{param}` 廣播鎖定禁葉節點改寫；`instance_id` 全案唯一；`plan archive` 支援頂層唯一子字串匹配；全面移除全域 `project://CHANGELOG.md` 強制同步（改為 `docs/` + Docstrings 雙層對齊）；`agents-workflow-coding` 僅依賴 `core` + `agents-workflow`（零 `ast` 直接依賴），`gate_p05` `BACKPROP` 採顯式欄位校驗，`gate_p06` 採分章節 `unchecked_by_section`、`§2` 實測守門與 `§3` 已勾選行簽核驗證。
  - **授權驗收節奏**：獲開發者核准開工後，沿用 `ast 2.0` 連續推進模式（`sub_01`～`sub_04` 完成單元/整合自測即批次免單步人工驗收直通，遇真實架構衝突熔斷回報），於 `sub_05` 完結時在 `core_v2/` 呈交 Windows 原生統一總驗收。

---

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_aw_sdk_markdown_and_prep` | Full Track | `Completed` | 前置 2 處底座微補丁（`dev` `CheckFinding.severity`、`core` `OPENCODE` 宿主方言）＋ `agents-workflow` 模組骨架、`sdk.py` 完整 DTO/Event 契約、`_byte_patch`、stdlib `frontmatter`/`affix`、AST 內建 `markdown` 適配與 `AW_VERIFY_MARKDOWN_REF` |
| **sub_02** | `sub_02_aw_compiler_publisher_and_validator` | Full Track | `Completed` | 雙階段批次巨集編譯器、8 顆自貢獻巨集 `@task`、9 大靜態門禁、三層發布器（`output_uri` 分組、`release_manifest.json`、動態 `readonly` + 受管子目錄 `gitignore`、事件去重）、`compile/release/target/list` CLI 與 `dev` `check_validators` 驗證器 |
| **sub_03** | `sub_03_aw_plan_engine_and_backlog` | Full Track | `Completed` | Plan DAG 攤平器（`compile_dag` + `Composite@{param}` 廣播鎖定 + 唯一鍵）、`changelog.md` CST 讀寫器與防偽重驗、本機 `active_plan.json` 焦點、內建雙鉤子與 `aw.{discuss,revision,handoff,todo,r01..r05}`、`plan` 全指令（`override --skip\|--truncate`）＋ `roadmap`/`todo`/`queue` 與 3 支事件 |
| **sub_04** | `sub_04_aw_base_assets_and_e2e` | Full Track | `Completed` | 遷移並徹底去領域化基座資產（5 規範、7 `*.tmpl.md` 模板、18 通用技能、17 插槽、4 宿主 `locales`、`contributes/{core,dev,agents-workflow}.json`）與 `P01..P08` / 基座 Plan E2E 驗證 |
| **sub_05** | `sub_05_aw_coding_module_and_e2e` | Full Track | `Completed` | 建立 `agents-workflow-coding`（`AwCodingConfig`、9 支純 SDK 門禁 `@task`、1 規範、8 模板、3 技能、9 跨模組參考檔、10 研發插槽與 11 基座注入，採雙層文檔對齊）、`S01..S08` / `P03`/`P05` 全鏈路 E2E 與 Windows 原生統一總驗收 |
| **sub_06** | `sub_06_aw_engine_gates_hardening` | Full Track | `Completed` | 依 v1 vs v2 軸 A 審計結果全面加固引擎、編譯器、發布器、門禁與 Plan/Backlog CLI（3 P0 + 7 P1 + 全量 P2 DX 補齊與回歸測試） |
| **sub_07** | `sub_07_aw_assets_content_hydration` | Full Track | `Completed` | 依軸 B/C 審計結果完整回填 6 份規範、16 份模板（含 `umbrella_overview.tmpl.md`）與 21 顆技能／參考手冊之實戰血肉，並完成編譯器 `region_cache` 效能加固與 Windows 原生總驗收 |
| **sub_08** | `sub_08_ab_benchmark_research` | Research | `Completed` | 以真實專案 `yslib.net` 建立雙盲對等沙盒執行 Round 1（5 場）與 Round 2 三大跨領域進階 A/B 實測（8 場），完成 4 項實戰修補驗證（CLI 100% 命中、Input -24.3%、Cache -26.4%）並收斂出口 ① 轉立 `sub_09` |
| **sub_09** | `sub_09_aw_task_macro_and_ux_polish` | Full Track | `Completed` | 導入編譯期 `@{task}("<module.task_id>", detail="cmd\|usage\|brief\|full")` 巨集、`cli_prefix: "auto"` 自動入口推算、`tasks.index.json` 靜態防斷鏈與全數 68 份資產＋`contributes` 零漏遷遷移 |
| **sub_10** | `sub_10_aw_coding_ast_exploration_skill` | Full Track | `Completed` | 於 `agents-workflow-coding` 新增程式碼結構與符號圖譜探索 Skill、注入 `AGENTS_SKILL_ROUTING` 並織入 `code.P02` / `code.r_verify_api` / `code.r_impact` / `code-optimizer`（透過 `@{task}("ast.*")` 零執行期依賴引用 `ast` 2.0，並預留 `knowledge-db` 2.0 插槽） |
| **sub_11** | `sub_11_hr_ab_benchmark_research` | Research | `Completed` | Round 3 單一基線（`yslib.net @ ac8feec7f3`）真實歷史提交重演 A/B Test（`HR-1` / `HR-2` / `HR-3`），以 100 分 Ground-Truth 品質尺 × Token/AST 效率雙軸驗證 `sub_09`/`sub_10` 並定位 2 項 P0 運行時真蟲與 2 項 UX 改進點（拍板出口 ① 流轉 `sub_12` 與 `sub_13`） |
| **sub_12** | `sub_12_core_ast_space_and_runtime_hardening` | Full Track | `Completed` | `ast` 移除預設 `ast/source`（零預設空間由下游按需貢獻）、`core/workspace` 改 `watch=False`、修復 `ast.bg_sync` 觸發 `core.space_updated` 因果閉環、空庫大倉不卡前景（`stale=True` + 背景同步）與解析迴圈合作取消防 `transport_lost` |
| **sub_13** | `sub_13_aw_ux_and_gate_semantics_polish` | Full Track | `Completed` | 調研 5 步階去 `r0X` 化（`aw.research_{frame,evidence,analyze,challenge,conclude}`）、`PlanGateResult.status_label` 自由語意標籤 + `severity="INFO"`、`NOT_STARTED` 前置進度摘要與 `auto/SKILL.md` 頂層 `P06` 硬出口守門 |
| **sub_14** | `sub_14_hr_v2_retest_research` | Full Track (Upgraded) | `Completed` | 延續 `sub_11` 完成 v2 同題目二測（226/300、0 系統錯誤），並依 `R02` 出口 ① 原地升級修復 `ast.bg_sync` 跨空間無效搶占與自相搶占活鎖，及強化 `/auto` 測試前強制觸發 `testing-sop` 守門 |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1 (`sub_01`)**：底座微補丁通過 `dev test` 且 `agents-workflow` SDK、`_byte_patch`、`frontmatter`/`affix` 與 `AW_VERIFY_MARKDOWN_REF` 單元自測全綠
- [x] **里程碑 2 (`sub_02`)**：雙階段巨集編譯器、8 顆內建巨集、9 大靜態門禁、三層發布器與 `dev check` 外部驗證器整合全綠
- [x] **里程碑 3 (`sub_03`)**：Plan DAG 狀態機、`changelog.md` 防偽重驗、`on_resume` 閱後即焚與 `roadmap`/`todo`/`queue` 整合全綠
- [x] **里程碑 4 (`sub_04`)**：`agents-workflow` 18 通用技能 / 5 規範 / 7 模板 / 4 宿主詞庫完整落地，`P01..P08` 與 `dev build` / `install @build` 全綠
- [x] **里程碑 5 (`sub_05`)**：`agents-workflow-coding` 獨立模組與 `S01..S08` 全鏈路 E2E 完成，且 `core_v2/` 艙內 `core`/`dev`/`ast`/`agents-workflow`/`agents-workflow-coding` 五模組 `dev check --all --strict` 與 Windows 原生統一總驗收全綠
- [x] **里程碑 6 (`sub_06`)**：軸 A 全數 3 P0 + 7 P1 + P2 引擎／門禁／CLI 加固落地並通過全量回歸測試
- [x] **里程碑 7 (`sub_07`)**：軸 B/C 6 規範 + 16 模板 + 21 技能與參考手冊血肉回填完成，五模組 `dev check --all --strict` 與 Windows 原生總驗收全綠
- [x] **里程碑 8 (`sub_08`)**：完成 AW 1.x vs 2.0 雙盲對等 A/B 實測（Round 1 + Round 2 共 13 場）量化歸因與 R01 調研定稿
- [x] **里程碑 9 (`sub_09`)**：`@{task}` 編譯巨集、`cli_prefix: "auto"` 入口推算與全數資產零漏遷遷移落地，通過 5 模組 `dev check --all --strict`、`aw compile`/`release` 與盲眼審計清零
- [x] **里程碑 10 (`sub_10`)**：`agents-workflow-coding` 程式碼結構探索技能、`AGENTS_SKILL_ROUTING` 路由與研發節點織入落地，且 `ast` 維持微內核零污染並通過全量 `dev check --all --strict` 與 E2E 驗證
- [x] **里程碑 11 (`sub_11`)**：完成 Round 3 單一基線歷史重演 6 場 A/B 實測（`HR-1`~`HR-3`），產出 `R01` 題本基準與 `R02` 品質 × 效率雙軸定論並收斂結案
- [x] **里程碑 12 (`sub_12`)**：`core` 與 `ast` 完成零預設空間收斂、因果閉環根治、大倉空庫非阻塞與合作取消保護，並通過 `dev check --strict` 與全量回歸測試
- [x] **里程碑 13 (`sub_13`)**：`agents-workflow` 與 `agents-workflow-coding` 完成調研步階重命名、`PlanGateResult.status_label` 自由語意與 `/auto` 頂層硬守門，並通過全量回歸、盲審與 P06 驗收停靠
- [x] **里程碑 14 (`sub_14`)**：完成 v2 二測三向評估（`R01`/`R02` `Concluded`）並原地升級完成 `ast.bg_sync` 無鎖過濾／序列化抗活鎖修復與 `/auto` `testing-sop` 硬前置守門，通過全量回歸測試與結案
