# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Wave 2 (L1 `filesystem` 21 檔) 四層繁中意圖標註與過度防禦精簡評估 (sub_02)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依主計畫拓樸順序執行 Wave 2 (L1 `filesystem` 共 21 檔：根套件、`fs`、`vfs`、`storage`、`space`) 第一段治理：先於零行為變更前提下完成 Step 1 Agent-First 四層繁體中文無歧義意圖標註，再結合全庫跨領域呼叫點掃描與 Wave 1 值物件建構不變量產出 Step 2《過度設計與冗餘防禦裁決清單》呈交開發者拍板。
- **核心目標**：100% 覆蓋 `core.filesystem` 全數 21 份模組頂層與 606 個類別／非 `@overload` 函式／方法（合計 **627 個符號**）之繁中契約標註（明確陳述輸入前提、鎖順序／OS I/O 副作用、回傳保證與拋錯條件，以及跨平台防坑 `# Why:` 註解），並盤點出進入內部安全邊界後可無損拔除之重複路徑／URI 驗證、多趟 `lstat`／目錄樹掃描與複製貼上樣板。
- **既有組件復用與查重 (Reuse Discovery)**：嚴格對齊 `core_v2/sub_module_design/filesystem/{fs,vfs,storage,space}.md` 四份活規格與 `core_v2/tests/test_gate0.py` AST 靜態契約規則（包含零跨協作者私有存取 `_assert_no_cross_collaborator_private_calls` 與禁用工單／步驟雜訊正則）。
- **邊界排除 (Explicitly Excluded)**：第一段（Step 1 + Step 2）嚴格維持執行期語法樹 **100% 零行為變更**（全部 21 檔已通過剝除 Docstring 後之 `ast.dump` 完全等價驗證）；未獲開發者對 Step 2 清單拍板前，絕不執行任何 Step 3 程式碼刪減或公開規格變更。
- **架構影響範圍**：`core_v2/source/core/core/filesystem/**/*.py`（Step 1 已完成全量標註：`13,715 -> 14,371` 行，`627/627` 符號 100% 覆蓋，與 Wave 1 合計已達 `1,139/1,139` 符號 100% 覆蓋）。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] Step 1 完成狀態、AST 零行為變更證明與雙模全量驗證**：已完成 `core.filesystem` 全部 21 檔四層繁中無歧義標註與跨平台／併發 `# Why:` 防坑註解，逐檔通過 `ast.dump(strip_docstrings(before)) == ast.dump(strip_docstrings(after))` 100% 執行語意等價驗證、`Gate 0` 禁詞正則零命中檢查，以及 `-B` 與 `-O -B`（開啟 `-W error::ResourceWarning`）雙模全量 **9 大測試套件**驗證。
- **[P00:DR-02] Step 2《Wave 2 (`filesystem`) 過度設計與冗餘防禦裁決清單》（待拍板）**：

### A. `【內部瘦身】` 候選項目（共 16 項：100% 不改公開 API 簽章與四份 `filesystem/*.md` 規格，且完全符合 `Gate 0` 規範）

| 編號 | 檔案與精確行號 | 目標符號 | 現況過度防禦／重複設計問題 | Step 3 具體精簡處方 | 預估淨減／效益 |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **FS-01** | `fs/atomic.py` (L226–L228, L836–L903) | `_normalize_darwin_root_alias`、`_unlink_extra_file_strict`、`_rmdir_strict_with_retry` | ① `_normalize_darwin_root_alias` 為 1 行無狀態私有轉發殼；② `_unlink_extra_file_strict` 與 `_rmdir_strict_with_retry` 複製貼上完全相同的 25 行「無連結檢查 → 補寫入權限 → Win32 6 次退避重試 → `lexists` 殘留轉 `ACCESS_DENIED`」骨架。 | 內聯呼叫 `normalize_posix_root_alias`；抽取單一共用退避移除輔助 `_remove_entry_strict_with_retry` 收斂檔案與空目錄嚴格刪除。 | 約 `-22` 行，消除重試骨架分叉 |
| **FS-02** | `fs/watcher.py` (L124–L184, L294–L321) | `_scan_resync_candidates`、`PollingDirectoryWatcher._scan_all` | 於監看根迴圈內每次遇到目錄根皆重複重建 `{str(k): (k, v) for k, v in prev_snap.items()}` 索引（多根時產生 `O(R × N)` 重複配置），且尾端對已由監看根收納的結果再次重跑整表 `_is_under_any_prefix` 推導。 | 將 `prev_by_raw` 提至外層單次建構共用，並移除尾端對已收納結果的重複全表前綴掃描。 | 約 `-8` 行，消除多根輪詢 `O(R × N)` 建表 |
| **FS-03** | `vfs/echo.py` (L42–L115) | `VfsEchoGuard.record_write` / `_prune_expired_locked` | 每次 `record_write` 皆呼叫 `_prune_expired_locked` 對整張 `OrderedDict` 做 `O(N)` 全表掃描，未利用固定 TTL 下佇列頭即最早到期項之單調性質，且與 `is_suppressed` 內聯過期清理重複。 | 改由 `OrderedDict` 頭部 `while` 彈出已到期項目（均攤 `O(1)`），統一過期淘汰輔助。 | 約 `-10` 行，寫入回音登記降至均攤 `O(1)` |
| **FS-04** | `vfs/readonly.py` (L23–L36, L161–L172, L213–L287) | `_validate_failed_path_pairs`、`ReadonlyPolicy.sync_files` / `authorized_write_tunnel` | ① 手寫字串純度與 UTF-8 檢查重複 `require_pure_str`；② `is_os_readonly` 含 `_lock is None` 死分支；③ 同鎖內串聯 `is_os_readonly` 與鎖檔／解鎖導致單一檔案重複執行 2～4 趟整條祖先鏈 `has_symlink_raw_path` 與 `lstat`。 | 改用 `require_pure_str`、刪死分支，提煉已驗無連結之內部模式切換輔助（僅保留 `tunnel` `finally` 跨外部寫入後之二次無連結檢查）。 | 約 `-18` 行，減少 50%～67% 重複 `lstat` |
| **FS-05** | `vfs/provider.py` (L59–L75, L886–L893) | `_validate_provider_uri`、`MemoryVfsProvider._validate_uri` | `SemanticUri` 建構不變量已保證 `rel_path` 正規化且逐段合法，此處仍於每次 VFS 讀寫熱路徑重複 `split("/")` 逐段重驗，且 `MemoryVfsProvider` 又將 tuple 重新 `"/".join` 還原為原字串。 | 僅保留型別、`scheme` 與 `not uri.uses_module_placeholder` 檢查；`MemoryVfsProvider._validate_uri` 直接回傳 `uri.rel_path`。 | 約 `-14` 行，消除熱路徑切分重組 |
| **FS-06** | `vfs/provider.py` (L78–L91, L189–L210, L282–L307) | `_ensure_realpath_contained`、`_replace_entry_with_retry`、`_resolve_physical_dir_target` | ① `_replace_entry_with_retry` 與 `vfs_replace_entry_with_retry` 為 1:1 轉發殼；② `_ensure_realpath_contained` 唯一呼叫點固定 `allow_equal=False`（死參數）；③ 多處呼叫 `has_symlink_raw_path` 前重複呼叫 `is_symlink_or_reparse`。 | 合併至 `vfs_replace_entry_with_retry`、移除死參數 `allow_equal`，並拔除緊鄰 `has_symlink_raw_path` 前之重複末端檢查。 | 約 `-18` 行，減少重複 `lstat` |
| **FS-07** | `vfs/scoped.py` (L236–L246, L979–L1035, L1908–L1921) | `KernelVfs.write_text_through_readonly`、`ScopedVfs.write_text*` / `write_json*`、`_is_host_control_uri` | ① `KernelVfs.write_text_through_readonly` 與父類 100% 重複（父類已動態呼叫 `self.write_bytes_through_readonly`）；② `write_text*` 與 `write_json*` 重複驗證與編碼；③ 對 `SemanticUri.rel_path` 重複 `.strip("/")` 且含已被首段集合涵蓋之死分支。 | 刪除 `KernelVfs` 重複覆寫方法，提煉 `_encode_vfs_text` / `_encode_vfs_json` 共用，並清理 `rel_path` 冗餘 `.strip("/")` 與死分支。 | 約 `-36` 行，消除子類複製貼上 |
| **FS-08** | `vfs/scoped.py` (L403–L522) | `_check_scheme_write_error`、`_is_covering_control_host_path` | 兩處複製貼上近 25 行相同的 `project` vs `yscb.host` / `yscb` 共深掛載豁免與控制面檔案／目錄遮蔽判定樹。 | 提煉單一純函式 `_is_protected_covering_control_rel` 共用，收斂控制面遮蔽規則為單一真相來源。 | 約 `-22` 行，防雙邊語意漂移 |
| **FS-09** | `vfs/scoped.py` (L1063–L1381) | `ScopedVfs._delete_impl`、`ScopedVfs.move` | 遞迴刪除與目錄搬移對同一棵實體子樹分別執行控制面攔截、唯讀保護掃描與回音收集共 3～4 趟獨立目錄樹走訪。 | 將遞迴子樹預檢（無連結確認、控制面保護、唯讀檢查與回音指紋收集）合併為單趟無連結 `scandir` 掃描。 | 約 `-30` 行，目錄搬移／刪除省 60%+ I/O |
| **FS-10** | `storage/blob_vault.py` (L95–L106, L228–L238, L316–L332) | `_stg_resolve_vault_subpath`、`BlobVault.exists` / `delete` | `_stg_resolve_vault_subpath` 已由 `resolve_contained_subpath` 完成整條路徑無 Symlink 驗證，`exists` 與 `delete` 隨即又呼叫 `has_symlink_raw_path` 對整條祖先目錄鏈重跑二次 `lstat`。 | 移除緊鄰 `_stg_resolve_vault_subpath` 後方之冗餘 `has_symlink_raw_path`（保留末端 `lstat` 與 `open_read` 既有防線）。 | 約 `-8` 行，省去雙倍祖先鏈 `lstat` |
| **FS-11** | `storage/database.py` (L903–L907, L930–L962, L1020–L1024) | `WriteTransaction.{execute,executemany,query_one,query_all}`、`_StgSnapshotReader` / `_StgWriteTransaction` | ① 四個寫入交易方法重複手寫 `_active_lease()`、SQL 純字串檢查與 `_stg_guard_ddl_savepoint`；② 為綁定私有租約額外定義兩個 3 行空殼子類別。 | 抽取 `WriteTransaction._run_guarded_sql` 共用前置檢查與 Savepoint 稽核；改以槽位工廠直接建構 `SnapshotReader` / `WriteTransaction` 移除空殼子類。 | 約 `-32` 行，精簡交易執行鏈 |
| **FS-12** | `space/hasher.py` (L88–L126) | `_hash_full_blake2b128`、`_hash_sparse_adaptive_blake2b128` | 全量與稀疏雜湊重複相同的無連結開啟、`finally: reader.close()` 與 Windows 事後二次 `has_symlink_raw_path` 驗證骨架。 | 提煉單一 `@contextmanager` `_verified_nofollow_hash_reader` 共用開啟、關閉與事後無連結複驗。 | 約 `-16` 行，消除資源管理重複碼 |
| **FS-13** | `space/scanner.py` (L122–L145, L889–L981, L1014–L1093) | 水位讀取輔助、`SpaceScanner._ack_cursor_validated`、`SpaceScanner.clean` | ① 兩組水位讀取函式 100% 同構；② `_ack_cursor_validated` 在唯讀預檢與寫入交易內複製貼上近 35 行完全相同的世代邊界、組態／Merkle 雜湊與游標單調性判斷；③ `clean()` 單空間與全空間分支重複水位墊高與四表刪除 SQL。 | 合併為 `_read_int_watermark`、抽取 `_is_cursor_ack_eligible` 純函式供讀寫兩階段共用，並提煉 `_clean_target_keys_tx` 收斂清理迴圈。 | 約 `-55` 行，根絕預檢／提交條件漂移 |
| **FS-14** | `space/registry.py` (L309–L370, L944–L961, L1388–L1418, L1680–L1759) | `_check_space_uri_owner_boundary` / `_resolve_uri_safe`、動態規格解析與移除排序 | ① `_resolve_uri_safe` 呼叫完 `_check_space_uri_owner_boundary` 後又對同一 URI 重複綁定 `@/` 與查詢 `mount_table.resolve_physical`；② `_load_stateless_dynamic_specs` 重複解析排序邏輯；③ `remove_dynamic_space` / `clear_dynamic_spaces` 對已排序列表過濾後又重建 `owner_rank` 二次 `sorted`。 | 合併單次 URI 邊界審計與實體路徑解析、共用 `_parse_dynamic_spec_rows(..., skip_invalid=...)`，並移除保序過濾後之冗餘重排。 | 約 `-40` 行，省去編譯期雙倍掛載解析 |
| **FS-15** | `space/registry.py` (L971–L1087, L1162–L1383, L2023–L2145) | `_walk_own_entries`、`_matches_space_fast_recursive`、`_explain_space_match_recursive`、`_resolve_candidates_in_space` | ① L2090 扣除 `neg_compose` 時誤呼 `_explain_space_match_recursive(...).matched` 白白配置診斷物件；② 同路徑於 `_walk_own_entries` 與 `_has_intervening_symlink` 末端重複 `lstat`；③ 快篩與 `explain` 重複約 80 行候選入口篩選與 `pos_compose` 控制平面過濾碼。 | `neg_compose` 改呼 `_matches_space_fast_recursive`、複用單次 `lstat` 與中介目錄無連結快取，並提煉共用入口與控制平面過濾輔助。 | 約 `-65` 行，大幅降低大型空間掃描開銷 |
| **FS-16** | `space/registry.py` (L2272–L2276) | `spc_compile_gitignore_rules` | 僅為呼叫 `_compile_rules` 之 1 行無狀態轉發殼（僅供同套件 `gitignore.py` 呼叫）。 | 直接以 `spc_compile_gitignore_rules` 作為實作函式（或收斂單一定義），拔除多餘 1 行包裝殼。 | `-5` 行 |

### B. `【契約級調整】` 候選項目（共 2 項：涉及公開 `__all__` 或 `filesystem/*.md` 規格書，請開發者拍板）

| 編號 | 檔案與精確行號 | 目標符號 | 全庫引用事實與設計重疊說明 | 選項建議（請拍板） |
| :---: | :--- | :--- | :--- | :--- |
| **FS-C01** | `fs/__init__.py`、`vfs/__init__.py`、`storage/__init__.py`、`space/__init__.py` | 零跨領域直接匯入之公開型別別名與回傳結構（型別別名：`BeforeReplaceHook`、`EchoSuppressionHook`、`SqlParam`、`SqlParams`、`SqlRow`；常數：`DEFAULT_WATCHER_IGNORED_DIRS`；回傳結構：`MountHealthEntry`、`ReadonlySyncResult`、`GitignoreSyncResult`） | 全庫跨領域（`metadata`/`packaging`/`execution`/`surface`/`yscb.py`）直接匯入上述名稱之次數皆為 **`0`**（呼叫端皆透過 `PollingDirectoryWatcher`、`ModuleDatabase`、`UriMountTable.health_report()`、`ReadonlyPolicy.sync_files()`、`GitignoreMaterializer.sync()` 間接消費其型別與回傳實例），目前均列於子套件 `__all__` 與對應 Living Specs。 | **選項 1（建議維持公開型別契約）**：全數保留於 `__all__` 與規格書，維持公開 API 參數／回傳型別在靜態型別檢查與下游模組標註上之自洽完整性。<br>**選項 2（僅收斂純型別別名與預設常數）**：將 `BeforeReplaceHook`、`EchoSuppressionHook`、`DEFAULT_WATCHER_IGNORED_DIRS`、`SqlParam`、`SqlParams`、`SqlRow` 移出公開 `__all__` 與規格書，保留具名回傳 `dataclass`。 |
| **FS-C02** | `space/registry.py` (L1918–L2012) + `space.md` | `SpaceRegistry.build_stateless_readonly_matcher` 與 `SpaceRegistry.build_stateless_readonly_owner_matcher` | 兩公開靜態工廠接收完全相同的 4 個參數，且唯一跨領域呼叫端 `execution/runtime/services.py` (L734–L745) 連續呼叫兩者，導致內核啟動時重複執行兩遍 SQLite 動態表讀取與四層空間全量編譯（`_build_stateless_ro_bundles`）；此外兩方法對非法參數之例外型別不一致（前者拋 `TypeError` 或回傳空閉包，後者拋 `ValueError`）。 | **選項 1（整併為單一雙閉包建構入口並統一純型別驗證）**：整併為單一 `SpaceRegistry.build_stateless_readonly_matchers(...) -> tuple[Callable[[HostPath], bool], Callable[[HostPath], Optional[ModuleId]]]`（或保留雙方法但新增單次雙閉包入口供 `services.py` 呼叫，並統一參數純型別驗證），消除啟動期雙倍 SQLite I/O 與空間編譯（同步更新 `space.md` 與 `services.py`）。<br>**選項 2（保守不動公開簽章）**：僅統一內部驗證輔助，維持兩公開靜態方法與 `space.md` 原狀。 |

### C. `【必留保命】` 關鍵防線清單（已於 Step 1 寫入契約與 `# Why:` 註解，Step 3 嚴禁誤刪）

1. **`fs/atomic.py` Win32 Reparse Tag + 建立期 SDDL DACL + `O_NOFOLLOW | O_NONBLOCK` 開檔前後 `(st_ino, st_dev)` 雙重比對**：分別防範 Windows NTFS Junction 繞過 `islink`、防範 `chmod` 無法收緊 NTFS 繼承權限導致暫存檔外洩，以及防範 TOCTOU 置換為 Symlink 或 FIFO 命名管道造成永久阻塞。
2. **`fs/lock.py` `.upg -> .xchg -> 主鎖` 升級閘門序與 `.pin` 租約雙重核對**：阻斷雙共享鎖同升死鎖、阻絕 Win32 解鎖重鎖瞬間遭外部插隊，並徹底消除跨行程探活與關機刪除 `.owner.json` 間之 TOCTOU 競態。
3. **`vfs/scoped.py` `_assert_no_uncollapsed_raw_symlink`、共址控制面豁免與 `_mint_scoped_vfs` 槽位鑄造守衛**：在 `os.path.normpath` 詞法摺疊消去 `symlink/..` 前逐段執行 `lstat` 攔截越界逃逸，並防止業務模組繞過 `VfsHub` 私自鑄造無遮罩視圖。
4. **`storage/database.py` SQLite `set_authorizer` 與 `SAVEPOINT` 事後稽核 + `_write_lock -> _pool_lock` 鎖序**：隔離業務 SQL 與 `_yscb_generation` / `_yscb_watermarks` 內核系統表，防止偽造空間世代號、外部 `ATTACH` 逃逸或讀寫連線池死鎖。
5. **`space/scanner.py` `20ms` Racy-Clean 強制重算、`consume_diff` 預釘選 `0` 與 `clean()` `gen_floor` 水位墊高**：防範同時間戳毫秒級改寫漏檢、防止讀取快照前變更日誌遭並發裁空，以及防止空間清空後舊游標誤認新世代。
6. **`vfs/{readonly,mount,provider}.py` 與 `space/registry.py` 模組內 `_*Internals` (`WeakKeyDictionary`) 橋接結構**：係為同時遵守 `Gate 0` 禁止跨協作者存取私有屬性（`_assert_no_cross_collaborator_private_calls`）與公開類別 1:1 規格書方法對齊（`_assert_class_full_parity`）所設之同套件內部橋接器，嚴禁誤改為直接存取 `obj._private` 以免破壞架構守門測試。

## 3. 開放議題與確認紀錄

- [x] Step 1：`core.filesystem` 全 21 檔（627 個符號）四層繁中無歧義標註與 AST 100% 執行語意等價驗證已完成，並通過 `-B` 與 `-O -B` 雙模全量 9 大測試套件。
- [x] Step 2 開發者已拍板：「皆保留 API 但做內部收斂」——100% 保留 `FS-C01` 與 `FS-C02` 全部公開 API 簽章與四份 `filesystem/*.md` 活規格不變，並將 `FS-01`～`FS-16` 全部內部瘦身及 `FS-C02` 無狀態唯讀工廠內部驗證／匹配邏輯收斂全數納入 Step 3 實作。
