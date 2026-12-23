# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：knowledge_db_v2  
> 建立日期：2026-12-22  
> 計畫狀態：Completed  
> Umbrella 模式：Pre-planned (預先規劃型)  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：於 `core_v2/` 艙內落地 `knowledge-db` 2.0（`module:knowledge-db`，CLI 別名 `kdb`），建立「SQLite WAL 六表零號公理 + 純 `AST 2.0` 下游 L1+L0 兩段增量同步 + 四欄獨立 BM25 & FastEmbed ONNX 0.5/0.5 RRF + 雙源雙向領域詞典 + 零目錄假設文檔雙表 `D1`~`D4` 與 `kdb.sync_docs` 防偽重驗零死鎖」之 2.0 正式架構，並於收尾對接生態系空間與全棧 A/B 總遷移前防退化終測。
- **架構邊界與鎖定決議（對齊 `kdb.md` v2.2 與 `kdb_scenarios.md` v2.2）**：
  - **零觸碰 1.x 主線與既有未提交檔**：嚴禁修改 `ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`/`AGENTS.md`/`.agents/**`/`CHANGELOG.md`、`.vscode/settings.json` 與未授權階段之 `verify_repo_meta.py`。
  - **零硬編碼業務空間**：`knowledge-db/contributes/knowledge-db.json` 宣告 `"space_weights": {}`；`agents-workflow` 之 `/docs`/`/plans` 空間貢獻與母倉 `project/module_source` 組態全數歸入尾部 `sub_05`。
  - **Tier 1 依賴與 `[GUARD]` 通道**：`manifest.json` 宣告 `pip_dependencies: ["fastembed", "onnxruntime", "numpy"]` 與 `"optional": {"agents-workflow": ...}`（受保護匯入，缺裝可乾淨載入）；`guard_notice` 與 `degraded_notice` 渲染於 `SearchOutput.render_text()` 頂部，`--json` 模式純淨承載於 DTO 欄位。
  - **正交技能與巨集化**：註冊專屬正交技能 `knowledge-db`（不重複 `ast` 指令）並以 `CODE_EXPLORATION_TOOLS` 插槽疊加至 `code-exploration`；所有 `inserts` 使用 `@{task}("knowledge-db.*")` 與頂層 `wires`。
  - **承襲 v1 `DN-10`/`DN-32` 實戰模式**：`bg_sync`（無鎖過濾）$\to$ `bg_sync_exec`（`lock="kdb:db", SERIALIZE`）、15s 心跳 TTL + `ctx.has_foreground_waiters()` 讓位、10 符號冷啟動探針、向量未滿覆蓋整體降級純 BM25、雙重 `UniversalRedundancyFilter`、`limit="auto"` 斷崖與階梯衰減。
  - **授權驗收節奏**：`sub_01`～`sub_04` 100% 聚焦單模組 `core_v2/yscb/source/knowledge-db/` 並連續推進至 `sub_04` `P06` Windows 原生統一驗收守門；待 Windows 驗收通過後再進入 `sub_05`（外部空間與活規格收尾）及 `sub_06`（全棧雙模 A/B 總遷移前防退化終測）。

---

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_kdb_contracts_lexical_and_store` | Full Track | `Completed` | 模組骨架、`sdk.py`、`config.py`、`lexical/`（分詞 + 4 欄 BM25）、`lexicon/`（雙源 CRUD + 雙向同義詞 + 禁 `DN/DR`）、`store/`（SQLite WAL 六表、多空間引用計數、`fqn` 向量繼承） |
| **sub_02** | `sub_02_kdb_embedding_sync_and_retrieval` | Full Track | `Completed` | `embedding/`（離線探針、負快取、前處理、10 符號探針）、`sync/`（L1+L0 分塊同步、Stage 1/2 心跳 TTL + 前景讓位）、`retrieval/`（Selector 防誤觸、0.5/0.5 RRF、`[GUARD]`、`DN-32` 降級）、`formatter/`（三級視圖、斷崖 + 階梯衰減、雙重去重） |
| **sub_03** | `sub_03_kdb_governance_entry_and_aw_assets` | Full Track | `Completed` | `governance/`（BOM/CRLF、雙表分流、GFM Slug、`D1`~`D4` + `AST_TRAVERSE_EDGES_REF` 繼承鏈）、`module_entry.py`（13 CLI `@task`、`bg_sync` 兩段事件、`macro_spaces_table`、`gate_sync_docs`）、`contributes/agents-workflow.json` + 正交 `assets/skills/knowledge-db/` |
| **sub_04** | `sub_04_kdb_tests_and_scenarios_e2e` | Full Track | `Completed` | 1:1 子系統測試集、`S01`~`S06` E2E、無 `agents-workflow` 孤立載入驗證、`dev check --strict`、`knowledge-db@build` 本機安裝、Pre-UX 盲審與 Windows 原生統一驗收守門 |
| **sub_05** | `sub_05_ecosystem_wiring_and_living_spec_promotion` | Full Track | `Completed` | 尾部外部遷移：`core`/`ast`/`agents-workflow` 零耦合詞典與空間貢獻、`P06->kdb.sync_docs->P07` 對齊、v1-vs-v2 盲審 P0+P1+P2 全 8 項修補、母倉 dogfooding 與 `kdb.md` 活規格轉正 |
| **sub_06** | `sub_06_full_stack_ab_regression_benchmark` | Revision | `Completed` | 總遷移前全棧雙模（1.x vs 2.0 完整棧）A/B 防退化終測與 `v0-fair` 純原生三向對照：Layer A 全面領先、Layer B R6 86.67 vs v1 82.50（`v1 R2 FS-3` 58.5），並記錄 `v0-fair` 洞見供後續量化評比專題 |
| **sub_07** | `sub_07_v1_v2_performance_pitfall_audit` | Research | `Completed` | v1 歷史效能坑點考古與 v2 全棧（`core`/`ast`/`kdb`/`aw`/`dev`）3,000+ 檔大倉效能與演算法複雜度深度審計（`R01` 檢出 14 P0 / 18 P1 / 20 P2，裁定出口 ① 三波實作） |
| **sub_08** | `sub_08_wave_a_core_and_ast_perf` | Full Track | `Completed` | Wave A 基礎乘數與連結器效能攻堅：`core`（`CORE-P0-1..5` + `P1-1..2` + `P2`）與 `ast`（`AST-P0-1..3` + `P1-1..8` + 關鍵 `P2` + 1,500 檔 C# 基準 `264.1ms`） |
| **sub_09** | `sub_09_wave_b_kdb_perf` | Full Track | `Completed` | Wave B `knowledge-db` 大倉檢索／同步／治理效能攻堅：`KDB-P0-1..6` + `P1-1..5` + `P2-1..5`（穩態熱搜尋 `482ms`、38k 向量矩陣快取 + `mark_generation_bumped`、Stage 1 `executemany`、Stage 2 讓位續跑、批次 `docs check`） |
| **sub_10** | `sub_10_wave_c_aw_dev_perf_and_benchmarks` | Full Track | `Completed` | Wave C 工具鏈體驗與收尾：`AW-P1-1..2`（`aw release` 短路 `written=0`）、`AW-P2-2`、`DEV-P1-1`、`DEV-P2-4`、全棧 5 模組熱部署、Pre-UX 盲審與統一 Windows 全棧 6 模組回歸驗收通過 |
| **sub_11** | `sub_11_aw_v2_engine_schema_and_iterate_workflow` | Full Track | `Completed` | 純 2.0 工作流引擎與 Schema 升級：`steps`/`workflows`/`wires` 全棧統一、全小寫 `kebab-case`、`<step-id>[@<param>][#<key>]`、`plan.md`（`Timeline` 相對連結 + `Changelog`）、`aw.sub-plan`（退役 `umbrella_overview`）、`aw.close` 三態、`code.iterate`、Skill `kind`/`trigger` 與 `@{aw.workflows_catalog}()` |
| **sub_12** | `sub_12_fullstack_v2_skill_architecture_refactor` | Full Track | `Completed` | 全倉 21 顆 Skill 2.0 心智架構重構與純淨化：`plan` 合一、退役頂層 `research`、`standards-docs` 去領域滲漏（`coding-docs.md`）、五大系列命名遷移、`AGENTS.md` 極簡 3 條路由、Phase 2 八項防線補位與全棧回歸驗收 |
| **sub_13** | `sub_13_perf_loop_and_dev_core_todos` | Full Track | `Completed` | 新增 `code.perf-loop` 不變性效能優化閉環工作流（`agents-workflow-coding`）並批次實作 `TODO-33`（Core 2.0 Daemon 活體現場檢視）與 `TODO-41`（`dev test -k` pytest 風格布林篩選解析器） |
| **sub_14** | `sub_14_cli_progress_streaming_and_long_tasks` | Full Track | `Completed` | 晉升並落地 `cli_progress_streaming_and_console_contract`（Stage 1 Runtime 進度包絡＋`CliProgressRenderer` 雙模 8 Hz 單行定格／10s 低頻心跳渲染；Stage 2 全棧 `core`/`dev`/`ast`/`knowledge-db` >10s 長任務進度回報） |
| **sub_15** | `sub_15_layer_a_perf_db_and_docs_check_fixes` | Full Track | `Completed` | 根治 `sub_06` Layer A 檢出三大硬傷：F1 `core` 熱掃描加速（`2,811 -> 239.8 ms`）、F2 `kdb`/`ast` DB 瘦身（`1,020.5 -> 415.2 MB`，`sym_rowid` + `float16` + 邊索引精簡）、F3 C# `enum` 抽取＋`D4` 檔名假陽性清零（`504 -> 45`）＋徹底退役 `target` 契約（`172 -> 0` errors） |
| **sub_16** | `sub_16_layer_b_workflow_kdb_ast_core_fixes` | Full Track | `Completed` | 根治 `sub_06` Layer B 實戰檢出四項缺陷：B-01 無狀態 `kdb.sync-docs`＋`docs check` 需求驅動 3.7× 提速、B-02 `kind="workflow"` 與 4 顆 `workflow-*` Skill＋禁寫 `brain/`、B-03 `ast.catch_up_sync` (`SERIALIZE`)、B-04 `core.status` `COLD_ONLY`＋三態文案＋`P07` 實讀強化 |
| **sub_17** | `sub_17_kdb_cold_cursor_fast_reverify_and_plan_notes` | Full Track | `Completed` | 根治 `sub_06` Round 2 實戰檢出三項缺陷：Bug A `kdb` 冷游標全倉誤重解析去重、Bug B `kdb.sync-docs` 防篡改非 `/plans` 簽章快通、Bug C `PlanCheckOutput.passed_notes` 透出動態過關摘要 |
| **sub_18** | `sub_18_skill_seam_fixes_and_aw_batch_workflow` | Full Track | `Completed` | 落地 `DR-01`～`DR-07`：3 處純結構 Skill 接縫修補、領域無關長任務批次自治工作流 `aw.batch`、`dev` 貢獻 `manual-yscb-dev`、`AGENTS.md §2` 補 `/manual-yscb-cli` 第 4 條路由、`test-optimizer`/`code-optimizer` 對接 `aw.batch` 與防嵌套 |
| **sub_19** | `sub_19_research_cognitive_checkpoints_audit_skills_and_standards` | Full Track | `Completed` | `PlanGateRequest.prior_state` 解耦 `kdb.sync-docs`、`workflows_catalog` 去展開欄、`aw.research` 認知斷點×3 節自由正文並移除 `code.research`、`code/test/skill-audit` 改名純化、`AgentsStandards.md` 漸進式討論與依賴定案紅線、全倉 27 技能瘦身 |
| **sub_20** | `sub_20_research_3step_testing_taxonomy_and_toggle` | Full Track | `Completed` | `aw.research` 3 步實質產物收斂（`frame -> analyze -> conclude`）、`P02` 五類任務測試策略歸類與 `P06`/`auto` 防跳測修正、`AwCodingConfig.testing`（`"on"`/`"off"`）編譯期 4 宿主零警告裁剪與執行期門禁分流 |
| **sub_21** | `sub_21_skills_manuals_contradiction_and_hygiene_sweep` | Full Track | `Completed` | Round 5 探索路由與 `IDLE -> aw.close` 收口，及兩輪 4 路 `/blind-subagent` 全倉 91 份編譯版技能／手冊／標準／模板清零（R1 47 項 P0~P2 + R2 20 項殘項收斂、0 死鏈、0 循環跳轉） |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1 (`sub_01`)**：`knowledge-db` 模組骨架、SDK/Config 契約、4 欄 BM25 詞彙引擎、雙源雙向領域詞典與 SQLite WAL 六表倉儲完成並通過靜態與單元檢核
- [x] **里程碑 2 (`sub_02`)**：FastEmbed ONNX 嵌入層、L1+L0 分塊兩段同步與心跳容差狀態機、0.5/0.5 RRF 混合檢索（含 `[GUARD]` 與 `DN-32` 降級）及三級視圖渲染層完成
- [x] **里程碑 3 (`sub_03`)**：零目錄假設文檔雙表 `D1`~`D4` 治理引擎、13 支 CLI `@task` 宣告式門面、`kdb.sync_docs` 門禁與正交 `agents-workflow` 資產落地
- [x] **里程碑 4 (`sub_04`)**：`knowledge-db` 全模組測試集（含 `S01`~`S06` E2E 與無 `aw` 孤立測試）完成、`dev check --strict` 0 fails/0 warns、Pre-UX 盲審通過並完成 Windows 原生驗收
- [x] **里程碑 5 (`sub_05`)**：`core`/`ast`/`agents-workflow` 零耦合空間與詞典貢獻、v1-vs-v2 平行盲審 P0+P1+P2 修補、母倉 `core_v2/yscb/config/` dogfooding、`aw release` 與 `kdb.md` 活規格轉正完成並通過 5 模組 Windows 原生 162/162 回歸
- [x] **里程碑 6 (`sub_06`)**：完成 1.x vs 2.0 完整棧雙模 A/B 總遷移前防退化終測（含 R1–R6、`v1 R2` 與 `v0-fair` 純原生三向對照）並產出定論報告
- [x] **里程碑 7 (`sub_07`)**：完成 v1 歷史效能坑點盤點與 v2 全棧大倉效能審計報告（`R01`），收斂必修清單並裁定出口 ① 三波實作
- [x] **里程碑 8 (`sub_08`)**：完成 Wave A（`core` + `ast` 全部 P0/P1 效能修復與大倉合成效能回歸測試）
- [x] **里程碑 9 (`sub_09`)**：完成 Wave B（`knowledge-db` 全部 P0/P1/P2 效能修復與 Stage 2 讓位續跑／檢索快取回歸測試）
- [x] **里程碑 10 (`sub_10`)**：完成 Wave C（`agents-workflow` + `dev` P1/P2 優化、全棧 `@build` 熱部署與統一 `P06` 驗收守門）
- [x] **里程碑 11 (`sub_11`)**：完成純 2.0 工作流引擎與 Schema 升級（`steps`/`workflows`/`wires`、`plan.md`、`@param#key`、`aw.sub-plan`、`aw.close`、`code.iterate`、`@{aw.workflows_catalog}()`）
- [x] **里程碑 12 (`sub_12`)**：完成全倉 21 顆 Skill 2.0 心智架構重構、底座純淨化、`AGENTS.md` 極簡 3 條路由與全棧 Windows 驗收守門
- [x] **里程碑 13 (`sub_13`)**：落地 `code.perf-loop` 效能閉環工作流與 `TODO-33`（Daemon 活體檢視）/`TODO-41`（`dev test -k` 布林篩選）並通過全棧回歸驗收
- [x] **里程碑 14 (`sub_14`)**：落地 CLI 雙模進度串流契約（`CliProgressRenderer` + Runtime 包絡）與全棧 4 模組 >10s 長任務進度回報並通過全棧回歸驗收
- [x] **里程碑 15 (`sub_15`)**：修復 `sub_06` Layer A 三大硬傷（F1 熱搜尋加速、F2 DB 瘦身、F3 `docs check` 假陽性與退役 `target`）並重跑 Layer A 驗證核心指標大幅改善且 Recall@5 維持 100%
- [x] **里程碑 16 (`sub_16`)**：修復 `sub_06` Layer B 實戰四項缺陷（B-01~B-04）並完成全棧 196/196 回歸驗收，推進 `FS-1`/`FS-2` Round 2 覆驗
- [x] **里程碑 17 (`sub_17`)**：修復 `sub_06` Round 2 檢出三項框架缺陷（Bug A 冷游標去重、Bug B `kdb.sync-docs` 防篡改快通、Bug C `PlanCheckOutput` 透出過關動態摘要）並通過 Windows 全量 62/62 回歸驗收
- [x] **里程碑 18 (`sub_18`)**：落地 `DR-01`～`DR-07`（3 處 Skill 接縫、`aw.batch`、`manual-yscb-dev`、`/manual-yscb-cli` 路由、`test-optimizer`/`code-optimizer` 對接 `aw.batch`）並完成 Windows `@build` 物化 27 技能與回歸驗收
- [x] **里程碑 19 (`sub_19`)**：落地 `PlanGateRequest.prior_state` 解耦 `kdb.sync-docs`、`aw.research` 認知斷點×3 節自由正文並移除 `code.research`、`code/test/skill-audit` 改名純化、漸進式討論紅線與全倉 27 技能瘦身
- [x] **里程碑 20 (`sub_20`)**：落地 `aw.research` 3 步實質產物收斂、`P02` 五類測試策略歸類與 `P06`/`auto` 防跳測提示詞修正、`AwCodingConfig.testing`（`"on"`/`"off"`）編譯期裁剪與門禁分流
- [x] **里程碑 21 (`sub_21`)**：完成 Round 5 四處精準收口與兩輪 4 路 `/blind-subagent` 全倉 91 份技能／手冊／標準／模板純化清零並通過全量回歸
- `sub_13_perf_loop_and_dev_core_todos`
- `sub_14_cli_progress_streaming_and_long_tasks`
- `sub_15_layer_a_perf_db_and_docs_check_fixes`
- `sub_16_layer_b_workflow_kdb_ast_core_fixes`
- `sub_17_kdb_cold_cursor_fast_reverify_and_plan_notes`
- `sub_18_skill_seam_fixes_and_aw_batch_workflow`
- `sub_19_research_cognitive_checkpoints_audit_skills_and_standards`
- `sub_20_research_3step_testing_taxonomy_and_toggle`
- `sub_21_skills_manuals_contradiction_and_hygiene_sweep`
