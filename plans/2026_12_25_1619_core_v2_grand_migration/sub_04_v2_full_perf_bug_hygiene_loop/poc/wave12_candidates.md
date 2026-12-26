# Wave 12 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`715c63ff`（`poc/wave11_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `22c93a67`、BUG `235ff5e5`、潔淨度 `2eb346ed`）
- **候選總數**：7 項（效能 1 項、BUG 2 項 P2、潔淨度 4 項）

---

## A. 效能候選 (1 項)

### `W12-P1` — `agents-workflow` `compiler.py` + `dev_validator.py`: 冷模式 `validate_module_contributes` 持久化輕量驗證快取（`cache://agents-workflow/compile_validation_cache.json`）與實例級 `base_state`/`base_key` 記憶化
- **座標**：`agents-workflow/agents_workflow/compiler.py:703-726, 908-975, 1069-1135, 1196-1253`、`agents-workflow/agents_workflow/dev_validator.py:381-399`
- **實證**：`03_dev_check_all_cold`（1259.01ms，IQR 26.67ms）中 `agents-workflow.validate_module_contributes`（×5）耗 287.29ms，其中 5 次 `compile_workspace_bundle` 佔 107.79ms（Call 1 冷編譯耗 81.60ms 並載入 341KB `md_region_cache.json`；Calls 2–5 重複解碼同 `AggregatedContributes` 耗 26.19ms），而 `dev_validator` 僅消費 `bundle.diagnostics`。
- **改法**：
  1. `compile_workspace_bundle` 新增內部選配參數 `diagnostics_only: bool = False`（`dev_validator.py:387` 傳 `True`）；持久化 ~15KB 驗證快取 `cache://agents-workflow/compile_validation_cache.json`（以 `(schema_version, engine_fp, base_key)` 為鍵，存 `diagnostics`、`non_cacheable`、`file_stats`、`exists_probes`、`dir_entries`、`config_snapshots` 與 `module://` 依賴 stat+BLAKE2b-16 雜湊），冷啟動驗證任一不符即回退完整 `_compile_workspace_bundle_uncached`。
  2. 於實例持有之 `CompileBundleCache` 記憶化 `(id(agg), root_key, target_filter, aw_cfg)` → `(_LoadedPackagingState, base_key)`，隨 `_clear_caches()` 清除，消除 Calls 2–5 之 4 次重複解碼。
- **預估**：`03_dev_check_all_cold` 淨加速 `-75~80ms`（`-6.0~6.4%`，~2.9× IQR）並降峰值配置記憶體。

---

## B. BUG 候選 (2 項，0 P1 / 2 P2)

### `W12-BUG-01` [P2] — `ast/ast_engine/grammar_registry.py:163-191`: `LanguageSpec.spaces` 使用裸空間名或聯集空間 `/<name>` 時與 `CoreSystemModule.match_spaces` 永遠失配
- **缺陷**：`CoreSystemModule.match_spaces`（`system_module.py:478`）僅回傳具名 `owner/name`（如 `"project/docs"`），而 `GrammarRegistry.match_extension` 僅做精確集合交集 `allowed & norm_spaces`（`{"/docs"} & {"project/docs"} == set()`），未將 `owner/name` 展開對齊 `/{name}`，導致空間限定語言在實戰 L0/L1 路徑靜默失配。
- **修法**：建立 `norm_spaces` 時將具名 `owner/name` 同步加入 `f"/{name}"`，並於 `space_id="/<name>"` 對具名 `allowed` 做對稱尾綴比對；補 `test_sdk_and_registry.py` 回歸斷言。

### `W12-BUG-02` [P2] — `core/surface/cli/entrypoint.py:1384-1391`: 共用模組別名（Shared Alias）呼叫 `GATED` 任務時，正規命令未還原為模組正式名稱導致 `gated_allow_rules` / `gated_allow_patterns` 失效
- **缺陷**：多模組共享別名（如 `aw`）時 `_SharedCliCommandNode.canonical_path` 首段為別名 `aw` 而非 `task_entry.task_id.module_id.value`；`entrypoint.py:1386` 直接將其傳給 `format_canonical_cli_command`，產出 `"aw deploy --dry-run"` 而非 `"alpha deploy --dry-run"`，導致既定 `^<module_id> ...$` 白名單失配。
- **修法**：改用 `canon_task_path = task_entry.command_path if task_entry.task_id.module_id == CORE_MODULE_ID else (task_entry.task_id.module_id.value, *task_entry.command_path)` 計算 `canonical_cmd`（保留 `_SharedCliCommandNode.canonical_path` 不動以保 `--help` 顯示）；補回歸單測。

---

## C. 程式碼潔淨度候選 (4 項，全屬同檔 Copy-Paste 去重；其餘維度皆 0)

- **`W12-H-01`** (`core/foundation/profiler.py:1919-1936` ↔ `1978-1995`): `FlightLogRouter` 收斂 `_last_daily_prune_date`/`_last_perf_prune_date` 為 `_last_prune_dates: dict[str, str]`，抽出私有 `_append_dated_jsonl` 消除 18L × 2 重複。
- **`W12-H-02`** (`core/packaging/installer/engine.py:763-781` ↔ `1040-1058`): 抽出 `_restore_storage_local_backups` 消除兩處 19L `storage.local/<mod>` 回滾迴圈重複。
- **`W12-H-03`** (`core/packaging/installer/engine.py:1839-1850, 1953-1964, 2002-2013, 2275-2286`): 抽出 `OfflinePackageEngine._build_noop_report` 消除 4 處 12L = 48L 無變更 `DeploymentReport` 組裝重複。
- **`W12-H-04`** (`ast/ast_engine/engine.py:1120-1149` ↔ `1168-1196`): 抽出 `AstService._prepare_l1_query` 消除 `query_nodes` 與 `traverse_edges` 前置 25L × 2 L1 快照就緒重複。
