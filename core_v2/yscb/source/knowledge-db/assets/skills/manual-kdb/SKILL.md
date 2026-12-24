---
name: manual-kdb
description: 透過 knowledge-db 2.0 執行跨空間程式碼與文檔混合語意檢索（search）、雙源領域詞典查詢與維護（means / lexicon）及零目錄假設文檔託管檢核（docs list / check）。觸發情境：以多關鍵字或概念跨檔搜尋未知程式碼／Bug 位置、探索未知路徑文檔、查詢專有名詞定義、或檢查託管 Markdown 標頭與死鏈前。
---

# 知識庫跨碼庫／文檔語意檢索、領域詞典與文檔託管 (`manual-kdb`)

本技能負責**跨全倉程式碼與文檔的 BM25 + 向量混合語意定位、專有名詞釋義與文檔一致性治理**（在不知精確符號名或檔名時先以 `kdb search` 跨檔定位，再銜接 @{skill}("manual-ast") 之 `ast outline / slice / callers / impact` 精準讀碼與拓撲分析；文檔分層準則見 @{skill}("standards-docs")）。

## 1. 意圖路由矩陣 (Intent Routing Matrix)

| 探索 / 治理意圖 | 標準動作（單一反射） | 禁止事項 |
| :--- | :--- | :--- |
| **多需求批次廣搜（單次 RPC）** | `@{task}("knowledge-db.search") -q "<主題1>" -q "<主題2>" [--limit=6]` | 嚴禁逐條單次輪詢拖長對話輪次（`-q` 與位置參數互斥） |
| **單一主題跨倉語意檢索** | `@{task}("knowledge-db.search") "<多關鍵詞或概念>" [--ftype=<ext>] [--limit=8] [-s]` | 嚴禁先用原生全倉 `grep` 盲搜代替語意檢索；僅需限定副檔名（如 `py`/`md`）時再加 `--ftype` |
| **查詢專案專有名詞／縮寫定義** | `@{task}("knowledge-db.means") "<term>" [--exact]` | 嚴禁自行臆測領域縮寫含義 |
| **維護專案領域詞典（Git 版控）** | `@{task}("knowledge-db.lexicon_add") "<term>" -d "<定義>" [--synonyms ...] [--related ...]` | 嚴禁寫入 `DN-XX` / `DR-XX` 編號紀錄 |
| **盤點託管／未託管文檔清冊** | `@{task}("knowledge-db.docs_list") [--scope=all\|managed\|unmanaged]` | 嚴禁假設所有 `.md` 皆位於固定 `docs/` 目錄 |
| **檢核文檔標頭、路徑與斷錨** | `@{task}("knowledge-db.docs_check") [path_prefix] [--strict]` | 嚴禁略過 `D1`~`D4` 檢核逕自宣告文檔對齊 |
| **檢視索引水位與向量覆蓋率** | `@{task}("knowledge-db.status")` | 嚴禁日常檢索前手動執行全量 `index -f` |

## 2. 三級搜尋視圖與空間過濾

- **三級輸出密度**：預設為 Tier 1 緊湊大綱（`--simple`）；加上 `-s`（`--preview`）檢視受 `--max-snippet-lines` 與 8,000 字元階梯預算保護之淨化切片；`-d`（`--detail`）檢視 `symbol_id`、`spaces` 與 `matched_terms`。
- **空間過濾按需下沉**：預設跨全部已配置正權重空間聯集檢索；僅在雜訊過多時查閱 [registered-spaces.md](./references/registered-spaces.md) 並加 `--space=<space_id>`。
- **託管文檔與 `kdb.sync-docs` 治理手冊**：YAML Frontmatter Schema 單一收口於 @{skill}("standards-docs")；託管／未託管分流與 `code.p06` → `kdb.sync-docs` → `code.p07` 兩段過關流程詳閱 [doc-governance-guide.md](./references/doc-governance-guide.md)（計畫帳本見 @{skill}("plan")）。
- **缺模型 `[GUARD]` 守衛**：若輸出頂部出現 `[GUARD] 向量檢索已啟用但本地尚未下載模型...`，必須停步請示開發者是否執行 `@{task}("knowledge-db.model_download")` 或於組態關閉 `enable_vector_search`，嚴禁私自連線下載或無視警告。

## 3. 常見踩坑指南 (Gotchas)

- **查詢內建 JIT 同步**：日常改碼後直接呼叫 `search` 即可，無須手動先跑 `index`；`clean` 屬 `[GATED]` 破壞性指令，未獲開發者顯式授權嚴禁主動執行。
- **鎖定座標後再精準讀取**：透過 `search` 取得候選檔案與行區間後，改以區段讀檔或結構工具精準檢視，避免反覆調用 `-s` 傾倒長文。
@{slot}("MANUAL_KDB_DOMAIN_GUIDES")
