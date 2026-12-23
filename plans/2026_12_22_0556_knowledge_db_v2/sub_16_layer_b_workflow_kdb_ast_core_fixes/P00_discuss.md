# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_16_layer_b_workflow_kdb_ast_core_fixes  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature / Bugfix  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據 `sub_06` Layer B（`gemini-helium-low` 實戰三題雙盲評測 [R02](../sub_06_full_stack_ab_regression_benchmark/R02_layer_b_ab_evaluation_report.md)）所揭露之 4 項高價值 v2 缺陷（`B-01`~`B-04`），經開發者逐題確認架構設計後，開立收尾子計畫 `sub_16` 一次根治並推進至 P06 驗收守門，為總遷移前 `FS-1`+`FS-2` 覆驗鋪路。
- **核心目標**：
  1. **`B-01` (`knowledge-db`)**：`kdb.sync-docs` 廢除跨計畫不可靠之全域 `WAITING_DOCS_SYNC` 世代阻斷，改為純無狀態 `D1`~`D4` 機器結構守門（`last_docs_check_gen` 僅作透明效能快取，零死鎖、100% 支援多線並行）＋ 依本計畫影響檔列出命中 `source_paths` 之託管 `docs/` 候選清單；同步將 `docs check` 改採「按引用型別需求驅動反查」，消除展開全目錄 4 萬顆符號跨 IPC 搬運造成的 25s 延遲。
  2. **`B-02` (`agents-workflow` + `agents-workflow-coding`)**：正式引入 `kind: "workflow"` 與 4 顆模組薄定義 `workflow-*` Skill（`workflow-research` 含 `WORKFLOW_RESEARCH_SPECIALIZATIONS` 領域特化插槽表供 `code.research` 注入、`workflow-code-full`、`workflow-code-iterate`、`workflow-code-perf-loop`）；於 `AgentsStandards.md` 明禁將專案計畫、規格與調研報告寫入 IDE 私有暫存／Artifact 目錄。
  3. **`B-03` (`ast`)**：保留公開 `ast.sync` 為 `PREEMPT`，新增內部 `ast.catch_up_sync`（`lock="ast:db", SERIALIZE`）專供唯讀查詢 inline catch-up 使用，徹底消除並發 `ast find` 互殺 `task_preempted`。
  4. **`B-04` (`core` + `agents-workflow` + `agents-workflow-coding`)**：`core.status` 改為 `DispatchMode.COLD_ONLY`，`Daemon` 狀態依組態精準呈現三態（`online` / `offline (on-demand CLI ready)` / `offline (disabled by config, cold CLI only)`），僅於 `context-init` 補註說明；`P07_walkthrough.tmpl.md` 維持 v2 雙層對齊契約（不加回 `CHANGELOG.md`）但強化 `docs/` 實讀語意同步要求。
- **邊界排除 (Explicitly Excluded)**：嚴禁觸碰 1.x 主線（`ys_codebase/source/**`, `docs/**`, 根 `yscb.py`/`AGENTS.md`/`.agents/**`/`CHANGELOG.md`）與 `.vscode/settings.json`；不加回 `CHANGELOG.md` 增量要求。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `kdb.sync-docs` 徹底去全域水位線門禁並加速 `docs check`**：全域水位線（含業務空間指紋）在多線並行計畫下同時存在誤殺與誤放缺陷；改為無狀態 `D1`~`D4` 機器守門（`error > 0 -> FAIL`、`error == 0 -> PASS`），`last_docs_check_gen` 僅作為未變更時之透明快取；`docs check` 改依文檔實際引用型別集合反查目標檔案，目標將 172 篇 `yslib.net` 文檔檢核由 `25s` 壓至 `< 3s`。
- **[P00:DR-02] 正式補齊 `kind: "workflow"` 與 `workflow-*` 模組薄定義系列**：採方式 A（模組薄定義＋插槽合成），`workflow-research` 提供 `WORKFLOW_RESEARCH_SPECIALIZATIONS` 插槽供下游領域模組注入（`aw-coding` 注入 `code.research`），對齊 `manual-*`/`standards-*` 技能對稱性。
- **[P00:DR-03] `ast` 查詢追趕走內部 `SERIALIZE`**：新增 `ast.catch_up_sync` (`cli=None, lock="ast:db", SERIALIZE`) 專供 `engine.py` 查詢追趕，公開 `ast.sync` 續留 `PREEMPT`。
- **[P00:DR-04] `core.status` 改 `COLD_ONLY`、`Daemon` 三態文案與 `P07` 維持雙層對齊**：`core.status` 改純冷指令不觸發 `auto_spawn`；僅於 `context-init` 註明 `offline` 不阻斷 `ast`/`kdb`；`P07` 維持 v2 雙層對齊（`docs/` + Docstrings）不加回 `CHANGELOG.md`。

---

## 3. 開放議題與確認紀錄

- 4 項議題（`B-01`~`B-04`）均已逐題與開發者對齊拍板，授權 Full Track + `/auto` 推進至 P06 驗收守門。
