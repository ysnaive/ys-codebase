---
name: manual-kdb
description: 透過 knowledge-db 2.0 執行跨空間資產與文檔自適應語意檢索（search -q）、空間感知精確字面值窮舉（-g/--grep）、檔案聚焦切片（-f/--file）、領域詞典（means/lexicon）與託管文檔檢核（docs list/check）。觸發情境：跨檔搜尋未知資產／文檔位置、多字面值批次窮舉、查詢專有名詞定義、檢核託管 Markdown 標頭與死鏈、或調用原生搜尋與讀檔工具跨檔探索前。
---

# 知識庫跨倉語意檢索、字面值窮舉與文檔託管 (`manual-kdb`)

負責**跨全倉資產與文檔的 BM25 + 向量自適應檢索、空間感知精確字面值窮舉、領域詞典與文檔治理**（@{if.begin}(has_skill="manual-ast")鎖定目標後銜接結構探索 @{skill}("manual-ast")；@{if.end}()文檔分層見 @{skill}("standards-docs")）。

## 1. 意圖路由矩陣

| 意圖 | 標準動作（單一反射） | 注意事項 |
| :--- | :--- | :--- |
| **多主題廣搜 + 多字面值窮舉（單次 RPC）** | `@{task}("knowledge-db.search") -q "<主題1>" -q "<主題2>" [-g "<精確字串或鍵名>"] [--ftype=<ext>]` | `-q` 與位置參數互斥；`-g` 可重複且可單獨執行或與 `-q` 混用，100% 窮舉常數／設定鍵／識別符並附精確行號 |
| **單一概念或識別符檢索** | `@{task}("knowledge-db.search") "<關鍵詞或識別符>" [--ftype=<ext>] [--limit=auto\|N]` | 單一識別符（含 `_`/`.`/`:` 或 CamelCase）自動附掛 `exact@L..` 並補齊引用檔；單檔局部查證可直接用原生 `@{locale}("agent_tool.grep_search")` |
| **第二輪檔案聚焦取切片** | `@{task}("knowledge-db.search") "<關鍵詞>" -f "<path1>" -f "<path2>" [-s]` | 鎖定 `<=3` 檔時預設 `auto` 自動輸出精簡切片，免多跑 1 輪讀檔 |
| **領域詞典查閱與維護** | `@{task}("knowledge-db.means") "<term>" [--exact]`｜`@{task}("knowledge-db.lexicon_add") "<term>" -d "<定義>" [--synonyms "a,b"] [--aliases "c,d"] [--related "e,f"]` | 更新既有詞條用 `@{task}("knowledge-db.lexicon_set")`；同義詞／別名／關聯採單一逗號分隔字串；嚴禁臆測縮寫或寫入 `DN-XX`/`DR-XX` 工單編號 |
| **託管／未託管文檔盤點與檢核** | `@{task}("knowledge-db.docs_list") [--scope=all\|managed\|unmanaged]`｜`@{task}("knowledge-db.docs_check") [prefix] [--strict]` | 零目錄假設（不假設全在 `docs/`）；切勿略過 `D1`~`D4` 檢核 |
| **檢視索引與向量水位** | `@{task}("knowledge-db.status")` | 日常查詢內建 JIT 同步，免先手動 `index -f` |

## 2. 量級自適應輸出密度與空間過濾

- **預設自適應 (`auto`)**：依總命中檔案數 `N` 自動切換——`N <= 3` 檔自動附精簡切片（`<=18` 行 / `6K` 預算）；`4 <= N <= 10` 檔採精簡符號大綱（Top 3 展符號，第 4 檔起 1 檔 1 行）；`N >= 11` 檔或大廣度 `-q` 批次自動壓為 1 檔 1 行高密度清單（含 Top 1 符號與 `exact@L..`）。
- **顯式旗標覆寫**：`--files-only`（強制 1 檔 1 行）、`--simple`（強制符號大綱）、`-s`（`--preview` 強制切片）、`-d`（`--detail` 強制全診斷）。
- **空間過濾與治理**：預設跨全部正權重空間聯集檢索；需限單空間時查閱 [registered-spaces.md](./references/registered-spaces.md) 加 `--space=<id>`。託管文檔與 `kdb.sync-docs` 兩段過關流程詳見 [doc-governance-guide.md](./references/doc-governance-guide.md)。
- **缺模型 `[GUARD]` 守衛**：出現 `[GUARD] 向量檢索已啟用但本地尚未下載模型...` 時，必停步請示是否跑 `@{task}("knowledge-db.model_download")` 或關閉 `enable_vector_search`，嚴禁私自下載或無視。

## 3. 常見踩坑指南 (Gotchas)

- **`clean` 屬 `[GATED]`**：未獲當輪顯式授權嚴禁執行；`--ftype=<ext>` 僅在明確需限定副檔名時按需附加。
@{slot}("MANUAL_KDB_DOMAIN_GUIDES")
