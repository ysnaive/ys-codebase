# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-30  
> **上游討論**：[../R01_code-audit.md](../R01_code-audit.md)、[../batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `foundation`/`filesystem`/`metadata`/`packaging` 實質缺陷修復 | 修復 `space/registry.py:2591` 直開 SQLite（改走 `storage/database.py` `query_only=ON` 與 symlink 保護）、`packaging/env/pool.py:418` `exc.detail.code`、`metadata/config/snapshot.py` `KeyboardInterrupt`/`SystemExit` 透傳、`metadata/config/matrix.py` `not` 循環不再靜默放行，以及 `proc`/`lock`/`codec`/`locale_chain`/`aggregator`/`validator`/`installer` 核准之 P1 缺陷。 | R01 §2.3 | P0 |
| **FR-02** | `execution` 鎖序、併發與資源洩漏修復 | 修復 `spawn_probe.py` `DN-07` 獨占探鎖、`coordinator.py` `try...finally` 放鎖晉升、`gates.py` `op_lock -> reentry_lock` 鎖序、`turn_session`/`worker_pool` 拆卸異常隔離、`contracts.py` `run_process` 正常結束不截短管線 join、`worker_pool`/`daemon/service` 回呼與停機分層保護及 `_watchers` 加鎖、以及 `Callable`/`Protocol` 與 `daemon_wire`/`services`/`dispatcher` P1。 | R01 §2.3 | P0 |
| **FR-03** | `surface` 跨倉安全邊界、資源回滾與跨版本修復 | `compile_contracts` 與 `doctor` 強制攔截 `cross_ws`；4 處 `CORE_MODULE_ID` 補 `not cross_ws`；修復 `system_access.py:551` 跨倉 `batch.deleted` 誤殺；修 `factory.py` `YSCB_FORCE_DAEMON` 與初始化回滾洩漏、`lazy_sessions.py` 鎖外建核與 `_retired` 回收、`space_sync.py` 唯讀原子交換與拆卸隔離、`system_pkg_ops.py` 遷移回滾隔離與清 `env_verify_stamp.json`、`entrypoint.py` `flight_router` 保護順序，及 `declarative`/`index_compiler`/`progress`/`fast_session` P1。 | R01 §2.3 | P0 |
| **FR-04** | `core` 19 組 `D2` 死碼與 DR-03 三組 Mode A 公開別名收斂 | 依 DR-03 收斂 `DaemonRunState -> ContainerState`、`SpaceRegistry.iter_raw_files -> iter_files(..., include_hashes=False)`、`DeepInfiller -> infill_json_object`（同步更新全部呼叫端、測試與 `docs/core/`）；清理其餘 16 組雙檢 `D2` 死碼／轉發殼／死參數。 | DR-03, R01 §2.7 | P1 |
| **EC-01** | 異常與跨倉邊界驗證 | 新增對應回歸測試覆蓋 `pool.py:418`、`matrix.py` `not` 循環、`snapshot.py` 中斷透傳、`compile_contracts`/`doctor` `cross_ws` 攔截、`system_access` `batch.deleted` 與 `run_process` 完整管線讀取。 | R01 §2.3 | P0 |
| **NFR-01** | 六域單向 DAG 與門面不變量 | 零違反六域單向 DAG、PEP 562 `_LAZY_EXPORTS == sorted(__all__)` 100% 一致、`dev check --all --strict` 0 fails/0 warns、`dev test core -j 2` 100% 通過、`kdb docs check` 0 errors/0 warns。 | R01 §2.3 | P0 |

- **既有踩坑與限制備忘**：本子計畫**不執行 13 檔 `S6` 巨石拆檔**（歸屬 `sub_03`），專注清空所有 `core` 實質缺陷與 `D2`/DR-03 收斂，降低單次改動風險面。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：嚴守 `foundation -> filesystem -> metadata -> packaging -> execution -> surface` 單向 DAG；將 `core.compile_contracts` 與 `core.doctor` 之跨倉拒絕下沉至執行期入口並對齊 `_READONLY_CORE_RPC_TASKS` 語意；`DeepInfiller` 收斂為純函式 `infill_json_object` 保持零狀態。
- **測試策略歸類**：Bug 修正 ＋ Mode A 收斂 → 擴充並同步更新 `yscb/source/core/tests/{test_foundation_fs,test_vfs_storage_space,test_metadata_packaging,test_surface_sdk,test_unplug,test_core_architecture,_cli_e2e_suite,_runtime_daemon_suite,_rc_e2e_suite}.py`。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/{foundation,filesystem,metadata,packaging}/**/*.py` | Modify | 修復 SQLite/pool/snapshot/matrix/proc/lock/codec/locale/aggregator/installer 缺陷與 DR-03/`D2` 清理 |
| `yscb/source/core/core/execution/**/*.py` | Modify | 修復 `DN-07`/鎖序/拆卸隔離/管線截斷/停機保護/跨版本反射與 `DaemonRunState`/`D2` 清理 |
| `yscb/source/core/core/surface/**/*.py` | Modify | 修復跨倉權限/`compile_contracts`/`doctor`/回滾洩漏/唯讀競態/句柄順序與 `D2` 清理 |
| `yscb/source/core/tests/**/*.py` & `docs/core/*.md` | Modify | 同步 Mode A 呼叫端、補齊 `P0` 回歸用例並同步 `docs/core/{execution,filesystem,metadata,packaging,reference}.md` |

- **ADR-01**：先於 `sub_02` 徹底收斂所有行為缺陷與 `D2`/DR-03 介面，再於 `sub_03` 專心執行 13 檔 `S6` 純結構拆檔與 `core/tests` 1:1 解構，避免「改行為」與「大搬移」混雜難追因。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
# core.metadata.config.infill (re-exported via core.metadata.config)
def infill_json_object(target: JsonValue, template: JsonValue) -> JsonValue: ...

# core.packaging.env.pool.ImmutableVenvPool / installer.provider.ProviderClient
@property
def venv_root(self) -> Path: ...
@property
def is_offline(self) -> bool: ...
@property
def default_provider(self) -> str: ...
```

- **錯誤與例外契約**：`core.compile_contracts` 與 `core.doctor` 遇跨倉請求回傳標準 `ErrorCode.ACCESS_DENIED`；`snapshot.py` 必原樣透傳 `KeyboardInterrupt`/`SystemExit`；`fs/lock.py` 僅於鎖競爭回傳 `False`，致命 `OSError` 必上拋。
- **Bottom-Up 實作順序**：(1) 並行修復 `foundation+filesystem+metadata+packaging`、`execution`、`surface` → (2) 同步 `core/tests` 與 `docs/core/` → (3) 全量驗證與 `@build` 熱部署。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：移除 `DaemonRunState`、`iter_raw_files`、`DeepInfiller` 若遺漏任何 `docs/` 引用將觸發 `kdb docs check` D4 錯誤；故由 `sub02-verifier` 強制執行 `kdb docs check` 與全倉 `ast grep` 零殘留驗證。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/{execution,filesystem,metadata,packaging,reference}.md` | Modify | 同步 `ContainerState`、`iter_files(..., include_hashes=False)`、`infill_json_object` 與跨倉安全邊界說明 |
| **微觀 (Docstrings)** | 異動之 `core` 生產碼 | Modify | 更新修改點 Docstring（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：修復 `core/{foundation,filesystem,metadata,packaging}` 全部核准 P0/P1 與 `D2`/DR-03 收斂
- [x] **TASK-02**：修復 `core/execution` 全部核准 P0/P1 與 `D2`/DR-03 收斂
- [x] **TASK-03**：修復 `core/surface` 全部核准 P0/P1 與 `D2`/DR-03 收斂，並同步更新 `core/tests/` 與補齊 P0 回歸測試
- [x] **TASK-DOC**：同步更新 `docs/core/` 與 Docstrings，全量驗證 `dev check --all --strict`、`dev test core -j 2`、`kdb docs check`、`doctor`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | 唯讀 SQLite 開啟輔助收斂為 `ModuleDatabase.open_readonly_connection(...)` 靜態方法，滿足 `test_core_cross_package_public_exports` | 已同步驗證 |
| TASK-02 | Minor | `context_vars.py` 移出 `_ActiveServicesEntry` 但保留頂層 `import core.execution.runtime as _rt` 供 `get_type_hints()` 解析；`module_slot.py` 以 `raw_obj.__dict__.get("_is_protocol") is True` 守 AST 規範；`_READONLY_CORE_RPC_TASKS` 移出 `core.compile_contracts`、保留已加跨倉攔截之 `core.doctor` | 已同步驗證 |
| TASK-03 | Minor | `cli_load_index_for_argv` 收斂為 `WorkspaceTasksIndexCache.load_for_argv(self, argv)` 實例方法 | 已同步更新呼叫端與測試 |
