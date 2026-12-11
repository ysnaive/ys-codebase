# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 模組公開 SDK 單向純淨拓樸引用、啟動器鎖檔原地回退與 @periodic 持久化收尾補強  
> 建立日期：2026-12-11  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Completed  
> 模型：Gemini 4 Neon (High)  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  - **C-1 模組公開 SDK 單向純淨 DAG 機制（`FR-01`、`FR-02`，結案 `TODO-36`）**：於 `ProtectedModuleLoader` 與 `_ScopedModuleFinder` 落地 `yscb.<mod_pkg>.sdk` 虛擬命名空間（支援 `sdk.py` 與 `sdk/__init__.py` 子套件、`mod-name` 正規化為 `mod_name`），嚴格限定僅可匯入自身或直接上游 `ModuleDescriptor.direct_dependencies`（含已安裝 `optional`），攔截跳層遞移與循環引用，並對 SDK 內部實施純契約白名單守門（僅允許 Python 標準庫、`core.surface.sdk`、`core.foundation.{primitives,errors}`、自身 `sdk/` 相對匯入與直接上游 `yscb.<dep>.sdk`，覆蓋 `_global_dunder_import`、`_scoped_wrapper` 與 `_guarded_gcd_import`）；以 `_yscb_v2_sdk_<ws8>_<mod_pkg>_<gen>` 註冊 `sys.modules` 支撐 `DataclassCodec` PEP 563 解析且絕不觸碰宿主 `sys.modules["yscb"]`，全路徑透傳 `sdk_catalog` 至 Tier 0、Tier 1（`WorkerBootstrapConfig`）、`OneShotVenvHost` 與冷探測 `ensure_installed_tasks_indices`，上游重載時沿反向依賴 DAG 失效下游槽位並呼叫 `DataclassCodec.evict_module_prefix`。
  - **C-2 啟動器鎖檔原地回退與契約對齊（`FR-03`）**：於 `core_v2/yscb.py` `_deploy_core_from_provider` 遇 Windows `.modules/core` 句柄鎖定 `PermissionError` 時自動降級為同目錄寫入探針、備份清單、唯讀位剝除、逐檔原子覆寫、多餘舊檔清理與異常回滾（全程防 Symlink/Reparse）；同步修正 `contracts.py` `ModuleDescriptor.venv_group` 為大小寫不敏感 `lower().startswith("mod_")`。
  - **C-3 `@periodic` UTC 持久化、長週期 Idle TTL 豁免與背景錯誤明細（`FR-04`，結案 `TODO-37`）**：於 `PeriodicTriggerLoop` 落地獨立 `_persist_lock` 鎖外原子持久化 `.cache/daemon/periodic_state.json`（續等剩餘秒數、逾期補跑一次、時鐘回撥安全夾限、損毀/Symlink fail-open）；存在已啟用長週期任務（`interval > eff_idle_ttl`）時自動豁免 Daemon Idle TTL 並於解除豁免時重置閒置計時（保留 `RC-04`/`RC-05` 短週期停機契約）；於 `DaemonStatusSnapshot` 與 `core.daemon.status` 輸出脫敏 16 筆非破壞性 `recent_background_errors`（不影響 `drain_background_errors()`，非 core／跨倉自動遮蔽）。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/execution/runtime/{contracts,wire,__init__,module_slot,route_index,turn_session,worker_pool,worker_entry,dispatcher}.py` | Modify | C-1 模組公開 SDK 虛擬命名空間、DAG/純契約守門、Tier 0/1 透傳、反向依賴重載與 `venv_group` 大小寫不敏感檢查 |
| `core_v2/source/core/core/surface/bootstrap/{factory,system_module}.py` | Modify | `factory.py` 填入 `direct_dependencies` 與冷探測 Tier 0/1 `sdk_catalog`；`system_module.py` 輸出與跨倉遮蔽 `recent_background_errors` |
| `core_v2/source/core/core/execution/daemon/service.py` | Modify | `PeriodicTriggerLoop` UTC 持久化、`has_long_period_task`、長週期 Idle TTL 豁免與 `DaemonStatusSnapshot.recent_background_errors` |
| `core_v2/yscb.py` | Modify | `_deploy_core_from_provider` Windows 鎖檔原地逐檔原子同步、唯讀剝除、Symlink 攔截與異常回滾 |
| `core_v2/sub_module_design/execution/{runtime,daemon}.md` | Modify | 1:1 同步更新 Active Living Specs 公開簽名與不變量 |
| `core_v2/tests/{test_runtime_daemon,test_surface_cli_e2e}.py` | Modify | 新增 C-1 / C-2 / C-3 正負向、跨進程、冷探測、鎖檔回滾與背景錯誤遮蔽永久回歸測試 |
| `plans/roadmap/TODO.md`、`core_v2/{handoff,ROADMAP}.md`、`CHANGELOG.md` | Modify | 依授權解鎖結案 `TODO-36`/`TODO-37` 並復鎖；同步交接快照、路線圖 LOC 與全域變更日誌 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：
  - Linux Python 3.12 `-B -W error::ResourceWarning -W error::SyntaxWarning --suite all`：**9/9 全套件 100% 通過**（`512.82s, 0 ResourceWarning, 0 SyntaxWarning`，含 Gate 0 活規格 1:1 校驗、15 階段物理拔除與 RC-01~RC-08）。
  - Linux Python 3.12 `-O -B -W error::ResourceWarning -W error::SyntaxWarning --suite all`：**9/9 全套件 100% 通過**（`544.97s, 0 ResourceWarning, 0 SyntaxWarning`）。
  - Pre-UX Blind Static Reviewer（獨立唯讀盲審 `41cfcf8e`）：Round 1 攔截 3 項 BLOCKER + 1 項 ADVISORY 並全部修復補測，Round 2 確認 **`REVIEW_STATUS: PASSED`**（此後無任何生產源碼異動）。
- **實機 UX / 人工驗證**：
  - `UX-01`（Windows 11 `-O` 全量實機驗證）：`[跳過/免測]`（開發者指示免測結案後 commit）。
  - `UX-02`（`core file-lock unlock plans/roadmap/TODO.md` 結案 `TODO-36`/`TODO-37` 並復鎖）：`[測試通過]`（開發者授權執行並完成）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md`、`core_v2/{handoff,ROADMAP}.md`、`plans/roadmap/TODO.md` | 已完成 | 追加本計畫發布亮點、刷新精確 LOC（核心 `87,562` / `yscb.py` `5,088` / 測試 `40,724`）並結案 `TODO-36`/`TODO-37` |
| **中觀 (Meso)** | `core_v2/sub_module_design/execution/{runtime,daemon}.md` | 已完成 | 1:1 同步所有新增/擴充之公開類別與方法簽名，並通過 Gate 0 雙向校驗 |
| **中觀 (Meso)** | `docs/<Category>/{README,[topic],DESIGN_NOTES}.md` | 免更 | 本計畫屬 `core_v2/` 潔淨室隔離重構，嚴守零觸碰 1.x `docs/` 邊界 |
| **微觀 (Micro)** | 受異動 `core_v2/source/core/core/**/*.py` 與 `core_v2/yscb.py` | 已完成 | 維持 Agent-First 繁中契約 Docstring 與 Why-Driven 註解，零工單標籤噪音 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 `print`/log、無敷衍 quick-and-dirty hack；嚴守 6 域 DAG 與 `core.surface.sdk` 53+38 符號鎖定；1.x `ys_codebase/source/**`、`docs/**` 與 `.vscode/settings.json` 零異動。
- [x] **測試完整覆蓋**：Linux `-B` 與 `-O -B` 全 9 大套件 100% 通過（`0 ResourceWarning`、`0 SyntaxWarning`），無跳過或被破壞之既有斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core-v2): add module public SDK DAG imports, launcher locked-dir fallback, and periodic persistence

- Implement yscb.<mod>.sdk virtual namespace with direct-dependency DAG gating, pure-contract import guard, Tier 0/1/cold-probe catalog propagation, host sys.modules["yscb"] zero-pollution isolation, and reverse-DAG reload invalidation (closes TODO-36)
- Add Windows locked .modules/core in-place atomic sync with rollback and symlink rejection in core_v2/yscb.py, and align case-insensitive mod_ prefix guard in ModuleDescriptor.venv_group
- Persist PeriodicTriggerLoop UTC completion timestamps to periodic_state.json, auto-exempt Idle TTL for enabled long-period tasks, and expose redacted 16-entry recent_background_errors in DaemonStatusSnapshot and core.daemon.status (closes TODO-37)
- Sync execution/{runtime,daemon}.md Living Specs, handoff/ROADMAP/CHANGELOG, and add permanent regression coverage (Linux -B and -O -B 9/9 suites PASS, 0 ResourceWarning)
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：已實機執行 `python3 yscb.py agents-workflow plan verify 2026_12_11_1048_core_v2_module_sdk_and_final_hardening` 驗證 100% Passed。
