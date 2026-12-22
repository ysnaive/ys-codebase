# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_05_ecosystem_wiring_and_living_spec_promotion  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：開啟並推進 `sub_05`，先以 `/blind-subagent` 調研 v1 既有功能防退化與 2.0 專屬增強項，再完成生態跨模組接線、`core_v2/` 母倉實機 dogfooding 與活規格轉正；明確糾正 `kdb.sync_docs` 應置於 `code.P06` 與 `code.P07` 之間（維持 `code.P07` 為 `code.full` 終點），且各模組詞條由各自模組獨立貢獻，嚴禁跨模組寄宿。
- **核心目標**：完成 `core` / `ast` / `agents-workflow` / `knowledge-db` 跨模組零耦合詞典與空間接線、修復盲眼調研檢出之 `ast_tracked` / `compiler.py` / 物化資產 / `ValueDetail` 缺陷、完成母倉 `core_v2/` 實機 dogfooding 並將 `kdb.md` 升格為 `_NON_CORE_ACTIVE_SPECS`。
- **既有組件復用與查重 (Reuse Discovery)**：全面復用 Core 2.0 `Contributes 2.0` 跨模組零耦合宣告、`agents-workflow` 頂層 `wires` 與 `@{literal}` / `@{task}` 編譯管線及 `verify_repo_meta.py` 活規格審計器。
- **邊界排除 (Explicitly Excluded)**：嚴禁觸碰 1.x 主線（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`/`AGENTS.md`/`.agents/**`/`CHANGELOG.md`）與 `.vscode/settings.json`；不改動 `code_p07_walkthrough.md`。
- **架構影響範圍**：`core_v2/yscb/source/{core,ast,agents-workflow,knowledge-db}/`、`core_v2/yscb/config/knowledge-db/contribute.json`、`core_v2/_meta/{verify_repo_meta.py,sub_module_design/knowledge-db/{kdb,kdb_scenarios}.md}`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `kdb.sync_docs` 掛接於 `code.P06` 與 `code.P07` 之間**：`code.full` 終點維持 `code.P07`；`wires` 設為 `{"node": "kdb.sync_docs", "after": ["code.P06"], "before": ["code.P07"], "scope": ["code.full"]}`，並同步對齊 `kdb.md`、`kdb_scenarios.md`、`CODE_P07_GUIDES` 與測試斷言。
- **[P00:DR-02] 零跨模組詞典耦合（各模組自管詞條）**：自 `knowledge-db/contributes/knowledge-db.json` 移除 `ScopedVfs` 改留自有詞條；`core`、`ast`、`agents-workflow` 各自新增 `contributes/knowledge-db.json` 貢獻自身領域詞條（`agents-workflow` 同步貢獻 `contributes/ast.json` `["/docs", "/plans"]` 與 `/docs: 1.2`、`/plans: 0.85` 權重）。
- **[P00:DR-03] 防退化 P0 修復與 2.0 工具鏈強化**：修復 `coordinator.py` `ast_tracked`（取 `SpaceIndexStats.space_id`）與 `ValueDetail.type_expr`、`compiler.py` `final_mctx` 與 donor 自訂巨集 dry-run、`registered-spaces.md` `@{literal}`、`doc-governance-guide.md` 納編譯、空空間 `[GUARD]` 提示及 `CODE_P04_GUIDES`/`CODE_RESEARCH_GUIDES` 插槽與 `config_guide.md` 健檢步。
- **[P00:DR-04] 母倉 Dogfooding 與活規格轉正**：新增 `core_v2/yscb/config/knowledge-db/contribute.json`（`project/module_source: 1.0`），重編安裝異動 `@build` 模組並於 `core_v2/` 實機跑通 `aw release --force` 與 `kdb` 指令，並將 `kdb.md` 升格至 `verify_repo_meta.py` `_NON_CORE_ACTIVE_SPECS`。

---

## 3. 開放議題與確認紀錄

- 開發者已確認 `P06 -> kdb.sync_docs -> P07`、各模組自管詞典邊界與授權 Full Track + `/auto` 連續推進至 `P06` 後停靠呈交 Windows 原生跨模組回歸驗收。
