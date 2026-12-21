# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：AST 2.0 完備性、v1 多語言平權與效能加固 (`sub_08_ast_v2_parity_and_perf`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Bug Fix  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：承接 4 路審計與 `sub_07` Core 2.0 解鎖，於 `sub_08` 一次清零 AST 2.0 全部 6 項 P0 阻斷（點路徑破壞、Markdown `section` 單行 span、單一 `space_key` 覆寫與缺 `since_gen`、`body_only` 級聯誤刪 `folded_groups`、`__file__` 檔案級邊遍歷消失、C/C++ `.h/.hpp` 原型消失）與多語言解析／查詢／效能 P1 回退，確保完全支撐 `agents-workflow 2.0` 與 `knowledge-db 2.0`。
- **核心目標**：維持 AST 2.0 零語言分支自注入與純唯讀憲法，同時達成與 v1 成熟能力 100% 平權、真實 `< 5 ms` 零全庫讀取 `body_only`、`ts.Query`/`ts.Parser` 快取，以及對齊 `ast.md` 預設 `("/source",)` 聯集空間與 `SchemaMigration(version=2)` 無痛升級。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `Core 2.0` 已解鎖之聯集空間 (`"/source"`)、`ModuleDatabase` `SchemaMigration` 機制、`ctx.resolve_uri()` 與 `core.surface.sdk.compile_dag`。
- **邊界排除 (Explicitly Excluded)**：不破壞 `[DN-AST-01]` 零遮蔽結構、不引入 `networkx`/`pickle`/`Any`、不修改 `core`/`dev` 或 1.x 主線。
- **架構影響範圍**：`core_v2/yscb/source/ast/`（`sdk.py`、`module_entry.py`、`contributes/ast.json`、`assets/queries/*.scm`、`ast_engine/**`、`tests/**`）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** **多空間 M:N 與無痛遷移 (`A7`)**：透過 `SchemaMigration(version=2)` 建立 `file_spaces(file_path, space_key)` 關聯表並回填既有 `files.space_key`，相容本機既有 `index.db`；`clean -s` 僅移除該空間關聯並在歸零時刪除檔案列；`QueryNodesInput` 補 `since_gen: Optional[int] = None`；`AstIndexUpdatedPayload` 補 `spaces_cleaned`。
- **[P00:DR-02]** **預設空間對齊規格**：隨 `sub_07` 開放聯集空間，將 `AstConfig.spaces` 與 `SyncInput.spaces` 預設值對齊 `ast.md` §2.1 改為 `("/source",)`。
- **[P00:DR-03]** **檔案級節點一等公民 (`B2`)**：於 `symbols` 表寫入 `{file}::__file__`（`kind="file"`），預設於 `find`/`query_nodes` 過濾（除非顯式指定 `kind="file"`），但完整參與 `resolve_selector` 與 `traverse_edges` CTE，修復 `traverse <file> -k imports`、頂層呼叫與無標題 Markdown 參照。
- **[P00:DR-04]** **零語言分支紅線**：所有多語言修復（TS `private`、Python `@staticmethod`/`self.field`/首行 docstring、C/C++ `.h/.hpp` 原型與基底類、Markdown `section` span）一律透過 `.scm` 查詢檔、`contributes/ast.json` 或語言無關之結構規則實作，嚴禁在 `ast_engine/` 出現 `if lang_id ==`。

---

## 3. 開放議題與確認紀錄

- 開發者已確認 `sub_08` 範疇與預設空間/遷移策略，並授權直接於 `core_v2/` 執行實機 dogfooding 驗證。
