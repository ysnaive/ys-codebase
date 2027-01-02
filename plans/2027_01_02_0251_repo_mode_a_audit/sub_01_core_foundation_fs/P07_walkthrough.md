# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2027-01-02  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：完成 `core.foundation` 與 `core.filesystem` 全量 Mode A 無損收斂、3 項 P0 安全／層級缺陷修復（`ConditionalValueRedactionRule` 宣告式脫敏、`SpcCapturedRegistryView.match_path` 純 `os.lstat` 防 Symlink 穿透、POSIX `vfs_read_bytes_posix_fast_path` 切回阻塞與 `set_inheritable(False)`）、`primitives.py` 四正交軸拆分、`vfs/policy.py` 與 `space/control_plane.py` 正交抽離、6 支底層測試套件 1:1 歸位淨化與 11 組 `T-06` 負向邊界補測，以及中觀 `docs/core/` 與微觀 Docstrings 同步。
- **關鍵設計取捨**：
  - `CliRedactionFlagSpec` 以宣告式 `ConditionalValueRedactionRule` 消除底座對上層 CLI 旗標之硬編碼，同時於預設規則保留 `DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES` 保底，確保 Daemon/Worker 未注入 `redaction_spec` 時 `FlightLogRouter.record_perf` 絕不外洩密鑰。
  - `HOST_CONTROL_FILENAMES` 定錨於 `core.foundation.primitives`（4 檔），`space/control_plane.py` 以 `HOST_CONTROL_FILENAMES | {".yscbignore"}` 保留 `20%` 語意差異；`now_utc_and_epoch_ms` 定錨於 `core.foundation.observability` 並匯出於 `core.foundation.__all__`。
  - 嚴格遵守禁拆紅線，保留 `codec.py`、`proc.py`、`database.py`、`lock.py`、`watcher.py`、`scanner.py`、`walker.py`、`compiler.py` 單檔狀態機／編解碼內聚性，僅做同檔階段分解與無狀態輔助函式抽離。
- **驗證成果摘要**：`dev check --all --strict` 10/10 模組 0 錯誤 0 警告；6 支目標重構套件 69/69（100%）通過、`core` 預設軌道 154/154 通過（另註記本機 Windows `LongPathsEnabled=0` 對 2 支未異動 `test_packaging_installer.py` 深層沙盒路徑之 260 字元宿主限制）；`core@build --force` 熱部署成功；`kdb docs check` 48 份託管文檔 `errors=0, warns=0`。UX-01 依母計畫批次中繼豁免條款標註 `[跳過/免測]`。

### 重構前後量化對照表 (Before / After Quantitative Comparison)

| 指標維度 | Before（重構前基線） | After（收斂後實測） | 變化與說明 |
| :--- | :---: | :---: | :--- |
| `core.foundation` 檔案數 / 總 LOC | 17 檔 / 11,717L | 21 檔 / 11,942L | +4 正交模組（`env_policy`、`json_strict`、`glob_matcher`、`_rss_abi`），`primitives.py` 瘦身至 1,322L |
| `core.foundation` 最大函式行數 | 165L（`redact_cli_args`） | 146L（`_run_cli_token_pass`） | -19L（-11.5%），消除雙趟重複掃描骨架 |
| `core.filesystem` 檔案數 / 總 LOC | 25 檔 / 17,497L | 27 檔 / 17,649L | +2 正交模組（`vfs/policy.py`、`space/control_plane.py`），`vfs/scoped.py` 瘦身至 1,473L |
| `core.filesystem` 最大函式行數 | 389L（`_walk_own_entries`） | 335L（`_walk_own_entries`） | -54L（-13.9%），葉檔匹配與幀狀態外提 |
| `core.filesystem` 最大巢狀深度 | 10（`vfs/scoped.py:_delete_impl`） | 8（`fs/watcher.py:_scan_resync_candidates`） | -2 層（-20%），解鎖／還原與搬移掃描階段分離 |
| 6 支測試檔行數分布 | arch 1,737 / fnd 1,996 / fs 741 / vfs 687 / stg 666 / spc 3,405 | arch 1,621 / fnd 2,179 / fs 789 / vfs 1,107 / stg 637 / spc 2,739 | `test_space.py` 減重 666L、跨系統案例 1:1 歸位至 `test_vfs.py`/`test_storage.py`，新增 11 組 `T-06` 負向測試 |
| 生產碼審計／工單編號殘留 | 0 | 0 | 全倉掃描確認零殘留 |
| `dev check --all --strict` / `kdb docs check` | - | 0 fails, 0 warns / 0 errors | 10/10 模組 + 48 份託管文檔 100% 綠燈 |

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/{env_policy,json_strict,glob_matcher,_rss_abi}.py` | New | 自 `primitives.py` 拆出環境策略／嚴格 JSON／POSIX Glob 三正交軸，並抽出跨平台即時 RSS ABI |
| `yscb/source/core/core/foundation/{__init__,primitives,codec,proc}.py` | Modify | 定錨 `HOST_CONTROL_FILENAMES`，更新 PEP 562 `_LAZY_EXPORTS`/`__all__`，改用 `_rss_abi` 與共用環境清洗器並清跨檔私有匯入 |
| `yscb/source/core/core/foundation/observability/{__init__,cancel,rotator}.py` | Modify | 新增 `now_utc_and_epoch_ms` SSOT，刪除 `_is_symlink_*` 單行私有殼與越界轉匯出，外提重試常數 |
| `yscb/source/core/core/foundation/profiler/{__init__,redaction,flight_log,rss,session}.py` | Modify | 引入 `ConditionalValueRedactionRule` 與預設保底；裁撤 `module_log_path` 收斂為純 3 軌路由；共用 `_rss_abi`；外提常數 |
| `yscb/source/core/core/surface/cli/parser.py` | Modify | `cli_redaction_flag_spec()` 顯式注入 `DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES` |
| `yscb/source/core/core/filesystem/fs/atomic.py` | Modify | 刪 `_is_stat_symlink_or_reparse` 殼、聚合 `bytes`/`stream` 原子寫入外框、暫存檔改同目錄 `.tmp_<pid>_<hex12>`、分解 `sync_tree_from_manifest` |
| `yscb/source/core/core/filesystem/vfs/policy.py` | New | 拆出 `AccessPolicy`、Scheme/控制面隔離矩陣與 `VfsRelocatedRoChild`，消費 `HOST_CONTROL_FILENAMES` |
| `yscb/source/core/core/filesystem/vfs/{__init__,mount,provider,readonly,scoped}.py` | Modify | 補 POSIX `set_blocking`/`set_inheritable`、共用 `vfs_validate_scheme`/唯讀位元/寫入外框、修 `move_root_lens` 型別、分解高巢狀函式 |
| `yscb/source/core/core/filesystem/storage/{__init__,database}.py` | Modify | 降格 `open_readonly_connection` 為模組級 `stg_open_readonly_connection`；補齊 DDL Savepoint 游標 `.close()` |
| `yscb/source/core/core/filesystem/space/control_plane.py` | New | 統一控制面保留檔名（聯集 `HOST_CONTROL_FILENAMES` 與 `.yscbignore`）與保護子樹 SSOT |
| `yscb/source/core/core/filesystem/space/{__init__,rules,compiler,gitignore,persistence,readonly_factory,registry,scanner,walker}.py` | Modify | 修復 `SpcCapturedRegistryView.match_path` 純 `lstat`；刪 `SpcCompiledRuleSet.items` 與 `SpaceRegistry.build_stateless_readonly_*` 殼層；統一 Racy-Clean 與清表交易；階段分解高巢狀函式 |
| `yscb/source/core/core/{execution,metadata,packaging}/**/*.py` | Modify | 同步直接匯入來源至拆分後之 `foundation` 子模組與模組級 `build_stateless_readonly_*` |
| `yscb/source/core/tests/{_paths,_boot,_unit_helpers,test_core_architecture,test_foundation,test_fs,test_vfs,test_storage,test_space,test_surface_bootstrap}.py` | Modify | 領域中立化 `dedicated_tier1_venv`、下沉 `provision_vfs_hub`、1:1 跨檔歸位、修正 `walker.os.scandir` Mock 靶點、更新架構白名單並補齊 `T-06` 負向測試 |
| `docs/core/{foundation,filesystem}.md` | Modify | 同步四軸拆分、`HOST_CONTROL_FILENAMES`、`now_utc_and_epoch_ms`、3 軌飛行日誌、`vfs/policy.py`、`space/control_plane.py` 與純 `lstat` 匹配契約 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組手冊)** | `docs/core/foundation.md` | 已更新 | 已更新 §1 架構圖與子模組表、`ConditionalValueRedactionRule`、`HOST_CONTROL_FILENAMES`、`now_utc_and_epoch_ms` 與純 3 軌飛行日誌契約，通過 `kdb docs check` |
| **中觀 (`docs/` 模組手冊)** | `docs/core/filesystem.md` | 已更新 | 已更新 `vfs/policy.py`、POSIX `set_blocking`/`set_inheritable`、`stg_open_readonly_connection`、`space/control_plane.py` 與純 `lstat` 單點匹配契約，通過 `kdb docs check` |
| **中觀 (`docs/` 總覽與防坑)** | `docs/core/README.md`、`docs/core/DESIGN_NOTES.md` | 免更 | 已實讀 `docs/core/README.md` 確認僅敘述六域宏觀職責未受本次內部重構影響；本次無新增反直覺設計妥協故 `DESIGN_NOTES.md` 免更 |
| **微觀 (Docstrings)** | 本次新增與異動之 `foundation/` 與 `filesystem/` 模組 | 已更新 | 公開 API Docstring 與 Why-Driven 註解已同步，生產註解零審計或工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
refactor(core): purify foundation & filesystem layers and align 1:1 tests
```
