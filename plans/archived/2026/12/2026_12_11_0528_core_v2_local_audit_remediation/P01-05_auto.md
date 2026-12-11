# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 遠端同步批次本地複核缺陷修復、潔淨室純化與文檔合規收斂  
> 建立日期：2026-12-11  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Completed  
> 模型：Gemini 4 Neon (High)  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | **根治 Linux Python 3.12 雙實測失敗 (`F-1`, `F-2`)** | (1) 將 `packaging/installer/provider.py:762` docstring 改為 raw docstring（`r"""..."""`），在 Python 3.12+ `-W error::SyntaxWarning` 與 `surface_cli_e2e` `--help` 空 stderr 斷言下零警告；(2) 以實證剖析定位 `runtime_daemon` 短 quiesce 租約自動恢復與 `reload_all` 耗時 ~3.7s（逾越 3.0s 門檻）之根因並進行結構性修復（嚴禁放寬 3.0s 測試門檻），使全 9 套件（含 `surface_cli_e2e`、`runtime_daemon`、`rc_e2e`）於 `-B` 與 `-O -B` 雙模 100% 通過且 `0 ResourceWarning`。 | P0 | [P00:DR-01], [P00:DR-05] |
| **FR-02** | **根治 3 項新 P1 缺陷 (`N-1`, `N-2`, `N-3`)** | (1) `OfflinePackageEngine.remove()` 僅針對「因本次移除而成員變動」之存活共置 `venv_group` 執行離線 `_ensure_tier1_envs` 與共享租約，不波及無關 Tier 1 模組；(2) `manifest.py:_cfg_validate_venv_group` 將保留前綴判斷改為大小寫不敏感 `group.lower().startswith("mod_")`（阻斷 Windows/macOS `MOD_*` 目錄碰撞），維持 `venv_group=None -> mod_<id>` 並同步說明於 `env.md`；(3) `CoreSystemModule` `_resolve_restore_pruned` 於讀取 `yscb.config.json` 失敗時改為直接中止報錯（Fail-Closed），禁止降級為空集合提前對全部模組發送 `MODULE_REMOVING` 與卸載。 | P0 | [P00:DR-01], [P00:DR-02], [P00:DR-05] |
| **FR-03** | **根治關鍵 P2 安全／資料／並發缺陷與靜默吞錯清理** | (1) 唯讀遞迴刪除／搬移與私有搬移收緊守門（`scoped.py`、`provider.py`、`atomic.py`）對含非 UTF-8 孤立代理碼位檔名改為 Fail-Closed 攔截（禁止被 `skip_non_utf8=True` 靜默略過）；(2) `registry.py:_matches_ro_bundle_entry` 於擁有者穿隧授權路徑遇規則評估 `YscbError` 時改為 Fail-Closed（視為受保護不可穿隧）；(3) `ImmutableVenvPool.ensure_env` 驅逐未就緒目標目錄前須先取得 `env_dir_<dirname>.lock` 排他鎖（忙時報錯不強刪運行中環境）；(4) `SnapshotVault` 孤兒 `.tmp_prev_*` 清理僅在對應 live 目標完整存在時方允許回收（避免刪除崩潰遺留之唯一活資料備份）；(5) `module_slot.py` `_commit_loaded_artifact` 校驗 `self._slots.get(mid) is slot` 且 `slot.artifact is None`，阻斷 Tier 0 ABA 重複載入並清理多餘包；(6) `worker_pool.py` 子進程 spawn 失敗必於 `except`/`finally` 清理 `--boot-file` 暫存檔；(7) 移除 `sdk/client.py`（6 處）與 `factory.py:3493` 新增之靜默 `except Exception: pass`，改為具名例外收斂或保留診斷紀錄。 | P1 | [P00:DR-01], [P00:DR-05] |
| **FR-04** | **潔淨室純化 (`3B`)、`iter_files` 定案 (`4A`) 與假綠／缺口回歸測試** | (1) 徹底移除 `test_gate0.py` 對 1.x `../ys_codebase/config/core/contribute.json` 的讀取與靜默跳過，改以 `core_v2/tests/` 內建獨立 fixture 必跑；(2) 於 `space.md` 補齊 `SpaceRegistry.iter_files(pattern=...)` POSIX glob 契約並補跨平台一致行為測試；(3) 修復假綠 `SignalWakeupGuard` 測試（`P1-03` 呼叫 `install()`），補齊 `P1-02`（Win32 `ensure_private_dir` 失敗分支 monkeypatch）、`P1-09`（`restore_snapshot` 失敗仍回滾 `.config.local`）、`P1-10`（`system_module` 補發 `CONTROL_RELOAD`）、`P1-18`（`--boot-file` 正常回收與 spawn 失敗清理）及 `FR-01`~`FR-03` 永久回歸測試；將 `test_runtime_daemon.py:3876` `<0.43s` 硬牆鐘斷言改為因果事件同步斷言。 | P1 | [P00:DR-03], [P00:DR-04] |
| **FR-05** | **活規格、全域文檔與遠端計畫合規收斂** | (1) 同步 `space.md`、`env.md`、`runtime.md`（修正 `--boot-file` 實作描述）與 `composition_and_bootstrap.md`（補錄 `try_fast_hot_invoke`）；(2) 補齊 `CHANGELOG.md` 遺漏之 `2026_12_04_1640` 條目、更新 `core_v2/handoff.md` 與 `core_v2/ROADMAP.md`（實際 LOC、計畫引用與誠實狀態）；(3) 修復遠端 4 份計畫合規瑕疵：還原 `2026_12_01_1238` `umbrella_overview.md` 與 `changelog.md` 原模型 `Gemini 3.1 Pro`、修正 `1738` `changelog.md` 狀態 `Completed`、整理 4 份計畫 `changelog.md` 標頭／時間序／表格、修正 `1120` 與 `1738` `P06_test_plan.md` `UX-01` 標記為 `[跳過/免測]`，並修正 `sub_05/P07` 不實 `stdin` 敘述。 | P1 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | Python 3.12+ 啟用 `-W error::SyntaxWarning` 編譯全核心模組，或透過子進程執行 `--help` 並斷言 `stderr == b""` | 全核心 `core_v2/source/core/core/**/*.py` 零 `SyntaxWarning`，`--help` 退出碼 0 且 `stderr` 完全為空。 |
| **EC-02** | 移除 Tier 1 模組 X 時，系統中另有完全無關之獨立 Tier 1 模組 Y 其 `.venv` 損毀且無離線 wheel；或顯式宣告 `venv_group: "MOD_ast"` | 移除 X 不檢驗亦不重建 Y 的環境而正常成功（僅對與 X 同共享群組且有存活兄弟模組之群組物化縮減版 `.venv`）；`MOD_ast` 遭 `manifest.py` 立即以 `CONFIG_INVALID` 拒斥。 |
| **EC-03** | `yscb.config.json` 損毀時執行 `core.module.restore`，或 `SnapshotVault.restore_snapshot` 在移開活目錄至 `.tmp_prev_*` 後崩潰且 live 目錄尚未還原 | `restore` 預檢階段即拋錯中止，0 則 `MODULE_REMOVING` 釋出、0 個本地模組遭誤卸載；孤兒清理檢查對應 live 目標不存在時保留 `.tmp_prev_*` 不誤刪。 |
| **EC-04** | POSIX 唯讀目錄內含孤立代理碼位檔名（如 `b"\xff"`）遭遞迴刪除／搬移；或擁有者穿隧檢核中另一擁有者之唯讀空間規則拋 `YscbError` | 唯讀守門明確偵測非 UTF-8 條目並拒絕放行（Fail-Closed）；擁有者穿隧規則異常保守視為受保護並拒絕穿隧。 |
| **EC-05** | 運行中 Tier 1 Worker 持有 `env_dir_<dirname>.lock` 共享鎖期間，另一行程呼叫 `ensure_env` 遇損毀標記欲驅逐目錄；或 `register_descriptors` 刪除重建槽位時與首次載入競態；或 Worker `ManagedProcessTree` 啟動拋 `OSError` / `os.fdopen` 拋錯 | `ensure_env` 持 `build_lock` 進入 `_evict_corrupt_target_dir` 時以非阻塞 `dir_lock.acquire(shared=False, blocking=False)` 探測（嚴守全局 `hash -> dir -> build` 鎖序防 AB-BA 死鎖），忙時拒絕刪毀並拋 `ErrorCode.ENV_BUILD_FAILED`；舊槽位載入提交見 `self._slots.get(mid) is not slot` 立即卸載新載入包並重試；`--boot-file` 與 `boot_fd` 於失敗後 0 殘留且 0 FD 洩漏。 |
| **EC-06** | `core_v2/` 脫離母倉於純潔淨環境執行 `Gate 0`，或呼叫 `SpaceRegistry.iter_files(pattern="src/*.py")` | `test_gate0.py` 不讀取 `../ys_codebase/` 且 100% 必跑內建 fixture；`iter_files` 嚴格遵循 `*` 不跨 `/`、`**` 跨段與大小寫敏感一致語意。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | **架構與依賴純淨** | 100% Python 3.11+ 標準庫、零 `Any`/`print`/`getattr`/`# type: ignore`、零新增靜默 `except Exception: pass`、6 域單向 DAG 與 15 階段 `unplug` 全綠、`core.surface.sdk` 維持精確 53 符號 + `sdk.advanced` 38 符號。 |
| **NFR-02** | **效能與雙模回歸** | `runtime_daemon` 短 quiesce 租約恢復穩定 $< 3.0\text{s}$（不放寬門檻）；Python 3.12 `-B` 與 `-O -B` 雙模全 9 套件（含 `surface_cli_e2e`、`runtime_daemon`、`rc_e2e`）100% 通過且 `0 ResourceWarning`、`0 SyntaxWarning`。 |
| **NFR-03** | **潔淨室與合規邊界** | `ys_codebase/source/**`、`ys_codebase/config/core/contribute.json` 與 `.vscode/settings.json` 本計畫全程零異動；所有活躍計畫（含本計畫與遠端 4 份計畫）皆通過 `plan verify`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` Python 3.12 `SyntaxWarning` 嚴格化**：Python 3.12 起非 raw 字串／docstring 內之未知跳脫（如 `\s`）會直接於 `stderr` 輸出 `SyntaxWarning`（`-W error` 下升格為 `SyntaxError`）；凡含 Windows UNC 路徑範例之 docstring 一律使用 `r"""..."""`。
- **`[!NOTE]` `F-2` 3.7s 退化已實證鎖定確切根因**：前置 `cProfile` 實證確認 `module_slot.py:1225` `_global_dunder_import` 攔截每次 `import`（含 Python 3.12 `pathlib` 內部呼叫）並兩度走訪堆疊呼叫 `is_trusted_core_filename()`，因無快取而於單次 `resume_from_quiesce` 觸發 `56,488` 次 `os.path.realpath()` 與 `828` 萬次函式呼叫（佔 95%+ 耗時）；為 `_WorkerHostGuardState.is_trusted_core_filename` 加上受界快取（並維持 `sys.modules[mod_name].__dict__ is frame.f_globals` 與核心根不變量）即可徹底根治。
- **`[!NOTE]` `Gate 0` 嚴格雙向對齊與自審紅線**：凡新增或修改 `core_v2/source/core/core/` 匯出符號皆須與對應活規格 1:1 同步，測試檔亦須符合 `Gate 0` 禁 `# type: ignore`、禁局域 `import` 與禁私自匯入內部未公開子模組規則。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[1. F-1 & F-2 (Root-Cause Remediation)]
provider.py:762 r"""...""" -> 0 SyntaxWarning on Python 3.12+
module_slot.py:_WorkerHostGuardState.is_trusted_core_filename -> bounded filename trust cache -> eliminate 56k realpath() calls -> < 1.0s

[2. P1 Remediation (N-1 / N-2 / N-3)]
OfflinePackageEngine.remove(mod_ids)
  └─ affected_groups = {removed_mf.venv_group} - {None}  # only shared groups whose membership changed
       └─ ensure_tier1_envs(surviving manifests in affected_groups, offline=True) + shared leases
manifest.py:_cfg_validate_venv_group -> group.lower().startswith("mod_") -> CONFIG_INVALID
CoreSystemModule._resolve_restore_pruned -> propagate load_host_config errors (zero spurious MODULE_REMOVING)

[3. P2 Security / Concurrency / Data Safety]
ScopedVfs._assert_subtree_not_readonly_protected + _tighten_private_moved_target -> walk_nonsymlink_dir_tree(..., skip_non_utf8=False) -> Fail-Closed
SpaceRegistry._matches_exclusive_owner -> _matches_ro_bundle_entry(..., propagate_errors=True) -> catch YscbError and return False (Fail-Closed for BOTH caller & foreign bundles)
ImmutableVenvPool._evict_corrupt_target_dir -> non-blocking env_dir_<dirname>.lock (preserves global hash -> dir -> build order, raises ENV_BUILD_FAILED if busy)
snapshot.py:_cfg_sweep_orphan_restore_temps -> skip .tmp_prev_<area>_* deletion if live <area> is absent (preserve sole copy; keep .staging_restore_* cleanup)
LocalModuleSlotRegistry._commit_loaded_artifact -> verify self._slots.get(mid) is slot and slot.artifact is None (cleanup duplicate)
HotWorkerPool._spawn_connected_worker -> guard boot_fd close before os.fdopen ownership + verify --boot-file unlink on spawn failure
sdk/client.py & bootstrap/factory.py -> replace silent except Exception: pass with explicit narrowed exceptions / diagnostics
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/packaging/installer/{provider,engine}.py` | Modify | `provider.py:762` raw docstring 消滅 `SyntaxWarning`；`engine.py:remove()` 僅驗證／物化成員變動之共置 `.venv` 群組 |
| `core_v2/source/core/core/metadata/config/{manifest,snapshot}.py` | Modify | `manifest.py` `group.lower().startswith("mod_")` 大小寫不敏感校驗；`snapshot.py` 孤兒 `.tmp_prev_*` 清理補 live 存活守衛防誤刪唯一活資料 |
| `core_v2/source/core/core/packaging/env/pool.py` | Modify | `ensure_env` 驅逐未就緒目標目錄前取排他 `env_dir_<dirname>.lock`，防止刪毀運行中 Worker 環境 |
| `core_v2/source/core/core/filesystem/{fs/atomic,vfs/scoped,vfs/provider,space/registry}.py` | Modify | 非 UTF-8 檔名唯讀守門與私有搬移 Fail-Closed；`registry.py` 擁有者穿隧規則評估異常改 Fail-Closed |
| `core_v2/source/core/core/execution/{daemon/service,runtime/module_slot,runtime/worker_pool,runtime/dispatcher}.py` | Modify | 修復 `F-2` quiesce 自動恢復／reload 3.7s 退化根因；`module_slot.py` Tier 0 ABA 重複載入防護；`worker_pool.py` spawn 失敗清理 `--boot-file` 暫存檔 |
| `core_v2/source/core/core/surface/{bootstrap/system_module,bootstrap/factory,sdk/client}.py` | Modify | `system_module.py` `restore` 讀組態失敗直接中止禁誤發 `MODULE_REMOVING`；移除 `sdk/client.py` 與 `factory.py` 新增靜默 `except Exception: pass` |
| `core_v2/sub_module_design/{filesystem/fs,filesystem/space,packaging/env,execution/runtime,surface/composition_and_bootstrap}.md` | Modify | 對齊 `walk_nonsymlink_dir_tree(..., skip_non_utf8=True)`、`iter_files` POSIX glob、`mod_` 大小寫不敏感、`--boot-file` 實作與 `try_fast_hot_invoke`（散文段）活規格 |
| `core_v2/tests/{test_gate0,test_foundation_fs,test_vfs_storage_space,test_metadata_packaging,test_runtime_daemon,test_surface_cli_e2e}.py` | Modify | 移除 `test_gate0.py` 對 `../ys_codebase/` 耦合改內建 fixture；修復 `P1-03` 假綠與 `<0.43s` 脆弱斷言；補齊 `P1-02`/`P1-09`/`P1-10`/`P1-18` 及 `FR-01`~`FR-03` 永久回歸測試 |
| `CHANGELOG.md`, `core_v2/{handoff,ROADMAP}.md`, `plans/{2026_12_01_1238_*,2026_12_04_1640_*,2026_12_05_1120_*,2026_12_05_1738_*}/*` | Modify | 補齊 `CHANGELOG.md` 1640 條目、更新 `handoff.md`/`ROADMAP.md`、修正遠端 4 計畫之模型／狀態／時間序／表格與 `UX-01` 標記 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] `remove()` 共置群組精準收斂**：僅當待移除模組中存在顯式共享 `venv_group` 且移除後該群組仍有存活兄弟模組時，才對該受影響群組之存活模組清單呼叫 `_ensure_tier1_envs(offline=True)` 與 `_hold_shared_env_leases`，獨立單模組（`mod_<id>`）與未受影響群組完全零開銷、零連坐失敗。
- **[P02:DR-02] 非 UTF-8 唯讀守門顯式異常通道**：在 `walk_nonsymlink_dir_tree` 新增選配參數或專用非跳過檢查，使 `_assert_subtree_not_readonly_protected` 與 `_tighten_private_moved_target` 遇含孤立代理碼位之目錄／檔名時立即以 `YscbError(ErrorCode.ACCESS_DENIED / CODEC_VALIDATION_FAILED)` 拒絕，嚴禁靜默跳過。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# 本計畫以既有公開簽名行為加固與錯誤契約純化為主，零破壞既有 53+38 SDK 公開導出
# core/filesystem/fs/atomic.py（同步 1:1 對齊 core_v2/sub_module_design/filesystem/fs.md）
def walk_nonsymlink_dir_tree(
    root_dir: str,
    *,
    ignored_dir_prefixes: tuple[str, ...] = (".tmp_", ".staging_", "__pycache__"),
    ignored_dir_names: frozenset[str] = frozenset(),
    skip_non_utf8: bool = True,
) -> Iterator[tuple[str, tuple[os.DirEntry[str], ...]]]: ...

# core/filesystem/space/registry.py（內部輔助函式新增 propagate_errors 參數）
def _matches_ro_bundle_entry(
    comp: _SpcCompiledSpace,
    b_snap: _SpcRegistrySnapshot,
    hp: HostPath,
    reserved_filter: Optional[Callable[[HostPath, str], bool]],
    *,
    propagate_errors: bool = False,
) -> bool: ...

# core/metadata/config/manifest.py: _cfg_validate_venv_group(raw_group) -> reject group.lower().startswith("mod_")
# core/packaging/installer/engine.py: OfflinePackageEngine.remove(...) -> only ensure/lease affected shared venv_groups
# core/packaging/env/pool.py: ImmutableVenvPool._evict_corrupt_target_dir(...) -> non-blocking exclusive env_dir_<dirname>.lock
# core/surface/bootstrap/system_module.py: _resolve_restore_pruned(...) -> propagate YscbError/OSError/ValueError
# core/execution/runtime/module_slot.py: _commit_loaded_artifact(...) -> guard slot identity & artifact is None (ABA)
# core/execution/runtime/module_slot.py: _WorkerHostGuardState.is_trusted_core_filename(...) -> bounded trust cache
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - `manifest.py` 對 `MOD_*` 顯式群組拋 `YscbError(ErrorCode.CONFIG_INVALID)`；
  - `system_module.py` `restore` 讀組態失敗原樣拋出 `YscbError`（不觸發 `MODULE_REMOVING`）；
  - `scoped.py` 唯讀守門遇非 UTF-8 唯讀條目拋 `YscbError(ErrorCode.READONLY_VIOLATION)`（或無法安全判讀／`vfs/provider.py` 私有搬移遇非 UTF-8 拋 `YscbError(ErrorCode.ACCESS_DENIED)`）；
  - `pool.py` `_evict_corrupt_target_dir` 非阻塞無法取得排他 `env_dir_<dirname>.lock` 時拋 `YscbError(ErrorCode.ENV_BUILD_FAILED)`（絕不強刪運行中目錄且不阻塞反轉鎖序）。
- **階段決策紀錄**：`[P03:DR-01]` 嚴格透過公開 Facade `core.filesystem.fs.walk_nonsymlink_dir_tree(..., skip_non_utf8=False)` 暴露非跳過模式並 1:1 同步 `core_v2/sub_module_design/filesystem/fs.md`（嚴禁跨 Facade 匯入私有 `_walk_nonsymlink_dir_tree_impl`）；`P1-02` Win32 測試須嚴守 `test_gate0.py` 黑盒測試守門（不匯入私有子模組，透過公開 API 與標準庫 mock 驗證）。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 與 `[P00:DR-01]` ~ `[P00:DR-05]` 100% 映射覆蓋，無遺漏且嚴守潔淨室排除邊界。
- [x] **邊界防護**：EC-01 ~ EC-06 涵蓋 Python 3.12 `SyntaxWarning`、`remove` 無關模組隔離、`restore` 損毀組態零誤發事件、非 UTF-8 唯讀攔截、`.tmp_prev_*` 唯一副本保護與 Tier 0 ABA 防護。
- [x] **依賴純淨**：嚴守 6 域單向 DAG、零 `Any`/`print`/`getattr`/`# type: ignore` 與 53+38 SDK 鎖定。
- **靈魂拷問與防護解法**：
  1. *`F-2` 3.7s 退化如何確證修復不損害安全不變量？* -> `cProfile` 已實證 95%+ 耗時來自 `is_trusted_core_filename()` 每次呼叫 `os.path.realpath()`；改為有界快取（上限 4096、綁定 `_TRUSTED_CORE_ROOT`）且前置 `sys.modules[mod_name].__dict__ is frame.f_globals` 不變量維持不變，安全語意 100% 等價。
  2. *`ensure_env` 取得排他 `env_dir_<dirname>.lock` 會不會與 `build_lock` 或 `EnvGarbageCollector` 產生 AB-BA 死鎖？* -> 全倉既有鎖序嚴格為 `hash_lock -> dir_lock -> build_lock`（`pool.py:3,734,891` 與 `gc.py:3`）；因 `ensure_env` 呼叫 `_evict_corrupt_target_dir` 時已持有 `build_lock`，故強制採用**非阻塞** `dir_lock.acquire(shared=False, blocking=False)`（忙即拋 `ENV_BUILD_FAILED` 絕不阻塞等待），100% 杜絕 AB-BA 死鎖且不影響就緒環境復用。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格 (Meso)** | `core_v2/sub_module_design/{filesystem/fs,filesystem/space,packaging/env,execution/runtime,surface/composition_and_bootstrap}.md` | Modify | 對齊 `walk_nonsymlink_dir_tree`、`iter_files`、`mod_` 大小寫不敏感、`--boot-file` 與 `try_fast_hot_invoke`（散文段） |
| **交接與路線圖** | `core_v2/{handoff,ROADMAP}.md` | Modify | 刷新實際 LOC、日期、計畫引用並移除過時描述 |
| **1.x 知識庫** | `docs/<Category>/*.md` | N/A | 嚴守潔淨室邊界零異動 |
| **微觀註解** | 受異動 `core_v2/source/core/core/**/*.py` | Modify | 維持乾淨正確 Docstring（含 raw docstring 防跳脫警告） |
| **發布日誌與歷史計畫** | `CHANGELOG.md` 與遠端 4 份計畫檔 | Modify | 補齊 `1640` 條目、修正模型／狀態／時間序／`UX-01`；本計畫結案條目於 P07 追加 |

- **決策定稿**：**[P04:DR-01]** 寫完本檔即派發盲眼 `Pre-Code Analyze Gate`（`research` subagent）核對 `[P00:DR-01]`~`[P00:DR-05]` 與憲法紅線；通過後依「`F-2` 根因剖析 -> 產品修復（Domain 1-6）-> 測試與 Gate 0 純化 -> 文檔與遠端計畫清理 -> 雙模全 9 套件實機驗證 -> Pre-UX 盲眼靜態審查」依序推進。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01（`F-1` + `F-2` 根因剖析與修復）**：修正 `provider.py:762` raw docstring 消滅 Python 3.12 `SyntaxWarning`；精細剖析 `runtime_daemon` `quiesce_resume` 與 `reload_all` 耗時 ~3.74s 之確切根因並執行結構性修復，驗證 `runtime_daemon` 短租約恢復穩定通過且不放寬 3.0s 門檻
- [x] **TASK-02（`N-1`, `N-2`, `N-3` 新 P1 修復）**：收斂 `OfflinePackageEngine.remove()` 僅針對受影響共享 `venv_group` 物化環境；修補 `manifest.py` `group.lower().startswith("mod_")`；修補 `system_module.py` `_resolve_restore_pruned` 讀組態失敗 Fail-Closed 不誤發 `MODULE_REMOVING`
- [x] **TASK-03（關鍵 P2 安全／資料／並發與靜默吞錯修復）**：修補非 UTF-8 檔名唯讀守門與私有搬移（`scoped.py`/`provider.py`/`atomic.py`）、`registry.py` 擁有者穿隧 Fail-Closed、`pool.py` `ensure_env` 排他 `env_dir` 鎖序對齊、`snapshot.py` `.tmp_prev_*` 唯一活資料保護、`module_slot.py` Tier 0 ABA 重複載入防護、`worker_pool.py` spawn 失敗清理 `--boot-file`、清除 `sdk/client.py`（6 處）與 `factory.py:3493` 靜默 `except Exception: pass`
- [x] **TASK-04（潔淨室 `test_gate0.py` 純化 + 假綠／缺口永久回歸測試）**：徹底移除 `test_gate0.py` 對 `../ys_codebase/` 耦合改內建 fixture；修復 `P1-03` 假綠 `SignalWakeupGuard` 測試與 `test_runtime_daemon.py:3876` 脆弱牆鐘斷言；補齊 `P1-02`/`P1-09`/`P1-10`/`P1-18` 與 `FR-01`~`FR-03` 及 `iter_files` 全量永久回歸測試
- [x] **TASK-DOC（活規格對齊與全域／遠端計畫合規清理）**：同步 `fs.md`/`space.md`/`env.md`/`runtime.md`/`composition_and_bootstrap.md`；補齊 `CHANGELOG.md` 1640 條目、更新 `handoff.md`/`ROADMAP.md`；修正遠端 4 份計畫之模型紀錄、狀態、時間序、表格與 `UX-01` 標記

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | 新增非 UTF-8 測試時同步發現 `atomic.py:1204` (`safe_realpath`) 與 `scoped.py:1258,1278` (`HostPath`) 遇孤立代理碼位會拋未捕獲 `UnicodeEncodeError`/`ValueError` | 已原地根治改為 `os.path.realpath` 條件分支與 `YscbError(ErrorCode.ACCESS_DENIED)` 並納入永久測試 |
| TASK-DOC | Minor | 遠端 4 支歷史 `changelog.md`（`1238`/`1640`/`1120`/`1738`）受 `agents-workflow/readonly` (`0o444`) 唯讀鎖保護，解鎖屬 `[GATED]` `core file-lock unlock` 紅線指令，未獲開發者顯式授權前嚴禁擅自解鎖或以 `chmod` 繞過 | 已於 P06 Checkpoint 獲開發者裁定方案 A 顯式授權，透過 `core file-lock unlock` 完成 4 支 `changelog.md` 還原模型／補齊 v1.1 表頭／對齊時區與 `Completed` 狀態，並以 `core file-lock sync` 重鎖且 4 計畫全數通過 `plan verify` |
| UX-01 | Minor | Windows 11 實機執行 `Gate 0` 捕獲 `core/surface/cli/approval.py:290` 直接引用 POSIX 專屬 `termios.error`，在無 `termios` 模組之 Windows 環境遭 `_assert_valid_except_handlers` 判定 `Non-BaseException`；接續實機 `foundation_fs` 捕獲遠端原測試 `test_foundation_fs.py:2594` 對大小寫不敏感 NTFS 執行 `os.link(HostCfg.JSON, hostcfg.json)` 引發 `WinError 183`；隨後依開發者指示以 `/blind-subagent` 執行 3 路跨平台平行盲審，檢出 9 項生產與 5 類測試跨平台實質疏漏；Windows 11 前 7 套件（含 `surface_cli_e2e`、`unplug` 15 階段）一次全綠後於 `runtime_daemon:2079` 暴露 `dispatcher._resolve_slow_threshold_ms` 忽略 `FlightLogRouter.config.slow_threshold_ms`（5000ms 退回預設 1000ms）之真實缺陷 | 完成全部 14 項跨平台手術級修復與 `FlightLogRouter.config` 屬性（同步 `foundation.md`）+ `dispatcher._resolve_slow_threshold_ms`/`_build_worker_flight_log_config` 尊重 `router.config` 修復；Linux `-O -B` 全 9 套件複驗全綠；`yscb.py:2385` 鎖檔原地同步回退留待結案後確認是否登記 TODO |
