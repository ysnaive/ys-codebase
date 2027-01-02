# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2027-01-02  
> **上游討論**：[batch_blueprint.md](../batch_blueprint.md)（消費既有審計 SSOT：[R01_core_foundation_meta.md](../R01_core_foundation_meta.md) 之 `core.metadata` 與 [R03_core_packaging_root.md](../R03_core_packaging_root.md)）  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `core.metadata` 錯誤碼契約修正與公開門面補齊 | 清除 `ConfigStore._config_write_lock` 永不可達之 `if not cand_lock.acquire(blocking=True)` 死分支並對齊 `ErrorCode.TASK_TIMEOUT`；刪除 `aggregator.py` 模組級 `__getattr__` 相容殼並同步更新測試呼叫端；於 `core.metadata.contributes` 匯出 `CoreHealthCheckContribution` 與 `extract_validated_health_checks` 並接線 `system_pkg_ops.py` 消除裸 `dict` 解析；於 `core.metadata.config.__all__` 補齊 `ModuleConfigLayersSnapshot`。 | DR-01 | P0 |
| **FR-02** | `core.metadata` 重複骨架收斂與複雜度分解 | 共用 JSON Schema 數值／唯一鍵／嚴格 Base64／整數鍵／VO 派發表與語系佔位符規則；收斂 `manifest.py` PEP 503/440 解析核心並將 `_CompiledModuleSurfaceRegistry` 拆出至 `config/surface_registry.py`；提煉 `secrets.py` 共用節點分類器與 `config/installed_probe.py`/`contributes/surface_helpers.py` 64 層向上宿主探測原語；以 `HostPath.comparison_key` 與 `core.foundation.HOST_CONTROL_FILENAMES` 統一 `is_control_plane_reserved_path`；以 `S1/S4/S5` 分解 `schema_validator.py`、`validator.py`、`surface_helpers.py`、`core_policy.py`、`merger.py`、`aggregator.py`；修正 `config/__init__.py` 符號數文件與 `matrix.py` 疤痕／重複 `CORE_MODULE_ID`。 | DR-02 | P1 |
| **FR-03** | `core.packaging` 正交拆檔與 Mode A 無殼收斂 | 自 `installer/models.py` 抽離 425L `O_NOFOLLOW` Inode 與 Zip 串流安全檢驗引擎至 `installer/zip_guard.py`（零轉發別名）；移除 `DependencySolver` 無狀態類別殼、`ImmutableVenvPool.{compute_env_spec,resolve_group_specs}` 靜態轉發殼、3 層 `*_robust_rmtree` 包裝與 `AtomicPackageDeployer._materialize_internal`／`_is_module_healthy_on_disk`／`has_healthy_materialized_version` 1 行殼並同步更新全倉呼叫端；清理 `pool.py`/`provider.py` 私有欄位穿透，聚合 `pool`/`tx_guard`/`deployer`/`provider`/`update_checker` 重複骨架，分解 `fetch_package_zip`/`restore`/`EnvGarbageCollector.collect`，外提 Win32 魔術常數並修正 `O(N^2)` 排序鍵。 | DR-03 | P0 |
| **FR-04** | 根啟動器 `yscb.py` 與維護發布腳本 `scripts/*` 修復 | `yscb.py`：於 `_fetch_bytes_from_source` 捕捉 `HTTPError` 時關閉回應流、`_SafeRedirectHandler` 拋錯前關閉 `fp`、`_validate_http_url` 拒絕 URL `userinfo`（`user:pass@host`）；解耦 `_BOOT_VALUE_PREFIX_FLAGS` 上層業務旗標硬編碼（改以旗標格式啟發式判定並保留所有既有快速說明行為），壓平 `_delegate_to_microkernel` 6 層巢狀與 `_handle_init` 階段，預驗 `self-update --sha256` 64 碼十六進位格式，外提 Win32 常數。`scripts/bootstrap_cabin.py`：以 `succeeded = False` + `try...finally` 確保任一非零子行程退出或例外必原子回滾 `yscb.config.json` 或清理半成品。`scripts/ci_release_pipeline.py`：對齊 `SemVer4` 預發行版號與 `~=`/`^=`/`2.0.*` 約束解析，改用有界 4 MiB / `ProxyHandler({})` HTTP 下載，刪除 0 引用 `_fetch_remote_json` 與死欄位 `failed_step`，JSON 落盤改採原子寫入。 | DR-04 | P0 |
| **FR-05** | 測試套件 1:1 歸位、Windows `MAX_PATH` 修復與 `T-06` 負向補強 | 將 `test_packaging_installer.py` 約 1,950L 越界 `metadata.{config,contributes}` 與 `packaging.env` 案例歸位至正準子系統檔，並將 `test_metadata_contributes.py` 之 `ConfigStore` 案例歸還 `test_metadata_config.py`；縮短 Windows 下超過 260 字元路徑上限之測試暫存子目錄名使 `dev test core -j 2` 100% 綠燈；去重 4 套 Zip 建置器與 2 套 HTTP 伺服器並移除死 `can_make_sym=False` 分支；清除 `test_surface_cli_e2e_launcher.py` 88 個死匯入並階段化重組；補齊 `metadata`/`packaging`/`yscb.py` 與 `scripts/*` 之 `T-06` 正負向單元測試。 | DR-05 | P0 |
| **EC-01** | 安全、資源釋放與失敗回滾邊界 | `yscb.py` HTTP 404/重導向拒絕對象零 Socket `ResourceWarning`，`http://user:pass@127.0.0.1` 被攔截；`bootstrap_cabin.py` 於任一步驟失敗後 `yscb.config.json` 精確還原（全新環境刪除半成品）；`ci_release_pipeline.py` 正確解析 `~=2.0.0.0`、`2.0.*` 與 `2.0.0.0-rc.1`；`ConfigStore._config_write_lock` 逾時透傳 `ErrorCode.TASK_TIMEOUT`；`SnapshotVault` 損毀／`health_checks` 越權／`readonly` 違規／`EnvHealthProbe` 逾時皆精確 Fail-Closed。 | DR-01..05 | P0 |
| **NFR-01** | 100% 行為等價、禁拆紅線與全套嚴格驗收 | 嚴守 `yscb.py` 單檔純標準庫、`OfflinePackageEngine`、`AtomicPackageDeployer`、`ConfigStore`、`SnapshotVault` 禁拆紅線及 Windows/`virtiofs` 防線；`dev check --all --strict`、`dev test core -j 2`（`failed=0, errors=0`）、`test_surface_cli_e2e_launcher --all-scopes`、`core@build --force`、`ast sync`、`kdb docs check` 0 錯誤 0 警告；生產註解零審計或工單編號。 | DR-01..05 | P0 |

- **既有踩坑與限制備忘**：
  - `AtomicPackageDeployer` 須完整保留 `_replace_dir_with_lock_retry` + `.yscb_probe` + `_inplace_atomic_sync_directory`；`ImmutableVenvPool` 須完整保留三層鎖序（`env_{hash16} -> env_dir_{dirname} -> env_build_{dirname}`）、物理 `lib64` 與 `symlinks=False` 降級。
  - `yscb.py` 必須維持純標準庫單檔，嚴禁引入任何第三方或頂層 `core` 匯入，且 `BOOTSTRAP_PROTOCOL_VERSION` 與 `_GLOBAL_LAUNCHER_FLAGS` 須與 `core/surface/cli/` 保持 100% 同步。
  - `tx_guard.py` 合併樹複製骨架時須保留 `20%` 分歧：`config`/`storage` 過濾 `IGNORED_FS_PREFIXES`，`storage.local` 僅過濾 `is_atomic_staging_filename` 以保留隱藏 SQLite 附屬檔。
  - `manifest.py` `release` 區塊並存 `"type"` 與 `"release_type"` 為雙向協定，禁止移除；`test_core_architecture.py` 之 `_ALLOWED_CORE_IMPORTS_BY_PREFIX` 與 `_ALLOWED_PEP562_FACADE_INITS` 須隨新子模組（`surface_registry.py`、`zip_guard.py`）同步更新。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：維持 `foundation -> filesystem -> metadata -> packaging -> execution -> surface` 單向 DAG。`metadata.config` 抽離共用宿主向上探測與 `surface_registry.py` 執行期弱引用表，並共用 JSON Schema 基礎校驗原語供 `metadata.contributes` 消費；`packaging.installer` 抽離 `zip_guard.py` 專責 `O_NOFOLLOW` 與壓縮炸彈防護，並移除無狀態類別殼改以純函式匯出；`yscb.py` 與 `scripts/*` 維持零外部依賴單檔獨立腳本並補足資源關閉與原子回滾保護。
- **測試策略歸類**：重構與效能優化 + 既有缺陷修復 → 歸位並擴充既有子系統測試檔：`yscb/source/core/tests/{test_metadata_config,test_metadata_contributes,test_packaging_env,test_packaging_installer,test_launcher_audit,test_surface_cli_e2e_launcher,test_unplug,test_core_architecture,test_surface_bootstrap,test_surface_cli_e2e_bootstrap,test_surface_cli_e2e_obs}.py`（另於 `test_launcher_audit.py` 或 `test_root_scripts.py` 承載 `scripts/*` 行為與負向測試）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/metadata/config/{__init__,installed_probe,manifest,matrix,schema_validator,secrets,snapshot}.py` | Modify | 修正 `_config_write_lock` 死分支、補 `ModuleConfigLayersSnapshot` 匯出、統一 PEP 503/440 解析與宿主探測、分解 `schema_validator`、聚合 `secrets`、清理 `matrix` 疤痕與外提重試常數 |
| `yscb/source/core/core/metadata/config/surface_registry.py` | New | 承接自 `manifest.py` 抽離之執行期 `_CompiledModuleSurfaceRegistry` 弱引用旁路表 |
| `yscb/source/core/core/metadata/contributes/{__init__,aggregator,core_policy,locale_validator,merger,surface_helpers,validator,workspace_builtins}.py` | Modify | 刪 `aggregator.__getattr__`、補 `CoreHealthCheckContribution` 與 `extract_validated_health_checks`、複用 `HOST_CONTROL_FILENAMES` 與跨平台 `comparison_key`、複用 `metadata.config` 基礎校驗原語並完成 `S1/S4/S5` 階段分解 |
| `yscb/source/core/core/packaging/env/{__init__,gc,pool,spec}.py` | Modify | 刪 `ImmutableVenvPool.{compute_env_spec,resolve_group_specs}` 與 `env_robust_rmtree`／`_rmtree_staging_with_retry`、匯出 `env_compute_spec_from_deps`、公開唯讀屬性、聚合鎖／暫存清理骨架、分解 `EnvGarbageCollector.collect`、外提 Win32 錯誤常數 |
| `yscb/source/core/core/packaging/installer/zip_guard.py` | New | 承接自 `models.py` 抽離之 `O_NOFOLLOW` Inode 與 Zip 壓縮炸彈串流檢驗引擎 |
| `yscb/source/core/core/packaging/installer/{__init__,deployer,engine,models,provider,solver,tx_guard,update_checker}.py` | Modify | 移除 `DependencySolver` 類別殼、`ins_robust_rmtree`、`_materialize_internal` 與 1 行健康殼；共用 HTTP 串流器／活躍版本蒐集／備份樹複製與就地清理；分解 `fetch_package_zip`/`restore`；修正 `O(N^2)` 排序鍵 |
| `yscb/source/core/core/surface/bootstrap/{contract_compiler,system_groups,system_pkg_ops}.py` | Modify | 同步改呼 `env_resolve_manifest_specs` 並於 `doctor` 改消費強型別 `extract_validated_health_checks` |
| `yscb.py` | Modify | 修復 `HTTPError`/重導向 Socket 關閉與 URL `userinfo` 攔截；移除 `_BOOT_VALUE_PREFIX_FLAGS` 上層業務旗標硬編碼；分解 `_handle_init` 與快速說明；預驗 `--sha256`；外提 Win32 常數 |
| `scripts/{bootstrap_cabin,ci_release_pipeline}.py` | Modify | `bootstrap_cabin.py` 改 `succeeded` + `try...finally` 原子回滾；`ci_release_pipeline.py` 對齊 `SemVer4`/PEP 440 約束、有界 HTTP 下載、刪死碼並改原子寫入 |
| `yscb/source/core/tests/{test_metadata_*,test_packaging_*,test_launcher_audit,test_root_scripts,test_surface_cli_e2e_launcher,test_unplug,test_core_architecture,test_surface_bootstrap,test_surface_cli_e2e_bootstrap,test_surface_cli_e2e_obs}.py` | New / Modify | 跨檔測試 1:1 歸位、Windows `MAX_PATH` 修復、去重夾具與死匯入、同步 `Mode A` 呼叫端並補齊 `T-06` 負向與根腳本測試 |

- **ADR-01**：`DependencySolver` 無狀態類別殼改以純函式 `resolve_install_plan` 與 `reconcile_installed_dependencies` 匯出於 `core.packaging.installer.__all__`；`ImmutableVenvPool` 移除兩支靜態轉發殼，統一經 `core.packaging.env` 匯出 `env_compute_spec_from_deps` 與 `env_resolve_manifest_specs`。
- **ADR-02**：`yscb.py` 放棄靜態列舉上層選配模組的 `_BOOT_VALUE_PREFIX_FLAGS`，於快速說明判斷改採「已知布林旗標集合 + `=` 鍵值對 + 啟動器保留帶值旗標 + 一般命令前綴」無業務硬編碼解析，維持 100% 既有快速說明相容性且免除跨模組旗標失步風險。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
# core.metadata.config (re-exported via core.metadata.config.__all__)
class ModuleConfigLayersSnapshot: ...  # added to __all__ & _LAZY_EXPORTS
# core.metadata.config.surface_registry (re-exported via core.metadata.config.__all__)
def register_compiled_module_surface_meta(...) -> None: ...
def lookup_compiled_module_surface_meta(...) -> ...: ...
def lookup_compiled_module_root_default_tasks(...) -> ...: ...
def lookup_compiled_module_group_summaries(...) -> ...: ...

# core.metadata.config.installed_probe (internal shared helper for metadata)
def cfg_probe_host_config_dir(
    start_dir: HostPath,
    *,
    host_dir: Optional[HostPath] = None,
    max_levels: int = 64,
) -> tuple[HostPath, ...]: ...

# core.metadata.contributes (re-exported via core.metadata.contributes.__all__)
@dataclass(frozen=True, slots=True)
class CoreHealthCheckContribution:
    task_id: str
    label: str = ""
    supports_remote: bool = False
    timeout_sec: float = 5.0
    enabled: bool = True

@dataclass(frozen=True, slots=True)
class ValidatedHealthCheckEntry:
    donor_module: str
    check_key: str
    contribution: CoreHealthCheckContribution

def extract_validated_health_checks(
    core_agg: AggregatedContributes,
) -> tuple[ValidatedHealthCheckEntry, ...]: ...

# core.packaging.env (re-exported via core.packaging.env.__all__)
def env_compute_spec_from_deps(group: str, pip_dependencies: Mapping[str, str]) -> EnvSpec: ...
def env_resolve_manifest_specs(manifests: Sequence[ModuleManifest]) -> dict[str, EnvSpec]: ...

# core.packaging.installer (re-exported via core.packaging.installer.__all__)
def resolve_install_plan(...) -> ...: ...
def reconcile_installed_dependencies(...) -> ...: ...

# core.packaging.installer.zip_guard (internal packaging.installer submodule)
class InsZipPathCollisionTracker: ...
def ins_open_verified_regular_fd(raw_path: str, *, max_bytes: int) -> tuple[int, int, int, int]: ...
def ins_verify_zip_archive(zip_path: HostPath, *, expected_sha256: Optional[str] = None) -> str: ...
def ins_extract_zip_to_staging(zip_path: HostPath, staging_dir: HostPath) -> None: ...
```

- **錯誤與例外契約**：`ConfigStore._config_write_lock` 逾時直接透傳 `YscbError(ErrorCode.TASK_TIMEOUT)`；`yscb.py` URL `userinfo` 攔截拋 `_BootstrapSecurityError`（退出碼 `4`）；`bootstrap_cabin.py` 任一步驟失敗必回滾 `yscb.config.json` 並回傳原始非零退出碼；`ci_release_pipeline.py` 約束求解支援 `~=`/`^=`/`2.0.*` 與預發行版號且 HTTP 下載超限拋 `RuntimeError`；其餘所有模組錯誤碼 100% 維持不變。
- **Bottom-Up 實作順序**：1. `core.metadata.config` + `core.metadata.contributes` 重構與 `surface` 接線 -> 2. `core.packaging.env` + `core.packaging.installer` 拆分與無殼收斂並同步呼叫端 -> 3. `yscb.py` + `scripts/*` 修復 -> 4. 測試套件 1:1 歸位、Windows `MAX_PATH` 修復與 `T-06` 補強 -> 5. 雙層文件對齊、全量回歸、`@build` 熱部署與收斂報告。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：
  1. 移除 `DependencySolver`、`ImmutableVenvPool.{compute_env_spec,resolve_group_specs}`、`*_robust_rmtree` 與 `aggregator.__getattr__` 時若有遺漏呼叫端或架構白名單未更新，將造成測試匯入失敗 -> 先用 `ast grep` 鎖定全倉呼叫座標，同波更新生產與測試端並立即跑 `test_core_architecture` 驗證。
  2. 遷移 `test_packaging_installer.py` 1,950L 測試時若遺漏任何既有斷言或觸發 Windows 260 字元路徑上限，將造成覆蓋率倒退或沙盒失敗 -> 逐段核對遷移清冊，並針對深層沙盒測試縮短暫存子目錄與群組名稱，跑滿 `dev test core -j 2` 確認 `failed=0, errors=0`。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/metadata.md` | Modify | 同步 `surface_registry.py`、`ModuleConfigLayersSnapshot`、`CoreHealthCheckContribution` 與 `extract_validated_health_checks` 說明 |
| **中觀 (`docs/`)** | `docs/core/packaging.md` | Modify | 同步 `zip_guard.py`、移除 `DependencySolver`（改純函式）與 `ImmutableVenvPool` 靜態殼（改 `env_resolve_manifest_specs`）之架構圖與元件表 |
| **中觀 (`docs/`)** | `docs/core/README.md` | Modify / 免更 | 實讀確認受影響符號與敘述是否需要同步，若無變動則標免更 |
| **微觀 (Docstrings)** | 本次異動之 `metadata/`、`packaging/`、`yscb.py` 與 `scripts/` | Modify | 更新新增／異動公開介面 Docstring 與 Why-Driven 註解，零審計或工單編號 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：`core.metadata.{config,contributes}` 修復、去重、正交抽離（`surface_registry.py`）、門面補齊（`ModuleConfigLayersSnapshot`、`CoreHealthCheckContribution`）與 `S1/S4/S5` 階段分解
- [x] **TASK-02**：`core.packaging.{env,installer}` 拆出 `zip_guard.py`、移除空殼與死碼、同構聚合、複雜度分解與全倉呼叫端同步
- [x] **TASK-03**：根啟動器 `yscb.py` 與維護腳本 `scripts/{bootstrap_cabin,ci_release_pipeline}.py` 修復與去耦
- [x] **TASK-04**：測試套件 1:1 歸位、Windows `MAX_PATH` 修復、死匯入清理與 `T-06`（含 `scripts/*`）負向測試補強
- [x] **TASK-DOC**：同步更新公開介面 Docstrings、Why-Driven 註解與中觀 `docs/core/`

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | `_try_render_fast_help` 保留為 `_delegate_to_microkernel` 內嵌子函式而非頂層函式，以完整符合 `dev check` 內建 `workspace-launcher` 靜態隔離守門（僅允許 `_BOOT_DELEGATE_FNS` 內匯入 `core.*`）。 | 維持原有外部契約與扁平結構（<=3 層巢狀） |
| TASK-04 | Minor | 根維護腳本 `scripts/{bootstrap_cabin,ci_release_pipeline}.py` 之行為與負向單元測試直接收斂於 `test_launcher_audit.py`，避免增生重複的測試檔；並將共用 `_build_pure_wheel` 移入 `_unit_helpers.py` 徹底消除跨測試檔私有匯入。 | 1:1 子系統歸屬更清晰，無需新增空殼檔 |
