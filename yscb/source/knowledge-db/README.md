# `knowledge-db` 2.0 (`kdb`)

YS-Codebase 2.0 混合語意檢索、雙源領域詞典與零目錄假設文檔託管模組。

## 核心能力

- **混合語意搜尋（`yscb kdb search`）**：四欄獨立 `avgdl` 加權 Okapi BM25（`k1=1.5, b=0.75`）+ FastEmbed ONNX 雙軌 `0.5/0.5` RRF（`k=60`）、`max + 0.2 * sum` 檔案群組聚合、三級視圖（`Simple / Preview / Detail`）、`limit="auto"` 斷崖與 8,000 字元階梯衰減、雙重 `UniversalRedundancyFilter` 及缺模型 `[GUARD]` 守衛。
- **雙源領域詞典（`yscb kdb means` / `yscb kdb lexicon`）**：`Contributes 2.0` 唯讀基底疊加 Git 版控 `storage://knowledge-db/lexicon.json`，支援雙向同義詞（`0.6x`）、單向別名（`0.6x`）、關聯詞（`0.25x`）`0 ms` 免重建展開，嚴禁收錄 `DN-XX` / `DR-XX`。
- **零目錄假設文檔雙表與 `D1`~`D4` 檢核（`yscb kdb docs list/check`）**：依頂部 Frontmatter 簽章鍵分流 `managed_docs` 與 `unmanaged_docs`，檢核標頭 Schema（`D1`）、`source_paths`（`D2`）、相對連結與 GFM `#anchor`（`D3`）及自有型別繼承鏈符號漂移（`D4`）。
- **零號公理**：本機 `storage.local://knowledge-db/`（SQLite WAL `index.db` 與 ONNX 權重快取）隨時可整包刪除並由版控檔案 100% 無損重建。

## 快速上手

```bash
yscb kdb status
yscb kdb model status
yscb kdb model download          # 選配：顯式冷進程預載本地 ONNX 模型
yscb kdb search "查詢關鍵詞" -s
yscb kdb means RRF
yscb kdb docs check
```
