| **修改 `core` 微內核或根目錄 `yscb.py` 源碼（六域單向 DAG、設定開關耦合、`SemanticUri` 雙參、`virtiofs`、鎖序、Fail-Closed 與唯讀鎖陷阱）** *(修改 yscb/source/core/ 前)* | `@{skill}("dev-mod-core")` |
| **修改 `dev` 工具鏈源碼、`dev/testing/`、`contributes/*.json` 或組態範本（`manifest.json` 唯讀鎖、三契約零殘留、`gated_allow_rules` 正則與 `-W error::ResourceWarning` 守門）** *(修改 yscb/source/dev/ 前)* | `@{skill}("dev-mod-dev")` |
| **修改 `ast` 語法樹與符號圖譜源碼、`.scm` 查詢、`contributes/*.json` 或測試（Tier 1 `venv_group: ast`、L0/L1 鎖邊界、`AST_INDEX_UPDATED_EVENT` 與 `scanned_spaces` 去重契約）** *(修改 yscb/source/ast/ 前)* | `@{skill}("dev-mod-ast")` |
| **修改 `knowledge-db` 源碼、組態、`contributes`、`assets` 技能或測試（純標準庫隔離、選配 `agents-workflow` 降級、`means` 零退出碼、探針快取與 `checkers` 防死鎖、雙水位指紋與 `standards-docs` 純度）** *(修改 yscb/source/knowledge-db/ 前)* | `@{skill}("dev-mod-kdb")` |
| **修改 `agents-workflow` 微內核源碼、巨集、計畫引擎或資產（零 `kdb` 硬依賴、雙階段巨集轉義、`aw.*` 協定、防偽重驗與熱部署順序）** *(修改 yscb/source/agents-workflow/ 前)* | `@{skill}("dev-mod-aw")` |
| **修改 `agents-workflow-coding` 能力包門禁、檢測器或資產（`subagents` 三態／`testing` 雙態條件編譯、純 SDK 隔離、`check_coding_docs` 無鎖與暫態目標錨點守門）** *(修改 yscb/source/agents-workflow-coding/ 前)* | `@{skill}("dev-mod-aw-coding")` |
