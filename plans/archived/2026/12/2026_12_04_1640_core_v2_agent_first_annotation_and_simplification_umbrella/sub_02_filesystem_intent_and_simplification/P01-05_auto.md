# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Wave 2 (L1 `filesystem` 21 檔) 四層繁中意圖標註與內部防禦收斂 (sub_02)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `core.filesystem` 全 21 檔 100% 四層繁中無歧義標註 | 完整覆蓋模組頂層、類別與非 `@overload` 函式／方法（收斂後共 `641` 個符號）之繁中契約標註與防坑 `# Why:` 註解，零觸發 `Gate 0` 禁用詞彙。 | P0 | [P00:DR-01] |
| **FR-02** | `FS-01`～`FS-16` 內部冗餘防禦與重複掃描收斂 | 拔除 1 行轉發殼、共用嚴格退避刪除輔助、將 `watcher` 內層 `prev_by_raw` 提至外層、`VfsEchoGuard` 佇列頭均攤 `O(1)` 過期清理、`ReadonlyPolicy` 與 `BlobVault` 重複 `lstat`/`has_symlink_raw_path` 去重、依賴 `SemanticUri` 不變量精簡 `provider`／`scoped` 熱路徑、合併 `move` 子樹預檢與回音收集、收斂 `database` 交易前置與 `hasher`／`scanner`／`registry` 重複條件樹。 | P0 | [P00:DR-02] |
| **FR-03** | `FS-C01` 與 `FS-C02` 公開 API 完整保留與內部實作收斂 | 100% 維持四個子套件公開 `__all__` 與 `sub_module_design/filesystem/{fs,vfs,storage,space}.md` 簽章不變；統一 `SpaceRegistry.build_stateless_readonly_matcher` 與 `build_stateless_readonly_owner_matcher` 之內部參數純型別驗證（`_validate_stateless_ro_args`）與單包匹配核心（`_matches_ro_bundle_entry`）。 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `KernelVfs.write_text_through_readonly` 在 `vfs.md` 列為自有方法 | 保留該方法簽章並以 1 行 `super().write_text_through_readonly(...)` 委派父類動態分派，兼顧零重複編碼與 `Gate 0` 自有方法 1:1 對齊。 |
| **EC-02** | `ReadonlyPolicy.authorized_write_tunnel` 外部寫入區塊執行期間檔案遭替換為 Symlink | 進入前合併單趟檢查，但 `finally` 重上鎖前嚴格保留二次 `has_symlink_raw_path` 重驗以阻斷 TOCTOU 置換。 |

### 1.3 非功能需求 (Non-Functional Requirements)

- **NFR-01**：100% 通過雙模（`-B` 與 `-O -B`）全量 9 大測試套件，嚴守 `0 ResourceWarning` 與 1:1 Living Spec AST 對齊。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- 嚴守 `Gate 0` `_assert_no_cross_collaborator_private_calls` 與 `_assert_class_full_parity`，保留模組內 `_*Internals`（`WeakKeyDictionary`）橋接器與 `_StgSnapshotReader`／`_StgWriteTransaction` 私有租約綁定子類。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

- L1 `core.filesystem`（`fs -> vfs -> storage -> space`）在入口處完成 `HostPath`、`SemanticUri` 與無連結收納驗證，內部各協作方法直接複用已驗證狀態與單趟目錄樹掃描結果，避免同一路徑在同一持鎖區間重複執行多趟祖先鏈 `lstat`。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 異動類型 | 變更摘要 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/filesystem/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/filesystem/fs/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/filesystem/fs/atomic.py` | Modify | 四層繁中標註與 `FS-01` 別名轉發殼拔除／嚴格退避刪除輔助收斂 |
| `core_v2/source/core/core/filesystem/fs/lock.py` | Modify | 四層繁中標註與跨行程鎖升降級 `# Why:` 防坑註解 |
| `core_v2/source/core/core/filesystem/fs/watcher.py` | Modify | 四層繁中標註與 `FS-02` `prev_by_raw` 外提收斂 |
| `core_v2/source/core/core/filesystem/vfs/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/filesystem/vfs/capabilities.py` | Modify | 四層繁中無歧義標註 |
| `core_v2/source/core/core/filesystem/vfs/echo.py` | Modify | 四層繁中標註與 `FS-03` `OrderedDict` 佇列頭均攤 `O(1)` 過期淘汰 |
| `core_v2/source/core/core/filesystem/vfs/mount.py` | Modify | 四層繁中無歧義標註 |
| `core_v2/source/core/core/filesystem/vfs/provider.py` | Modify | 四層繁中標註與 `FS-05`、`FS-06` URI 區段重驗與重複末端檢查收斂 |
| `core_v2/source/core/core/filesystem/vfs/readonly.py` | Modify | 四層繁中標註與 `FS-04` 同鎖內重複 `lstat`/`has_symlink_raw_path` 收斂 |
| `core_v2/source/core/core/filesystem/vfs/scoped.py` | Modify | 四層繁中標註與 `FS-07`、`FS-08`、`FS-09` 控制面遮蔽單一真相來源與單趟 `move` 預檢 |
| `core_v2/source/core/core/filesystem/storage/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/filesystem/storage/blob_vault.py` | Modify | 四層繁中標註與 `FS-10` 移除重複全祖先鏈 `has_symlink_raw_path` |
| `core_v2/source/core/core/filesystem/storage/database.py` | Modify | 四層繁中標註與 `FS-11` 讀寫交易 SQL 驗證前置收斂 |
| `core_v2/source/core/core/filesystem/space/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/filesystem/space/gitignore.py` | Modify | 四層繁中標註與 `FS-16` 改直呼 `spc_capture_registry_view` |
| `core_v2/source/core/core/filesystem/space/hasher.py` | Modify | 四層繁中標註與 `FS-12` 無連結讀取及事後複驗共用封裝 |
| `core_v2/source/core/core/filesystem/space/registry.py` | Modify | 四層繁中標註與 `FS-14`～`FS-16`、`FS-C02` 內部收斂 |
| `core_v2/source/core/core/filesystem/space/rules.py` | Modify | 四層繁中無歧義標註 |
| `core_v2/source/core/core/filesystem/space/scanner.py` | Modify | 四層繁中標註與 `FS-13` 水位讀取、游標資格判定與清理 SQL 收斂 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[ADR-01] 100% 保留公開契約並於內部收斂重複 I/O 與判定樹**：遵照開發者拍板保留全部公開型別別名、回傳結構與雙無狀態唯讀匹配靜態方法簽章，僅於模組內部提煉單一真相輔助函式與單趟掃描，確保下游零破壞。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# 公開 API 100% 維持不變；新增內部收斂核心輔助簽名代表：
def _is_covering_mount_control_blocked(
    m_scheme: str,
    m_uri: SemanticUri,
    covering: tuple[tuple[str, SemanticUri], ...],
    co_deepest_schemes: frozenset[str],
    *,
    exempt_host: bool,
    exempt_yscb: bool,
    root_len_by_scheme: dict[str, int],
) -> bool: ...

def _is_cursor_ack_eligible(
    *,
    snap_gen: int,
    snap_cfg: str,
    snap_merkle: str,
    floor_gen: int,
    cur_row: Optional[Sequence[object]],
    batch: SpaceDiffBatch,
) -> bool: ...
```

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：`FS-01`～`FS-16` 與 `FS-C01`/`FS-C02`（保留公開 API 並做內部收斂）100% 落實
- [x] **邊界防護**：保留 Win32 Reparse/SDDL、`.upg -> .xchg -> 主鎖` 閘門、SQLite `set_authorizer`/`SAVEPOINT`、`20ms` Racy-Clean 與 `_*Internals` 橋接器
- [x] **依賴純淨**：100% 通過 `test_gate0.py` DAG 與四份 `filesystem/*.md` 對齊檢查

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- 本波次保留全部公開簽章不變，`sub_module_design/filesystem/{fs,vfs,storage,space}.md` 四份活規格無需變更且已通過 1:1 AST 對齊驗證。

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：完成 `core.filesystem` 全 21 檔四層繁中無歧義標註（100% 符號覆蓋與 AST 等價驗證）
- [x] **TASK-02**：完成 `FS-01`～`FS-16` 與 `FS-C02` 內部收斂實作及回歸驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

- 無偏差。`FS-07` 因 `vfs.md` 明列 `KernelVfs.write_text_through_readonly` 為自有方法，改以 1 行 `super().write_text_through_readonly(...)` 委派；`FS-11` 保留 `_StgSnapshotReader` 與 `_StgWriteTransaction` 私有租約綁定子類以遵守 `Gate 0` 跨協作者私有存取禁令。
