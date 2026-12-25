### `knowledge-db` (`kdb`) — 託管文檔靜態治理與雙向領域詞典

- 託管文檔盤點與檢核：`@{task}("knowledge-db.docs_list") [path_prefix...] [--scope=managed|unmanaged] [--full]`、`@{task}("knowledge-db.docs_check") [path_prefix...] [--strict]`（詳見 @{skill}("manual-kdb")）
- 領域術語釋義與編修：`@{task}("knowledge-db.means") <term...>`、`@{task}("knowledge-db.lexicon_list")`、`@{task}("knowledge-db.lexicon_add")`
- 治理水位檢視：`@{task}("knowledge-db.status")`（`@{task}("knowledge-db.clean")` 為 `[CONDITIONAL]` 清庫指令）
