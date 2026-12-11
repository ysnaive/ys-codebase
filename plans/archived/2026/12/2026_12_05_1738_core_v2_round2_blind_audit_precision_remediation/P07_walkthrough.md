# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 第二輪盲審實證缺陷精準修復、契約對齊與假綠測試純化  
> 建立日期：2026-12-05  
> 所屬主計畫：無（獨立標準軌計畫）  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：完整收斂 Core 2.0 第二輪全倉正交盲審經父代理實證確認之 `P0-01`、`P1-01 ~ P1-12`、`P2-05` 核心邊界缺陷與 2 項假綠測試（`P2-01`、`P2-02`），落實開發者拍板之三項架構契約（方案 `1A`、`mod_<id>` 預設環境群組、方案 `3A`），明確排除 `OR-01 ~ OR-03` 過度細化項與已延後之 `S4/S5` 效能重構，並嚴守 `./core_v2/` 潔淨室隔離（1.x `ys_codebase/source/*` 與 `ys_codebase/config/core/contribute.json` 零異動）：
  1. **單段萬用字元線性權杖機與方案 `3A` 未錨定 `re.search` 靜態守門（`P0-01`、`P1-02`）**：將 `foundation/primitives.py` 單段萬用字元編譯器改為雙指標線性權杖機 `_compile_single_glob_segment_matcher`（最壞時間 $O(|P| \cdot |S|)$，空間 $O(1)$），根除多星號 `contribute.json` 規則指數回溯；於 `has_regex_redos_risk(..., unanchored_search=True)` 實作起點錨定代數（識別多行 `(?m)^` 非字串起點、尾端不可達錨點與部分未錨定聯集分支），靜態攔截 JSON Schema `pattern` 未錨定超線性搜尋退化，同步更新 `sub_module_design/metadata/config.md`。
  2. **JSON `HostPath` 詞法 UNC 同源守門、SQLite 四斜線 UNC 唯讀 URI、大小寫監看與快照嚴格回滾（`P1-01`、`P1-03`、`P1-04`、`P1-05`、`P2-05`）**：於 `ConfigStore` 與 `ContributesAggregator`/`validator.py`（涵蓋自參照遞迴與參數化 `Generic[T]` `@dataclass`）在建構 `HostPath` 前執行零系統呼叫詞法 UNC 同源檢查；將 `ModuleDatabase` 唯讀 URI 之 Windows UNC 路徑正規化為 `file:////<server>/<share>/...?mode=ro`；補齊 `PollingDirectoryWatcher` 對目錄與單檔監看根之 Windows 純大小寫更名偵測及 `SpaceScanner._patch_paths_locked` 正名 `actual_abs` 寫入；強化 `SnapshotVault.restore_snapshot` 移除舊宿主 `yscb.config.json` 失敗時逆序回滾 `config/` 與 `storage/`。
  3. **方案 `1A` `.gitignore` 最小權限邊界、單模組 `mod_<id>` 對齊與 `remove()` 共置環境物化（`P1-06`、`P1-07`、`P1-10`）**：在不改動 `ys_codebase/config/core/contribute.json` 前提下精化 `gitignore.py`（含共置工作區與 `core > project > 模組` 最小權限交集防組合提權），放行 `"project"` 宿主對 `<yscb_root>/release/**` 之正向忽略規則並阻擋 `!` 豁免、前導／中段 `**`、`..` 穿越與第三方模組越權；同步更新 `sub_module_design/packaging/env.md`、`spec.py`、`client.py` 與 `collect_active_env_specs`（依 `spec.dirname` 去重），將 `venv_group is None` 無條件映射為 `f"mod_{manifest.id.value}"`；於 `OfflinePackageEngine.remove` 交易提交前為存活兄弟模組離線物化縮減版共置 `.venv`。
  4. **Tier 0 脫鉤閘門／鎖外載入、真實管道預關閉排空、`init` 鎖內複驗與假綠測試純化（`P1-08`、`P1-09`、`P1-11`、`P1-12`、`P2-01`、`P2-02`）**：為 `StepHostRunner._run_tier0_bounded` 綁定 `Tier0HostExitCoordinator`、冷會話脫鉤等待與三層呼叫上下文 TLS；將 `WorkspaceKernel._resolve_tier0_disk_output_type` 移出 `_reload_lock` 外執行並增設 ABA 重裝防護；於 CLI 與啟動器 `yscb.py` 攔截 `BrokenPipeError`/`EPIPE`/Windows `EINVAL` 並以 `os.dup2(devnull)` 排空緩衝，確保真實子行程退出碼為 `0`；於 `yscb.py:_handle_init` 排他鎖內補齊雙根加鎖與 `AGENT`/`fix_mode`/`ignore_sha` 複驗；以 `(-1, -1, -1)` 缺檔哨兵與 `st_ino` 三元組加固 `_stat_disk_schema_sig`，並徹底修復 `test_runtime_daemon.py` 與 `test_metadata_packaging.py` 假綠測試。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | 實作雙指標線性權杖機 `_compile_single_glob_segment_matcher` 根除單段多星號 ReDoS |
| `core_v2/source/core/core/filesystem/fs/watcher.py` | Modify | 支援目錄與單檔監看根之 Windows 純大小寫更名偵測與 `resync_paths` 鍵名同步更新 |
| `core_v2/source/core/core/filesystem/space/scanner.py` | Modify | `_patch_paths_locked` 寫入磁碟正名 `actual_abs` 防止大小寫偏差覆寫資料庫 |
| `core_v2/source/core/core/filesystem/space/gitignore.py` | Modify | 落實方案 `1A` 放行 `"project"` 對 `<yscb_root>/release/**` 正向忽略（含共置佈局與最小權限交集防組合提權） |
| `core_v2/source/core/core/filesystem/storage/database.py` | Modify | 將 Windows UNC 唯讀 SQLite URI 正規化為四斜線空 Authority 格式 `file:////...` |
| `core_v2/source/core/core/metadata/config/matrix.py` | Modify | `has_regex_redos_risk` 新增 `unanchored_search` 靜態守門，並補齊遞迴／泛型 `HostPath` 詞法 UNC 同源檢查 |
| `core_v2/source/core/core/metadata/config/snapshot.py` | Modify | `restore_snapshot` 對舊宿主組態執行嚴格無連結刪檔，失敗時逆序完整回滾 |
| `core_v2/source/core/core/metadata/contributes/{validator,provenance,aggregator}.py` | Modify | 啟用 `unanchored_search=True`、貫通遞迴／泛型 `HostPath` 詞法 UNC 校驗與 `_stat_disk_schema_sig` `(-1,-1,-1)`/`st_ino` 簽章 |
| `core_v2/source/core/core/packaging/env/spec.py` | Modify | `venv_group is None` 無條件映射為 `f"mod_{manifest.id.value}"` 隔離預設單模組環境 |
| `core_v2/source/core/core/packaging/installer/engine.py` | Modify | `remove()` 提交前離線物化存活兄弟模組之縮減版共置 `.venv` |
| `core_v2/source/core/core/execution/runtime/step_host.py` | Modify | `_run_tier0_bounded` 整合 `Tier0HostExitCoordinator`、冷會話脫鉤保留與呼叫上下文 TLS |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | `_resolve_tier0_disk_output_type` 改於 `_reload_lock` 鎖外載入並依 `spec.dirname` 去重環境規格 |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | 統一管道關閉 `os.dup2(devnull)` 緩衝排空（含更新提示輸出）避免退出時二次拋錯 |
| `core_v2/source/core/core/surface/sdk/client.py` | Modify | 同步對齊 `venv_group is None -> f"mod_{mf.id.value}"` 預期環境解析 |
| `core_v2/yscb.py` | Modify | 補齊管道關閉 `os.dup2(devnull)` 排空與 `_handle_init` 雙根排他鎖內 `AGENT`/`fix_mode`/`ignore_sha` 複驗 |
| `core_v2/sub_module_design/metadata/config.md` | Modify | 同步更新 `has_regex_redos_risk` 選配關鍵字參數 `unanchored_search: bool = False` 簽名 |
| `core_v2/sub_module_design/packaging/env.md` | Modify | 同步修訂 §1 與 §2.1 預設單模組 `group` 為 `mod_<id>` 之規格契約 |
| `core_v2/tests/test_{gate0,foundation_fs,vfs_storage_space,metadata_packaging,surface_sdk,runtime_daemon,surface_cli_e2e}.py` | Modify | 實證母倉 `.gitignore` 物化、消除 2 項假綠測試並補齊全套跨平台與並發邊界回歸測試 |
| `CHANGELOG.md` | Modify | 頂部新增本計畫結案摘要 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：**100% Passed (`18/18` 雙模套件 + 獨立 `-P` `test_gate0.py` + 空白新環境全 CLI 煙霧測試，`0 ResourceWarning`)**
  - 獨立安全路徑守門 (`-P -B -W error::ResourceWarning`)：`test_gate0.py` 全綠通過（`50.73s` + 第三輪收斂複驗通過，`0 ResourceWarning`）。
  - 標準模式 (`-B -W error::ResourceWarning`，總計 `396.75s` + 收斂後靶向複驗 `25.83s`)：`gate0` (`45.33s`)、`foundation_fs` (`1.29s`)、`vfs_storage_space` (`3.53s`)、`metadata_packaging` (`22.25s`)、`surface_sdk` (`3.56s`)、`surface_cli_e2e` (`246.54s`)、`unplug` (`6.04s`)、`runtime_daemon` (`15.95s`)、`rc_e2e` (`51.92s`) 全數通過。
  - 最佳化模式 (`-O -B -W error::ResourceWarning`，總計 `446.36s` + 收斂後靶向複驗 `33.99s`)：`gate0` (`46.26s`)、`foundation_fs` (`1.36s`)、`vfs_storage_space` (`3.59s`)、`metadata_packaging` (`30.35s`)、`surface_sdk` (`4.40s`)、`surface_cli_e2e` (`251.21s`)、`unplug` (`8.68s`)、`runtime_daemon` (`28.16s`)、`rc_e2e` (`73.13s`) 全數通過。
  - 模擬新環境空白部署全 CLI 煙霧驗證：本地打包 `core` `2.0.0.0.zip` 與 `demo_smoke` `1.0.0.0.zip`，驗證 `init` -> 雙步 `--approve=<nonce>` `install` -> `demo_smoke hello` -> `list` -> `gitignore sync` -> `remove` -> 真實預關閉 OS 管道 `--help`（`rc=0, stderr=""`）全綠通過（`7.76s, 0 ResourceWarning`）。
  - 三輪 `Fresh-Eyes` 雙盲冷眼審查收斂：Domain 4~6 達成 `REVIEW_STATUS: PASSED (MAJOR_ISSUES_COUNT: 0)`，Domain 1~3 達成 `0 P0 / 0 P1` 並將檢出之最後 3 項 `P2` 邊界與測試斷言當場根治且雙模複驗全綠。
- **實機 UX / 人工驗證**：`UX-01` `[測試通過]`（雲端 VM 全套 `18/18` 雙模驗證、真實預關閉管道與空白工作區本地 Release Provider 全 CLI 煙霧驗證均通過，並經三輪冷眼雙盲審查收斂；本地端可執行 `python yscb.py gdrive pull` 進行發布前驗收）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 已更新 | 已於頂部新增本計畫修復亮點、三項契約對齊與雙模 `18/18` 驗證紀錄 |
| **中觀 (Meso)** | `docs/<Category>/README.md` | 免更 | 嚴守 `./core_v2/` 潔淨室隔離，1.x `docs/` 維持零異動 |
| **中觀 (Meso)** | `core_v2/sub_module_design/{metadata/config,packaging/env}.md` | 已更新 | `has_regex_redos_risk` 簽名與 `mod_<id>` 預設環境規格與實作 1:1 同步並通過 `Gate 0` |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 關鍵邊界取捨已內化至活規格與源碼 `# Why:` 註解 |
| **微觀 (Micro)** | `core_v2/source/core/core/**/*.py` 函式註解 | 已更新 | 全部新增與修改符號 100% 具備繁中無歧義四層契約標註且零工單代號 |

### 4.2 品質與清理檢核

- [x] **代碼清理**：無死代碼、無除錯 print/log、無工單代號註解噪音、無 `OR-01~03` 過度細化變更。
- [x] **測試完整覆蓋**：所有單元測試、邊界回歸測試與雙模整合測試 100% 通過，假綠斷言已全面純化。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
fix(core-v2): linearize single-segment glob, guard unanchored regex and lexical UNC paths, align mod_<id> env isolation and project release gitignore, and purify false-green tests
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_05_1738_core_v2_round2_blind_audit_precision_remediation` 驗證 100% Passed（`0 Errors, 0 Warnings`；本地端 `python yscb.py gdrive pull` 後可再實機複驗）。
