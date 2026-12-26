# Wave 13 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`07933c8e`（`poc/wave12_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `143f7e56`、BUG `c54957e0`、潔淨度 `45c34fe6`）
- **候選總數**：6 項（效能 2 項、BUG 2 項含 1 P1、潔淨度 2 項均屬 Wave 12 新增檔去重）

---

## A. 效能候選 (2 項)

### `W13-P1` — `ast` `treesitter_driver.py` + `hashing.py` + `store.py`/`sync_engine.py`: 單趟合併 Tree-sitter 查詢、`pat_idx` 派發與無註解 O(1) `named_child_count` 快路徑、空庫重建延後建次級索引
- **座標**：`ast/ast_engine/parsers/treesitter_driver.py:585-775`、`ast/ast_engine/hashing.py:72-120,203-360`、`ast/ast_engine/grammar_registry.py:377-404`、`ast/ast_engine/parsers/ts_helpers.py:232-248`、`ast/ast_engine/store.py:798-860,1076-1114`、`ast/ast_engine/sync_engine.py:669-695`
- **實證**：`04_ast_cold_index`（5285.65ms，IQR 101.42ms）：
  1. 合併單查詢檔語言之 `q_src + span_scm` 為單趟 `QueryCursor.matches`＋`raw_str` 存 `(sb, -eb)` 去 lambda 排序：252 `.py` 實測 `634.4 -> 487.2ms`（`-147.2ms`，0/252 SHA-256 誤差）。
  2. `pat_idx` 預分類派發＋無註解標記時直取 C 層 O(1) `args_node.named_child_count`：76,830 筆呼叫實測 `360.3 -> 230.4ms`（`-129.9ms`，邊數完全等價）。
  3. `prelinked_full_rebuild` 單一 `WriteTx` 內先 `DROP INDEX` 批次 `executemany` 後 `CREATE INDEX IF NOT EXISTS`：實測 `-35~70ms`。
- **預估**：`04_ast_cold_index` 合計 **`-312~347ms`（`-5.9~6.6%`，>3× IQR）**。

### `W13-P2` — `agents-workflow` + `core` `contract_compiler.py`: 驗證快取免重複重驗不可變 `module://` 探針＋契約編譯器單次載入磁碟快取與兄弟 `manifest.json` 快取
- **座標**：`agents-workflow/agents_workflow/{compiler.py:930-946,1335-1356, _validation_cache.py:255-315}`、`core/surface/bootstrap/{contract_compiler.py:500-544,612-648,735-840, factory.py:372,884-900}`
- **實證**：`03_dev_check_all_cold`（1202.38ms，IQR 20.72ms）：
  1. **2a**：`dev check --all` 呼叫 `revalidate_validation_disk_entry` 5 次共 63.80ms，其中 154/161 探針為嚴格不可變之 `module://`（單次 10.11ms）；實例級 `CompileBundleCache.verified_module_disk_keys` 記錄首驗通過之 `(root_key, disk_key)`，後續呼叫跳過不可變 `module://` 重驗（仍完整即時重驗非模組探針與 donor 源碼比對），省 `-40~48ms`。
  2. **2b**：`core.compile_contracts` 11 次呼叫重讀 `contracts_compile_cache.json` 6 次（24.92ms）並重掃兄弟 `yscb/source/*/manifest.json` 10 次（34.06ms）；於 `WorkspaceKernel` 實例掛載受 `_reload_lock` 保護之磁碟快取 `(mtime_ns, size, parsed_entries)` 快照與 `os.lstat` 驗證之兄弟 `manifest` 快取，省 `-48~50ms`。
- **預估**：`03_dev_check_all_cold` 合計 **`-88~98ms`（`-7.3~8.2%`，~4.5× IQR）**。

---

## B. BUG 候選 (2 項)

### `W13-BUG-01` [P1] — `ast/ast_engine/linker.py:276-361, 798-808`: `_resolve_module_file` 與 `_resolve_single_edge` 無法解析無 `/` 之裸檔名相對／標頭匯入與同目錄 Markdown 連結
- **缺陷**：子目錄內 C/C++ `#include "foo.h"`、SPICE `.include "models.lib"`、工作區 `include/foo.h` 之 `#include <foo.h>`，以及子目錄不帶 `./` 之同目錄 Markdown 連結 `[Spec](spec.md)` / `[Spec](spec.md#Overview)` 皆因 `is_rel_or_slash` 漏判裸檔名而落入點號模組分支（拆成 `foo/h.h`）或跳過檔案解析導致 `UNRESOLVED`／`EXTERNAL`。
- **修法**：(1) `_resolve_module_file` 於 `relative_level == 1` 或 `is_rel_or_slash` 時優先查 `normalize_rel_ref_path(source_file, raw) in idx.file_set`，未中再查根目錄 `raw in idx.file_set`；點號分支未中且 `exts` 非空時補查 `idx.files_by_suffix.get(raw)`；(2) `_resolve_single_edge` 檔案連結入口條件擴充為 `edge_kind == EdgeKind.REFERENCES and ("/" in expr or "#" in expr or (not file_rec.is_code_domain and "." in expr))`（查無檔案時正常落回符號解析）。

### `W13-BUG-02` [P2] — `agents-workflow/agents_workflow/compiler.py:203-256, 1437`: `_load_locale_key_sets` 忽略 `donor_overlay`，導致 `dev check`/`dev build` 驗證過期已安裝語系檔
- **缺陷**：`_load_locale_key_sets` 硬編碼讀取 `module://agents-workflow/locales/{definition,<dialect>}.json`，導致 `source/agents-workflow/locales/` 新增或刪除語系鍵時 `dev check agents-workflow` 誤報失敗或漏報通過。
- **修法**：新增選配參數 `donor_overlay: Optional[DonorCompileOverlay] = None` 並於 L1437 傳入，當 `donor_overlay.module_id == "agents-workflow"` 時改讀 `SemanticUri.parse(donor_overlay.source_root_uri).join("locales/...")`。

---

## C. 程式碼潔淨度候選 (2 項，皆屬 Wave 12 新增檔去重；全倉其餘 254 檔均 0 缺失)

- **`W13-H-01`** (`agents-workflow/agents_workflow/{_validation_cache.py:300-403, compiler.py:1114-1192, _vfs_cache.py:194-202}`): 複用 `_vfs_cache._relative_entry_names`，於 `_validation_cache.py` 抽出 `_verify_dir_rel_entries_match` 與共用 donor 驗證核心 `_verify_donor_deps_against_source`，消除 3 處／~75L 重複。
- **`W13-H-02`** (`agents-workflow/agents_workflow/{_validation_cache.py:263-286, compiler.py:1017-1045}`): 於 `_validation_cache.py` 抽出 `revalidate_vfs_probes` 消除兩處 25L 非 `module://` VFS 探針重驗重複。
