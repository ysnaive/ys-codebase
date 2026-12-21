# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_02_aw_compiler_publisher_and_validator  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：執行 `agents_workflow_v2` 傘計畫子計畫 `sub_02`，實作 `agents-workflow` 2.0 雙階段批次巨集編譯器、8 顆自貢獻巨集 `@task`、9 大靜態門禁、三層物化發布器、事件監聽、Packaging CLI 與 `dev check` 外部驗證器。
- **核心目標**：交付完整、零特例、通過 `dev check --all --strict` 與全量編譯/發布/驗證單元與整合測試之 Packaging 內核。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `sub_01` 之 `sdk.py`、`_byte_patch.py`、`frontmatter.py`、`affix.py`、`ast_adapter.py`，以及 Core 2.0 `LocaleCatalog`、`core.config.{inspect,set}`、`core.compile_contracts`、`core.tasks.list`、`ScopedVfs` 唯讀穿隧與動態空間 `set_dynamic`。
- **邊界排除 (Explicitly Excluded)**：不含 Plan DAG 引擎與 `plan/roadmap/todo/queue`（`sub_03`）、不含 18 技能/5 規範/7 模板正式資產撰寫（`sub_04`）、不含 `agents-workflow-coding`（`sub_05`）。
- **架構影響範圍**：`core_v2/yscb/source/agents-workflow/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 單一語法原語 `@{fn}(args...)` 與 `@{fn.begin}/.<clause>/.end`：內核僅強制 `.begin/.end` 配對與字面量參數解析，中間子句合法性委派下游 `@task`；獨佔整行自動吞行；HTML 註解經 AST `html_block`/`html_tag` 過濾跳過。
- **[P00:DR-02]** 三層統一 `(output_uri -> active_targets)` 分組：共用 `AGENTS.md`、共用 `.agents/skills/`（`antigravity` + `codex`）與全區單例 Tier 3（全量活躍 `release_targets`）套用同一套多宿主並聯（` | `、`table_row` ` \| `、`link_destination` 首位目標、`if(target=...)` 寬鬆聯集）。
- **[P00:DR-03]** Stage 2 以單調不動點迴圈（上限 4 輪）先收斂所有 `SKILL.md` 存活與空檔自動剔除集合，再對非空技能執行 Post-Stage-2 stdlib YAML 檢核與 `name:` 改寫，最後編譯 `references/*.md`、Tier 3 與 Tier 1。
- **[P00:DR-04]** 動態 `agents-workflow/gitignore` 嚴守「受管單一技能子目錄粒度 `/{skills_dir}/{eff_name}/`」，嚴禁整目錄忽略 `skills_dir`；動態 `agents-workflow/readonly` 保護 Tier 2 受管子目錄、Tier 3 `published/**` 與 `workflow.archived://**`（不含活躍計畫 `changelog.md`）；零舊版標記相容層（純 `<!-- === {marker} BEGIN/END === -->`）。
- **[P00:DR-05]** `aw target list` 為 `SAFE`，`aw target add/remove/set` 為 `CONDITIONAL`（透過 `core.config.set`）；`release` 僅綁 `CONFIG_CHANGED_EVENT` 與 `WORKSPACE_RELOADED_EVENT`（加 `lock="agents-workflow:release"` 防雙跑）；`MODULE_REMOVING_EVENT` 僅於自身被卸載時執行清理。
- **[P00:DR-06]** `agents-workflow.validate_module_contributes` 採 `try: from yscb.dev.sdk ... except ImportError:` 同結構本地 DTO 兜底，對受檢模組查 `core.compile_contracts`、已安裝外部模組查 `core.tasks.list`，合法發送 `WARN` 與 `FAIL`。

---

## 3. 開放議題與確認紀錄

- 全數決策已於傘計畫開立前逐項確認定案。
