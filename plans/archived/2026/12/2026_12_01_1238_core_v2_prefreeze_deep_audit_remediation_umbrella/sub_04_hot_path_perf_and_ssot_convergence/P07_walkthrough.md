# 成果展示與結案報告 (Walkthrough)

> 功能名稱：CLI 熱轉發捷徑、熱路徑增量快取與 Schema/Glob 單一真相源收斂 (sub_04)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Gemini 3.1 Pro  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **CLI 熱轉發捷徑與執行期快取加速（`S3`、`TODO-34`）**：於 `surface/bootstrap/factory.py` 實作 `_LazyCliKernelSession.try_fast_hot_invoke`，對齊 `FlightLogRouter` 設定、Wire JSON 預檢、`WorkspaceTasksIndexCache` 路由（排除 `COLD_ONLY` / 變更類 / `interactive_tty`）、`timeout_ms` 傳遞與 `raw_out is None` 安全冷回退，將熱 CLI 呼叫中位數由 `94.951 ms` 降至 `48.8676 ms`（`-48.5%`）；同步透過 `execution/runtime/services.py`（`blake2b` stat + SQLite `state.db`/`wal`/`shm` 檔頭簽章）與 `contracts.py` 雙快取欄位將 Worker 步級開銷降低 `-52.5%`、`InvokeRequest` 複製降低 `-98.6%`。
- **VFS 前綴快篩與 Glob/Schema 單一真相源（`S4`）**：於 `filesystem/vfs/mount.py` 實作 Unicode `normcase` 安全分段前綴快篩（`iter_covering_mounts` × 50 由 `157.5282 ms` 降至 `7.9388 ms`，`-95.0%`）；於 `foundation/primitives.py` 實作線性 DP `compile_posix_glob_matcher` 完整支援 `[^]`、`[--0]`、`[a--z]` 並攔截反轉區間 `[z-a]`，徹底根除多層 `**` 指數級 ReDoS（22 段 `>75.0 ms -> 0.0593 ms`）；於 `metadata/contributes/aggregator.py` 納入遞迴 JSON/語系檔 `st_ino` 與 `_schema.json` 連動失效（`-21.7%`）。
- **紀律退回低效益微優化與 18 份 Living Specs 1:1 對齊**：針對 `SpaceScanner.patch_paths` 實測僅改善 `+1.2%`（`< 3%`）之 122 行變更依 `P-06` 鐵律乾淨退回；同步更新 `core_v2/sub_module_design/` 下相關 Living Specs 與 `handoff.md`、`ROADMAP.md`、`plans/roadmap/TODO.md`、`CHANGELOG.md` 通過 `Gate 0` 1:1 AST 校驗。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 落地 `_LazyCliKernelSession.try_fast_hot_invoke` CLI 熱轉發捷徑與冷回退安全邊界 |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | 以 `blake2b` 檔案 stat 與 SQLite WAL/SHM 檔頭簽章快取熱容器服務建構 |
| `core_v2/source/core/core/execution/runtime/contracts.py` | Modify | 分離 `_frozen_raw_proxy_cache` 與 `_frozen_env_proxy_cache` 加速 `InvokeRequest` 衍生 |
| `core_v2/source/core/core/filesystem/vfs/mount.py` | Modify | 新增 Unicode `normcase` 安全詞法分段前綴索引加速 `iter_covering_mounts` |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | 收斂線性時間 POSIX Glob DP 匹配器，支援完整字元集邊界並消除 `**` ReDoS |
| `core_v2/source/core/core/filesystem/space/rules.py` | Modify | 正規化 gitignore `[^...]` 字元集否定語法並複用底層單一 Glob 引擎 |
| `core_v2/source/core/core/metadata/contributes/aggregator.py` | Modify | 實作含遞迴 JSON/locale、`st_ino` 與 `_schema.json` 連動失效之貢獻聚合快取 |
| `core_v2/sub_module_design/**/*.md` | Modify | 1:1 同步 Living Specs 公開契約與架構說明以通過 `test_gate0` AST 守門 |
| `core_v2/handoff.md` / `core_v2/ROADMAP.md` / `CHANGELOG.md` | Modify | 完成三層文檔同步，結案 `TODO-29`、`TODO-30`、`TODO-34`（`TODO-35`、`TODO-36` 待 Wave 1.3 閉環） |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：`core_v2` 全量 9 大測試套件（`gate0`、`foundation_fs`、`vfs_storage_space`、`metadata_packaging`、`surface_sdk`、`surface_cli_e2e`、`unplug` 15 階段、`runtime_daemon`、`rc_e2e` `RC-01`～`RC-08`）於標準模式與 `python3 -O` 最佳化模式均 **100% 通過**，全程 `0 ResourceWarning`、零未捕獲背景例外、零執行緒與孤兒進程殘留；首輪架構手術已落地，後續獨立覆核殘留邊界與全領域永久回歸測試統一由 `sub_05` 與 `sub_06` 閉環驗收。
- **實機 UX / 人工驗證**：於全新隔離暫存工作區掛載本地離線 Release Provider 執行 `yscb.py init`、兩階段 `--approve` `install demo`、冷熱雙模 `status --json` / `config list --json` / `uri list --json` 以及 `daemon start --detach` / `daemon stop`，全數 `rc=0` 通過且 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）公開契約 100% 零破壞。

| 項目編號 | 優化 / 架構手術標的 | 優化前中位數 (Before) | 優化後中位數 (After) | 提升幅度 / 驗證結論 |
| :--- | :--- | :---: | :---: | :--- |
| `PERF-01` / `S3` (`TODO-34`) | `_LazyCliKernelSession.try_fast_hot_invoke` CLI 熱轉發 | `94.951 ms` | `48.8676 ms` | `-48.5%`（省去冷內核實例化，100% 語意等價） |
| `PERF-02` / `S3` | 熱容器步級 `build_worker_module_services_factory` 快取 | `4.2847 ms` | `2.0368 ms` | `-52.5%`（含 SQLite WAL/SHM 檔頭即時失效） |
| `PERF-03` / `S3` | `UriMountTable.iter_covering_mounts` × 50 前綴快篩 | `157.5282 ms` | `7.9388 ms` | `-95.0%`（`19.8x` 加速，Unicode 分段安全） |
| `PERF-05` / `S4` | `ContributesAggregator.aggregate("core")` × 10 快取 | `4.743 ms` | `3.7127 ms` | `-21.7%`（含 `_schema.json` 與語系檔連動失效） |
| `PERF-06a` / `S4` | 病態多層 `**` Glob 非匹配（15 段 / 22 段）線性 DP | `0.596 ms` / `>75.0 ms` | `0.039 ms` / `0.0593 ms` | `-93.5%` / `>1260x`（徹底根除指數級 ReDoS） |
| `PERF-06b` / `S3` | `InvokeRequest` 120 鍵巢狀字典 `dataclasses.replace` × 8 | `4.4587 ms` | `0.0639 ms` | `-98.6%`（`69.8x` 加速，雙欄獨立強引用快取） |
| `PERF-04`（紀律退回） | `SpaceScanner.patch_paths` 5,000 檔單檔增量修補 | `58.6099 ms` | `57.9211 ms` | 僅 `+1.2%`（`< 3%`，依 `P-06` 規範退回 122 行變更） |


---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 已更新 | 同步記錄 Core 2.0 封版前深度審計修復亮點並結案 `TODO-29/30/34`（`TODO-35/36` 維持開啟待 Wave 1.3 `dev 2.0` 雙端閉環） |
| **中觀 (Meso)** | `core_v2/ROADMAP.md`、`core_v2/handoff.md` | 已更新 | 對齊封版前架構手術 `S1`～`S6`、效能基準數據與最新交接基線 |
| **中觀 (Meso)** | `core_v2/sub_module_design/**/*.md` | 已更新 | 18 份 Living Specs 與業務源碼通過 `test_gate0` 1:1 AST 雙向對齊校驗 |
| **中觀 (Meso)** | `core_v2/sub_module_design/DESIGN_NOTES.md` | 免更 | 本次為根因對齊與契約收斂，無新增反直覺設計妥協（防膨脹守門） |
| **微觀 (Micro)** | `core_v2/source/core/core/**/*.py` | 已更新 | 補齊關鍵邊界不變量、Fail-Closed 鎖定與快取失效條件之精確註解與 Docstring |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有單元測試與整合測試 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
perf(core_v2): add fast hot CLI forwarding, linear glob DP, mount prefix index, and SSOT caches
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella` 驗證 100% Passed（若檢出未通過項則原地修正重驗）。
