---
name: manual-ast
description: 透過 AST 2.0 零鎖結構大綱（outline）、符號部位無損切片（slice）與確定性符號圖譜（find/callers/callees/impact/hierarchy/refs/traverse）執行程式碼結構探索與影響面評估。觸發情境：查閱大檔類別簽名與行號、切取方法本體或骨架、精準搜尋符號定義、追蹤呼叫／繼承／型別引用關係、評估公開介面修改爆炸半徑、或調用原生搜尋與讀檔工具探索源碼前。
---

# 程式碼結構與符號圖譜探索 (`manual-ast`)

透過 `ast` 2.0 執行分層結構讀碼與確定性關係分析（行號 100% 真實）。

## 1. 核心探索漏斗

@{slot}("MANUAL_AST_TOOLS")

| 探索階段 | 標準動作（單一反射） | 策略與效益 |
| :--- | :--- | :--- |
| **Stage 1：符號定義定位** | `@{task}("ast.query_nodes") "<query>" [-f <file>] [-s <space>] [-k <kind,...>] [-v <vis>]` | 依相關度排序（精確 > 前綴 > 子字串）並向上折疊已命中容器之子成員，免成員洗版（帶 `.`/`::` 或單數成員類型 `-k method,field` 展開） |
| **Stage 1.5：結構大綱（L0 零鎖）** | `@{task}("ast.outline") <files...> [-v non-private] [-k methods\|fields\|properties\|types] [-m]` | 單指令多檔列出全部符號與真實行號（內建 8K 無損折疊防截斷），檔頭標註總行數（`<=150L` vs `>150L -> large: slice`） |
| **Stage 2：精準讀碼與切片** | `@{task}("ast.slice_parts") "<p1>::<fqn1>" ["<p2>::<fqn2>" ...] [-p outer\|signature\|doc\|body\|skeleton] [--raw]` | **`<=150L` 小檔免大綱一次直讀**；**凡已跑過 `ast outline` 或 `>150L` 目標檔，一律依大綱行號僅用 `ast slice` 或區段 `read_file` 單輪切完目標函式，嚴禁再整檔全讀** |
| **Stage 3：呼叫、引用與影響面** | `@{task}("ast.callers") "<sel>" [--depth 1]`｜`@{task}("ast.impact") "<sel>" [--depth 3]`｜`@{task}("ast.refs") "<sel>"` | 修改公開介面、常數或刪碼前盤點呼叫端、顯式 `import` 綁定與 `type_expr` 型別引用 |

## 2. 進階圖譜、定址語法與索引狀態

- **進階圖譜**：下游 `@{task}("ast.callees") "<sel>"`｜繼承 `@{task}("ast.hierarchy") "<sel>" [-d both\|in\|out]`｜有向圖與懸空邊 `@{task}("ast.traverse_edges") "<sel>" [--status-filter unresolved]`｜體檢 `@{task}("ast.query_nodes") --min-lines <N>` / `--orphans-only`。
- **定址語法**：`[kind ] [<path>::]<qualified_name>[(param_types)][#ordinal]`（雙冒號 `<path>::<fqn>` 走純 L0 零鎖快路徑；`-p skeleton` 折疊函式體並維持 `1-based` 行號；跨檔重名 `[AMBIGUOUS]` 時補 `<path>::`）。
- **索引狀態**：`@{task}("ast.status")` 檢視水位；L1 查詢內建增量追趕（大改後可附 `--sync` 或跑 `@{task}("ast.sync")`）。`@{task}("ast.clean")` 屬 `[GATED]`，未獲授權禁執行。

@{slot}("MANUAL_AST_GUIDES")

## 3. 常見踩坑指南 (Gotchas)

- **`-s` 空間預設免填**：自動搜全部已索引空間；勿憑目錄名臆測 `-s`，需限定先跑 `@{task}("ast.status")` 查精確 ID。
- **非呼叫與字串字面值引用必做兜底**：`ast callers/impact` 聚焦呼叫與繼承，`ast refs` 另涵蓋 `import` 綁定與 `type_expr`，但動態屬性、設定鍵字串、CLI 旗標或反射仍須搭配@{if.begin}(module="knowledge-db") `@{task}("knowledge-db.search") -g` 或@{if.end}()原生 `@{locale}("agent_tool.grep_search")` 全倉排雷。
- **遇 `[Partial Siblings]` 加 `-m`**：一次檢視跨檔 `partial class` 完整成員。
