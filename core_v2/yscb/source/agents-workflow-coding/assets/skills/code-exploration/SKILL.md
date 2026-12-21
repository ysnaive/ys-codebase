---
name: code-exploration
description: 透過 AST 2.0 零鎖單檔大綱（outline）、結構化部位無損切片（slice）與確定性符號圖譜（find/callers/callees/impact/hierarchy/refs/traverse）執行程式碼漏斗探索與影響面評估。觸發情境：探索未知源碼結構、查閱大檔類別簽名與行號、切取方法本體或骨架、追蹤上下游呼叫與繼承關係、評估修改爆炸半徑、或調用原生搜尋與讀檔工具探索源碼前。
---

# 程式碼結構與符號圖譜探索 (`code-exploration`)

透過 `ast` 2.0（L0 零鎖即時大綱／無損部位切片 + L1 全倉確定性符號圖譜）執行**三段式讀碼漏斗**：先定位符號座標，再以 `outline` 或 `slice -p skeleton` 掌握檔案骨架與真實行號，最後精準切片或區段讀取，嚴格杜絕重複整檔盲讀與上下文膨脹。

## 1. 意圖路由與三段式探索漏斗 (Intent Routing Matrix)

| 探索階段 / 意圖 | 標準動作（單一反射） | 禁止事項 |
| :--- | :--- | :--- |
| **Stage 1：全倉符號定位與條件篩選** | `@{task}("ast.query_nodes") "<query>" [-f <file>] [-s <space>] [-l <lang>] [-k <kind>] [-v <vis>]` | 嚴禁直接對大目錄全檔翻讀或盲目廣搜 |
| **Stage 1.5：已知檔案查結構大綱與行號（L0 零鎖）** | `@{task}("ast.outline") <files...> [-v non-private] [-k methods\|fields\|types] [-m]` | 嚴禁對大型源碼檔未看大綱即盲猜行號區間；見 `[Partial Siblings]` 時加 `-m` 合併跨檔分部 |
| **Stage 2：精準切取符號部位或區段讀檔（L0 零鎖）** | `@{task}("ast.slice_parts") "<path>::<fqn>" [-p outer\|signature\|doc\|body\|skeleton] [--raw]`；或依大綱 `Lstart-Lend` 調用 `@{locale}("agent_tool.file_read_range")`（建議單次 $\le 160$ 行） | 嚴禁未看骨架即重複整檔調用 `@{locale}("agent_tool.view_file")` 傾倒 |
| **追蹤上游呼叫者 (`callers`)** | `@{task}("ast.callers") "<selector>" [--depth 1] [--include-refs]` | 嚴禁僅靠純文字搜尋函式名猜測呼叫端 |
| **追蹤下游被呼叫目標 (`callees`)** | `@{task}("ast.callees") "<selector>" [--depth 1]`（預設展開抽象／介面具象實作） | 嚴禁逐檔手動肉眼展開深層呼叫鏈 |
| **評估修改爆炸半徑 (`impact`)** | `@{task}("ast.impact") "<selector>" [--depth 3] [--include-refs]` | 嚴禁變更公開簽名或核心結構前跳過影響面盤點 |
| **檢視繼承、介面與分部折疊 (`hierarchy`)** | `@{task}("ast.hierarchy") "<selector>" [-d both\|in\|out] [--depth 4]` | 嚴禁以純文字搜尋推測跨檔繼承樹 |
| **刪碼前跨空間全引用防線 (`refs`)** | `@{task}("ast.refs") "<selector>"`（一次展開 `CALLS/INHERITS/IMPLEMENTS/IMPORTS/REFERENCES`） | 嚴禁僅憑 `callers == 0` 直接刪除符號 |
| **通用有向圖遍歷與懸空呼叫審計 (`traverse`)** | `@{task}("ast.traverse_edges") "<selector>" [-d in\|out\|both] [-k ...] [--status-filter unresolved]` | 嚴禁忽略懸空引用邊 |
| **巨型函式體檢與孤兒死碼初篩 (`find`)** | `@{task}("ast.query_nodes") --min-lines <N>` / `@{task}("ast.query_nodes") --orphans-only` | 嚴禁未經雙重查證即將孤兒清單直接定罪刪除 |

@{slot}("CODE_EXPLORATION_TOOLS")

## 2. 確定性符號定址與索引狀態速查

- **統一符號選擇器語法**：`[kind ] [<path>::]<qualified_name>[(param_types)][#ordinal]`
  - **純 L0 零鎖快路徑**：`slice` 傳入 `<path>::<fqn>`（例：`src/engine.py::Engine.run`）免查 L1 資料庫即刻無損切片，且與 C++ 作用域 `::` 自動區分；`-p skeleton` 會折疊實作主體並維持原檔真實 `1-based` 行號。
  - **同名異載與歧義消解**：查詢 `Class.Method`（不帶參數）匹配同父型別多載時自動聯集展開；跨不同父型別同名符號返回 `[AMBIGUOUS]`（`exit_code=1`）與候選列表，補上 `<path>::` 或參數型別重查即可。
- **索引水位與增量同步**：
  - `@{task}("ast.status")` 零鎖查看各空間世代水位、髒檔數與可用 Tree-sitter 語法；L1 查詢內建增量追趕，遇 `[STALE SNAPSHOT]` 提示或大批量異動後附加 `--sync` 或執行 `@{task}("ast.sync")` 即可。
  - `@{task}("ast.clean")` 屬 `[GATED]` 冷啟動清庫指令，未獲開發者顯式授權嚴禁主動執行。

@{slot}("CODE_EXPLORATION_GUIDES")

## 3. 常見踩坑指南 (Gotchas)

- **嚴禁使用單冒號 `<file>:<symbol>`**：符號定址強制採用雙冒號 `<path>::<fqn>`，單冒號會導致選擇器解析失敗。
- **大檔優先 `outline` 或 `slice -p skeleton`**：對中大型源碼檔先看大綱或骨架鎖定行號，再精準切取目標方法，避免同檔反覆全量讀取。
- **`--orphans-only` / `callers == 0` 絕不等於 0 引用**：靜態呼叫圖譜不涵蓋所有隱性引用；刪碼前必須結合 `@{task}("ast.refs")` 與 `@{locale}("agent_tool.grep_search")` 雙重查證，明確排除 POCO／DTO 欄位型別、泛型 `<T>`、多型虛擬分派、`[InternalsVisibleTo]`、反射／裝飾器與組態字串引用。
- **跨檔 `partial class` 與標頭實作對**：執行 `outline` 見 `[Partial Siblings]` 提示時，加上 `-m`（`--merged`）檢視跨檔聚合完整成員表，避免漏讀姊妹檔成員。
