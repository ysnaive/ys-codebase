### `knowledge-db` (`kdb`) — 託管文檔靜態治理與雙向領域詞典

- 託管文檔盤點與檢核：`@{task}("knowledge-db.docs_list") [path_prefix...] [--scope=managed|unmanaged] [--full]`、`@{task}("knowledge-db.docs_check") [path_prefix...] [--strict]`（檢核 `D1`–`D4` 與下游 `checkers`，規範見 @{skill}("standards-docs") 與 @{skill}("manual-kdb")）
- 領域術語釋義與編修：`@{task}("knowledge-db.means") <term...>`（未收錄亦回傳退出碼 `0`）、`@{task}("knowledge-db.lexicon_list")`、`@{task}("knowledge-db.lexicon_add")`、`@{task}("knowledge-db.lexicon_set")`
- 治理水位檢視：`@{task}("knowledge-db.status")`（`@{task}("knowledge-db.clean")` 為 `[CONDITIONAL]` `COLD_ONLY` 清庫指令）
