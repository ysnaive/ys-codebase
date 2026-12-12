# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 敵對微觀安全防線瘦身（第 2 刀：`metadata` / `packaging` / `filesystem` / `system_module`）  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Completed  
> 模型：Gemini 4 Neon (High)  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `metadata` 拔除 ReDoS 代數分析與詞法 UNC 同源檢核 | 移除 `metadata/config/matrix.py` 911 行 ReDoS 代數分析引擎（`_RxUnicode*`、`_RxAnalyzer`、`has_regex_redos_risk`）與 `metadata/config/__init__.py` 匯出（並更新頂部註解 `19 -> 18`）及 `contributes/validator.py` 呼叫點；所有 5 處原呼叫點維持長度上限（`<= 512`）與 `re.compile()` 校驗（不影響 `secret_field` `[REDACTED]` 匹配）。完整移除 `matrix.py` `_cfg_check_lexical_host_path_unc`/`_cfg_precheck_typed_host_paths`/`unc_anchor`、`contributes/validator.py` `ctb_check_lexical_host_path_unc`/`ctb_precheck_typed_host_paths`（含 `aggregator.py` 呼叫點）與 `contributes/surface_helpers.py` `_is_safe_lexical_local_or_same_share`。 | P0 | [P00:DR-01] |
| **FR-02** | `packaging/installer` 拔除 NAT64 SSRF Pinned Socket 與詞法 UNC | 移除 `packaging/installer/provider.py` 中 `_SsrfSpecialNetworks`、`_classify_ip_tier`、`_ProviderHttpTierBudget`、`_PinnedProviderHttp*Connection/Handler`、重型 `_SafeHttpRedirectHandler` 與 `ins_assert_lexical_unc_same_share`（含 `update_checker.py` 呼叫點）；以精簡標準 `urllib.request` Opener 取代（保留 `raise_security_error: bool = True` 參數，僅放行 `http`/`https`、非 loopback 拒明文 HTTP、重導向上限與串流大小上限，重導向拒斥前關閉 `fp`）。 | P0 | [P00:DR-02] |
| **FR-03** | `filesystem/{fs,vfs}` 拔除 Win32 `ctypes` DACL、逐段 TOCTOU 與局部 Surrogate 輔助 | 移除 `filesystem/fs/atomic.py` 全數 Win32 `ctypes` DACL 黑魔法（`_WinSidAndAttributes`、`_windows_owner_only_sd`、`_open_windows_owner_only_temp_fd`、`_tighten_windows_private_*`），保留 `ensure_private_dir` 公開簽名改以 `mkdir` + POSIX `os.chmod(0o700)` 實作；保留 `is_contained_nonsymlink_path` 與 `is_symlink_or_reparse` 既有簽名並將內部收斂為簡潔 containment + 基本 `is_symlink()`；移除 `atomic.py` / `vfs/scoped.py` 局部 `_has_lone_surrogate` 並同步移除 `walk_nonsymlink_dir_tree` 之 `skip_non_utf8` 參數（含 `fs.md` 與呼叫端）；嚴格不觸及 `foundation/primitives.py`（留待 `sub_04`）。 | P0 | [P00:DR-03] |
| **FR-04** | `ScopedVfs.import_tree_dereferencing_symlinks` 精簡去配額 | 保留公開方法簽名與語意，由 297 行精簡至 ~65 行：移除四維靜態配額與 `(st_dev, st_ino, st_size, st_mtime_ns)` 雙遍指紋防 TOCTOU 複驗，保留循環符號連結偵測（`visited (st_dev, st_ino)`）、`src_dir` 邊界防越界與透過 VFS 原子寫入目標空間。 | P0 | [P00:DR-04] |
| **FR-05** | `system_module.py` 同倉實體路徑放開與跨倉隔離保留 | 嚴格保留全部 `is_active_cross_workspace_call()` 跨倉隔離、敏感組態 `[REDACTED]` 及 `enforce_isolation` 寫入／私有 Scheme 授權守門（`_verify_file_lock_target_access`、`_verify_uri_inspection_access`）；僅放開同倉（`not cross_ws`）非 `core` 業務模組對 `core.status`、`core.list`（本地 provider）、`core.env.{list,check}`（保留 `site_packages_uris`）、`core.uri.{list,resolve,to_uri,check}` 與 `core.file_lock.{status,lock,unlock}` 之實體路徑可見性與錯誤訊息原樣回傳。 | P0 | [P00:DR-05] |
| **FR-06** | 活規格與測試同步減法 | 1:1 同步 `metadata/config.md`、`packaging/installer.md`、`filesystem/{fs,vfs}.md`、`surface/composition_and_bootstrap.md`；清理專測已移除敵對防禦（ReDoS 代數、SSRF IP-tier、Win32 DACL、四維配額、同倉實體路徑遮蔽）之測試案例並維持核心契約覆蓋。 | P0 | [P00:DR-01..05] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | JSON Schema `pattern` 語法無效或超過長度上限 | 仍於 `re.compile()` 階段失敗並拋出明確 Schema 驗證錯誤，不接受無法編譯正則。 |
| **EC-02** | `ProviderClient` / `UpdateChecker` 面對非 loopback 明文 `http://`、重導向超限或超限回應體 | 仍拋出安全／配置錯誤拒收，且異常前關閉重導向 `fp` 維持 0 `ResourceWarning`。 |
| **EC-03** | `atomic_write_bytes` / `ensure_private_dir` 遭遇符號連結目標或路徑穿越（`..`） | 維持基本 `is_symlink()` 與 `is_relative_to()` 攔截，POSIX 仍套用 `0o600`/`0o700` 權限。 |
| **EC-04** | `import_tree_dereferencing_symlinks` 遭遇指向目錄環路（symlink cycle）或外部逃逸目標 | 以 `visited (st_dev, st_ino)` 與邊界檢查阻斷並拋出 `YscbError`，絕不無限遞迴或寫入越界來源。 |
| **EC-05** | A 倉模組巢狀呼叫 B 倉之 `core.status` / `core.env.{list,check}` / `core.uri.*` / `core.config.*` / `core.file_lock.*` | `is_active_cross_workspace_call() == True` 嚴格遮蔽 B 倉實體路徑（`host_dir`/`yscb_root`/`env_dir`/`site_packages_dirs`/`site_packages_uris`）與敏感設定；同倉非 `core` 模組仍受 `_verify_file_lock_target_access` 與 `_verify_uri_inspection_access` 保護控制面與私有 Scheme。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 規模與可維護性 | 生產碼淨瘦身 $\ge 1,800$ LOC；`filesystem/fs/atomic.py` 0 處 `ctypes` Win32 DACL；`packaging/installer/provider.py` 0 處 `ipaddress` / Pinned Socket；`metadata/config/matrix.py` 0 處 `_RxAnalyzer` / ReDoS 代數分析。 |
| **NFR-02** | 依賴與品質紅線 | 維持 100% 標準庫、0 `Any`、0 `ResourceWarning`、0 `SyntaxWarning`、6 大功能域單向 DAG 與 Gate 0 雙向 1:1 規格對齊（`-B` 與 `-O -B` 雙模皆通過）；`foundation/` 與 1.x 主線零異動。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `core.metadata.config.__all__` 移出 `has_regex_redos_risk` 後，必須同步移除 `core_v2/sub_module_design/metadata/config.md` 對應公開簽名與 `test_metadata_packaging.py` 匯入／測試，否則 Gate 0 雙向簽名對齊失敗。
- **`[!NOTE]`** `is_symlink_or_reparse`、`ensure_private_dir`、`is_contained_nonsymlink_path` 與 `import_tree_dereferencing_symlinks` 跨多域被引用，保留原簽名僅簡化內部實作可避免無謂跨倉擴散；`foundation/primitives.py:is_disallowed_reparse_tag` 明確留待 `sub_04`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[metadata/{config,contributes}]  -> standard re.compile() + HostPath validation (no 911L ReDoS algebra, no lexical UNC)
[packaging/installer/{provider,update_checker}] -> standard urllib opener (http/https, HTTPS for non-loopback, redirect/size cap)
[filesystem/{fs/atomic,vfs/provider,vfs/scoped}] -> POSIX os.chmod(0o700/0o600) + is_relative_to/is_symlink + ~65L dereferencing tree import
[surface/bootstrap/system_module] -> same-workspace physical paths visible (+ site_packages_uris); cross-workspace strictly masked
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/metadata/config/{matrix.py, __init__.py}` | Modify | 移除 911 行 ReDoS 代數分析器與 `_cfg_check_lexical_host_path_unc`/`_cfg_precheck_typed_host_paths`/`unc_anchor` |
| `core_v2/source/core/core/metadata/contributes/{validator.py, aggregator.py, surface_helpers.py}` | Modify | 移除 `has_regex_redos_risk`、`ctb_check_lexical_host_path_unc`/`ctb_precheck_typed_host_paths`（含 `aggregator.py` 呼叫點）與 `_is_safe_lexical_local_or_same_share` |
| `core_v2/source/core/core/packaging/installer/{provider.py, update_checker.py}` | Modify | 移除 600 行 NAT64/SSRF Pinned Socket 與 `ins_assert_lexical_unc_same_share`，改用精簡標準 `urllib.request` Opener |
| `core_v2/source/core/core/filesystem/fs/atomic.py` | Modify | 移除 Win32 `ctypes` DACL、逐段 symlink TOCTOU 走訪、重型 `O_NOFOLLOW` 與 `_has_lone_surrogate`；收斂 `is_symlink_or_reparse` 與 `ensure_private_dir` |
| `core_v2/source/core/core/filesystem/vfs/{provider.py, scoped.py}` | Modify | 移除 `vfs/provider.py` 私有搬移 DACL 過度樣板；精簡 `scoped.py:import_tree_dereferencing_symlinks`（297 $\to$ ~65 LOC）與移除局部 `_has_lone_surrogate` |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | 同倉放開實體路徑（保留 `site_packages_uris`），維持全部 `is_active_cross_workspace_call()` 跨倉隔離 |
| `core_v2/sub_module_design/{metadata/config,packaging/installer,filesystem/fs,filesystem/vfs,surface/composition_and_bootstrap}.md` | Modify | 1:1 同步移除 `has_regex_redos_risk` 公開簽名並更新精簡後防線敘述 |
| `core_v2/tests/{test_metadata_packaging,test_foundation_fs,test_vfs_storage_space,test_surface_cli_e2e,test_gate0}.py` | Modify | 清理專測已移除敵對防禦之測試案例，並調整同倉實體路徑可見性斷言 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `has_regex_redos_risk` 屬純敵對防禦且無任何業務功能依賴，直接移出 `metadata.config` 公開門面與活規格；`ensure_private_dir`、`is_contained_nonsymlink_path`、`is_symlink_or_reparse`、`import_tree_dereferencing_symlinks` 保留既有簽名避免跨功能域耦合震盪。
- **[P02:DR-02]** `system_module.py` 以單一布林 `cross_ws = is_active_cross_workspace_call()` 劃定實體路徑遮蔽邊界（`expose_physical = not cross_ws`），同倉共生模組不再因 `caller_mod != CORE_MODULE_ID` 被迫盲操作。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core.metadata.config: 移除 has_regex_redos_risk；其餘 18 項公開符號簽名不變
# core.packaging.installer.provider (內部輔助):
def ins_build_safe_http_opener(
    initial_url: str,
    *,
    raise_security_error: bool = True,
    max_redirects: int = 5,
) -> urllib.request.OpenerDirector: ...

# core.filesystem.fs (對齊 fs.md；僅移除 walk_nonsymlink_dir_tree.skip_non_utf8):
def ensure_private_dir(target_dir: HostPath) -> None: ...
def is_symlink_or_reparse(raw_path: str) -> bool: ...
def is_contained_nonsymlink_path(
    root: HostPath | Path | str,
    candidate: HostPath | Path | str,
    *,
    allow_equal: bool = False,
    is_dir: bool = False,
    ignored_dir_prefixes: tuple[str, ...] = (),
    ignored_dir_names: frozenset[str] = frozenset(),
) -> bool: ...
def walk_nonsymlink_dir_tree(
    root_dir: HostPath,
    *,
    ignored_dir_prefixes: tuple[str, ...] = (),
    ignored_dir_names: frozenset[str] = frozenset(),
) -> Iterator[tuple[HostPath, str, bool]]: ...

# core.filesystem.vfs (公開簽名 100% 不變，內部精簡):
class ScopedVfs:
    def import_tree_dereferencing_symlinks(self, src_dir: HostPath, dst_uri: SemanticUri | str) -> int: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - Schema `pattern` 無法 `re.compile()` 或超長拋出 `YscbError(ErrorCode.CONFIG_INVALID, ...)`。
  - 非 loopback 明文 `http://`、非法 URL Scheme 或重導向超限拋出安全／下載錯誤；跨倉敏感存取維持 `ErrorCode.SECURITY_GATED` / 實體路徑遮蔽。
- **階段決策紀錄**：`[P03:DR-01]` 除移出 `core.metadata.config.has_regex_redos_risk` 外，其餘所有公開符號與 `core.surface.sdk`（53+38）契約 100% 向下相容。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 皆已於介面簽名與異動清單完整對齊
- [x] **邊界防護**：EC-01 ~ EC-05 皆有具體錯誤攔截與降級策略
- [x] **依賴純淨**：100% 符合 NFR-01 ~ NFR-02 指標約束
- **靈魂拷問與防護解法**：
  1. **移除 Win32 `ctypes` DACL 後，Windows 上呼叫 `ensure_private_dir` 或 `.config.local` 寫入是否會報錯或破壞 POSIX `0o700`/`0o600`？**：不會。POSIX 保留標準 `os.chmod(0o700/0o600)`，Windows 採標準 `mkdir(parents=True, exist_ok=True)` 與正常原子寫入（免 `ctypes` 黑魔法），同時保留基本 `is_symlink()` 防穿越。
  2. **放開同倉實體路徑後，`vscode-support` 使用 `site_packages_uris` 或跨倉隔離是否受影響？**：完全不影響；`core.env.list` 同倉同時輸出 `site_packages_dirs` 與 `site_packages_uris`，跨倉則兩者與 `env_dir` 一併遮蔽。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格** | `core_v2/sub_module_design/{metadata/config,packaging/installer,filesystem/fs,filesystem/vfs,surface/composition_and_bootstrap}.md` | Modify | 移除 `has_regex_redos_risk` 並對齊精簡後防線設計 |
| **微觀註解** | 各異動模組頂部與函式 Docstrings | Modify | 移除過期之 ReDoS / SSRF / Win32 DACL / 同倉遮蔽描述 |
| **1.x 知識庫 (`docs/`)** | `docs/**` | N/A | 潔淨室邊界排除（1.x 主線不動） |
| **發布日誌** | `CHANGELOG.md` | Modify | P07 結案時登記 `sub_02` 瘦身摘要 |

- **決策定稿**：**[P04:DR-01]** 採 5 項有序任務（`TASK-01` ~ `TASK-05`）依功能域正序施工並以全套件雙模驗證收尾。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：瘦身 `metadata/config/{matrix.py,__init__.py}` 與 `metadata/contributes/{validator.py,aggregator.py,surface_helpers.py}`（拔除 ReDoS 代數分析、全套詞法 UNC 預檢與更新 `__init__.py` 符號計數）。
- [x] **TASK-02**：瘦身 `packaging/installer/{provider.py,update_checker.py}`（拔除 NAT64/SSRF Pinned Socket 與詞法 UNC，改精簡標準 `urllib.request` Opener 並保留 `raise_security_error`）。
- [x] **TASK-03**：瘦身 `filesystem/fs/atomic.py`、`filesystem/vfs/{provider.py,scoped.py}`（拔除 Win32 `ctypes` DACL、逐段 TOCTOU、局部 `_has_lone_surrogate` 與 `walk_nonsymlink_dir_tree.skip_non_utf8`，精簡 `import_tree_dereferencing_symlinks`）。
- [x] **TASK-04**：收斂 `surface/bootstrap/system_module.py` 同倉實體路徑遮蔽（涵蓋 `core.status`、`core.list`、`core.env.{list,check}`、`core.uri.*`、`core.file_lock.*`，嚴格保留 `is_active_cross_workspace_call()` 跨倉隔離、`site_packages_uris` 與寫入／私有 Scheme 授權守門）。
- [x] **TASK-05**：同步活規格與清理專測已移除敵對防禦之測試案例（含 `test_gate0.py:88-91` 移除廢棄 `_IMMUTABLE_GLOBAL_CALLS`），執行全受影響套件（`gate0`、`unplug`、`foundation_fs`、`vfs_storage_space`、`metadata_packaging`、`surface_sdk`、`surface_cli_e2e`）`-B`/`-O -B` 雙模回歸驗證。

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| **TASK-03** | `Minor` | `atomic.py:is_symlink_or_reparse` 於 Windows 保留 3 行標準 `os.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT` 檢查（不含 `is_disallowed_reparse_tag` 細分標籤），原因為 Windows 非管理員環境之目錄聯結點（NTFS Junction）不會被 `os.path.islink()` 識別，保留 3 行標準檢核即可確保跨平台防逃逸契約與 `test_foundation_fs.py` 一致。 | 零新增依賴且未觸及 `foundation/primitives.py`（`is_disallowed_reparse_tag` 仍留待 `sub_04`）。 |
