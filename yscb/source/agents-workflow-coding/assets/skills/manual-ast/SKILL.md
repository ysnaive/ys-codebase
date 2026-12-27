---
name: manual-ast
description: 透過 AST 2.0 跨空間多字面值批次掃描（grep）、符號定義定位（find）、零鎖結構大綱（outline）、符號部位無損切片（slice）與確定性引用圖譜（refs/callers/callees/impact/hierarchy/traverse）執行全倉程式碼與文檔檢索。觸發情境：跨檔搜尋常數／字串／文檔關鍵詞、定位符號定義、查閱大檔類別簽名與行號、切取方法本體、追蹤呼叫／繼承／型別引用關係、或調用原生搜尋與讀檔工具探索工作區前。
---

# 程式碼結構、多字面值掃描與符號圖譜探索 (`manual-ast`)

透過 `ast` 2.0 執行跨納管空間批次檢索、分層結構讀碼與確定性關係分析（行號 100% 真實）。

## 1. 核心探索漏斗

@{slot}("MANUAL_AST_TOOLS")

| 探索階段 | 標準動作（單一反射） | 策略與效益 |
| :--- | :--- | :--- |
| **Stage 1A：跨空間多字面值批次掃描** | `@{task}("ast.grep") "<詞1>" "<詞2>" [-g "<詞3>"] [-f <file>] [--ftype <ext>] [-i]` | 單次 RPC 並發窮舉多個常數、設定鍵、CSS/訊息字串或文檔關鍵詞（零鎖直掃所有納管空間含 `docs/`，自動折疊防截斷；**搜尋以 `-` 開頭之字面值如 `--all-scopes` 時必改用 `-g "<詞>"`** 防被解析為選項） |
| **Stage 1B：符號定義定位** | `@{task}("ast.query_nodes") "<query>" [-f <file>] [-s <space>] [-k <kind,...>] [-v <vis>]` | 依相關度排序（精確 > 前綴 > 子字串）並向上折疊已命中容器之子成員，免成員洗版（帶 `.`/`::` 或單數成員類型 `-k method,field` 展開） |
| **Stage 1.5：結構大綱（L0 零鎖）** | `@{task}("ast.outline") <files...> [-v non-private] [-k methods\|fields\|properties\|types] [-m]` | 單指令多檔列出全部符號與真實行號（內建 8K 無損折疊防截斷），核對同檔完整公開命名譜系；遇 `[Partial Siblings]` 加 `-m` 合併檢視 |
| **Stage 2：分流精準讀碼（禁大段通讀參考檔與擠牙膏）** | `@{task}("ast.slice_parts") "<p1>::<fqn1>" ["<p2>::<fqn2>" ...] [-p outer\|signature\|doc\|body\|skeleton]` | **`<=150L` 小檔免大綱一次直讀**；`>150L` 大檔嚴格分流：**唯讀參考／查證介面與測試慣例**一律先 `ast outline` 再用單次多目標 `ast slice`（或依命中行號窄讀 `<=120L`，嚴禁對非修改參考檔直讀數百行）；**已確認欲落刀修改之目標方法／區段**則依 `outline` `Lstart-Lend` 於同一輪一次讀完該目標成員，嚴禁跨多輪每次 50 行擠牙膏 |
| **Stage 3：引用與影響面防線** | `@{task}("ast.refs") "<sel>"`｜`@{task}("ast.callers") "<sel>"`｜`@{task}("ast.impact") "<sel>" [--depth 3]` | 修改公開介面或刪碼前盤點呼叫端、顯式 `import` 綁定與 `type_expr` 型別引用；動態字串／反射搭配 `@{task}("ast.grep")` 排雷 |

## 2. 進階圖譜、定址語法與索引狀態

- **進階圖譜**：下游 `@{task}("ast.callees") "<sel>"`｜繼承 `@{task}("ast.hierarchy") "<sel>" [-d both\|in\|out]`｜有向圖與懸空邊 `@{task}("ast.traverse_edges") "<sel>" [--status-filter unresolved]`｜體檢 `@{task}("ast.query_nodes") --min-lines <N>` / `--orphans-only`。
- **定址語法**：`[kind ] [<path>::]<qualified_name>[(param_types)][#ordinal]`（雙冒號 `<path>::<fqn>` 走純 L0 零鎖快路徑；跨檔重名 `[AMBIGUOUS]` 時補 `<path>::`）。
- **空間與狀態**：`-s` 預設免填（自動涵蓋全部已註冊納管空間）；`@{task}("ast.status")` 檢視水位，L1 查詢內建增量追趕（大改後可附 `--sync` 或跑 `@{task}("ast.sync")`）；`@{task}("ast.clean")` 為 `[CONDITIONAL]` 清庫指令。

@{slot}("MANUAL_AST_GUIDES")
