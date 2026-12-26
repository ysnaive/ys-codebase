# Wave 9 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`d2266930`（`poc/wave8_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `5bceb395`、BUG `9789d483`、潔淨度 `0bf72691`）
- **候選總數**：10 項（效能 1 項、BUG 4 項、潔淨度 5 項）

---

## A. 效能候選 (1 項)

### `W9-P1` — `core/packaging/installer/deployer.py` (+ 選配 `yscb.py` / `bootstrap_cabin.py`): 模組物化期預編譯 `__pycache__/*.pyc` 位元組碼快取
- **座標**：`core/packaging/installer/deployer.py:937-946, 546-646`（選配對齊：`yscb.py:1207`、`scripts/bootstrap_cabin.py:210`）
- **實證**：全倉所有子行程（`worker_pool.py:775`、`contract_compiler.py:398`、`system_pkg_ops.py:317`、`yscb.py:1451`、`bootstrap_cabin.py:217`）均設 `PYTHONDONTWRITEBYTECODE=1` / `-B`，且 `.modules/` 唯讀；但 CPython `SourceFileLoader` 在 `-B` 與唯讀目錄下仍直接 `marshal.loads` 既有合法 `.pyc`。實測 `builtins.compile` 佔 `--help` 53%（103ms）、`status --cold` 46%（499ms）、`dev check` 568ms；A/B 預編譯後 `core` 冷匯入 `-60.1%`（-412ms）、warm CLI 匯入 `-51.0%`（-78ms）。
- **改法**：於 `deployer.py` 頂層匯入標準庫 `py_compile`，新增 `_precompile_staged_bytecode(staging_hp, target_hp)` 以 `walk_nonsymlink_dir_tree` 走訪非 symlink `.py` 呼叫 `py_compile.compile(src_py, dfile=final_py, doraise=False)`（位於 `_strip_staging_templates_and_verify` 之後、`_atomic_swap_staged_module_dir` 之前；Windows 原地退避同步後對 `target_hp` 補編一次）。並評估 `optimize=0` 與 `-O` (`optimize=1`) 雙編譯或 `sys.flags.optimize` 之取捨。
- **預估**：全 10 項 workload 同步受益（`01` `-23~30%`、`02` `-36~44%`、`03` `-22~25%`、`04` `-9~11%`、`05~10` `-12~24%`）。

---

## B. BUG 候選 (4 項)

### `W9-BUG-01` [P1] — `core/filesystem/storage/database.py:1182-1204`: DDL 守衛 SQL `LIKE '_yscb_%'` 未跳脫 `_` 萬用字元
- **缺陷**：SQLite 將 `_` 視為單字元萬用字元，導致合法使用者表如 `myscb_items` 在任何 `ALTER TABLE` 時被誤判 `ACCESS_DENIED` 並回滾。
- **修法**：L1186, L1189 改用 `WHERE substr(lower(name), 1, 6) = '_yscb_' OR substr(lower(tbl_name), 1, 6) = '_yscb_'`。

### `W9-BUG-02` [P1] — `ast/ast_engine/store.py:1247-1305`: `load_body_only_context` 未追蹤非髒檔匯入型別之欄位 `type_expr`
- **缺陷**：`caller.py` 呼叫 `A.b.ping()`（`A` 在 `a_mod.py`、`b: B` 指向 `b_mod.py::B`）時，`run_full_4pass_link` 解析為 `b_mod.py::B.ping`，但 `body_only` 增量同步降級為 `UNRESOLVED`（未載入 `a_mod.py` 的 `import_bindings` 與 `B` 符號）。
- **修法**：在 `store.py:1265-1305` 16 跳迴圈內，對載入之子成員非空 `type_expr` 與型別 `bases` 補載所屬檔案之 `import_bindings` 並將目標型別納入 `next_types` 與 `extra_files`。

### `W9-BUG-03` [P2] — `ast/ast_engine/sync_engine.py:39-63`: `compute_ast_config_hash` 遺漏 6 項影響 L1 符號圖譜之 `LanguageSpec` 欄位
- **缺陷**：遺漏 `spaces`、`query_files`、`inline`、`visibility_rules`、`scope_rules`、`receiver_aliases`，導致上述規則變更無法觸發組態漂移自動重建。
- **修法**：補齊上述 6 項欄位序列化進 `compute_ast_config_hash`。

### `W9-BUG-04` [P2] — `core/execution/daemon/service.py:741`: `PeriodicTriggerLoop._run_periodic_once` 於 `finally:` 內使用 `return`
- **缺陷**：靜默吞沒未捕獲之 `BaseException` / `_emit_error` 例外，且觸犯 PEP 765（Python 3.14+ `-W error::SyntaxWarning`）。
- **修法**：L741 `return` 改為 `break`。

---

## C. 程式碼潔淨度候選 (5 項，全屬同子包／同模組 Copy-Paste 去重)

- **`W9-H-01`** (`core/packaging/installer`): `models.py:70-74,732-772` ↔ `provider.py:86-90,724-759` — 抽出 `ins_open_verified_regular_fd` 共用 27L 無追蹤 `os.open`+`fstat`+inode/size 核驗與旗標常數。
- **`W9-H-02`** (`agents-workflow-coding`): `gates.py:445-457,607-619,725-737,944-956,1253-1265` — 抽出 `_verify_single_doc` 消除 5×13=65L 重複單檔守門樣板。
- **`W9-H-03`** (`core/surface/bootstrap`): `system_groups.py:802-817` ↔ `system_module.py:456-471` — 於 `system_access.py` 抽出 `resolve_isolated_match_target` 消除 15L 跨倉隔離解析重複。
- **`W9-H-04`** (`core/execution/runtime`): `contracts.py:1194-1205` ↔ `wire.py:93-104` — 抽出 `normalize_direct_dependencies` 消除 12L `direct_dependencies` 去重校驗。
- **`W9-H-05`** (`ast`): `linker.py:32-48` ↔ `store.py:430-442` ↔ `parsers/ts_helpers.py:41-54` — 於 `models.py` 抽出 `strip_angle_generics(text, *, preserve_unmatched_gt=False)` 整併三處 `<...>` 剝除器（44L）。
