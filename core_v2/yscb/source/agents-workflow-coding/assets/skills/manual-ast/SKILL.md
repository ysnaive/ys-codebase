---
name: manual-ast
description: 透過 AST 2.0 零鎖單檔大綱（outline）、結構化部位無損切片（slice）與確定性符號圖譜（find/callers/callees/impact/hierarchy/refs/traverse）執行程式碼漏斗探索與影響面評估。觸發情境：探索未知源碼結構、查閱大檔類別簽名與行號、切取方法本體或骨架、追蹤上下游呼叫與繼承關係、評估修改爆炸半徑、或調用原生搜尋與讀檔工具探索源碼前。
---

# 程式碼結構與符號圖譜探索 (`manual-ast`)

透過 `ast` 2.0 執行**分層讀碼漏斗**：先定位檔案座標，再以零鎖 `outline` / `slice` 精準取證（避免整檔盲讀消耗上下文並確保引用行號 100% 真實）。

## 1. 核心探索漏斗（前置語意入口 + AST 四步）

@{slot}("MANUAL_AST_TOOLS")

| 探索階段 / 意圖 | 標準動作（單一反射） | 為什麼這樣做 (Why) |
| :--- | :--- | :--- |
| **Stage 1：全倉符號定位** | `@{task}("ast.query_nodes") "<query>" [-f <file>] [-s <space>] [-k <kind[,kind...]>] [-v <vis>]` | 確定性鎖定型別與方法所在檔案與行號，免盲掃目錄（`-k` 支援逗號多值） |
| **Stage 1.5：單檔結構大綱（L0 零鎖）** | `@{task}("ast.outline") <files...> [-v non-private] [-k methods\|fields\|properties\|types] [-m]` | 秒級取得成員簽名、真實行號與 `[Partial Siblings]` 姊妹檔（`-k` 支援逗號多值） |
| **Stage 2：無損符號切片（L0 零鎖）** | `@{task}("ast.slice_parts") "<p1>::<fqn1>" ["<p2>::<fqn2>" ...] [-p outer\|signature\|doc\|body\|skeleton] [--raw]`；或依大綱 `Lstart-Lend` 用 `@{locale}("agent_tool.file_read_range")`（單次 $\le 160$ 行） | 支援單指令一次切出多個目標函式本體或骨架，免重複整檔 `@{locale}("agent_tool.view_file")` 傾倒 |
| **Stage 3：呼叫者與影響半徑** | `@{task}("ast.callers") "<selector>" [--depth 1] [--include-refs]`／`@{task}("ast.impact") "<selector>" [--depth 3] [--include-refs]` | 修改公開介面或重構前精準盤點跨模組與測試呼叫端 |

## 2. 進階圖譜查詢、符號語法與索引狀態

- **進階圖譜**：下游呼叫 `@{task}("ast.callees") "<sel>"`｜繼承與介面 `@{task}("ast.hierarchy") "<sel>" [-d both\|in\|out]`｜刪碼前全引用防線 `@{task}("ast.refs") "<sel>"`｜有向圖與懸空邊 `@{task}("ast.traverse_edges") "<sel>" [--status-filter unresolved]`｜體檢篩選 `@{task}("ast.query_nodes") --min-lines <N>` / `--orphans-only`。
- **符號定址語法**：`[kind ] [<path>::]<qualified_name>[(param_types)][#ordinal]`（例：`src/engine.py::Engine.run`）；`slice` 帶 `<path>::<fqn>` 走純 L0 零鎖快路徑，`-p skeleton` 折疊函式體並維持原檔 `1-based` 行號。同名異載自動聯集；跨型別重名回 `[AMBIGUOUS]` 時補 `<path>::` 即可。
- **索引狀態**：`@{task}("ast.status")` 零鎖檢視水位；L1 查詢內建增量追趕（大改後可附 `--sync` 或跑 `@{task}("ast.sync")`）。`@{task}("ast.clean")` 屬 `[GATED]`，未獲授權不可執行。

@{slot}("MANUAL_AST_GUIDES")

## 3. 常見踩坑指南 (Gotchas)

- **`-s` 空間過濾預設免填**：`ast find` / `callers` / `impact` 預設自動搜尋全部已索引空間；切勿憑目錄名臆測 `-s <space>`，確需限定空間時先跑 `@{task}("ast.status")` 確認精確空間 ID（如 `project/src`）。
- **符號定址用雙冒號 `<path>::<fqn>`**：單冒號 `<file>:<symbol>` 會導致解析失敗。
- **定位檔案後優先 `outline` / `slice`（且多目標一次合併）**：勿連跑多次單檔查詢後又整檔盲讀大檔；新增或修改公開型別／API 命名前，必先跑 `@{task}("ast.outline") <file>` 核對同檔完整命名譜系，切勿憑單一搜尋片段類推命名。
- **`--orphans-only` / `callers == 0` 不等於 0 引用**：刪碼前必以 `@{task}("ast.refs")` + `@{locale}("agent_tool.grep_search")` 雙重排雷（POCO、泛型 `<T>`、多型、`[InternalsVisibleTo]`、反射／組態字串）。
- **遇 `[Partial Siblings]` 加 `-m`（`--merged`）**：一次檢視跨檔 `partial class` 完整成員，避免漏讀姊妹檔。
