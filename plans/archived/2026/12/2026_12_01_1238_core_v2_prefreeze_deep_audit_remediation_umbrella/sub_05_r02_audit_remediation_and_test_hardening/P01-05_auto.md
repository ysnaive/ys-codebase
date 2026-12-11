# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：R02 獨立覆核缺陷清零、漏實作規格補齊與全領域回歸測試加固 (sub_05)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | P0 致命缺陷全量根除 (`R02-P0-01`～`04`) | 修復 `declarative.py` `close_all_lifo()`、`deployer.py` 備份前置防誤刪與執行位保留、`engine.py` `private_parent` 防鎖死 `yscb_root`、以及 `caller_mode.py` 本機 Agent 防偽造 `CI_PIPELINE`。 | P0 | [P00:DR-01] |
| **FR-02** | P1 核心安全、快取一致性與 `TODO-34` 熱轉發打通 (`R02-P1-01`～`11`) | 真正打通 `try_fast_hot_invoke`（零 `WorkspaceKernel.__init__`、支援 `host_dir != yscb_root` 與 `profiler_tree`）；完成 Win32 DACL Fail-Closed、`SignalWakeupGuard` `SIGTERM` 與執行緒回收、`redact_cli_args`、`sync_tree_from_manifest`、`surface_helpers`、`aggregator`、`services` Racy-Clean、`engine` 獨立回滾與共享租約、`CONTROL_RESUME` `reloaded` 及跨進程 `ResourceWarning`/UTF-8 守門。 | P0 | [P00:DR-02] |
| **FR-03** | 五項漏實作規格與 P2 邊界／活規格／文檔收斂 | 實作 `approval.py` 錯配即焚、`parser.py` 長旗標保護、`worker_pool`/`worker_entry` `stdin` 引導、`module_slot` 非持鎖 Hook 與跨模組匯入阻斷；消除 `contracts.py` 全域快取洩漏，修補 `matrix.py`、`entrypoint.py`、`system_module.py`、`primitives.py`、`rules.py`、`provider.py`、`blob_vault.py`、`snapshot.py`、`pool.py`、`registry.py`、`test_gate0.py`、`test_unplug.py` 與治理文檔。 | P1 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `_backup_existing_files` 遇符號連結或超限檔案拋出 `YscbError` | 於進入目標目錄寫入 `try` 區塊前即失敗退出並僅清理 `.old_backup_*`，原活體模組檔案與目錄 100% 完整保留。 |
| **EC-02** | 非主執行緒呼叫 `SignalWakeupGuard.close()` 後進程收到 `SIGTERM` | 主執行緒訊號處理器偵測無活躍 Guard 時原地還原原始 `SIG_DFL` 並呼叫 `signal.raise_signal(sig_num)` 正常終止進程。 |
| **EC-03** | 單次 `--approve` 權杖遭遇 CLI 語法錯誤 vs. 跨任務或篡改參數重放 | CLI 語法錯誤於解析階段返回退出碼 `2` 不消耗權杖；進入 `consume_token` 後一旦任務或 `args_hash` 不符立即銷毀該權杖。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 零洩漏與雙模相容 | 全 9 大驗證套件於標準 `-B` 與最佳化 `-O -B` 雙模皆 100% 通過、`0 ResourceWarning`、零殘留子進程與執行緒。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **[!NOTE]**：`core_v2` 生產與測試 `.py` 檔案受 `test_gate0.py` 靜態掃描保護，嚴禁於任何註解或字串中出現工單或審計編號標籤。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

維持六大正交功能域單向匯入 DAG，將快取失效、跨進程鎖序與安全邊界收斂於各域單一職責點，並同步強化 `test_gate0.py` 與 `test_unplug.py` 靜態與動態拔除探針。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/primitives.py` 等 3 檔 | Modify | Glob 前導斜線、無鎖訊號喚醒閉環與 `redact_cli_args` 結構化跳過 |
| `core_v2/source/core/core/filesystem/fs/atomic.py` 等 5 檔 | Modify | Win32 DACL Fail-Closed、`sync_tree_from_manifest` 6 邊界、POSIX `open_read` 重試與死代碼清理 |
| `core_v2/source/core/core/metadata/config/matrix.py` 等 4 檔 | Modify | Schema 結構錯誤透傳、Secret 循環防護、快取無條件失效與 `project` 倉外綁定攔截 |
| `core_v2/source/core/core/packaging/installer/deployer.py` 等 3 檔 | Modify | 備份前置防誤刪、父目錄權限隔離、獨立回滾與 `env_pool` 排序共享租約複驗 |
| `core_v2/source/core/core/execution/runtime/contracts.py` 等 7 檔 | Modify | 無全域快取凍結映射、非持鎖 Hook、`stdin` 引導、20ms Racy-Clean 與 `CONTROL_RESUME` `reloaded` |
| `core_v2/source/core/core/surface/bootstrap/factory.py` 等 8 檔 | Modify | `close_all_lifo`、Agent 防偽造 CI、Token 錯配即焚、`try_fast_hot_invoke` 打通與私密 URI 遮蔽 |
| `core_v2/tests/` 全套件與 `core_v2/verify_execution_live.py` | Modify | 補齊全部永久自動化回歸測試與跨進程 `ResourceWarning` 陷阱 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]**：以自帶型別標記之不可變 `Mapping` 包裝取代 `contracts.py` 模組級 `@lru_cache`，同時滿足 $O(1)$ 重複凍結短路、零記憶體洩漏與 `Gate 0` 無全域可變狀態鐵律。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/execution/runtime/gates.py
def schedule_deferred_resume(self, expected_epoch: Optional[int]) -> bool: ...

# core/packaging/env/pool.py
def acquire_env_shared_lease(pool: ImmutableVenvPool, env_hash: EnvHash, *, blocking: bool = False, timeout_sec: float = 5.0) -> Optional[FileLock]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：所有權限收緊、目錄同步與 Schema 結構錯誤一律採 Fail-Closed 拋出對應 `YscbError`（`ACCESS_DENIED` / `SECURITY_GATED` / `CONFIG_INVALID` / `PACKAGE_INTEGRITY_ERROR`）。
- **階段決策紀錄**：[P03:DR-01] 對外公開門面簽名維持 100% 向下相容並與 Active Living Specs 1:1 對齊。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- **需求對齊**：FR-01 ~ FR-03 完整覆蓋 `R02` 全部檢出項與 5 項未落地規格。
- **邊界防護**：EC-01 ~ EC-03 均配置專屬回歸測試驗證失敗路徑不破壞現場。
- **依賴純淨**：100% 符合 NFR-01 標準庫純淨與零資源洩漏約束。
- **靈魂拷問與防護解法**：確保 `test_gate0.py` 支援潔淨室獨立驗證並封堵類別層可變預設運算式。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/ROADMAP.md`、`core_v2/handoff.md` | Modify | 誠實對齊 `TODO-34`、`TODO-35`、`TODO-36` 狀態與 15 階段拔除驗證紀錄 |
| **專題手冊** | `core_v2/sub_module_design/` 相關規格書 | Modify | 對齊 12 欄 `manifest.json`、跨倉 `GATED` 阻斷與 `ci_approve_gated` 優先序說明 |
| **設計決策** | `plans/roadmap/TODO.md` | Modify | 還原模型標頭並維持未結案項目誠實追蹤 |
| **微觀註解** | `core_v2/source/core/core/**/*.py` | Modify | 補齊邊界不變量 Docstrings 且零工單標籤殘留 |
| **發布日誌** | `CHANGELOG.md` | Modify | 去重並統一為標準計畫標題格式 |

- **決策定稿**：**[P04:DR-01]** 核准進入實作與永久回歸測試建置。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：修復 Domain 1～4（`foundation`、`filesystem`、`metadata`、`packaging`）之 P0/P1/P2 缺陷與 `test_gate0`/`test_unplug`/`_harness`/`verify_execution_live` 守門
- [x] **TASK-02**：修復 Domain 5～6（`execution`、`surface`、`yscb.py`）之 P0/P1/P2 缺陷、5 項漏實作規格與 `try_fast_hot_invoke` 熱直通車
- [x] **TASK-03**：於 6 大領域與 E2E 測試套件落盤全數永久回歸測試
- [x] **TASK-DOC**：對齊活規格、`CHANGELOG.md`、`ROADMAP.md`、`handoff.md` 與 `TODO.md`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
