---
name: manual-kdb
description: 透過 knowledge-db 2.0 執行託管／未託管文檔雙表清冊盤點（docs list）、D1-D4 標頭與源碼錨點靜態檢核（docs check）及雙向領域詞典查閱維護（means/lexicon）。觸發情境：盤點受波及託管文檔、檢核 Markdown Frontmatter／死鏈／過時成員引用、或查詢與補錄專案領域專有名詞時。
---

# 知識庫文檔靜態治理與雙向領域詞典 (`manual-kdb`)

負責**託管 Markdown 文檔清冊與 `D1`~`D4` 靜態一致性檢核，以及專案雙向領域詞典維護**（文檔分層規範見 @{skill}("standards-docs")@{if.begin}(has_skill="manual-ast")；跨檔關鍵詞與符號搜尋請用 @{skill}("manual-ast")@{if.end}()）。

## 1. 意圖路由矩陣

| 意圖 | 標準動作（單一反射） | 注意事項 |
| :--- | :--- | :--- |
| **託管／未託管文檔盤點** | `@{task}("knowledge-db.docs_list") [--scope=all\|managed\|unmanaged] [--space=<id>]` | 列出 `doc_type`、`status` 與 `source_paths` 綁定數；零目錄假設（不假設全在 `docs/`） |
| **`D1`~`D4` 文檔一致性檢核** | `@{task}("knowledge-db.docs_check") [path_prefix] [--strict]` | 檢核 Frontmatter、`source_paths`、`related_docs`、相對連結與 `` `Type.Member` `` 存活（自動摺疊超長警告；傳 `path_prefix` 查單一目錄／檔案） |
| **領域詞典查閱與維護** | `@{task}("knowledge-db.means") "<term>" [--exact]`｜`@{task}("knowledge-db.lexicon_add") "<term>" -d "<定義>" [--synonyms "a,b"] [--aliases "c,d"] [--related "e,f"]` | 更新既有詞條用 `@{task}("knowledge-db.lexicon_set")`；同義詞／別名／關聯採單一逗號分隔字串；嚴禁寫入 `DN-XX`/`DR-XX` 工單編號 |
| **檢視治理狀態水位** | `@{task}("knowledge-db.status")` | `docs list/check` 內建增量同步；`@{task}("knowledge-db.clean")` 屬 `[GATED]`，未獲當輪授權嚴禁執行 |

## 2. 託管分流與 `kdb.sync-docs` 門禁

- 託管簽章分流、`D1`~`D4` 檢核細則與 `kdb.sync-docs` 兩段式過關流程詳見 [doc-governance-guide.md](./references/doc-governance-guide.md)。
