---
name: manual-kdb
description: 透過 knowledge-db 2.0 執行託管／未託管文檔雙表清冊盤點（docs list）、D1-D4 標頭與源碼錨點靜態檢核（docs check）及雙向領域詞典查閱維護（means/lexicon）。觸發情境：盤點受波及託管文檔、檢核 Markdown Frontmatter／死鏈／過時成員引用、或查詢與補錄專案領域專有名詞時。
---

# 知識庫文檔靜態治理與雙向領域詞典 (`manual-kdb`)

負責**託管 Markdown 文檔清冊與 `D1`~`D4` 靜態一致性檢核，以及專案雙向領域詞典維護**（文檔分層規範見 @{skill}("standards-docs")@{if.begin}(has_skill="manual-ast")；跨檔關鍵詞與符號搜尋請用 @{skill}("manual-ast")@{if.end}()）。

## 1. 意圖路由矩陣

| 意圖 | 標準動作（單一反射） | 注意事項 |
| :--- | :--- | :--- |
| **託管／未託管文檔盤點** | `@{task}("knowledge-db.docs_list") [path_prefix...] [--scope=all\|managed\|unmanaged] [--space=<id>] [--full]` | 超過 30 篇時預設自動按目錄聚合摘要（傳入目錄前綴如 `docs/ModuleA` 可展開單一子樹明細，免傾倒全倉清冊） |
| **`D1`~`D4` 文檔一致性檢核** | `@{task}("knowledge-db.docs_check") [path_prefix...] [--strict]` | 支援單次傳入多個目錄或檔案前綴批次檢核 Frontmatter、`source_paths`、相對連結與 `` `Type.Member` `` 存活（省略前綴檢核全倉並自動摺疊超長診斷） |
| **領域詞典查閱與維護** | `@{task}("knowledge-db.means") <term...> [--exact]`｜`@{task}("knowledge-db.lexicon_add") "<term>" -d "<定義>" [--synonyms "a,b"] [--aliases "c,d"] [--related "e,f"]` | `means` 支援多詞批次查詢（未收錄亦回傳退出碼 `0` 不中斷 `&&`）；更新既有詞條用 `@{task}("knowledge-db.lexicon_set")`；嚴禁寫入 `DN-XX`/`DR-XX` |
| **檢視治理狀態水位** | `@{task}("knowledge-db.status")` | `docs list/check` 內建增量同步；`@{task}("knowledge-db.clean")` 為 `[CONDITIONAL]` 清庫指令 |

## 2. 託管分流與 `kdb.sync-docs` 門禁

- 託管簽章分流、`D1`~`D4` 檢核細則與 `kdb.sync-docs` 兩段式過關流程詳見 [doc-governance-guide.md](./references/doc-governance-guide.md)。
