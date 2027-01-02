# 專題調研與分析報告：Core Filesystem 領域（fs / vfs / storage / space）Mode A 程式碼與測試全量審計

> **調研主題**：YS-Codebase 2.0 `core.filesystem` 全量靜態品質審計（`/code-audit` `Mode A`）與測試套件審計（`/test-audit`）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；`§2` 採完全自由格式排版，依主題性質客觀呈現實證與分析，嚴禁硬湊無意義陪跑方案。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  - `core.filesystem` 為 YS-Codebase 2.0 微核心（Tier 0 純標準庫）之底層檔案系統與狀態儲存基石，統轄無符號連結實體 I/O 原語（`fs`）、14 組語意 URI 沙盒虛擬檔案系統（`vfs`）、模組專屬 SQLite WAL MVCC 與 CAS 二進位庫（`storage`），以及四層宣告式邏輯檔案空間代數與增量掃描引擎（`space`）。
  - 本分片（Shard R02）執行 **100% 唯讀**之 `Mode A`（允許破壞性清理內部相容別名、單行轉發殼層與無狀態偽方法，並同步更新全倉呼叫端）深度 `/code-audit`（`D1`–`D5` 診斷與 `S1`–`S6` 無損處方）及 `/test-audit`（`T-01`–`T-06` 異味盤點與檔案／方法級 1:1 整併映射）。

- **調研範疇與約束條件**：
  - **生產程式碼範疇（25 個 `.py` 檔案，共 17,671 實體行，100% 逐行審計）**：
    - 根門面：`yscb/source/core/core/filesystem/__init__.py`（6L）
    - `fs/`（4 檔，2,539L）：`__init__.py`（111L）、`atomic.py`（1,177L）、`lock.py`（720L）、`watcher.py`（531L）
    - `vfs/`（7 檔，5,580L）：`__init__.py`（69L）、`capabilities.py`（46L）、`echo.py`（127L）、`readonly.py`（304L）、`mount.py`（1,217L）、`provider.py`（1,546L）、`scoped.py`（2,270L）
    - `storage/`（3 檔，2,199L）：`__init__.py`（29L）、`blob_vault.py`（374L）、`database.py`（1,796L）
    - `space/`（10 檔，7,347L）：`__init__.py`（66L）、`hasher.py`（198L）、`persistence.py`（220L）、`readonly_factory.py`（297L）、`gitignore.py`（604L）、`registry.py`（761L）、`compiler.py`（1,042L）、`rules.py`（1,132L）、`scanner.py`（1,265L）、`walker.py`（1,589L；含套件空行共 7,174L）
  - **測試程式碼範疇（4 個測試檔，共 5,499 實體行，100% 逐行審計）**：
    - `yscb/source/core/tests/test_fs.py`（741L，6 個測試方法）
    - `yscb/source/core/tests/test_vfs.py`（687L，6 個測試方法）
    - `yscb/source/core/tests/test_storage.py`（666L，4 個測試方法）
    - `yscb/source/core/tests/test_space.py`（3,405L，15 個測試方法）
  - **硬性審計約束與三大禁拆紅線**：
    - 嚴守 `CodeQualityStandards.md` 四大反過度工程護欄與 `S6` 三大禁拆閘門（Three No-Split Gates）：凡共享單一鎖序／記憶體狀態表之狀態機（如 SQLite WAL 連線池、五階段檔案鎖、三鎖監看器、增量掃描游標引擎）或共享單一累加器之線性管線，**嚴禁僅因 LOC 偏高而強行拆檔**。
    - 凡 `D2` 死碼刪除或 `Mode A` 簽章／入口收斂，均須通過全倉 `python yscb.py ast refs` + `python yscb.py ast grep` 雙重驗證，排除 DTO、多型分派、動態屬性綁定與組態反射偽陽性。
    - 嚴守 `core` 平台防禦不變量：保留 `virtiofs`/FUSE SQLite `?mode=rw` + `PRAGMA query_only = ON` 與 `-shm` 清理／重開防 `SIGBUS`、Windows 四斜線空 authority SQLite UNC URI、Windows 重解析點精準攔截（僅擋 `SYMLINK` 與 `MOUNT_POINT`，放行 WOF 雲端佔位符）及 `Honest-but-Buggy` 威脅模型。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 子系統拓樸、公開契約邊界與三大禁拆閘門核驗

#### 1. 跨領域與領域內單向 DAG 實證（`D2` 宏觀拓樸：`Pass`）
經全量 AST `Import` / `ImportFrom` 靜態解析驗證，`core.filesystem` 25 個模組 **100% 遵守六領域單向無環依賴**：
- **零向上依賴與零第三方套件**：全數僅依賴 Python 3.11+ 標準庫與 `core.foundation.*`，零匯入 `metadata`、`packaging`、`execution`、`surface`。
- **領域內嚴格分層（`space -> storage -> vfs -> fs -> foundation`）**：
  - `fs` 僅依賴 `core.foundation`（內部 `lock`、`watcher` -> `atomic`）。
  - `vfs` 僅依賴 `core.foundation` 與 `core.filesystem.fs`（內部 `scoped -> {mount, provider, readonly, echo, capabilities}`，`mount -> {provider, capabilities}`，`provider -> capabilities`）。
  - `storage` 僅依賴 `core.foundation`、`fs` 與 `vfs`（內部 `blob_vault -> database`）。
  - `space` 僅依賴 `core.foundation`、`fs`、`vfs` 與 `storage`（內部 `{scanner, gitignore} -> registry -> readonly_factory -> walker -> compiler -> {hasher, persistence} -> rules`）。
- **零循環匯入與零函式內延遲匯入**：三個門面 `__init__.py`（`fs`、`vfs`、`space`）採用標準 PEP 562 `_LAZY_EXPORTS` 按需載入以消除冷啟動匯入開銷，子模組內部無任何方法級 `import` 逃避環路之情事。

#### 2. 公開 SDK 與跨領域契約邊界盤點

| 契約層級 | 匯出門面 | `core.filesystem` 暴露符號 | `Mode A` 變更約束 |
| :--- | :--- | :--- | :--- |
| **主 SDK（63 符號）** | `core.surface.sdk.__all__` | `ScopedVfs`、`ModuleDatabase`、`BlobVault`、`SchemaMigration`、`SpaceSpec`、`SpaceFileEntry`、`SpaceDiffBatch`、`SpaceStatusSnapshot` | 跨模組公開契約；移除類別上誤暴之內部 `@staticmethod` 須同步核驗全倉第一方模組零引用。 |
| **進階 SDK（46 符號）** | `core.surface.sdk.advanced.__all__` | `VfsCapabilities`、`VfsStat`、`StorageOpenOptions`、`SnapshotReader`、`WriteTransaction`、`ConsumerCursor`、`HashPolicy` | 跨模組進階契約；保持 `sdk.__all__` 與 `sdk.advanced.__all__` 交集為空（如 `WriteTransaction.delete_watermark` 由 `knowledge-db` 直接使用，禁止誤判死碼）。 |
| **核心跨領域門面** | `fs` / `vfs` / `storage` / `space` `__all__` | `FileLock`、`PollingDirectoryWatcher`、`atomic_write_*`、`resolve_contained_*`、`sync_tree_from_manifest`、`VfsHub`、`KernelVfs`、`UriMountTable`、`ReadonlyPolicy`、`VfsEchoGuard`、`SpaceRegistry`、`SpaceScanner`、`GitignoreMaterializer` | 僅供 `core.{metadata,packaging,execution,surface}` 與 `core/tests/` 呼叫；`Mode A` 可直接收斂轉發殼層並同步更新核心內部呼叫點。 |

#### 3. 三大禁拆閘門（Three No-Split Gates）適用性裁定
針對本分片 `>500L` 模組逐一檢驗正交變更軸與禁拆條件，**以下 6 個高行數模組明確裁定禁止按 LOC 強拆**：
1. `storage/database.py`（1,796L）— **命中禁拆閘門 #1**：`ModuleDatabase` 圍繞 `_write_lock -> _pool_lock` 雙鎖序、`_OpenDbPathState` 全行程 `-shm` 參照計數、`_StgWriteAuthGate` Authorizer 狀態與 `virtiofs` 防 `SIGBUS` 重開協定構成緊密耦合之 WAL MVCC 狀態機。
2. `fs/lock.py`（720L）— **命中禁拆閘門 #1**：`FileLock` 圍繞 `_guard` 條件鎖、五階段 `_LockPhase`、`_acquire_gen` 世代號與 `.upg -> .xchg -> main` 全域鎖序運作，不可拆分。
3. `fs/watcher.py`（531L）— **命中禁拆閘門 #1**：`PollingDirectoryWatcher` 嚴守 `_callback_lock -> _scan_lock -> _state_lock` 鎖序與雙背景執行緒佇列狀態機。
4. `space/scanner.py`（1,265L）— **命中禁拆閘門 #1**：`SpaceScanner` 圍繞 `_scan_lock -> write_transaction -> _inflight_lock` 維護飛行游標釘選、Racy-Clean 時間窗與日誌折疊狀態機。
5. `space/walker.py`（1,589L）— **命中禁拆閘門 #2**：共享座標／前綴快取之目錄剪枝、高速匹配、解釋溯源與反向路徑解析走訪引擎（僅需方法內 `S1` 階段分解，不拆檔）。
6. `space/compiler.py`（1,042L）— **命中禁拆閘門 #2**：兩階段四層規格合併、無主空間合成、雙 DAG 檢環與 `config_hash` 單向編譯管線（僅抽離與 `rules.py` 重複之控制面保留區常數與判定至獨立策略模組）。

---

### 2.2 靜態程式碼診斷矩陣（`D1`–`D5` Findings & `S1`–`S6` Prescriptions）

#### 1. 全量發現分級總表（`P0: 3`、`P1: 8`、`P2: 2`）

| 編號 | 檔案與精確行號 (`File:Line`) | 維度 | 等級 | 病灶摘要 (Smell & Root Cause) | 處方定律 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| `[F-01]` | `yscb/source/core/core/filesystem/space/registry.py:679-694` | `D5` / `D3` | `[P0]` | `SpcCapturedRegistryView.match_path` 對未驗證 `dirty_paths` 呼叫 `target_hp.path.is_dir()`（`os.stat` **穿透跟隨 Symlink**），繞過 `lstat` 無連結防線且漏做 `pos_entry_prefixes` 快篩與重複系統呼叫。 | `S3` |
| `[F-02]` | `yscb/source/core/core/filesystem/vfs/provider.py:692-751` | `D4` | `[P0]` | `vfs_read_bytes_posix_fast_path` 以 `O_NOFOLLOW\|O_NONBLOCK` 開啟 `fd` 並驗明 `S_ISREG` 後，漏呼 `os.set_blocking(fd, True)` 即交 `BufferedReader.read()`，違反自身行 47 不變量，於 FUSE/`virtiofs` 遇 `EAGAIN` 有截斷或拋 `BlockingIOError` 風險。 | `S3` |
| `[F-03]` | `yscb/source/core/core/filesystem/vfs/scoped.py:86-984, 1893-2142`；`space/rules.py:915-1132`；`space/compiler.py:88-119, 446-517`；`space/gitignore.py:29-35`；`space/registry.py:582` | `D1` / `D5` | `[P0]` | 正交變更軸混雜與控制面策略四處散落複製：`scoped.py`（2,270L）混載「Scheme/控制面隔離策略矩陣 + VFS 讀寫門面 + 外部不可信路徑／解連結匯入器」三軸；`space` 控制面保留名單於 `rules.py`、`compiler.py`、`gitignore.py`、`registry.py` 四處重複維護。 | `S6`、`S3` |
| `[F-04]` | `yscb/source/core/core/filesystem/fs/atomic.py:59-61`；`vfs/scoped.py:259-261, 390-395` | `D2` | `[P1]` | 殘留 3 個零外部引用之單行轉發殼層：`_is_stat_symlink_or_reparse`、`_is_host_control_uri`、`_is_foreign_read_isolated_uri`。 | `S2` |
| `[F-05]` | `yscb/source/core/core/filesystem/space/rules.py:717, 805-807` | `D2` | `[P1]` | 雙重驗證 0 引用死碼屬性 `SpcCompiledRuleSet.items` 與僅為該屬性保留之冗餘欄位 `self._rules`。 | `S2` |
| `[F-06]` | `yscb/source/core/core/filesystem/storage/database.py:1478-1491`；`space/registry.py:614-649` | `D1` / `D2` | `[P1]` | `ModuleDatabase.open_readonly_connection` 於主 SDK 公開類別暴露僅供 `space` 內部單點使用之裸 `sqlite3.Connection` 無狀態 `@staticmethod`；`SpaceRegistry.build_stateless_readonly_*` 兩組無狀態 `@staticmethod` 僅作 1 行轉發。 | `S2` |
| `[F-07]` | `yscb/source/core/core/filesystem/vfs/mount.py:29, 80-85, 1166-1174`；`space/scanner.py:21-26` | `D2` / `D3` | `[P1]` | `mount.py` 跨檔匯入私有 `_SCHEME_TOKEN_RE` 並 100% 重複實作 `_validate_mount_scheme_str`，且行 1166 內聯重複 `vfs_iter_covering_mount_pairs_verified_str`；`scanner.py` 經 `registry` 轉手匯入非門面符號 `spc_ensure_space_tables`。 | `S3` |
| `[F-08]` | `yscb/source/core/core/filesystem/fs/atomic.py:384-436, 471-545`；`vfs/provider.py:81-85, 362-431, 785-879`；`vfs/readonly.py:38-44`；`vfs/scoped.py:1198-1337` | `D3` | `[P1]` | `fs` 與 `vfs` 三層（`atomic` -> `provider` -> `scoped`）之 `bytes` 與 `stream` 原子寫入／唯讀通道／回音紀錄骨架各存在 >90% 鏡像重複；`_is_lstat_readonly` 與 `_is_stat_os_readonly` 重複判定跨平台唯讀位元。 | `S3` |
| `[F-09]` | `yscb/source/core/core/filesystem/space/persistence.py:147-169, 182`；`space/scanner.py:50, 195-220, 269-310`；`space/walker.py:130-159` | `D3` / `D5` | `[P1]` | `persistence.py` 與 `scanner.py` 重複定義 20ms Racy-Clean 常數與「墊高 `gen_floor`/`pruned_gen` + 清空四張掃描表 + `mark_generation_bumped`」交易骨架；`_resolve_patch_rel_path` 複製 `_compute_space_rel_path` 推導邏輯。 | `S3` |
| `[F-10]` | `yscb/source/core/core/filesystem/vfs/scoped.py:617, 642, 674-677, 915-953, 1609-1612`；`vfs/provider.py:362-431`；`space/scanner.py:357-405`；`space/walker.py:449-462, 534-548` | `D4` | `[P1]` | `_validate_move_walk_child` 參數 `move_root_lens` 型別誤標為 `tuple[int, ...]`（實際傳入 `dict[str, int]`）且兩處重複手算已預計算之 `vfs_physical_mount_root_lens`；5 組內部核心函式參數達 8–13 個鬆散參數團塊。 | `S5` |
| `[F-11]` | `yscb/source/core/core/filesystem/space/walker.py:744-1132`；`space/compiler.py:721-1042`；`space/scanner.py:752-989`；`vfs/scoped.py:1433-1531, 1541-1741, 1993-2142`；`fs/atomic.py:846-976` | `D3` / `D1` | `[P1]` | 7 處超長程序（99–389L）違反 SLAP 與 `<=3` 層縮排上限（最高達 6 層巢狀，且 `_walk_own_entries` 以未具名 8 元組傳遞 DFS 堆疊幀；`ScopedVfs.move` 內重複兩段 `ExitStack` 通道與 `EXDEV` 捕獲區塊）。 | `S1`、`S4`、`S5` |
| `[F-12]` | `yscb/source/core/core/filesystem/storage/database.py:1158-1162` | `D4` | `[P2]` | `_stg_guard_ddl_savepoint` 失敗回滾分支之兩次 `lease.conn.execute(...)` 未鏈接 `.close()` 釋放暫態 `sqlite3.Cursor`（與行 424 `_stg_safe_rollback` 不一致）。 | `S3` |
| `[F-13]` | `yscb/source/core/core/filesystem/space/registry.py:151`；`space/rules.py:34`；`space/compiler.py:86` | `D2` / `D5` | `[P2]` | `_init_overlay_instance` docstring 殘留過時弱引用描述；`_UNIVERSAL_GLOBS` 與 `_WILDCARD_INC_TOKENS` 重複常數；`space/` 跨檔匯入混用前導底線 `_Spc*`/`_fn` 與套件內部 `Spc*`/`spc_*` 命名慣例。 | `S5` |

---

#### 2. `[P0]` 與關鍵 `[P1]` 病灶深度實證與無損重構處方

1. **`[F-01]` `SpcCapturedRegistryView.match_path` 穿透符號連結與雙重 stat 漏洞（`space/registry.py:679-694`，`[P0]` / `S3`）**：
   - **實證剖析**：`SpaceScanner._patch_paths_locked`（`scanner.py:821, 837`）於尚未執行行 854 `is_symlink_or_reparse(raw_d)` 過濾前，即將監看器回報之外部路徑 `d_hp` 傳入 `view.match_path(sid, d_hp)`。`SpcCapturedRegistryView.match_path` 行 684 呼叫 `target_hp.path.is_dir()`（底層執行跟隨連結之 `os.stat()`），隨後 `_explain_space_match_recursive` 因 `prechecked_lstat=False` 再執行一次 `os.lstat()`。若受監看目錄出現指向沙盒外或阻塞式特殊掛載之符號連結，行 684 將直接穿透連結目標，且漏掉 `SpaceRegistry.match_path`（行 398–420）具備之 `_probe_target_lstat_kind` 單次 `lstat` 攔截與 `snap.pos_entry_prefixes` O(1) 前綴快篩。
   - **無損處方（`S3`）**：提煉模組級共用函式 `_match_host_path_on_snapshot(snap: _SpcRegistrySnapshot, comp: _SpcCompiledSpace, target_hp: HostPath) -> SpaceMatchExplain`，統一以單次 `_probe_target_lstat_kind(target_hp)`（純 `os.lstat`）判定 `(is_sym, is_d, is_nonreg)`、執行 `pos_entry_prefixes` 快篩並傳入 `prechecked_lstat=True`；`SpaceRegistry.match_path` 與 `SpcCapturedRegistryView.match_path` 共用該實作（對已刪除缺檔路徑 `_probe_target_lstat_kind` 回傳 `(False, False, False)`，100% 保持增量刪除修補語意等價）。

2. **`[F-02]` POSIX 唯讀快路徑 `O_NONBLOCK` 描述符未切回阻塞模式（`vfs/provider.py:692-751`，`[P0]` / `S3`）**：
   - **實證剖析**：`provider.py:47-51` 明訂 `_NOFOLLOW_OPEN_FLAGS` 於 POSIX 附加 `O_NOFOLLOW | O_NONBLOCK` 以防開啟命名管道 FIFO 永久阻塞，並要求「驗明一般檔後切回阻塞」。`PhysicalDirectoryProvider.open_read`（行 1085–1087）、`BlobVault.open_read`（`blob_vault.py:303-305`）與 `_open_nofollow_regular_reader`（`space/hasher.py:85-87`）皆在 `fstat` 確認 `S_ISREG` 後執行 `os.set_blocking(fd, True)` 與 `os.set_inheritable(fd, False)`；唯獨承載 POSIX 下所有 `ScopedVfs.read_bytes/read_text/read_json` 預設熱路徑之 `vfs_read_bytes_posix_fast_path`（行 739–751）在 `fstat` 後直接呼叫 `os.fdopen(fd, "rb")` 並 `handle.read()`。
   - **無損處方（`S3`）**：於 `provider.py:745` 確認 `stat.S_ISREG(f_st.st_mode)` 後、`os.fdopen(fd, "rb")` 前補齊 `os.set_blocking(fd, True)` 與 `os.set_inheritable(fd, False)`。

3. **`[F-03]` `vfs/scoped.py` 三正交軸拆解與 `space` 控制面保留區單一事實源收斂（`[P0]` / `S6` + `S3`）**：
   - **實證剖析**：
     - `vfs/scoped.py`（2,270L）同時承載三個獨立演進軸：(1) 宣告式 Scheme 隔離表與覆蓋掛載控制面裁決引擎（行 86–742）；(2) `ScopedVfs` / `KernelVfs` / `VfsHub` 常規檔案 I/O、唯讀通道與回音守衛協調門面（行 987–1891、2145–2270）；(3) CLI 不可信外部路徑／UNC／NTFS 串流解析器 `resolve_caller_uri`（行 846–912、1893–1991）與跨目錄解參考匯入引擎 `import_tree_dereferencing_symlinks`（行 1993–2142）。
     - `space/` 內部針對控制面保留根檔與保護子樹維護了 4 份獨立清單：`rules.py:921, 1009`（`_SPC_HOST_ROOT_CONTROL_FILENAMES`、`_SPC_YSCB_PROTECTED_SUBTREES`）、`compiler.py:88-116`（`_FAST_HOST_ROOT_CONTROL_FILENAMES`、`_FAST_YSCB_PROTECTED_FIRST`、`_FAST_YSCB_PROTECTED_TWO_SEG`）、`gitignore.py:29-35, 148-161` 與 `registry.py:582`，極易在新增工作區保護區段時發生漏改漂移。
   - **無損處方（`S6` + `S3`）**：
     - 將 `vfs/scoped.py` 按正交軸拆為 `vfs/policy.py`（`AccessPolicy`、`_VfsScopeConfig` 與 Scheme／控制面讀寫裁決純函式）、`vfs/tree_import.py`（或外部邊界轉換輔助：`resolve_caller_uri` 與 `import_tree_dereferencing_symlinks` 底層實作）及 `vfs/scoped.py`（`ScopedVfs`、`KernelVfs`、`VfsHub` 門面），透過 `vfs/__init__.py` `_LAZY_EXPORTS` 保持匯出契約零變動。
     - 於 `space/` 新增 `space/control_plane.py` 統一收斂 `SpcControlPlaneRoots`、`_SpcFastControlRoots`、保護子樹／控制檔常數（由單一基準自動推導單段與雙段快篩 `frozenset`）及慢速／快速雙路徑保留區判定函式，使 `rules.py` 純化為公開 DTO 與三座標 Glob 規則集。

4. **`[F-08]` `bytes` / `stream` 三層鏡像骨架與唯讀位元判定同構聚合（`[P1]` / `S3` 20% 差異守衛）**：
   - **實證與差異守衛**：
     - `fs/atomic.py`：`atomic_write_stream`（行 471–507）與 `atomic_write_bytes`（行 510–545）在權限驗證、無連結父目錄建立、`eff_mode` 推算、`.tmp_<pid>_<hex12>` 落盤、`before_replace` 回呼、替換前重驗非連結、`_replace_with_nt_retry`、`_fsync_parent_dir_posix` 與 `finally` 殘留清理上完全同構。**20% 差異守衛**：`atomic_write_stream` 逐塊強制 `isinstance(chunk, bytes)` 並累計回傳寫入位元組數 `int`，而 `atomic_write_bytes` 接受單一緩衝區直接寫入並回傳 `None`；應提煉 `_atomic_stage_and_replace(dest, write_payload_fn, *, before_replace, file_mode, executable)` 共用外框，保留各自寫入閉包之精確型別檢查與回傳型別。
     - `vfs/provider.py` 與 `vfs/scoped.py`：提煉 `_physical_write_common` 封裝目標解析、`EISDIR` 檢查、`config.local` 私有祖先建立、`0o600` 模式推導與 `SECURITY_GATED -> ACCESS_DENIED` 錯誤轉譯；提煉 `ScopedVfs._execute_mutation_write` 統一封裝 `_prepare_mutation`、非根檢查、`authorized_write_tunnel` 與隧道重鎖後二次 `echo_guard.record_write`。
     - 跨平台 OS 唯讀判定：於 `vfs` 低層統一提供 `vfs_is_stat_os_readonly(st, *, require_regular: bool = False)`，消除 `provider.py:81` 與 `readonly.py:38` 重複實作（保留 `scoped.py:745` 非 UTF-8 原始路徑降級檢查 `S_IWUSR` 之語意或明確收斂對齊）。

5. **`[F-09]`～`[F-11]` 空間掃描狀態清理聚合、型別契約修正與超長高巢狀函式 `S1`/`S4`/`S5` 分解（`[P1]`）**：
   - **`space` 持久化與路徑推導去重（`[F-09]`）**：將 `SPC_ITER_RACY_CLEAN_WINDOW_NS` 與 `_RACY_CLEAN_WINDOW_NS`（皆為 `20_000_000` ns）統一收斂至 `space/persistence.py` 之 `SPC_RACY_CLEAN_WINDOW_NS`；將 `spc_purge_evicted_space_scan_state_tx` 與 `scanner.py:_raise_floor_and_delete_space_tables_tx` 合併為共用交易輔助函式；由 `walker.py` 匯出 `spc_compute_space_rel_path` 供 `scanner.py:_resolve_patch_rel_path` 直接委派。
   - **型別標註修正與參數團塊封裝（`[F-10]`）**：將 `vfs/scoped.py:924` `_validate_move_walk_child` 錯誤標註之 `move_root_lens: tuple[int, ...]`（及行 617、642 之 `dict[str, int]`）統一修正為 `Mapping[str, int]`，並刪除行 674–677 與 1609–1612 重複手算字典，直接複用 `vfs_physical_mount_root_lens(cfg.mount_table)`；將 `_validate_move_walk_child`（10 參數）、`_physical_write_*`（8 參數）、`_commit_snapshot_delta*`（12–13 參數）與 `_walk_own_entries` 之未具名 8 元組堆疊幀（`walker.py:903-916`）封裝為 `frozen=True, slots=True` 內部上下文 `dataclass`。
   - **超長程序線性階段分解（`[F-11]`）**：在不產生 3–5 行碎裂 nano-functions 前提下，將 `_walk_own_entries`（389L，6 層縮排）、`spc_compile_all_spaces`（322L）、`_patch_paths_locked`（238L）、`ScopedVfs.move`（201L，合併行 1697 與 1724 兩處重複 `ExitStack` + `_finalize_move_relocation` + `_record_move_echo` + `EXDEV` 骨架）、`import_tree_dereferencing_symlinks`（150L，移除行 2109 重複 `cfg = self._cfg()`）與 `sync_tree_from_manifest`（131L）各自拆解為 3–4 個 25–55 行具名階段函式，並以頂部衛句（`S4`）將主迴圈壓回 `<=3` 層縮排。

---

### 2.3 雙重驗證死碼與 `[Mode A]` 破壞性收斂同步更新清單

#### 1. `ast refs` + `ast grep` 雙重驗證明細與同步更新呼叫點（Callers to Update in Sync）

| 目標符號 (`File:Line`) | 類別 | `ast refs` 靜態圖結果 | `ast grep` 全文掃描結果 | `[Mode A]` 處置與同步更新呼叫點 (`file:line`) |
| :--- | :--- | :--- | :--- | :--- |
| `fs/atomic.py:59-61` `_is_stat_symlink_or_reparse` | 1 行轉發殼層 | 僅同檔 2 函式（6 處）呼叫 | 僅 `atomic.py` 7 處命中（無外部引用） | **直接刪除**；同檔更新 `yscb/source/core/core/filesystem/fs/atomic.py:116, 150, 189, 203, 207, 218` 改直呼已匯入之 `is_stat_symlink_or_reparse`。 |
| `vfs/scoped.py:259-261` `_is_host_control_uri` | 1 行轉發殼層 | 僅同檔 2 處呼叫 | 僅 `scoped.py` 3 處命中 | **直接刪除**；同檔更新 `yscb/source/core/core/filesystem/vfs/scoped.py:624, 2030` 改呼 `_is_host_control_rel(m_uri.rel_path)`。 |
| `vfs/scoped.py:390-395` `_is_foreign_read_isolated_uri` | 1 行轉發殼層 | 僅同檔 2 處呼叫 | 僅 `scoped.py` 3 處命中 | **直接刪除**；同檔更新 `yscb/source/core/core/filesystem/vfs/scoped.py:890, 2018` 改呼 `_is_foreign_read_isolated_pair(cfg, m_uri.scheme, m_uri.rel_path)`。 |
| `vfs/mount.py:80-85` `_validate_mount_scheme_str` | 重複輔助函式 | 僅同檔 4 處呼叫 | 僅 `mount.py` 命中 | **直接刪除並解除 `_SCHEME_TOKEN_RE` 私有跨檔匯入**；改由 `vfs/provider.py:54` 匯出 `vfs_validate_scheme`，同步更新 `mount.py:29, 128, 160, 709, 833`。 |
| `space/rules.py:717, 805-807` `SpcCompiledRuleSet.items` / `._rules` | 0 引用死碼屬性 | `0 matching relations` | `SpcCompiledRuleSet.items`、`compiled_include.items`、`compiled_exclude.items` 全倉 0 命中 | **直接刪除** `items` property 與 `self._rules` 實例欄位（零外部呼叫點需更新）。 |
| `storage/database.py:1478-1491` `ModuleDatabase.open_readonly_connection` | 公開 SDK 類別上之無狀態 `@staticmethod` | 1 處（`readonly_factory.py:51`） | 全倉 685 檔僅 2 檔命中（定義 + 1 呼叫） | **自公開 SDK 類別 `ModuleDatabase` 移除**，降為 `storage/database.py` 模組級 `stg_open_readonly_connection`；同步更新唯一呼叫點：`yscb/source/core/core/filesystem/space/readonly_factory.py:51`。 |
| `space/registry.py:614-649` `SpaceRegistry.build_stateless_readonly_matcher` 與 `build_stateless_readonly_owner_matcher` | 無狀態 `@staticmethod` 1 行轉發殼層 | 各 3 檔命中（`services.py`、`test_space.py`、`test_surface_bootstrap.py`） | 全倉僅該 3 檔 + `registry.py`/`readonly_factory.py` 命中 | **刪除 `SpaceRegistry` 上兩組 `@staticmethod` 殼層**，改由 `core.filesystem.space` 直接匯出模組級工廠函式；同步更新呼叫點：<br>• `yscb/source/core/core/execution/runtime/services.py:1062, 1069`<br>• `yscb/source/core/tests/test_space.py:1521, 1522, 2373, 2797, 2805`<br>• `yscb/source/core/tests/test_surface_bootstrap.py:1206, 1211, 1222` |

#### 2. 反向反詰與偽陽性排除紀錄（False-Positive Falsification）
1. **`except (Exception, SystemExit, GeneratorExit):` 回呼隔離慣例（排除 `D4` 誤報）**：`fs/atomic.py:1150`（`dir_pruner`）與 `fs/watcher.py:188, 419, 494, 528` 捕獲 `SystemExit` 與 `GeneratorExit`，經全倉 `ast grep "GeneratorExit"` 交叉查證，確認對齊 `core/foundation/primitives.py:1284` 與 `core/foundation/observability/cancel.py:104` 之微核心觀察者隔離契約（防止有瑕疵之模組回呼透過 `sys.exit()` 擊穿背景 Daemon，同時保留 `KeyboardInterrupt`），屬刻意架構防禦，非吞錯缺陷。
2. **`SpaceRegistry.is_watch_dir_pruned` 與 `WriteTransaction.delete_watermark`（排除 `D2` 死碼誤報）**：兩者在 `ast refs` 靜態呼叫圖皆顯示 `0 matching relations`，但經 `ast grep` 雙重驗證查獲 `core/surface/bootstrap/space_sync.py:667` 以綁定方法屬性注入 `space_dir_pruner=space_registry.is_watch_dir_pruned`，且 `yscb/source/knowledge-db/knowledge_db/store/repository.py:332` 跨模組動態呼叫 `tx.delete_watermark(k)`（`WriteTransaction` 列於 `sdk.advanced.__all__`）。兩者皆為活躍契約，惟均缺乏直接單元測試（轉列 `T-06` 補測項）。
3. **`vfs` 與 `space` 核心專屬 Scheme 集合差異（排除錯誤合併）**：`vfs/scoped.py:89` `_KERNEL_ONLY_SCHEMES` 含 `"yscb.host"`（阻擋非核心模組寫入或匯入宿主根），而 `space/rules.py:915` `_SPC_KERNEL_ONLY_SCHEMES` 不含 `"yscb.host"`（允許 `project` 靜態空間引用 `yscb.host://` 唯讀外部目錄，並於 `registry.py:232` 單獨阻擋第三方動態空間），兩者語意邊界刻意不同，禁止強行合併。
4. **`_StgSnapshotReader` / `_StgWriteTransaction` 私有子類別（排除過度設計誤報）**：`storage/database.py:1012, 1132` 透過私有子類別綁定 `_lease`，使外部直接實例化公開 `SnapshotReader()` / `WriteTransaction()` 時恆保持 `_lease = None` 並觸發 `TEARDOWN_ERROR`，與 `ScopedVfs` 之 `_mint_scoped_vfs` 屬同一最小權限鑄造慣例，予以保留。

---

### 2.4 測試套件六大異味審計（`T-01`–`T-06`）與 1:1 整併映射表

#### 1. 四大測試檔六維度健康診斷總覽

- **`[T-01]` 空洞／寬鬆斷言與過時 Mock 靶點**：
  - 整體真實副作用驗證品質優良（真實跨行程 `subprocess.Popen` 檔案鎖、SQLite WAL 多執行緒讀寫屏障、真實檔案與權限位元檢驗）。
  - **關鍵瑕疵**：
    1. `yscb/source/core/tests/test_space.py:2565, 3055, 3076, 3087` 以 `mock.patch("core.filesystem.space.registry.os.scandir", ...)` 攔截 `scandir` 計數，但實際執行 `os.scandir` 者為 `walker.py` 而非 `registry.py`（僅因 Python 共用全域 `os` 模組物件而僥倖生效，一旦 `registry.py` 移除 `import os` 將立即崩潰，反觀行 3287 已改用正確之 `mock.patch.object(walker_mod.os, "scandir", ...)`）。
    2. `test_space.py:2544-2566` 以 `object.__new__(HostPath)` 繞過建構子並同時 Mock `scanner` 內部 5 個私有／系統函式；`test_space.py:3138-3139` 直接穿透私有 `perf_db._write_auth_gate` 與 `perf_db._write_conn`（可改經公開 `SnapshotReader.query_one("PRAGMA ...")` 或公開行為驗證）。
    3. `test_fs.py:635` `_verify_robust_rmtree_nofollow` 直接呼叫 `os.symlink` 而未複用同檔行 44 `_try_create_symlink_or_junction`，導致無管理員權限之 Windows 環境跳過目錄 Junction 不穿透刪除測試。
- **`[T-02]` 碎片化、跨子系統錯置、工單命名與重複沙盒建置（核心重災區）**：
  - **檔案中間殘留拼接重複匯入**：`test_fs.py:536` 於檔案中段重複出現 `from dev.testing import LogicalTestFixture`（行 16 已匯入）；`test_space.py:39-51` 殘留未使用之 `MountHealthEntry`、`ReadonlySyncResult`、`ScopedVfs`、`VfsStat` 匯入。
  - **工單編號殘留命名**：`test_space.py:2937, 2939, 3399` 殘留 `_verify_task04_fts5_and_incremental_patch_paths`、`task04_fts5_and_patch` 及 `# 1. A1:` / `# 2. C4:` 歷史任務標籤；`test_storage.py:546` 殘留已遷走案例之舊名 `_verify_sqlite_error_classification_and_uri_globs`。
  - **嚴重跨子系統錯置（Cross-Subsystem Dumping）**：
    - `test_fs.py:414-439` 於檔案鎖測試內夾帶測試 `core.foundation.compile_posix_glob_matcher`（應歸屬 `foundation` 測試）。
    - `test_storage.py:311-320` 夾帶 `ScopedVfs.read_json` 深度／Surrogate 測試；`test_storage.py:350-538`（189L）`_verify_covering_mounts_open_read_and_local_isolation` **98% 為純 `ScopedVfs` 覆蓋掛載、`open_read` 與 `config.local` 隔離測試**，應遷回 `test_vfs.py`。
    - `test_space.py`（3,405L）混入約 **1,150 行純 `vfs` 與 `storage` 測試**（含 `ScopedVfs.move`、`import_tree_dereferencing_symlinks`、`config.local` `0o700/0o600` 權限收緊、非 UTF-8 唯讀刪移防護、跨 Provider `MemoryVfsProvider` 搬移碰撞、SQLite Authorizer `_yscb_*`/PRAGMA/SAVEPOINT/TRIGGER/ALTER TABLE 攔截、Windows 四斜線 UNC URI、FTS5 + `schema_version` 虛擬表快取、`BlobVault` CAS 分片碰撞與自癒），導致單一方法 `_verify_scheme_isolation_subtree_move_and_gitignore_markers` 膨脹至 **923 行**（行 1762–2684，需掛載 `@test_timeout(90_000)` 並連建 13 套獨立沙盒與 SQLite 庫）。
  - **跨測試檔私有耦合與重複 Fixture**：`test_storage.py:43`、`test_space.py:74` 與 `test_surface_bootstrap.py:109` 皆跨測試檔 `from test_vfs import _provision_vfs_hub`（應下沉至 `_unit_helpers.py`），且 `test_space.py` 內部仍重複手寫 28 次 `VfsHub` + `ModuleDatabase` + `SpaceRegistry` 樣板。
- **`[T-03]` 墓碑與死碼測試**：`Pass`（零 `assertFalse(hasattr(...))` 墓碑與零廢棄 API 測試）。
- **`[T-04]` 反向跨層耦合與靜態文件字串檢查**：`Pass`（零向上匯入選配業務模組、零 Markdown 文件 grep 假測試）。
- **`[T-05]` 工作區污染與資源殘留**：`Pass`（全數運行於 `LogicalTestFixture.temp_dir`，背景執行緒、子行程與 SQLite 連線皆於 `with` / `finally` 釋放，通過 `-W error::ResourceWarning`；惟 `test_fs.py:337` 在既有 `self.temp_dir` 內又多套一層冗餘 `tempfile.TemporaryDirectory`）。
- **`[T-06]` 核心公開與關鍵內部防線負向／邊界覆蓋缺口**：詳見本節第 4 點補測清單（含 `SpaceRegistry.is_watch_dir_pruned` 全倉 0 測試、`readonly_factory` 動態庫損毀降級最小閉包全倉 0 測試、`SpaceScanner.clean()` 全域與未註冊殘留清理全倉 0 測試、`WriteTransaction.delete_watermark` 0 測試、`VfsEchoGuard` TTL/LRU 淘汰 0 測試、`FileLock` 雙共享升級 `.upg` 死鎖攔截與取消中斷 0 測試）。

---

#### 2. 檔案級 1:1 歸屬與淨化處置總表（4 檔：`Keep: 1`、`Merge: 3`、`Delete: 0`）

| 現有測試檔案 | 實體行數 | 目標 `test_<subsystem>.py` | 命中異味 ID | 處置動作 | 檔案級收斂摘要 |
| :--- | :---: | :--- | :---: | :---: | :--- |
| `yscb/source/core/tests/test_fs.py` | 741L | `yscb/source/core/tests/test_fs.py` | `[T-01]`、`[T-02]`、`[T-06]` | `Keep` | 保留 1:1 檔案邊界；移除行 536 重複匯入與行 337 冗餘 `TemporaryDirectory`，遷出行 414–439 `compile_posix_glob_matcher` 至 `foundation` 測試，合併兩段 `sync_tree` 並補齊 `fs` `T-06` 負向案例。 |
| `yscb/source/core/tests/test_vfs.py` | 687L | `yscb/source/core/tests/test_vfs.py`（共用 `_provision_vfs_hub` 下沉 `_unit_helpers.py`） | `[T-02]`、`[T-06]` | `Merge` | 吸收 `test_storage.py` 與 `test_space.py` 錯置之純 `vfs` 案例（覆蓋掛載隔離、`open_read`、`move`、`import_tree_dereferencing_symlinks`、`config.local` 權限收緊、非 UTF-8 唯讀防護）並補齊 `VfsEchoGuard` TTL/LRU 邊界。 |
| `yscb/source/core/tests/test_storage.py` | 666L | `yscb/source/core/tests/test_storage.py` | `[T-02]`、`[T-06]` | `Merge` | 遷出純 `vfs` 覆蓋掛載與 `read_json` 案例至 `test_vfs.py`；吸收 `test_space.py` 錯置之 SQLite Authorizer 防護、Windows 四斜線 UNC、FTS5 + 虛擬表快取、Profiler Storage 鉤子與 `BlobVault` 分片碰撞／自癒案例，補齊 `delete_watermark` 與 `TEARDOWN_ERROR` 邊界。 |
| `yscb/source/core/tests/test_space.py` | 3,405L | `yscb/source/core/tests/test_space.py` | `[T-01]`、`[T-02]`、`[T-06]` | `Merge` | 遷出 ~1,150L 錯置之 `vfs`/`storage` 案例；清除 `task04` 工單命名與未使用匯入；以共用 `_open_space_env` 消除 28 處重複建庫樣板；拆解 923L 巨型方法並修正 `walker.os.scandir` Mock 靶點，預計瘦身至 ~1,850L 純 `space` 高內聚測試並補齊 `is_watch_dir_pruned`／唯讀閉包降級／`clean()` 缺口。 |

---

#### 3. 方法級 1:1 遷移與整併映射全表（全 4 檔共 31 個測試方法 100% 覆蓋）

| 來源檔案與方法（含底層 `_verify_*` 行段） | 異味 ID | 目標檔案與收斂後方法 | 處置動作與整併說明 |
| :--- | :---: | :--- | :--- |
| `test_fs.py::test_filesystem_fs` (`L60-270`) | `[T-02]` | `test_fs.py::test_atomic_containment_and_cross_proc_lock` + `test_watcher_pruning_and_resync` | `Method-Split/Merge`：保留原子寫入／收納／跨行程鎖為主軸，將 `L164-270` 監看器段落併入統一監看器測試。 |
| `test_fs.py::test_sync_tree_pycache_and_private_dir_edges` (`L273-332`) | `[T-02]` | `test_fs.py::test_private_dir_and_manifest_tree_sync` | `Method-Merge`：折疊 8 行轉發外殼 `_verify_sync_tree_pycache_and_private_dir_edges` 與 `_verify_private_dir_and_manifest_sync_edges`。 |
| `test_fs.py::test_filelock_displaced_inode_and_nested_watch_roots` (`L335-534`) | `[T-02]`、`[T-05]` | `test_fs.py::test_filelock_transitions_and_displaced_inode` + `test_watcher_pruning_and_resync`；`L414-439` -> `test_foundation*.py` | `Cross-File Move & Merge`：移除冗餘 `TemporaryDirectory` 與行 536 重複匯入；將 `compile_posix_glob_matcher` 遷回 `foundation` 測試；監看器重入與大小寫更名併入統一監看器測試。 |
| `test_fs.py::test_watcher_dir_pruner` (`L539-599`) | `[T-02]` | `test_fs.py::test_watcher_pruning_and_resync` | `Method-Merge`：與 `test_nested_ignored_subroot_watch_and_zero_debounce` 共享沙盒整併。 |
| `test_fs.py::test_robust_rmtree_nofollow` (`L603-648`) | `[T-01]` | `test_fs.py::test_robust_rmtree_nofollow` | `Keep & Harden`：改用 `_try_create_symlink_or_junction` 補齊無管理員權限 Windows 下之目錄 Junction 不穿透驗證。 |
| `test_fs.py::test_nested_ignored_subroot_watch_and_zero_debounce` (`L670-741`) | `[T-02]` | `test_fs.py::test_watcher_pruning_and_resync` | `Method-Merge`：整併入統一 `PollingDirectoryWatcher` 情境測試。 |
| `test_vfs.py::test_vfs_scheme_matrix_and_mount_guards` (`L85-180`) | — | `test_vfs.py::test_vfs_scheme_matrix_and_mount_guards` | `Keep`（將 `_provision_vfs_hub` 抽至 `_unit_helpers.py` 消除跨測試檔匯入）。 |
| `test_vfs.py::test_vfs_containment_readonly_echo_and_memory` (`L183-373`) | — | `test_vfs.py::test_vfs_containment_readonly_echo_and_memory` | `Keep & Extend`：吸收 `VfsEchoGuard` TTL 到期與 `max_entries` LRU 淘汰斷言。 |
| `test_vfs.py::test_scoped_vfs_glob_and_resolve_caller_uri` (`L376-514`) | — | `test_vfs.py::test_scoped_vfs_glob_and_resolve_caller_uri` | `Keep & Merge`：吸收 `test_space.py:1879-1925, 1948-1959, 2093-2101` 共址／祖先工作區與未定義 Scheme `resolve_caller_uri` 案例。 |
| `test_vfs.py::test_readonly_policy_preserves_posix_exec_bits` (`L518-565`) | `[T-02]` | `test_vfs.py::test_readonly_policy_and_executable_bits` | `Method-Merge`：與 `test_vfs_executable_flag` 整併為單一 POSIX 執行位元與唯讀鎖定情境測試。 |
| `test_vfs.py::test_write_stream_atomic_and_owner_only_isolation` (`L568-622`) | — | `test_vfs.py::test_write_stream_atomic_and_owner_only_isolation` | `Keep & Merge`：吸收 `test_storage.py:311-320` `read_json` 深度／Surrogate 限制與 `PAYLOAD_TOO_LARGE` 邊界。 |
| `test_vfs.py::test_vfs_executable_flag` (`L625-663`) | `[T-02]` | `test_vfs.py::test_readonly_policy_and_executable_bits` | `Method-Merge`：併入上列執行位元測試。 |
| `test_storage.py::test_storage_gatekeeping_wal_mvcc_migrations_and_vault` (`L50-347`) | `[T-02]` | `test_storage.py::test_storage_gatekeeping_wal_mvcc_migrations_and_vault`（`L311-320` -> `test_vfs.py`） | `Keep & Merge`：遷出 `L311-320` `read_json` 至 `test_vfs.py`；吸收 `test_space.py:2102-2114` `BlobVault` 分片碰撞與 CAS 損毀自癒案例。 |
| `test_storage.py::test_covering_mounts_open_read_and_local_isolation` (`L350-538`) | `[T-02]` | `test_vfs.py::test_covering_mounts_open_read_and_local_isolation` | `Cross-File Move`：189L 純 `ScopedVfs` 覆蓋掛載、`open_read` 與 `config.local` 隔離測試整體遷回 `test_vfs.py`。 |
| `test_storage.py::test_sqlite_error_classification` (`L546-615`) | `[T-02]` | `test_storage.py::test_sqlite_authorizer_and_error_classification` | `Method-Merge`：更正底層輔助函式過時名稱（移除 `_and_uri_globs`），吸收 `test_space.py:1975-2046, 2180-2188, 2487-2513` Authorizer 防護與 Windows 四斜線 UNC 案例。 |
| `test_storage.py::test_residual_wal_checkpoint` (`L619-649`) | — | `test_storage.py::test_residual_wal_checkpoint` | `Keep`。 |
| `test_space.py::test_space_algebra_pruning_and_dynamic_gitignore` (`L77-470`) | `[T-02]` | `test_space.py::test_space_algebra_pruning_and_dynamic_gitignore`（`L386-393` self-move -> `test_vfs.py`） | `Keep`（遷出 8 行純 `kernel_vfs.move` 自我搬移斷言至 `test_vfs.py`）。 |
| `test_space.py::test_space_scanner_policies_racy_clean_and_cursors` (`L473-913`) | — | `test_space.py::test_space_scanner_policies_racy_clean_and_cursors` | `Keep & Extend`：補齊 `SpaceScanner.clean()` 全域清空與未註冊殘留空間清理斷言。 |
| `test_space.py::test_cross_mount_boundaries_and_space_algebra_invariants` (`L917-1226`) | `[T-02]` | `L917-1051` -> `test_vfs.py::test_covering_mounts_open_read_and_local_isolation`；`L1053-1226` -> `test_space.py::test_space_glob_demorgan_and_watch_roots` | `Cross-File Split`：前半 135L 純 `MountRule`/`PhysicalDirectoryProvider`/`ScopedVfs` 搬移回音測試遷回 `test_vfs.py`；後半保留於 `test_space.py`。 |
| `test_space.py::test_space_uri_globs` (`L1229-1272`) | `[T-02]` | `test_space.py::test_space_glob_demorgan_and_watch_roots` | `Method-Merge`：與上列空間 Glob／字元集規則測試合併共享 Fixture。 |
| `test_space.py::test_storage_and_space_profiler_hooks` (`L1293-1399`) | `[T-02]` | `L1314-1345` -> `test_storage.py`；`L1347-1399` -> `test_space.py::test_space_profiler_and_perf_invariants` | `Cross-File Split`：純 `ModuleDatabase` Profiler 斷言遷回 `test_storage.py`，`SpaceScanner` Profiler 與效能不變量合併。 |
| `test_space.py::test_space_alias_isolation_gitignore_and_posix_reserved_delete` (`L1402-1488`) | `[T-02]` | `L1429-1434` (`aux.c` delete) -> `test_vfs.py`；其餘併入 `test_space.py::test_gitignore_materializer_security_and_escaping` | `Cross-File Split & Merge`。 |
| `test_space.py::test_owner_readonly_tunnel_and_symlink_import` (`L1491-1613`) | `[T-02]` | `L1546-1600` (`import_tree_dereferencing_symlinks`) -> `test_vfs.py::test_import_tree_dereferencing_symlinks`；其餘留 `test_space.py::test_stateless_readonly_owner_tunnel` | `Cross-File Split`：將外部目錄解連結匯入測試遷回 `test_vfs.py`。 |
| `test_space.py::test_concurrent_atomic_open_read_and_caret_rules` (`L1616-1683`) | `[T-02]` | `L1616-1656` (caret glob) -> `test_space.py::test_space_glob_demorgan_and_watch_roots`；`L1658-1683` (concurrent VFS read/write) -> `test_vfs.py` | `Cross-File Split & Merge`。 |
| `test_space.py::test_scoped_move_git_guards_and_ignored_watch_subroots` (`L1689-1758`) | `[T-02]` | `L1689-1740` (`ScopedVfs.move` `.git` guards) -> `test_vfs.py::test_scoped_vfs_move_and_subtree_guards`；`L1742-1758` -> `test_space.py::test_space_glob_demorgan_and_watch_roots` | `Cross-File Split & Merge`。 |
| `test_space.py::test_scheme_isolation_subtree_move_and_gitignore_markers` (`L1762-2684`, **923L**) | `[T-01]`、`[T-02]` | **三向拆解**：<br>1. `vfs` 段落（`AccessPolicy`、`move`、解連結匯入、`config.local` `0o700/0o600`、跨 Provider 搬移碰撞）-> `test_vfs.py`<br>2. `storage` 段落（Authorizer `_yscb_*`/PRAGMA/TRIGGER/SAVEPOINT/ALTER、四斜線 UNC URI、`BlobVault`）-> `test_storage.py`<br>3. `space` 段落（`.gitignore` 跳脫／共址／`release` 規則、`.temp` 隔離、`config_hash`、`patch_paths` 正規化並改 Patch `walker.os.scandir`）-> `test_space.py` 兩組專責方法 | `Cross-File Decompose`：徹底消除 923L 巨型大雜燴與 `@test_timeout(90_000)` 瓶頸。 |
| `test_space.py::test_non_utf8_readonly_owner_tunnel_and_iter_pattern` (`L2687-2863`) | `[T-02]` | `L2687-2785` (non-UTF-8 `ScopedVfs.delete/move` & `config.local` move) -> `test_vfs.py`；`L2787-2863` -> `test_space.py::test_stateless_readonly_owner_tunnel` & `test_space_glob_demorgan_and_watch_roots` | `Cross-File Split & Merge`。 |
| `test_space.py::test_space_registry_dag_parallel_edges_and_errors` (`L2866-2934`) | — | `test_space.py::test_space_registry_dag_parallel_edges_and_errors` | `Keep`（複用共用 `_open_space_env`）。 |
| `test_space.py::test_fts5_and_incremental_patch_paths` (`L2937-3111`) | `[T-01]`、`[T-02]` | `L2937-2984` (FTS5 + `PRAGMA data_version`) -> `test_storage.py::test_fts5_and_vtab_schema_cache`；`L2986-3111` -> `test_space.py::test_incremental_patch_paths_zero_scandir` | `Cross-File Split`：清除 `_verify_task04_*` 工單命名，並將 `registry.os.scandir` Mock 修正為 `walker.os.scandir`。 |
| `test_space.py::test_storage_and_space_performance_invariants` (`L3114-3303`) | `[T-01]`、`[T-02]` | `L3114-3205` (`ModuleDatabase` DDL audit & vtab cache) -> `test_storage.py::test_fts5_and_vtab_schema_cache`；`L3207-3303` -> `test_space.py::test_space_profiler_and_perf_invariants` | `Cross-File Split`：移除對 `perf_db._write_conn` 私有欄位直讀，改經公開查詢介面驗證。 |
| `test_space.py::test_module_source_space_includes_source_core_while_gitignore_and_readonly_block` (`L3306-3353`) | — | `test_space.py::test_module_source_space_includes_source_core_while_gitignore_and_readonly_block` | `Keep`。 |

---

#### 4. `[T-06]` 核心負向與邊界測試補齊清單（Downstream `ET-*` Supplements）

1. **`ET-FS-01`（`test_fs.py`）**：補測 `FileLock.upgrade_to_exclusive` 雙共享讀端同時升級觸發 `.upg` 預留閘 `ErrorCode.ILLEGAL_LOCK_REENTRANCY`、等待期間 `CancellationToken.cancel()` 拋 `TaskCancelledException` 與跨執行緒 `release()` 安全搶占歸零，以及 `atomic_write_stream`、`read_nofollow_regular_bytes(max_bytes=...)` 超限回 `None`、`resolve_contained_child_dir`、`try_acquire_contained_lock`。
2. **`ET-VFS-01`（`test_vfs.py`）**：補測 `VfsEchoGuard` `ttl_sec <= 0`/`NaN`/`Inf` 拒絕、TTL 過期自動清理與 `max_entries` LRU 溢位淘汰；補測直接呼叫 `ScopedVfs()` 拋 `RuntimeError`、`ScopedVfs.read_json` 逾 4MiB 拋 `ErrorCode.PAYLOAD_TOO_LARGE` 及 `VfsStat`/`ReadonlySyncResult` 拒絕 `bool` 混充 `int`。
3. **`ET-STG-01`（`test_storage.py`）**：補測 `WriteTransaction.delete_watermark` 讀寫冪等語意、離開 `read_snapshot()`/`write_transaction()` 後操作租約拋 `ErrorCode.TEARDOWN_ERROR`、SQL 參數 `int64` 溢位與 `NaN`/`Inf` 拒絕，以及 `BlobVault` 目標指向既有常規檔拋 `ErrorCode.STORAGE_CORRUPT` 與裸 64 碼 SHA-256 回退查詢。
4. **`ET-SPC-01`（`test_space.py`）**：補測 `SpaceRegistry.is_watch_dir_pruned`（控制面保留子樹、多空間祖先目錄不可誤剪、被監看空間 `exclude` 剪枝）、`SpcCapturedRegistryView.match_path` 對指向外部目錄之 Symlink 零穿透（驗證 `[F-01]` 修復）、`readonly_factory` 於單一模組動態空間損毀／成環時退回最小依賴閉包保護其餘模組唯讀防線，以及 `SpaceScanner.clean()` 全域清空與未註冊殘留空間清理。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  - `core.filesystem`（25 個生產檔案 17,671L + 4 個測試檔案 5,499L）宏觀架構與六領域單向 DAG（`space -> storage -> vfs -> fs -> foundation`）極為嚴謹，跨平台防禦（`virtiofs` WAL 防 `SIGBUS`、Windows 重解析點精準攔截、`.upg -> .xchg` 鎖升降級、20ms Racy-Clean 時間窗）設計成熟，6 個核心狀態機／線性管線模組均符合三大禁拆閘門，無須亦不應按行數強拆。
  - 生產程式碼共檢出 **`P0: 3`、`P1: 8`、`P2: 2`**（合計 13 項）：其中 `[P0]` 聚焦於 (1) `SpcCapturedRegistryView.match_path` 呼叫 `Path.is_dir()` 跟隨符號連結繞過 `lstat` 邊界（`[F-01]`）、(2) `vfs_read_bytes_posix_fast_path` 漏將 `O_NONBLOCK` 切回阻塞模式（`[F-02]`）、以及 (3) `vfs/scoped.py` 三正交變更軸混載與 `space` 控制面保留名單四處重複維護（`[F-03]`）；`[P1]` 涵蓋雙重驗證死碼與轉發殼層清理、公開 SDK `ModuleDatabase.open_readonly_connection` 最小暴露收斂、`bytes`/`stream` 與空間清理骨架同構聚合、錯誤型別標註修正與超長高巢狀函式 `S1`/`S4`/`S5` 階段分解。
  - 測試套件審計（4 檔：`Keep: 1`、`Merge: 3`、`Delete: 0`）顯示無墓碑或工作區污染，但存在顯著跨子系統錯置（`test_storage.py` 含 189L 純 `vfs` 測試，`test_space.py` 3,405L 混入 ~1,150L `vfs`/`storage` 測試與 923L 巨型方法）、過時 `registry.os.scandir` Mock 靶點及 4 組關鍵 `T-06` 負向測試缺口。

- **後續建議（選填）**：
  - 建議併入全倉審計總計畫後，採用 **`aw.batch`（或分階段 `code.full`）** 依底層至上層單向順序執行無損收斂與測試淨化：
    1. **Sub-Step 1（`fs` + `vfs` 收斂與 `test_fs.py`/`test_vfs.py` 淨化）**：修復 `[F-02]` `os.set_blocking(fd, True)`，執行 `[F-03]` `vfs/policy.py` 正交拆解、`[F-04]`/`[F-07]`/`[F-08]`/`[F-10]`/`[F-11]` 無損重構，將 `_provision_vfs_hub` 下沉 `_unit_helpers.py`，把錯置於 `test_storage.py`/`test_space.py` 之純 `vfs` 案例遷回 `test_vfs.py` 並補齊 `ET-FS-01`、`ET-VFS-01`。
    2. **Sub-Step 2（`storage` + `space` 收斂與 `test_storage.py`/`test_space.py` 淨化）**：修復 `[F-01]` `SpcCapturedRegistryView.match_path` 無連結共用實作，執行 `[F-03]` `space/control_plane.py` 單一事實源提取、`[F-05]`/`[F-06]` `[Mode A]` 死碼與無狀態 `@staticmethod` 收斂（同步更新 `services.py` 與測試呼叫點）、`[F-09]`/`[F-11]`/`[F-12]`/`[F-13]` 收斂，完成 `test_storage.py` 與 `test_space.py` 1:1 歸位瘦身並補齊 `ET-STG-01`、`ET-SPC-01`。
    3. **驗證閘門**：每階段執行 `python yscb.py dev check core --strict` 與 `python yscb.py dev test core -j 2`，並同步雙層文件 `docs/core/filesystem.md`（若觸及內部模組結構描述）。

- [x] 確認開發者對調研結論與後續方向之拍板
