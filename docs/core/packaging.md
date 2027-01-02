---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/core/core/packaging/env"
  - "yscb/source/core/core/packaging/installer"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "./foundation.md"
  - "./filesystem.md"
  - "./metadata.md"
  - "../_project/ARCHITECTURE.md"
last_updated: "2027-01-02"
---

# `core.packaging`：不可變雜湊虛擬環境池與純離線模組包引擎

`core.packaging` 由 `core.packaging.env` 與 `core.packaging.installer` 兩個純靜態磁碟與套件子系統構成，負責 Tier 1 虛擬環境建置與回收，以及模組包的下載、驗證、依賴求解、原子部署、移除與更新檢查。

---

## 1. 模組邊界與離線解耦拓撲

```mermaid
flowchart TD
    F["core.foundation"]
    FS["core.filesystem.{fs, vfs}"]
    CFG["core.metadata.config"]
    CTB["core.metadata.contributes"]
    ENV["core.packaging.env<br/>ImmutableVenvPool / EnvHealthProbe / EnvGarbageCollector"]
    INS["core.packaging.installer<br/>OfflinePackageEngine / resolve_install_plan / AtomicPackageDeployer"]

    ENV --> F
    ENV --> FS
    ENV --> CFG
    INS --> F
    INS --> FS
    INS --> CFG
    INS --> CTB
    INS --> ENV
```

- **允許依賴**：`foundation/*`、`filesystem.{fs, vfs}`、`metadata.{config, contributes}`（`env` 僅依賴 `metadata.config`，不依賴 `contributes` 或 `installer`）。
- **禁止依賴**：`execution/*`、`surface/*`。
- **純離線引擎職責邊界**：`packaging.installer` 不認識 `Task`、`Event`、`Daemon` 或 `QUIESCE`，亦不執行任何模組業務代碼或升級遷移腳本；所有動態停機、事件廣播與升級遷移任務調度皆由上層系統管理任務編排，並透過 `DeploymentReport.transitions`（`UpgradeTransition`）與 `OfflinePackageEngine.migration_rollback_scope` 銜接。

---

## 2. 不可變雜湊 `.venv` 池（`core.packaging.env`）

### 2.1 Tier 分流、`venv_group` 共置與目錄雜湊命名
- **Tier 0 模組**（`manifest.pip_dependencies` 為空）：不建立 `.venv`，直接運行於內核 Python 進程。
- **Tier 1 模組**（`manifest.pip_dependencies` 非空）：由 `env_resolve_manifest_specs`（搭配單群組 `env_compute_spec_from_deps`）依 `venv_group` 分組解算為 `EnvSpec`：
  - 宣告相同 `venv_group` 之模組共享同一 `.venv`（所有成員 `pip_dependencies` 經 PEP 503 正規化並合併同名套件為排序去重逗號合取）。
  - 未宣告 `venv_group`（`None`）之單一 Tier 1 模組映射為保留前綴群組 `mod_<module_id>`（顯式 `venv_group` 不分大小寫禁止以 `mod_` 開頭，避免跨平台命名空間碰撞）。
- **雜湊與路徑契約**：
  - `EnvHash` 由 `py_tag`（如 `py312`）、`sys.platform`、`platform.machine().lower()` 與排序後之 `canonical_pip_specs` 經正規 JSON SHA-256 取前 16 hex 算出。
  - 實體路徑為 `{yscb_root}/.venv/{group}_{py_tag}_{hash16}/`，升級依賴時新建目錄、零原地覆寫舊環境，徹底避免 Windows `.pyd`/`.dll` 句柄鎖衝突。
  - `ImmutableVenvPool.get_site_packages_dirs` 同時產出 POSIX（`lib/pythonX.Y/site-packages`）與 Windows（`Lib/site-packages`）候選路徑供 IDE 投影消費。

### 2.2 原子 Staging、安全安裝與三層跨進程鎖序
1. **原子三步建置**：先於 `.venv/.staging_{dirname}_{pid}_{seq}/` 建立虛擬環境與安裝套件 -> 全部成功後以 `atomic_write_json` 寫入 `.yscb_env_meta.json`（含 `"complete": true` 作為提交標記） -> 以 `os.replace` 原子更名為目標 `{dirname}`（若並發已由他進程搶先建成有效環境則清理自身 Staging 並復用）。
2. **無符號連結降級與純 Wheel 防線**：
   - 建置前於 `.venv/` 實測符號連結能力，於 `virtiofs` 或無權限之 Windows 環境自動降級 `symlinks=False`（`copies=True`），一律以 `with_pip=False` 建構並優先由宿主 `sys.executable -I -m pip --isolated --python <venv_python> install` 安裝（僅宿主缺 `pip` 或版本低於 22.3 時回退 `ensurepip`）。
   - 子進程經 `ManagedProcessTree` 啟動並受 `timeout_sec` 與 `cancel_token` 監管，強制附加 `--only-binary=:all:`、`--no-warn-script-location`、`--disable-pip-version-check`；離線模式或 `YSCB_OFFLINE=1` 時強制附加 `--no-index`（並可指定 `--find-links=<wheel_cache>`）。無預編譯 Wheel 即拋 `YscbError(ErrorCode.ENV_BUILD_FAILED)`。
3. **固定三層鎖序（防死鎖與使用中誤刪）**：
   - 嚴格遵循 `env_{hash16}.lock`（跨群組雜湊共享租約） -> `env_dir_{dirname}.lock`（Worker 執行期共享租約 vs. 修復／GC 排他鎖） -> `env_build_{dirname}.lock`（單目錄建置／修復互斥鎖）。
   - 運行中 Worker 透過 `acquire_env_lease_for_python` 與 `acquire_env_shared_lease` 持有共享鎖，並以 `touch_env_last_used`（預設 `min_interval_sec=3600.0`）節流更新 `.yscb_env_meta.json` 的 `last_used_epoch_sec`。

### 2.3 健康探針與回滾友善垃圾回收
- **`EnvHealthProbe`**：
  - `check_quick`：$O(1)$ 檢查目錄存在、Python 執行檔有效與 `.yscb_env_meta.json` 之 `complete == True` 及元資料一致。
  - `check_deep`：於隔離無 TTY 子進程（`-I`）驗證直譯器未退回宿主並實測匯入指定模組，逾時立即清殺整棵進程樹。
  - `repair`：依三層鎖序重建損毀環境並回傳 `EnvBuildResult`。
- **`EnvGarbageCollector`（`EnvGcPolicy`）**：
  - 優先清理無活體 PID 之孤兒 `.staging_*` 目錄。
  - 對非活躍環境採非阻塞排他探測三層鎖並重驗目錄簽章防 TOCTOU，遇競爭或 Windows 鎖檔立即記入 `EnvGcResult.skipped_locked_dirs` 跳過而不中斷。
  - `force_all=False` 時，每個群組保留最新 `keep_inactive_per_group`（預設 `1`）份且未超過 `grace_days`（預設 `7.0` 天）之舊環境於 `retained_rollback_dirs`，確保離線 `rollback` 可直接復用舊 `.venv` 無須重跑 `pip`。

---

## 3. 離線模組包引擎與 2.0 套件結構（`core.packaging.installer`）

### 3.1 2.0 Zip 套件結構與 `*.tmpl` 零殘留契約
系統維持「明文二分法」：僅 `source/<mod>/` 與 `.modules/<mod>/` 以明文目錄存在；`.build/`、`release/` 與 `.mirror/` 均為單檔 `.zip` 歸檔。

| 歸檔內路徑 | 部署至 `.modules/<mod>/` 後處置 | 職責說明 |
| :--- | :--- | :--- |
| `manifest.json` | **保留**（並同步寫入 `index.json` 覆寫依賴） | 2.0 強型別模組清單。 |
| `tasks.index.json` | **保留** | 編譯產出之任務靜態索引，供 CLI 零匯入路由與 `--help` 渲染。 |
| `config.schema.json` | **保留**（選配） | 由模組組態 `@dataclass` 導出之 JSON Schema 與預設值。 |
| `contributes/_schema.json` | **保留**（選配） | 由 `compile_extension_points` 導出之擴充點靜態契約（供 Tier 1 零匯入聚合）。 |
| `contributes/<target>.json` | **保留**（選配） | 模組對目標模組的宣告式擴充檔。 |
| `configurable/*.tmpl` | **部署後無條件整目錄剝離 `configurable/`** | `config.project.json.tmpl` 經 `infill_json_object` 補齊缺失鍵；其餘 `*.tmpl` 僅於目標不存在時去 `.tmpl` 複製至 `config/<mod>/`。 |
| `.yscbignore` | **部署後無條件刪除** | 打包階段忽略清單，不應殘留於運行目錄。 |

### 3.2 核心元件職責總覽

| 元件 | 模組檔案 | 核心職責與安全契約 |
| :--- | :--- | :--- |
| `ProviderClient` | `provider.py` | 擷取遠端 HTTPS、本機目錄、本地 `@build` 或同版源碼即時打包歸檔；非 loopback 強制 HTTPS 且重導禁止降級，跨平台拒絕非 loopback `file://` 主機與 UNC（防 Windows SMB/NTLMv2 外洩）；下載強制上限 `MAX_REMOTE_PACKAGE_BYTES = 20 MiB` 並於完整通過雜湊與壓縮炸彈驗證後原子替換。 |
| `MirrorStore` | `mirror.py` | 管理 `.mirror/` 套件與索引快取；拒收符號連結、強制核驗 Zip CRC（`testzip`）與 SHA-256（`@build` 或顯式 `ignore_sha256=True` 豁免），原子更新索引並保留本機既有 Zip 紀錄防遠端淘汰失聯。 |
| `resolve_install_plan` / `reconcile_installed_dependencies` | `solver.py` | 依賴閉包回溯求解與主版本相容檢核（`resolve_install_plan`）、已安裝依賴三態自癒（`reconcile_installed_dependencies`）與 `core` 優先加字典序決定性拓撲排序；本地 `.build` 開發包允許匹配同三元組精確依賴約束以便熱替換驗證。 |
| Zip 安全驗證引擎 | `zip_guard.py` | 獨立自 `models.py` 之底層 `O_NOFOLLOW` 檔案描述子開啟、inode 防抽換複驗、路徑大小寫碰撞追蹤（`InsZipPathCollisionTracker`）與 Zip 壓縮炸彈／FIFO／`ZIP_STORED` 串流檢驗引擎。 |
| `AtomicPackageDeployer` | `deployer.py` | 解壓驗證、部署 `configurable/*.tmpl`、無條件剝除 `configurable/` 與 `.yscbignore`、原子替換 `.modules/<mod>` 與三級清理移除（`remove_module`，保護 `core` 不可移除）。 |
| `OfflinePackageEngine` | `engine.py`、`tx_guard.py` | 統籌 `install`、`update`、`restore`、`validate_remove_targets`、`remove`、`reload_from_mirror`、`rollback` 與 `migration_rollback_scope`（低階工作區備份守衛、鏡像交易日誌與 `MigrationRollbackHandle` 拆置於 `tx_guard.py`）；鎖序固定為進程內 `_op_lock` -> `FileLock` -> 依雜湊序取得 `.venv` 租約。 |
| `UpdateChecker` | `update_checker.py` | 定期（預設 `DEFAULT_INTERVAL_SEC = 43200.0` 秒、`DEFAULT_TIMEOUT_SEC = 2.0` 秒）檢查模組更新與宿主 `yscb.py` 漂移；離線或沙盒靜音時零 I/O 回傳空報告，網路異常靜默降級不阻斷主流程。 |

---

## 4. 依賴求解、原子替換、交易回滾與清理等級

### 4.1 依賴覆寫、同版打包與 `pruned` 自動補位
1. **事後依賴覆寫不變量**：`index.json["releases"][ver]["dependencies"]` 永遠優先覆寫 Zip 內部 `manifest.json["dependencies"]`，並於 Staging 解壓時同步回寫 `staging/manifest.json`，確保離線 `reload_from_mirror` 與 `rollback` 100% 冪等保留修補後依賴。
2. **同 Major 鎖定與三態自癒**：`update` 與 `UpdateChecker.evaluate_module_candidate` 預設鎖定同 Major（`^current_version`），並優先評估 `core` 候選版本計算有效 `core` 版本（`core@build` 免過濾）驗證相容性；批次提交前執行 `reconcile_installed_dependencies`：全滿足即短路、缺相依自動補裝、過舊自動交集升級、無交集即拋 `YscbError(ErrorCode.DEPENDENCY_CONFLICT)` 並全量回滾。
3. **嚴格同版即時打包與 SHA-256 守門**：本地 `release/<mod>/` 缺少目標 `<ver>.zip` 時，僅在 `source/<mod>/manifest.json` 的 `version` 與目標版本嚴格相等時即時打包寫入 `.mirror/`，嚴禁版本不符混裝或直接複製源碼至 `.modules/`；若 `index.json` 已宣告正式包 `sha256`（含編譯契約）且未傳 `--ignore-sha256`，缺編譯契約之裸源碼打包仍嚴格 Fail-Closed 報 `PACKAGE_INTEGRITY_ERROR` 並提示先以 `dev build <mod> --release` 產出確定性歸檔或改裝 `<mod>@build`。
4. **`pruned` 自動補位**：`restore` 遇到已被遠端滑動視窗淘汰之 `pruned` 版本且本機無鏡像時，自動補位同 `(major, minor, patch)` 三元組最高 `active` 版本並同步更新 `yscb.config.json`。

### 4.2 套件安全、目錄鎖降級與交易回滾閉環
- **歸檔安全防線**：下載限額 20 MiB、CRC + SHA-256 校驗、壓縮比與解壓總量（壓縮炸彈）守衛、嚴格 Zip Slip 路徑邊界檢查與 `O_NOFOLLOW` + inode 防 TOCTOU 複驗；任何違規拋 `YscbError(ErrorCode.PACKAGE_INTEGRITY_ERROR)`。
- **目錄原子替換與句柄鎖降級**：`.modules/<mod>` 與 `.staging_*` 雙向替換皆先透過 `_replace_dir_with_lock_retry` 對短暫 `PermissionError`/`EACCES`/`EBUSY`/`EPERM` 執行有界退避重試；若重試後仍受 Windows NTFS 或 `virtiofs` 唯讀句柄阻擋，無論是 `target -> old` 或 `staging -> target` 階段，皆經 `.yscb_probe` 實機可寫探針驗證後降級為逐檔備份原子同步（`_inplace_atomic_sync_directory` + `_precompile_staged_bytecode`，任一失敗全量還原原檔案），並於換版成功後清理死行程 `.old_*`/`.staging_*` 殘留。
- **批次交易與 `migration_rollback_scope`**：
  - `install` / `update` / `remove` / `restore` 開始前先經 `SnapshotVault.create_snapshot` 建立保護點；執行期間任一環節失敗即還原工作區快照與鏡像日誌並重物化 `.modules/`。
  - 上層執行升級遷移 `Task` 前可開啟 `OfflinePackageEngine.migration_rollback_scope()` 取得 `MigrationRollbackHandle`：先透過 `snapshot_module_storage_local(module_id)` 備份受影響模組之 `storage.local/<mod>/`，若遷移任務失敗呼叫 `restore()`（或直接調用 handle）即可將工作區組態、`.mirror/`、`.modules/` 與該模組 `storage.local/` 一併原子回復至交易前狀態。
- **`remove` 的共享群組環境保護**：移除模組時僅針對因顯式共享 `venv_group` 成員變動而改變合併雜湊的受影響群組進行離線環境物化與租用，避免無關模組的損毀環境阻斷移除操作。

### 4.3 `PurgeLevel` 三級清理邊界

| `PurgeLevel` | 保留空間 | 刪除目標（以目標 `<mod>` 為限，永不允許移除 `core`） |
| :--- | :--- | :--- |
| **`NONE`**（預設） | 保留所有組態、資料與快取 | 僅刪除 `.modules/<mod>/` |
| **`CLEAN`** | 保留 `config/<mod>/`、`config.local/<mod>/`、`storage/<mod>/` | `.modules/<mod>/` + `.cache/<mod>/` + `storage.local/<mod>/` |
| **`PURGE`** | 無（徹底清空該模組五大資料空間） | `.modules/<mod>/` + `config/<mod>/` + `config.local/<mod>/` + `storage/<mod>/` + `storage.local/<mod>/` + `.cache/<mod>/` |

### 4.4 `UpdateChecker` 宿主漂移與檢查節流
- 檢查前先以 `atomic_write_json` 寫入 `last_checked_at` 防止離線環境重複逾時；跨 `pruned` 版本區間自動聚合最高 `ReleaseUrgency`（確保不遺漏 `critical` 更新）。
- 比對遠端宿主啟動器 `yscb.py` 漂移時，優先透過純靜態 AST 解析頂層 `__version__` 字串常數做方向性版本比較（絕不 `import` 執行啟動器代碼），缺乏版號時回退至跨平台 LF 正規化 SHA-256 比對。
