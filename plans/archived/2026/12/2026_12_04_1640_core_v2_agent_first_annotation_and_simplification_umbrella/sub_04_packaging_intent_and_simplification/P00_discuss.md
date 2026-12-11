# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Wave 4 (L3 `packaging` 14 檔) 四層繁中意圖標註與確定性內部收斂 (sub_04)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依主計畫拓樸順序推進 Wave 4 (L3 `packaging` 14 檔)：`env/*` 與 `installer/*` 全數檔案之 Agent-First 四層繁體中文無歧義標註，並依「後續皆直接收斂確定性，非確定性皆先以保留門面收斂內部，先把所有模塊都跑一遍」之全域指令直接完成確定性內部收斂與子計畫結案。
- **核心目標**：
  1. **Step 1（已完成）**：完成 `core_v2/source/core/core/packaging/` 旗下 14 個 `.py` 檔案（`14` 份模組級 Docstring + `344` 個類別／函式／方法符號 = **`358` 個符號 100% 覆蓋**，Step 1 標註行數 `10,136 -> 10,475` LOC）之四層繁體中文無歧義意圖標註，經 `strip_docstrings` AST 比對驗證 **100% 執行語意等價**，且 `Gate 0` 禁用詞彙正則 **0 命中**。
  2. **Step 2 & Step 3（已完成）**：在不變動公開 `__all__` 與活規格 `env.md`、`installer.md` 前提下，直接執行 `PKG-01`～`PKG-06` 確定性內部瘦身（`10,475 -> 10,402` LOC），並完整盤點 `PKG-C01`～`PKG-C04` 契約級候選供全模組跑完後由開發者統一審閱。
- **既有組件復用與查重 (Reuse Discovery)**：對齊 `sub_module_design/packaging/{env,installer}.md`、`tests/test_gate0.py` 單向 DAG 與公開方法 1:1 對等性規則。
- **邊界排除 (Explicitly Excluded)**：保留所有公開 API 門面與活規格不變；嚴禁觸碰跨進程鎖順序、SSRF 重導向收緊與 Zip Bomb 防護紅線。
- **架構影響範圍**：`core_v2/source/core/core/packaging/{__init__.py, env/*, installer/*}` 共 14 檔。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] Step 1 四層繁體中文無歧義標註驗收結果**：
  - 涵蓋 `__init__.py`、`env/{__init__,gc,pool,probe,spec}.py`、`installer/{__init__,deployer,engine,mirror,models,provider,solver,update_checker}.py` 共 14 檔，100% 通過 AST `strip_docstrings` 等價性與 `Gate 0` 靜態審查。
- **[P00:DR-02] Step 2/3 確定性內部收斂與契約級候選分流**：

### A. `【內部瘦身】` 已執行項目（`PKG-01`～`PKG-06`：100% 保留公開 API 與 `env.md` / `installer.md` 活規格）

| 編號 | 檔案與位置 | 目標符號 | 冗餘根因與收斂實作 |
| :--- | :--- | :--- | :--- |
| `PKG-01` | `installer/models.py` | `_freeze_dependency_map` / `_freeze_version_map` / `_freeze_env_spec_map` | 三組 `Mapping[ModuleId, T]` 迴圈驗證與 `MappingProxyType` 封裝完全重複；收斂為單一泛型輔助 `_freeze_typed_module_map`（採 `TypeVar` 維持零 `Any`）。 |
| `PKG-02` | `installer/models.py` | `_iterative_rmtree_once` | 根節點與目錄掃描分支對 symlink / 非目錄重解析點重複拆分相同呼叫；合併為單一無穿透分支。 |
| `PKG-03` | `installer/engine.py` | `_extract_tx_temp_pid` / `_extract_root_tx_stage_pid` | 兩支暫存目錄 PID 萃取函式邏輯重複（僅前綴組與最少分段數不同）；整併為單一參數化 `_extract_prefixed_temp_pid`。 |
| `PKG-04` | `installer/provider.py` | `_get_ssrf_special_networks` / `_get_shared_default_ssl_ctx` | 1 行無狀態轉發包裝器；直接存取 `_SSRF_SPECIAL_NETWORKS` 常數與 `_SharedSslContextHolder.get()`。 |
| `PKG-05` | `installer/solver.py` | `_derive_yscb_root_from_mirror` | 1 行屬性直讀包裝器（`return mirror.yscb_root`）；於呼叫點直接取 `mirror.yscb_root`。 |
| `PKG-06` | `installer/update_checker.py` | `UpdateChecker._read_state_doc` / `_encode_candidates_json` | 單一呼叫點 1 行私有轉發方法內聯，並將候選編碼迴圈精簡為串列推導式，同步清理無用 `JsonObject` 匯入。 |

### B. `【契約級調整】` 保留門面待開發者拍板項目（`PKG-C01`～`PKG-C04`）

| 編號 | 檔案與目標符號 | 跨領域引用統計 | 現況說明與後續門面整併建議 |
| :--- | :--- | :---: | :--- |
| `PKG-C01` | `env/pool.py`、`env/spec.py`：`env_resolve_venv_root`、`env_extract_dirname_tail_hash`、`env_try_acquire_gc_locks_nonblocking`、`acquire_env_shared_lease`、`env_repair_under_lock`、`env_validate_group_name`、`env_compute_spec_from_deps`、`env_resolve_manifest_specs` | `ext=0` | 僅供 `packaging.env` 同子套件跨檔協作或 `packaging.installer` 內部使用，外部領域皆透過 `ImmutableVenvPool` / `EnvHealthProbe` / `EnvGarbageCollector` 操作；後續可評估收斂 `env.md` 公開匯出表面。 |
| `PKG-C02` | `installer/{deployer,models,provider,solver}.py`：`ins_*` 跨檔輔助與 `InsResolvedBuildZip` | `ext=0` | 屬 `installer` 子套件內跨模組協作函式（非 `installer/__init__.py` 主門面契約），外部零直接引用；已保留現狀，後續可評估降為套件內部私有協定。 |
| `PKG-C03` | `installer/{deployer,mirror,solver,engine}.py`：`AtomicPackageDeployer`、`MirrorStore`、`DependencySolver`、`MigrationRollbackHandle` | `ext=0`（除組裝注入外） | 下游僅透過 `WorkspaceKernel.package_engine` (`OfflinePackageEngine`) 與遷移範圍間接使用；建議保留型別供測試與組裝，或於 `installer.md` 標註為組裝級內部元件。 |
| `PKG-C04` | `installer/provider.py` vs `core_v2/yscb.py`：防 SSRF 釘選連線與安全重導向處理器 | 雙處平行實作 | `yscb.py` 因零第三方與零微內核依賴冷啟動限制須獨立內建 stdlib 防 SSRF Opener；後續若固定統一安全常數表可建立測試期雙邊規則同構校驗防止漂移。 |

### C. `【必留保命】` 關鍵安全與並發防線（嚴禁誤刪）
- **三層環境鎖順序**：`ImmutableVenvPool` 與 `EnvGarbageCollector` 嚴守 `雜湊鎖 -> 目錄租約鎖 -> 建置鎖` 取鎖順序與 `fresh_sig` 雙重驗簽，防止並發建置與 GC 發生死鎖或 TOCTOU 誤刪。
- **交易鎖與工作區守衛回滾**：`OfflinePackageEngine` 嚴守 `_op_lock -> installer.lock -> 排序環境共享租約` 順序，並搭配 `_InsTxWorkspaceGuard` 與 `_InsMirrorTxJournal` 保證中途失敗完整回滾。
- **SSRF 單向等級收緊與 DNS Pinning**：`provider.py` 與 `_SharedSslContextHolder`（`Gate 0` 不可變類別屬性守門）防止重導向降級至內網或雲端 Metadata IP。
- **Zip 雙重核驗與 Windows 鎖檔就地同步**：`ins_open_verified_zip_stream` 以 `O_NOFOLLOW` + `fstat` 防調包，且 `AtomicPackageDeployer` 在 Windows 句柄鎖定目錄時自動降級為備份就地原子同步。

## 3. 開放議題與確認紀錄

- 依使用者全域授權指令（確定性直接收斂、非確定性保留公開門面並記錄候選），本子計畫所有執行決策均已確認完畢，狀態標記為 `Confirmed`。
