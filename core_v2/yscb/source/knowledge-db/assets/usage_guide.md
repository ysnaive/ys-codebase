### `knowledge-db` (`kdb`) — 混合語意檢索、詞典與文檔治理

- 混合語意檢索：`@{task}("knowledge-db.search") "<query>" [-s|-d|--simple] [--ftype=md] [--space=<id>]`（詳見 @{skill}("manual-kdb")）
- 領域術語釋義與編修：`@{task}("knowledge-db.means") "<term>"`、`@{task}("knowledge-db.lexicon_list")`、`@{task}("knowledge-db.lexicon_add")`
- 託管文檔盤點與檢核：`@{task}("knowledge-db.docs_list")`、`@{task}("knowledge-db.docs_check") [--strict]`
- 唯讀索引與模型狀態：`@{task}("knowledge-db.status")`、`@{task}("knowledge-db.model_status")`
- 需開發者授權下載模型：`@{task}("knowledge-db.model_download")`（須先請示確認，嚴禁私自連線下載）
