---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/core/core/filesystem/fs"
  - "yscb/source/core/core/filesystem/vfs"
  - "yscb/source/core/core/filesystem/storage"
  - "yscb/source/core/core/filesystem/space"
related_docs:
  - "./README.md"
  - "./DESIGN_NOTES.md"
  - "./foundation.md"
  - "./metadata.md"
  - "../_project/ARCHITECTURE.md"
last_updated: "2026-12-26"
---

# `core.filesystem`：底層檔案原語、能力 VFS、WAL 儲存與邏輯檔案空間

`core.filesystem` 統轄所有與本地檔案系統、語意路徑隔離、SQLite WAL 持久化及邏輯檔案空間代數相關的純機制層原語，嚴格保持與上層業務（`metadata`、`packaging`、`execution`、`surface`）零反向耦合。

---

## 1. 四子套件分層拓撲與職責邊界

```mermaid
flowchart TD
    F["core.foundation"]
    FS["filesystem.fs<br/>原子寫入 / 符號連結圍欄 / FileLock / 輪詢監聽"]
    VFS["filesystem.vfs<br/>能力遮罩 / 14 協議掛載 / 雙層唯讀 / ScopedVfs"]
    ST["filesystem.storage<br/>SQLite WAL MVCC / 單向遷移 / BlobVault"]
    SP["filesystem.space<br/>邏輯空間代數 / 動態空間 / 增量快照 / .gitignore"]

    FS --> F
    VFS --> F
    VFS --> FS
    ST --> F
    ST --> FS
    ST --> VFS
    SP --> F
    SP --> FS
    SP --> VFS
    SP --> ST
```

- **允許依賴**：`core.foundation` 與同域下層子套件（嚴格單向：`fs -> vfs -> storage -> space`）。
- **禁止依賴**：`metadata/*`、`packaging/*`、`execution/*`、`surface/*`。

---

## 2. 底層檔案原語（`core.filesystem.fs`）

| 元件／原語群 | 核心契約與安全不變量 |
| :--- | :--- |
| **原子寫入與無連結圍欄**（`atomic.py`） | `atomic_write_bytes` / `atomic_write_json` 採同目錄 `.tmp_*` 暫存 + `fsync` + `os.replace`（避免跨裝置 `EXDEV`），並透傳 `before_replace(mtime_ns, size, ino)` 供回音抑制登記；`resolve_contained_subpath`、`is_contained_nonsymlink_path`、`read_nofollow_regular_bytes`、`hash_nofollow_regular_sha256` 與 `walk_nonsymlink_dir_tree` 全鏈路封鎖符號連結、Windows 重解析點（含 Junction）、NTFS `:` 資料流與保留裝置名，並透過 `IGNORED_FS_PREFIXES`（`(".tmp_", ".staging_", "__pycache__")`）濾除暫存中介項。 |
| **跨進程升降級檔案鎖**（`lock.py`） | `FileLock` 支援共享（`shared=True`）與排他（`shared=False`）鎖，並追蹤 `is_acquired` / `is_shared`。開啟前後雙驗無符號連結並以 `O_NOFOLLOW` + `fstat S_ISREG` 防止導向特殊檔案；`upgrade_to_exclusive` 依序取得 `.upg` 非阻塞預留閘與 `.xchg` 轉換閘，即時攔截雙共享持有者同時升級死鎖並保護既持鎖不被破壞。 |
| **輪詢目錄監聽器**（`watcher.py`） | `PollingDirectoryWatcher` 以純標準庫遞迴快照比對、去抖動合併（具防飢餓最大延遲上限）、`EchoSuppressionHook` 自寫回音抑制與 `resync_paths` 即時同步運作。監聽器不內建業務目錄忽略假設，所有剪枝責任皆由呼叫端透過 `ignored_dir_names` 與 `dir_pruner` 顯式注入。 |

---

## 3. 能力遮罩虛擬檔案系統（`core.filesystem.vfs`）

`core.filesystem.vfs` 以顯式 DI 注入之 `VfsHub` / `UriMountTable` / `ScopedVfs` 取代任何全域路徑單例，並以 `VfsCapabilities` 位元遮罩（`READABLE`、`WRITABLE`、`PERSISTENT`、`GIT_TRACKED`、`ENUMERABLE`、`PHYSICAL_PATH`）驅動上層權限與儲存落點判定。

### 3.1 Scheme B 14 組標準語意協議與預設能力矩陣

`build_standard_mount_rules` 依顯式傳入之 `host_dir`、`yscb_root` 與選配 `project_root` 建置 14 組標準掛載規則；當 `project_root` 未設定（`None`）時，存取 `project://` 確定性拋出 `YscbError(ErrorCode.URI_UNDEFINED)` 並附帶修復指引，嚴禁隱式回退 `os.getcwd()`。

| 協議 Token | 預設物理路徑 | `READABLE` | `WRITABLE` | `PERSISTENT` | `GIT_TRACKED` | `ENUMERABLE` | `PHYSICAL_PATH` | 一般業務模組寫入權（`ScopedVfs`） |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `yscb://` | `{yscb_root}` | Y | N | Y | Y | Y | Y | 唯讀 |
| `yscb.host://` | `{host_dir}` | Y | N | Y | Y | Y | Y | 唯讀 |
| `project://` | `config.project_root` | Y | Y | Y | Y | Y | Y | 允許（受 `ReadonlyPolicy` 與全覆蓋掛載約束） |
| `module://` | `yscb://.modules/` | Y | N | Y | N | Y | Y | 唯讀（僅 `KernelVfs` 可寫） |
| `module.source://` | `yscb://source/` | Y | Y | Y | Y | Y | Y | 預設唯讀（經 `AccessPolicy` 授權可寫） |
| `module.build://` | `yscb://.build/` | Y | Y | N | N | Y | Y | 預設唯讀（經 `AccessPolicy` 授權可寫） |
| `module.mirror://` | `yscb://.mirror/` | Y | N | Y | N | Y | Y | 唯讀（僅 `KernelVfs` 可寫） |
| `config://` | `yscb://config/` | Y | Y | Y | Y | Y | Y | 預設唯讀（可經 `AccessPolicy` 授權，但非 `core` 永不可寫 `config://core/`） |
| `config.local://` | `yscb://config.local/` | Y | Y | Y | N | Y | Y | 僅自身 `@/` 可寫（強制私密權限） |
| `cache://` | `yscb://.cache/` | Y | Y | **N** | N | Y | Y | 僅自身 `@/` 可寫 |
| `storage://` | `yscb://storage/` | Y | Y | Y | **Y** | Y | Y | 預設僅自身 `@/` 可寫（可授權跨模組，但非 `core` 永不可寫 `storage://core/`） |
| `storage.local://` | `yscb://storage.local/` | Y | Y | **Y** | **N** | Y | Y | 僅自身 `@/` 可寫（SQLite / `BlobVault` 唯一合法落點） |
| `snapshot://` | `yscb://.snapshots/` | Y | N | Y | N | Y | Y | 唯讀（僅 `KernelVfs` 可寫） |
| `yscb.venv://` | `yscb://.venv/` | Y | N | Y | N | Y | Y | 唯讀（僅 `KernelVfs` 可寫） |

> [!NOTE]
> 模組自訂協議由 `MountRule` 宣告（支援指向 `project://...` 或非保留 `yscb://<subdir>`），`UriMountTable` 於建構期展開別名鏈並以位元交集（`&`）僅允許收緊能力、不可越權放大；若偵測到循環引用立即拋出 `YscbError(ErrorCode.URI_CYCLE)`。

### 3.2 Provider、雙層唯讀、免回音與隔離不變量
- **可抽換 `VfsProvider`**：生產環境使用 `PhysicalDirectoryProvider`（全程委派 `filesystem.fs` 原子寫入與無符號連結圍欄，且 `write_text` 預設將純文字正規化為 UTF-8 LF）；單元測試可注入純記憶體 `MemoryVfsProvider` 達成零磁碟等價驗證。
- **跨協議同實體路徑收斂**：`ReadonlyPolicy` 與 `VfsEchoGuard` 一律以正規化 `HostPath` 為鍵，確保指向同一實體檔的多組協議（如 `aw.plans://a.md` 與 `project://plans/a.md`）共用一致的唯讀防護與自寫回音抑制。
- **雙層唯讀防護（`ReadonlyPolicy`）**：
  1. **VFS 層**：未授權 `ScopedVfs` 寫入受保護路徑一律拋 `YscbError(ErrorCode.READONLY_VIOLATION)`。
  2. **OS 位元層**：鎖定時於 POSIX 剝除寫入位元同時保留既有 `+x`（`(mode & 0o777) & ~0o222`），解鎖恢復擁有者寫入位元（`| 0o200`）；於 Windows 設 `FILE_ATTRIBUTE_READONLY`。具授權之 `KernelVfs` 或 `AccessPolicy.readonly_tunnel_modules` 透過 `ReadonlyPolicy.authorized_write_tunnel` 執行「解鎖 -> 原子替換 -> `finally` 強制重鎖」。
- **全覆蓋掛載最嚴格寫入守門與同倉最小讀黑名單（`ScopedVfs`）**：
  - 寫入前經 `UriMountTable.iter_covering_mounts` 檢查所有覆蓋目標實體路徑的掛載並採最嚴格權限，封堵共址工作區覆寫宿主控制檔或穿透唯讀別名。
  - `config.local://`、`cache://`、`storage.local://` 僅允許寫入自身 `@/` 且禁止經 `AccessPolicy.extra_writable_schemes` 跨模組授權；跨 Scheme 移入 `config.local://` 時強制走原子重寫以套用私密檔案權限（`0o700`/`0o600` 或 Win32 擁有者專屬 DACL）。
  - 非 `core` 讀取／列舉／`try_get_physical_path` 僅封鎖機密（`config.local://` 根與他模組、`yscb.host://yscb.config.local.json`、`yscb://` 暫存目錄）與四個純內核實作目錄（`yscb://`、`yscb.venv://`、`snapshot://`、`module.mirror://` 最深層命中），放行同倉跨模組唯讀存取 `storage.local://`、`cache://`、`module://` 與非機密 `yscb.host://`。
  - `ScopedVfs.glob` 採線性 POSIX 分段匹配並繼承讀取黑名單；`ScopedVfs.resolve_caller_uri` 於路徑折疊前即驗證無符號連結（違規拋 `SECURITY_GATED`）並依最深掛載優先 `project://` 映射，違規存取拋 `ACCESS_DENIED`。

---

## 4. SQLite WAL MVCC 儲存引擎與 `BlobVault`（`core.filesystem.storage`）

`core.filesystem.storage` 為索引型與狀態型模組提供零 ORM、純標準庫 `sqlite3` WAL MVCC 持久化底座與外部大檔案倉庫。

### 4.1 能力位元剛性守門（唯獨 `storage.local://` 合法）
`ModuleDatabase` 與 `BlobVault` 建構第一步即驗證目標 URI 的 `VfsCapabilities`：
- **必須具備**：`READABLE | WRITABLE | PERSISTENT | PHYSICAL_PATH`；
- **嚴禁具備**：`GIT_TRACKED`（封鎖 `storage://`、`config://`、`project://` 避免二進位庫與 WAL 檔污染版控）；
- **阻擋暫態空間**：缺少 `PERSISTENT`（如 `cache://`、`MemoryVfsProvider`）或缺少 `PHYSICAL_PATH` 一律拋出 `YscbError(ErrorCode.ACCESS_DENIED)`。結合 `ScopedVfs` 隔離後，非 `core` 模組僅能在自身 `storage.local://@/` 下開庫。

### 4.2 標準 PRAGMA、系統表與事務模型
- **標準連線初始化**：寫連線設定 `PRAGMA journal_mode = WAL`、`PRAGMA synchronous = NORMAL`、`PRAGMA foreign_keys = ON`、`PRAGMA temp_store = MEMORY`、`PRAGMA cache_size = -32768`（32 MiB）、`PRAGMA busy_timeout = 5000`、`PRAGMA wal_autocheckpoint = 1000`（可透過 `StorageOpenOptions` 調整，`read_only_pool_size=4`）。
- **唯讀快照連線與 `virtiofs` 防護**：開庫前逐一以 `lstat` 封鎖主檔及 `-wal`/`-shm`/`-journal` 旁路符號連結；唯讀連線優先以 `?mode=rw` 搭配 `PRAGMA query_only = ON`（僅 OS 唯讀拒寫時回退 `?mode=ro`），新建遷移或偵測到殘留 WAL 時先行 checkpoint 並重開寫連線，根治 Linux 容器 `virtiofs`/FUSE 上唯讀映射 `-shm` 觸發 `SIGBUS`。
- **系統中繼表與 Authorizer 保護**：自動維護 `_yscb_generation`（單調提交世代 `SnapshotGen`）與 `_yscb_watermarks`（鍵值水位表）；透過 SQLite `set_authorizer` 與 `SAVEPOINT` 事後掃描 `sqlite_master` 攔截業務 SQL 竄改 `_yscb_*` 系統表、私開交易邊界或 `ATTACH` 外部庫。
- **單向 Schema 遷移**：開庫於獨佔 `BEGIN IMMEDIATE` 事務比對 `PRAGMA user_version` 與遞增 `SchemaMigration` 序列（1 起算無跳號）；若磁碟版本高於程式碼版本立即拋出 `YscbError(ErrorCode.SCHEMA_MIGRATION_ERROR)`，嚴禁靜默降級。
- **零鎖讀取與取消安全寫入**：
  - `ModuleDatabase.read_snapshot`（`SnapshotReader`）採 `BEGIN DEFERRED` 讀取上一版已提交快照並在 `finally` 回滾釋放讀取鎖，避免阻塞 WAL checkpoint。
  - `ModuleDatabase.write_transaction`（`WriteTransaction`）一律以 `BEGIN IMMEDIATE` 起事務根治雙連線升級死鎖；支援 `CancellationToken` 於開始前與提交前雙重檢查，遇取消或異常自動完整回滾；單一事務內多次呼叫 `WriteTransaction.mark_generation_bumped` 為冪等（最多推進 1 世代）。
  - 鎖序保證 `close()` 先等待在途唯讀連線歸還再依 `_write_lock -> _pool_lock` 關閉所有連線，確保零 `ResourceWarning` 與 Windows 立即刪除無殘留句柄。
- **精準錯誤分類**：`SQLITE_BUSY`/`SQLITE_LOCKED` 轉 `TASK_TIMEOUT`；業務語法／完整性／缺表等轉 `BUSINESS_FAILURE`（遷移期間轉 `SCHEMA_MIGRATION_ERROR`）；僅真實 I/O 或磁碟頁損毀（`SQLITE_IOERR`/`SQLITE_CORRUPT`/`SQLITE_NOTADB`）轉 `STORAGE_CORRUPT`（絕不靜默刪庫）。

### 4.3 `BlobVault` 外部大檔倉
- `BlobVault.put_content_addressed` 以 SHA-256 前 2 hex 分片落盤（`<root>/<h[:2]>/<h>.blob`），同內容冪等短路；`BlobVault.put_keyed` 禁止覆寫 hex 分片或 64 碼名避免污染 CAS 區。
- 全程走 `atomic_write_bytes` 與 `O_NOFOLLOW` + `(st_ino, st_dev)` 防 TOCTOU 讀取；`BlobVault.gc_unreferenced` 回收孤兒 Blob 時安全跳過 `.tmp_*` 暫存檔。

---

## 5. 統一邏輯檔案空間與 `.gitignore` 物化（`core.filesystem.space`）

`core.filesystem.space` 將邏輯空間定義、持久化動態空間、檔案指紋快照與多消費者增量游標收斂於單一 SQLite WAL 庫（`storage.local://core/space/state.db`），徹底消除多檔同步鎖撕裂。

### 5.1 三源兩趟編譯拓撲與內建空間
`SpaceRegistry` 透過 DI 接收靜態 `SpaceSpec` 並合併 `state.db` 內持久化動態空間（零匯入 `metadata`）：
1. **三源優先疊加**：模組靜態貢獻 -> 專案組態覆寫 -> `state.db` 動態空間（及測試期 `SpaceRegistry.with_overlay`）。
2. **Pass 1（同名聯集與無主合成）**：同一 `<owner>/<name>` 的 `entries`/`include`/`exclude`/`presets`/`compose` 取保序去重聯集（`["*"] ∪ [any] = ["*"]`）；為每個 `<name>` 自動合成無主聯集空間 `/<name>`。
3. **Pass 2（無環展開）**：先委派 `compile_dag` 檢環並依拓撲序展開 `presets`，再展開 `compose`；成環即拋 `YscbError(ErrorCode.SPACE_CYCLE)`。非 `core` 模組之 `readonly` 空間額外執行遞迴審計，防透過 `compose` 或規則內嵌 URI 越權鎖定他方路徑。
4. **三大內建核心空間**：
   - `core/gitignore`（與 `/gitignore`）：正向定義 Git 忽略集合（`watch=False`），驅動 `GitignoreMaterializer` 並可供其他空間以 `!gitignore` 排除。
   - `core/workspace`（與 `/workspace`）：專案遞迴掃描最外層預設邊界。
   - `/readonly`（合成空間）：匯聚各模組靜態與動態 `<owner>/readonly` 宣告，編譯後餵入 `ReadonlyPolicy`（具 fail-closed 降級保護：旁支動態空間損毀時仍抽離 `readonly` 最小閉包維持唯讀防線）。

### 5.2 規則對稱、安全剪枝與純檔案集代數
- **正反向對稱**：`include` 與 `exclude` 均支援語意 URI 前綴、相對路徑與檔名／目錄區段，尾隨 `/` 目錄規則對其後代常規檔對稱生效。
- **`!<preset>` 局部子樹安全剪枝**：走訪目錄 $D$ 命中負向 preset $T$ 的 `include` 且未命中 $T.\text{exclude}$ 時，**僅當 $T.\text{exclude}$ 不可能匹配 $D$ 任何後代**方可 $O(1)$ 剪枝跳過；存在潛在子樹豁免時必須深入逐檔評估。
- **`compose` 純檔案集差集**：母空間自身的 `include`/`exclude` **僅過濾母空間自身 `entries`**，絕不對 `compose` 子空間結果進行二次過濾：
  $$\text{Files}(S) = \Big(\text{OwnEntries}(S) \;\cup\; \bigcup_{P \in \text{PosCompose}(S)} \text{Files}(P)\Big) \;\setminus\; \bigcup_{N \in \text{NegCompose}(S)} \text{Files}(N)$$
- **POSIX Glob 鎖定**：`SpaceRegistry.iter_files` 的 `pattern` 統一經 `compile_posix_glob_matcher` 編譯，跨平台一律區分大小寫（`*` 不跨 `/`，`**` 跨 0..N 層；不含 `/` 時同時比對完整相對路徑與 basename）。

### 5.3 單庫 5 表增量快照、多消費者游標與 `GitignoreMaterializer`
- **單庫 ACID 5 表**：`dynamic_spaces`、`space_snapshots`、`space_files`、`space_change_log`、`consumer_cursors`。
- **雙階段增量掃描（`SpaceScanner`）**：
  - Stage 1 以 `os.scandir` 比對 `(mtime_ns, size_bytes)` 並對 `< 10ms` 新近修改套用 Racy-Clean 重算防護。
  - Stage 2 依 `HashPolicy`（`STAT_ONLY` / `ADAPTIVE` / `FULL_HASH`）以無連結 `O_NOFOLLOW|O_NONBLOCK` 讀取並注入域前綴與長度計算決定性 Blake2b 雜湊與排序 `merkle_root`。
  - 空間 `config_hash` 變更時自動將不再匹配的舊檔標記為 `deleted` 並推進 `SnapshotGen`；`SpaceScanner.clean` 清除快照前墊高 `gen_floor` 防未來世代號倒退。
- **At-Least-Once 消費與零寫盤短路**：`SpaceScanner.consume_diff` 僅在 `with` 區塊正常結束時呼叫 `SpaceScanner.ack_cursor` 推進游標；若 `(acked_gen, config_hash, merkle_root)` 與磁碟游標一致，`ack_cursor` 零寫盤短路回傳 `False`。
- **`GitignoreMaterializer`**：收集所有 `<owner>/gitignore` 並防非 `core` 透過 `!` 豁免暴露 `*.local.json` 或觸碰控制面；受管區塊（`BEGIN_MARKER`..`END_MARKER`）內按 `core` 置頂、其餘模組字母序、`project` 置底分組輸出 `# [<owner>]`，並嚴守 Zero-Touch（位元組完全一致時不寫盤不改 `mtime`）。
