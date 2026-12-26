### `ast` — 靜態語法樹、多字面值掃描與確定性符號圖譜引擎

- **零鎖檢索與讀碼漏斗（免等待索引鎖即時回應）**：
  - `@{task}("ast.grep") <pattern...> [-g <pat>] [-f <path>] [--ftype <ext>] [-s <space>] [-i] [--limit N]` — 跨所有已註冊納管空間（含源碼、測試與 `knowledge-db` 註冊之 `/docs`、`agents-workflow` 註冊之 `/plans`）單次掃描多個精確字面值（非正則，內建 4,000 字元自適應折疊與二進位跳過）。
  - `@{task}("ast.outline") <files...> [-v non-private] [-b static|non-static] [-k methods|fields|properties|types] [-m] [--no-doc]` — 零鎖檢視檔案階層大綱與真實行號（`-k` 支援逗號多值；`-m` 合併跨檔 `partial` 成員；超 8,000 字元自動三級無損壓縮）。
  - `@{task}("ast.slice_parts") <file>::<fqn> [-p outer|signature|doc|body|skeleton|name|parameters|return_type] [--raw]` — 無損切取指定符號部位（`<file>::<fqn>` 走純 L0；`-p skeleton` 折疊實作體並維持原檔真實 `1-based` 行號）。
- **全倉靜態圖譜與影響面分析（L1 SQLite WAL）**：
  - `@{task}("ast.query_nodes") [query] [-f] [-s] [-l] [-k <kind[,kind...]>] [--names] [-v] [--min-lines N] [--orphans-only] [--include-markup] [--sync]` — 相關度排序＋父容器折疊符號檢索、巨型方法體檢與零外部入邊死碼審計。
  - `@{task}("ast.callers")` / `@{task}("ast.callees")` / `@{task}("ast.impact")` / `@{task}("ast.hierarchy")` / `@{task}("ast.traverse_edges")` `<seeds...> [--depth N] [--sync]` — 反向呼叫、正向被呼叫（預設展開抽象／介面具象實作，可傳 `--no-expand-overrides` 關閉）、多跳影響面、繼承階層與自訂圖譜遍歷（支援 `--status-filter unresolved` 斷鏈審計）；`@{task}("ast.refs") <seeds...> [--sync]` — 固定 1-hop 跨空間全引用防線（含顯式 `import` 綁定、`type_expr` 欄位型別與文檔引用）。
  - `@{task}("ast.status")` / `@{task}("ast.sync") [--rebuild]` — 零鎖檢視世代水位與已安裝語法，或執行兩段式增量同步／全量重建；`@{task}("ast.clean")` 為 `COLD_ONLY` + `[CONDITIONAL]` 清庫指令。
