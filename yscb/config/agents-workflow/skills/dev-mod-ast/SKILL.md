---
name: dev-mod-ast
description: 修改 yscb/source/ast/ 前必讀：把關 AST 2.0 組態模式開關、跨模組共演化耦合、Tier 1 venv_group 與零遮蔽隔離、L0/L1 SQLite WAL 鎖與快取邊界、事件與選擇器/scanned_spaces 不變量及建置測試編排。觸發情境：編輯、重構或除錯 yscb/source/ast/ 內源碼、assets/queries/*.scm、contributes/*.json、assets/*_guide.md 或 tests/ 前。
---

# `ast 2.0` 模組研發防呆與不變量守門 (`dev-mod-ast`)

修改 `yscb/source/ast/` 任一檔案前，必核對以下六大維度不變量並按需查閱系統知識庫。

## 1. 組態、模式與派發開關

- **`AstConfig` 5 鍵邊界**：`default_spaces=()`（零硬編碼，禁在模組內寫死空間）；`auto_sync_max_dirty_files=5`（`1..5` 自動追平、`>5` 陳舊直讀；組態漂移亦套用此門檻）；`max_batch_size=256`（超限報 `CODEC_VALIDATION_FAILED`）；`max_traverse_depth=16`、`max_traverse_nodes=2000`。
- **模式分流不變量**：`outline -m` 必先無過濾收集跨檔 `partial` 兄弟檔再套 `-v/-b/-k`；`slice <path>::<fqn>` 100% 純 L0，裸選擇器才經 L1 `resolve`；`find` 預設排除 `file` 與非程式碼域（`--include-markup` 納入），`query` 非空時嚴禁將 `LIMIT/OFFSET` 下推至 SQL 跳過 `rank_and_collapse_find_nodes`；`traverse --status-filter unresolved` 走專屬 SQL 快路徑。

## 2. 跨模組共演化與隱藏耦合

- **型別身分單源**：`ast_engine/models.py` 必反向重匯出 `yscb.ast.sdk`，嚴禁重複定義 dataclass 破壞跨層 `isinstance`。
- **下游強耦合面**：
  - `knowledge-db` 依賴 `AST_INDEX_UPDATED_EVENT`、`SyncOutput.scanned_spaces`、`QueryNodesInput.names`/`since_gen` 與 `AST_QUERY_REGIONS_REF`。
  - `agents-workflow`（`ast_adapter.py`）直接依賴內建 `language="markdown"` 之 9 種 `SyntaxRegion`（`frontmatter`/`fenced_code_block`/`table_row`/`code_span`/`link_destination`/`html_block`/`html_tag`/`list_item`/`task_checkbox`），且其磁碟快取指紋僅涵蓋 `manifest.json` 與 `contributes/ast.json`。
- **文檔與 Schema 連動**：異動 CLI 子命令或旗標時，同步更新 `assets/usage_guide.md`（使用 `@{literal.begin}()@{task}("...")@{literal.end}()`）、`assets/config_guide.md`、`README.md`、`docs/ast/{spec,reference}.md` 與 `agents-workflow-coding` 之 `manual-ast`；修改 `store.py` 遷移時必同步 `_V4_SECONDARY_INDEX_NAMES` / `_V4_SECONDARY_INDEX_CREATE_SQL`。

## 3. 隔離與選配依賴邊界

- **零遮蔽與零空間侵入**：`yscb/source/ast/` 根目錄嚴禁 `__init__.py` 與 `ast/` 子目錄（防劫持標準庫 `import ast`）；`contributes/core.json` 僅允註冊純唯讀 `health_checks`（嚴禁宣告 `spaces`、`uri_schemes` 或 `gated_allow_rules`）。
- **Tier 1 `venv_group: "ast"` 與純淨門禁**：`manifest.json` 固定隔離 Tree-sitter `>=0.23.0` 與 7 套 Grammar wheels；嚴禁 `networkx`/`pickle`；`sdk.py` 禁 `typing.Any`/`print(`/`getattr(`；`ast_engine/` 嚴禁 `if language == ...` / `elif lang == ...` 硬編碼分支（全由 `TestAstConstitutionalAudit` 與 `dev check ast --strict` 靜態攔截）。
- **零啟動原生載入**：`on_init` 與 `GrammarRegistry.probe_grammars` 僅得以 `importlib.util.find_spec` 探測，嚴禁匯入期載入 `.so`/`.dll`。

## 4. 鎖分層、快取、事件與平台限制

- **寫鎖四分層**：所有 L0/L1 查詢、`grep` 與 `ast.bg_sync`（`DAEMON_ONLY`/`PARALLEL`）一律 `lock=None` 防重入死鎖；`ast.sync` 與 `ast.clean` 持 `ast:db` `PREEMPT`；`ast.catch_up_sync` 與 `ast.bg_sync_exec` 持 `ast:db` `SERIALIZE`（讀路徑追平禁改呼 `ast.sync` 防並發互搶）。
- **抗迴圈與抗檔鎖**：`ast.bg_sync_exec` **必維持 `skip_scan=True`** 防 `SPACE_UPDATED_EVENT` 因果迴圈；`ast.clean` **必維持 `COLD_ONLY` 並先 `self._store.close()`** 防 Windows WAL `-wal`/`-shm` 檔鎖。
- **快取與 SQLite/平台邊界**：`compute_ast_config_hash` 僅雜湊 `.scm` URI（原地改 `.scm` 須跑 `ast sync --rebuild`）；`L0Service._region_cache` 512 筆 FIFO；`ast_meta.ast_stats_cache` 於 `body_only` 增量更新；所有 `IN (...)` 查詢經 `iter_chunks`（`SQLITE_IN_CHUNK_SIZE=500`）防 SQLite 999 參數上限；Linux `virtiofs` 測試用 `-j 2`。

## 5. 靜默 API、`.scm` 與選擇器不變量

- **事件與 `scanned_spaces` 精確去重**：`AST_INDEX_UPDATED_EVENT` 僅於 `ast_generation` 推進或 `clean` 後發射（`noop` 嚴禁發射）；`SyncOutput.scanned_spaces` 僅得收錄本次實際成功執行 `ctx.spaces.scan` 之正規化精確空間鍵（`skip_scan=True` 或失敗者禁入列），供 `knowledge-db` 以精確成員比對跳過重掃。
- **`.scm` 與 L0 邊界**：符號採 `@definition.<kind>`、`@symbol.*`、`@call.site`+`@call.target`、`@import.stmt`/`@export.stmt`；區段採 `@region.<kind>`、`@attr.<key>`、`@span.<key>`、`#set! attr.<key>`；行內層限 `inline`/`pipe_table_cell` 並經位元組預篩（`` ` ``/`<`/`](`）。**`query_regions` 嚴格跳過符號樹與 `post_parse_tasks`**；`post_parse_tasks` 後必重算密封 `decl_sig_hash`；座標必經 `make_span_from_points` 收斂尾端換行；`parts` 禁寫入 SQLite。
- **選擇器與查詢不變量**：`parse_selector` 僅當 `::` 左側含 `/`/`\`/`://`/`.` 才拆 `file_prefix`（保 C++ `::`）；Tier 0–3 消歧遇同容器歸 `OVERLOAD_GROUP`、單一 `folded_groups` 歸 `RESOLVED`、跨容器 `>=2` 一律 `AMBIGUOUS`（`exit_code=1`）。`refs` 查詢期補掃 `import_bindings` + `type_expr`（不物化進 `edges`）；`clean -s` 依 M:N `file_spaces` 僅刪歸屬歸零之孤兒檔。

## 6. 建置測試編排與知識庫指標

- **改碼驗證閉環**：`python yscb.py dev check ast --strict` → `python yscb.py dev test ast -j 2`（改動共享契約補測 `knowledge-db` 與 `agents-workflow`）→ `python yscb.py dev build ast` → `python yscb.py install ast@build --force` → 再執行 `aw compile`/`aw release`。嚴禁手改 `manifest.json` `version` 或在源碼殘留自動生成契約檔（`STALE_CONTRACT_ARTIFACT`）。
- **系統知識庫**：總覽 `@{path}("kdb.docs://ast/README.md")`｜規格 `@{path}("kdb.docs://ast/spec.md")`｜內部設計 `@{path}("kdb.docs://ast/engine.md")`｜查表 `@{path}("kdb.docs://ast/reference.md")`｜防坑 `@{path}("kdb.docs://ast/DESIGN_NOTES.md")`。

## 常見踩坑指南 (Gotchas)

- **原地改 `.scm` 後發現 L1 索引沒更新**：`compute_ast_config_hash` 只雜湊查詢 URI 字串不讀檔內容，驗證 `.scm` 修改必跑 `ast sync --rebuild` 或 `ast clean`。
- **在 `ast find` 對非空 `query` 加 SQL `LIMIT`**：會破壞 `rank_and_collapse_find_nodes` 排序與父容器折疊，導致同名子方法淹沒類別本體。
- **誤把 `skip_scan=True` 或未掃描空間塞進 `scanned_spaces`**：會害 `knowledge-db` 誤以為已掃描而跳過 `ctx.spaces.scan`，導致文檔變更漏檢。
