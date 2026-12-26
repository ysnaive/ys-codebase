# Wave 8 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`4924f752`（`poc/wave7_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `f11aa075`、BUG `d6b048b0`、潔淨度 `2db9b2fa`）
- **候選總數**：18 項（效能 2 項、BUG 4 項、潔淨度 12 項）

---

## A. 效能候選 (2 項)

### `W8-P1` — `core/execution/runtime` + `surface/cli/index.py`: 拆分輕量 CLI 契約 (`cli_contracts.py`) 與 Daemon 線路封套 (`daemon_wire.py`)，切斷 CLI 熱路徑對 `contracts.py`（1,963L）與 `core.execution.event` 之預載
- **座標**：`core/execution/runtime/{contracts.py:1-1963, __init__.py:124-252, context_vars.py:13, wire.py:12-22}`、`core/surface/cli/index.py:15,306`
- **實證**：`01_launcher_help_cold` 載入 `runtime.contracts` 佔 28.78ms（14.2%）；warm daemon 啟動 `contracts` + `wire` 佔 36.04ms（28.2%）。`cli/index.py` 頂層匯入 `core.execution.event` 僅供 `payload_filter` 正規化。
- **改法**：同子包新增內部模組 `cli_contracts.py`（移入 CLI 路由與呼叫端實際用到之 21+ 純常數／Enum／輕量 DTO，內聯 17L 純 `primitives` `_normalize_payload_filter`）與 `daemon_wire.py`（移入 `DaemonRpcInvokeEnvelope`/`DaemonRpcInvokeReply`），更新既有 `runtime/__init__.py` `_LAZY_EXPORTS`（零 `__all__` / 白名單異動）；`context_vars.py:13` 改 `import core.execution.runtime as _rt`；`cli/index.py` 移除頂層 `core.execution.event` 匯入。
- **預估**：`01_launcher_help_cold` `-10.8%~-11.8%`；`05`/`07`/`08`/`10` `-8.5%~-10.4%`。

### `W8-P2` — `core/surface/cli/{entrypoint,fast_session,approval}.py`: 切斷 Warm Daemon 熱路徑對 `ConfigStore`（`config.{matrix,manifest,infill}` 2,486L）與 `fs.lock` 之預載與重複讀檔
- **座標**：`core/surface/cli/{entrypoint.py:66,298-367,917-939,980,1277-1286, fast_session.py:51,238,407,458-466, approval.py:19}`
- **實證**：`from core.metadata.config import ConfigStore` + `fs.lock` 在 `entrypoint` 序列佔 25.92ms，對比 `import core.metadata.config as _cfg` 僅 0.49ms；加上重複讀 JSON 共省 26–29ms（warm daemon `-10%~-11%`；與 `W8-P1` 並施合計 `-19%~-21%`）。
- **改法**：`entrypoint.py`/`fast_session.py` 改 `import core.metadata.config as _cfg`、按需建構 `ConfigStore`（`.modules/core/config.schema.json` 不存在時直接合併已讀 `proj_doc`/`loc_doc`）；`entrypoint.py:1277` 直接以 `sec_policy.core_doc` 展開語系鏈、`_maybe_emit_module_drift_notice` 改以已讀 `host_doc` + 輕量 `os.scandir` 偵測漂移；`approval.py:19` 改 `import core.filesystem.fs as _fs` 按需存取 `_fs.FileLock`。

---

## B. BUG 候選 (4 項)

### `W8-BUG-01` [P1] — `ast`: 4-Pass Linker 對 Barrel Re-export 產生之 `EdgeKind.IMPORTS` 邊永久殘留 `unresolved`，破壞全量與增量等價不變量
- **座標**：`yscb/source/ast/ast_engine/linker.py:441-462, 487-529, 1138-1155`
- **缺陷**：`_pass2_imports` 在多跳 barrel 不動點迴圈前即寫出 `syn_edges` 之 `EdgeKind.IMPORTS` 邊；後續 barrel 展開將 `ImportBindingRow` 升級為 `RESOLVED` 卻未同步更新對應 `IMPORTS` 邊，導致 `run_full_4pass_link` 殘留 `UNRESOLVED` 而 `run_body_only_link` 翻為 `RESOLVED`。
- **修法**：延後至 barrel 不動點收斂後依最終 `ImportBindingRow.resolution_status` 統一寫出 `EdgeKind.IMPORTS` 合成邊（或保留索引於升級時同步 `replace`）。

### `W8-BUG-02` [P2] — `ast`: `L0Service._region_cache` 鍵值遺漏 `grammar_ref_for_extension`，導致 `.ts` 與 `.tsx` 同內容發生快取污染
- **座標**：`yscb/source/ast/ast_engine/l0_service.py:397-419`
- **缺陷**：`cache_key = (lang.lang_id, content_hash, req.kinds)` 未含依副檔名解析之 `grammar_ref`，造成相同內容的 `.ts` 與 `.tsx` 互相污染語法區間快取。
- **修法**：計算 `grammar_ref = lang.grammar_ref_for_extension(PurePosixPath(norm_path).suffix)` 納入 `cache_key`。

### `W8-BUG-03` [P2] — `ast`: `selector.py` Tier 3 檔案路徑後綴查詢未轉義 SQLite `GLOB` 萬用字元
- **座標**：`yscb/source/ast/ast_engine/selector.py:227-230`
- **缺陷**：`s.file_path GLOB f"*/{norm_fp}"` 將 `[id]/page.tsx` 的 `[id]` 解釋為字元集，漏配 `[id]/page.tsx` 反錯配 `i/page.tsx`。
- **修法**：改用無萬用字元精確後綴比對或轉義 `LIKE ... ESCAPE '\\'`（比照 `engine.py:72-73`）。

### `W8-BUG-04` [P2] — `agents-workflow`: `release_manifest.json` 短迴路未傳遞／檢查自訂外部巨集之 `non_cacheable` 旗標
- **座標**：`agents_workflow/compiler.py:106-119,285,1175`、`agents_workflow/releaser.py:355-481,617-633`
- **缺陷**：呼叫外部自訂巨集時 `compiler.py:285` 已設 `dep_rec.non_cacheable = True`，但未寫入 `CompiledWorkspaceBundle` 與 `release_manifest.json`，導致第 2 次 `aw release` 錯誤短接略過外部自訂巨集重算。
- **修法**：`CompiledWorkspaceBundle` 加 `non_cacheable: bool = False`，於 `_compile_and_store_cached` 傳遞、寫入 `release_manifest.json`，並在 `_try_short_circuit_release` 遇 `non_cacheable is True` 回傳 `None`。

---

## C. 程式碼潔淨度候選 (12 項)

- **`W8-H-01`** (`core/tests`): `test_vfs_storage_space.py:4734` — 移除函式內未用 `import sqlite3`。
- **`W8-H-02`** (`core/tests`): `_harness.py:2132-2144, 2324` — 移除無引用測試常數 `EMBEDDED_MODULE_TEMPLATES` 與其 `__all__` 條目。
- **`W8-H-03`** (`core`): `execution/runtime/step_host.py:84,86` — 移除 `EquivCallContext` 未寫未讀欄位 `is_nested`、`bypass_reload`。
- **`W8-H-04`** (`core`): `execution/runtime/turn_session.py:61,67` + `dispatcher.py:1950,1958` — 移除 `ActiveTurnSession` 只寫不讀欄位 `primary_task_id`、`effective_deadline`。
- **`W8-H-05`** (`agents-workflow`): `macro_parser.py:28-29,355,425,537` — 移除 `_RawMarker` 只寫不讀欄位 `raw_name`、`base_name`。
- **`W8-H-06`** (`agents-workflow`): `frontmatter.py:26,171` — 移除 `ParsedFrontmatter` 只寫不讀欄位 `body_start_index`。
- **`W8-H-07`** (`core`): `filesystem/vfs/scoped.py:2031-2047` — 移除 `KernelVfs.write_text_through_readonly` 冗餘 `super()` 覆寫（直接繼承 `ScopedVfs`）。
- **`W8-H-08`** (`dev`): `dev/checker.py:1311-1319,1354-1365` ↔ `1463-1471,1482-1493` — 抽取 `_lookup_py_audit_cache` / `_store_py_audit_cache` 消除 42L 重複。
- **`W8-H-09`** (`ast`): `ast_engine/selector.py:59-79` ↔ `sdk.py:460-482` — `split_top_level_params` 委派 `yscb.ast.sdk._split_selector_params`（不改 `__all__`）。
- **`W8-H-10`** (`ast`): `ast_engine/linker.py:316-326` ↔ `store.py:444-456` — 抽取共用 `normalize_rel_ref_path` 於 `link_types.py`。
- **`W8-H-11`** (`knowledge-db`): `governance/checker.py:1200-1209` ↔ `1420-1429` — 抽取 `_prewarm_ancestor_file_symbols` 消除 10L 重複。
- **`W8-H-12`** (`ast/tests`): `test_l1_store_and_linker.py:928-950` ↔ `_ast_space_helper.py:9-30` — 刪除重複 `_configure_test_ast_space`，改用 `_ast_space_helper.configure_test_ast_space`。
