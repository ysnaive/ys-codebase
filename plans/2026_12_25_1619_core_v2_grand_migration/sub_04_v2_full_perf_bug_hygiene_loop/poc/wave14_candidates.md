# Wave 14 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`b973df38`（`poc/wave13_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `6c2f506d`、BUG `e6e88a15`、潔淨度 `c175b8ad`）
- **候選總數**：8 項（效能 2 項、BUG 2 項皆 P2 / 0 P1、潔淨度 4 項皆 copy-paste 去重 / 全倉 254 檔死碼與吞錯歸零）

---

## A. 效能候選 (2 項)

### `W14-P1` — `ast/grep_service.py` + `core/filesystem/{fs/atomic.py, vfs/provider.py, vfs/scoped.py}`: UTF-8 字节字面值快掃＋POSIX 唯讀 `read_bytes` 去重覆 `lstat`/路徑重驗
- **座標**：`ast/ast_engine/grep_service.py:70-157`、`core/filesystem/fs/atomic.py:71-101`、`core/filesystem/vfs/provider.py:584-635`、`core/filesystem/vfs/scoped.py:1069-1085`
- **提案**：
  - **Part A (`grep_service.py`)**：區分大小寫且不含 `\ufffd` 時將 pattern 預編 UTF-8 `bytes`；排除孤立 `\r` 與非 ASCII 斷行（`\xc2\x85`/`\xe2\x80\xa8`/`\xe2\x80\xa9`）後，以 C 層 `b_ndl in raw_bytes` 跳過未命中檔，命中檔以 `bytes.find()` + `count(b"\n")` 跳掃並僅解碼首條 `sample` 行；`uri_by_path` 直接保留 `SemanticUri` 免 400 次重解析（實測 `-17.9ms`）。
  - **Part B (`core` VFS/FS)**：POSIX 唯讀路徑對已由 `SemanticUri` 驗過之分段免重複 `validate_relative_segment` 與 `root.join()`（保留 `realpath(raw_root)` 與全中間目錄 `lstat` 驗 symlink），葉檔免雙重 `lstat` 直接 `os.open(..., O_RDONLY|O_NOFOLLOW|O_NONBLOCK)` + `os.fstat(fd)`（保留 `ELOOP->ACCESS_DENIED`、`S_ISDIR->IsADirectoryError`、FIFO 安全；實測 `-14.2ms`）。
- **預估**：`06_ast_grep_multi_warm`（417.41ms, IQR 2.41ms）淨降 **`-30.6~32.1ms`（`-7.3%~-7.7%`）**，並兼惠 `03`/`04`/`09`。

### `W14-P2` — `ast/ast_engine/sync_engine.py:570-715`: `full_rebuild` 區間暫停 CPython 循環 GC（`gc.disable()`/`finally: gc.enable()`）
- **座標**：`yscb/source/ast/ast_engine/sync_engine.py:570-715`
- **提案**：冷索引期間 400k+ 純無環 frozen dataclass 觸發 CPython 循環 GC 空掃（Parse 316ms + Link 138ms），於 `full_rebuild`（受 `lock="ast:db"` 串行化）以 `try/finally` 暫停循環 GC 並於結束後恢復。
- **預估**：`04_ast_cold_index`（5260.86ms, IQR 38.49ms）淨降 **`-463~577ms`（`-8.8%~-11.0%`）**。
- **待反方重點審查**：是否觸犯 `AGENTS.md` §3（全域直譯器狀態／紅線）、`dev/ast_rules.py` 規則或常駐 AST Worker 並發請求安全性（如 `gc.isenabled()` 嵌套／併發讀取）。

---

## B. BUG 候選 (2 項，皆 P2)

### `W14-BUG-01` [P2] — `ast/ast_engine/store.py:345-366`: `edge_fingerprint()` 漏算 `start_line/start_col/end_line/end_col/snippet`
- **缺陷**：`contract_relink`（`force_files=frozenset()`）當既有呼叫維持同 `(start_byte, end_byte)` 但改變引數文字（變更 `snippet`）或前置等長換行（改變 `start_line/start_col`）時，`edge_fingerprint` 誤判無變更而跳過寫回，導致邊表與 `--rebuild` 不等價。
- **提案**：於 `edge_fingerprint()` 補納入 `r.span.start_line, r.span.start_col, r.span.end_line, r.span.end_col, r.snippet`。

### `W14-BUG-02` [P2] — `ast/ast_engine/engine.py:135-177`: `ast_config_hash` 漂移且 0 髒檔時 `_ensure_snapshot_ready` 誤報 `is_stale=False` 且不重建
- **缺陷**：`ast_config_hash` 變動但空間游標無新髒檔（`diff=0`）時，`pending_dirty=0` 導致 L1 查詢既不觸發 `AST_CATCH_UP_SYNC_REF` 亦回傳 `is_stale=False`，與 `ast status`（`is_stale=True`）及 `docs/ast/engine.md` §3.1/§3.3 矛盾。
- **提案**：顯式追蹤 `config_drifted = (stored_cfg_hash is not None and stored_cfg_hash != cur_cfg_hash)`；若為真，當 `total_space_files <= cfg.auto_sync_max_dirty_files` 觸發 `AST_CATCH_UP_SYNC_REF(SyncInput(spaces=(), rebuild=False))`，否則回傳 `(target_spaces, True, max(pending_dirty, total_space_files))`。

---

## C. 程式碼潔淨度候選 (4 項，全屬 copy-paste 去重)

- **`W14-H-01`** (`core/metadata/config/matrix.py:1686-1715` vs `:2060-2088`): `ConfigStore` 抽出 `_read_and_merge_module_layers(mod_id, *, tolerate_invalid_schema)` 消除 28L 三層組態合併重複。
- **`W14-H-02`** (`core/filesystem/storage/database.py:727-753` vs `:756-779`): `_STG_DDL_AUTH_ACTIONS` 置前，`_STG_AUTH_MUTATION_ACTIONS = _STG_DDL_AUTH_ACTIONS | frozenset({...})` 消除 20L DDL 常數重複。
- **`W14-H-03`** (`core/tests/test_metadata_packaging.py:6097-6123` vs `:6239-6268`): 抽出同檔私有輔助 `_build_fake_env_result(...)` 消除 27–30L 假 venv 構造重複（零改動斷言）。
- **`W14-H-04`** (`core/tests/_cli_e2e_suite.py:309-335` vs `core/tests/test_cli_progress.py:92-124`): 上提共用 `init_minimal_workspace(...)` 至 `core/tests/_harness.py` 消除 27–33L 腳手架重複（零改動斷言）。
