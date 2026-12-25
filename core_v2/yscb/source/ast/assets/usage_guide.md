### `ast` — 靜態語法樹、多字面值掃描與確定性符號圖譜引擎

- **零鎖檢索與讀碼漏斗（免等待索引鎖即時回應）**：
  - `@{task}("ast.grep") <pattern...> [-g <pat>] [-f <path>] [--ftype <ext>] [-s <space>] [-i]` — 跨所有已註冊納管空間（含源碼、測試與文檔）單次並發掃描多個常數、字串、設定鍵或關鍵詞（內建 4K 字元自適應折疊防爆 Context）。
  - `@{task}("ast.outline") <files...> [-v non-private] [-k methods|fields|properties|types] [-m]` — 檢視檔案結構大綱與首行契約摘要（`-k` 支援逗號多值，如 `-k methods,properties`；`-m` 合併跨檔 `partial` 成員）。
  - `@{task}("ast.slice_parts") <file>::<fqn> [-p outer|signature|doc|body|skeleton] [--raw]` — 無損切取指定符號部位（`-p skeleton` 折疊方法體並保留原檔真實 `1-based` 行號）。
- **全倉靜態圖譜與影響面分析（L1 SQLite WAL）**：
  - `@{task}("ast.query_nodes") [query] [-f] [-s] [-l] [-k <kind[,kind...]>] [-v] [--min-lines N] [--orphans-only]` — 全倉符號檢索、巨型函式體檢與零外部入邊死碼篩選（`-k` 支援逗號多值或重複傳入）。
  - `@{task}("ast.callers")` / `@{task}("ast.callees")` / `@{task}("ast.impact")` / `@{task}("ast.hierarchy")` / `@{task}("ast.traverse_edges")` `<seeds...> [--depth N] [--sync]` — 反向呼叫、正向被呼叫（自動展開抽象／介面具象實作）、多跳影響面、繼承階層與自訂圖譜遍歷；`@{task}("ast.refs") <seeds...> [--sync]` — 固定 1-hop 跨空間全引用（含顯式 `import` 綁定與 `type_expr` 型別引用）防線。
  - `@{task}("ast.status")` / `@{task}("ast.sync") [--rebuild]` — 檢視索引水位或執行兩段式增量同步；`@{task}("ast.clean")` 為 `COLD_ONLY` + `[CONDITIONAL]` 清庫指令。
