# 技術調研與深度審計報告 (Technical Research & Deep Audit Report)

> 功能名稱：Core 2.0 封版前全量深度審計根因修復主傘計畫  
> 調研主題：Core 2.0 封版前九維度深度審計與三軌根因手術報告  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Gemini 3.1 Pro  
> 模板版本：v1.2  

## 1. 背景與調研目標 (Background & Objectives)


* **專案基準與目標平台**：`YS-Codebase Core 2.0`（`core_v2` 封版前候選基線，雲端同步索引快照 `2026-11-26T08:03:41Z` [`repo/.yscb_gdrive.json`](https://drive.google.com/file/d/1pwySLbv7OHKe-FStTThZKw8DnqIfmDvk/view?usp=drivesdk)）｜`Python 3.11+`（零第三方套件純標準庫核心）｜平台基準：`Linux (POSIX) / Windows (NTFS & Win32) / macOS (APFS & Darwin) × x64 / ARM64`

* **受審範圍與執行軌跡**：[repo/main/core_v2](https://www.google.com/search?q=https://drive.google.com/drive/folders/1UlVH4_ZQXKf8exi_t917-yaq0mgV_94y) 全域六大正交領域（`foundation`、`filesystem`、`metadata`、`packaging`、`execution`、`surface` 共 94 個 `.py` 業務模組 / `67,932 LOC`，其中雲端因同步排除缺漏實存 89 個 `.py`）、獨立引導器 [`core_v2/yscb.py`](https://drive.google.com/file/d/1y6CZMWKR_vMKrexZo3ialeaSPYHtBQ5c/view?usp=drivesdk)（`3,386 LOC`）、18 份 Active Living Specs 與 Draft [`core_v2/sub_module_design/dev/dev.md`](https://drive.google.com/file/d/17Vp2KOfsbSjvcD1uYI33gb6a_esaUb5A/view?usp=drivesdk)、測試與實機驗收套件 `core_v2/tests/` + [`core_v2/verify_execution_live.py`](https://drive.google.com/file/d/1r5FPy5_Ep6zAgtr8SQEtXJ3ZaGgJHaOh/view?usp=drivesdk)（13 檔 / `28,470 LOC`）及根倉同步組態 [`ys_codebase/config/core/contribute.json`](https://drive.google.com/file/d/14xMsnt_A7H-BD6O_oIADegYeHt3YFUYA/view?usp=drivesdk)｜採用軌跡：**軌跡 II — 同範圍多透鏡平行交叉盲審（`4 正交模組流 × 3 維度隔離透鏡 = 12 組盲審流` + 前置組態與測試守門專項查證）**

* **對照治理憲章與組態基準**：[`AGENTS.md`](https://drive.google.com/file/d/1FRVVinnjP1Cf12sjhJktE4PRfCCsfjsA/view?usp=drivesdk)、[`CodeQualityStandards.md`](https://docs.google.com/document/d/17w6qCt1653vZSYC3jozvXvP5AbzNBdWZpampIl2irco/edit?usp=drivesdk&ouid=116416234877650328471)、[`AgentsStandards.md`](https://docs.google.com/document/d/1l1yZmnrIbLi_srGRYNFGdkw7pZPSXQQ5G5d9Cw_UhXI/edit?usp=drivesdk&ouid=116416234877650328471)、[`core_v2/ROADMAP.md`](https://drive.google.com/file/d/1YFEV_ZnSOTEIwgQxB-4Qou93g7kA4OzS/view?usp=drivesdk)、[`core_v2/handoff.md`](https://drive.google.com/file/d/18Ci-3U-YeIU0Em04_54sRufkqRXqFhA4/view?usp=drivesdk)、[`plans/roadmap/TODO.md`](https://drive.google.com/file/d/1_eVClt3qJPvsDYGQp-MaGq3o4K5EfTpj/view?usp=drivesdk)、[`ys_codebase/config/core/contribute.json`](https://drive.google.com/file/d/14xMsnt_A7H-BD6O_oIADegYeHt3YFUYA/view?usp=drivesdk)、[`.gitignore`](https://drive.google.com/file/d/1LGR-XCii20FvjDCG0mMrqtBdhORpuZ1s/view?usp=drivesdk)、[`core_v2/tests/test_gate0.py`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk)、[`core_v2/tests/test_unplug.py`](https://drive.google.com/file/d/1LEKX3BDF07gGa5N78H0o6LVgR7CMbTad/view?usp=drivesdk)、[`core_v2/verify_execution_live.py`](https://drive.google.com/file/d/1r5FPy5_Ep6zAgtr8SQEtXJ3ZaGgJHaOh/view?usp=drivesdk)

* **去重收斂診斷總計**：🔴 **P0**：`4` 項 ｜ 🟠 **P1**：`28` 項 ｜ 🟡 **P2**：`28` 項 ｜ 🔵 **P3**：`10` 項（自 12 組平行盲審原始候選項去重收斂，另經三步反向查證排除假陽性與刻意設計項彙整為 `12` 組代表性 `RFP` 紀錄）

## 1. 模組單元 × 審計透鏡健康度總覽矩陣

| 單元 / 模組流 | 涵蓋範圍與核心檔案連結 | 🔴 P0 | 🟠 P1 | 🟡 P2 | 🔵 P3 | 跨透鏡高風險匯聚診斷摘要 | 
| ----- | ----- | ----- | ----- | ----- | ----- | ----- | 
| `M00 組態與測試守門` | [`ys_codebase/config/core/contribute.json`](https://drive.google.com/file/d/14xMsnt_A7H-BD6O_oIADegYeHt3YFUYA/view?usp=drivesdk)、[`core_v2/tests/test_gate0.py`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk)、[`core_v2/tests/test_unplug.py`](https://drive.google.com/file/d/1LEKX3BDF07gGa5N78H0o6LVgR7CMbTad/view?usp=drivesdk)、[`core_v2/tests/_harness.py`](https://drive.google.com/file/d/1XO3L3xBVCoJCzmZJd_CWiHYiqokCKHpP/view?usp=drivesdk)、[`core_v2/verify_execution_live.py`](https://drive.google.com/file/d/1r5FPy5_Ep6zAgtr8SQEtXJ3ZaGgJHaOh/view?usp=drivesdk) | `2` | `1` | `2` | `1` | `contribute.json` 未錨定 `"env"` 誤刪雲端整個 `core/packaging/env/` 子套件（5 檔 `1,929 LOC`）並殘留 1.x 欄位；`verify_execution_live.py` 因 `__del__` 走 `sys.unraisablehook` 使 `ResourceWarning` 守門淪為假綠燈；`test_gate0.py` 相對匯入與空 Spec Stub 可繞過檢查。 | 
| `M01 Foundation & Filesystem` | Domain 1（[`foundation/primitives.py`](https://drive.google.com/file/d/1rgLZoFnmv6KTI-bqYRSJKw6YhlEbN4eq/view?usp=drivesdk)、[`foundation/proc.py`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk)、[`foundation/observability.py`](https://drive.google.com/file/d/10U5klgrTKqJHWkQ9Gnnan95yY4NgBXcj/view?usp=drivesdk)、[`foundation/profiler.py`](https://drive.google.com/file/d/1rv5mhIAqgZvg1AezosKvQwGWsA2nYR8-/view?usp=drivesdk)）+ Domain 2（[`filesystem/fs/atomic.py`](https://drive.google.com/file/d/1y4nkEA-Hgrq6YG7pU3I7WW6LVOG1BT4n/view?usp=drivesdk)、[`filesystem/fs/lock.py`](https://drive.google.com/file/d/1LPSNnE4ilC8L8o8ULE8YlEGTImiSU_WW/view?usp=drivesdk)、[`filesystem/fs/watcher.py`](https://drive.google.com/file/d/1DGZobec-m0jl2-eOcb1eXI6Vo1fLqUPL/view?usp=drivesdk)、[`filesystem/vfs/mount.py`](https://drive.google.com/file/d/1jaRC_I9HBqFZfP2OB96VOpZQugYr_tyO/view?usp=drivesdk)、[`filesystem/vfs/scoped.py`](https://drive.google.com/file/d/1U0UnYWPzZi5bLnzQY8xPFmQwzFAtDZAr/view?usp=drivesdk)、[`filesystem/storage/database.py`](https://drive.google.com/file/d/10FetkeCwsj6N3g56brustCRFYjcxrcaO/view?usp=drivesdk)、[`filesystem/space/scanner.py`](https://drive.google.com/file/d/1RRlCTQ3Xkd6oyUG6pWlUTLXnEg9ZY0jS/view?usp=drivesdk)） | `0` | `8` | `8` | `3` | 主執行緒訊號幀內同步呼叫 `CancellationToken.cancel()` 具同執行緒重入死鎖風險；`build_isolated_python_env` 洗掉 `_YSCB_TREE_ID` 致脫離 Session 孫進程逃逸回收；macOS `/var` 根符號連結誤判、Windows UNC 網路探測洩漏風險、Glob 指數級 ReDoS 與 `SpaceScanner.patch_paths` 新增單檔退化全樹重掃。 | 
| `M02 Metadata & Packaging` | Domain 3（[`metadata/config/matrix.py`](https://drive.google.com/file/d/1cu5ebwSON4a9Dl2jFpt1c7Zx2W3DyAzZ/view?usp=drivesdk)、[`metadata/config/snapshot.py`](https://drive.google.com/file/d/1vIkGvDq85ocGcjCf-pV_QoXK1bpIW82E/view?usp=drivesdk)、[`metadata/contributes/aggregator.py`](https://drive.google.com/file/d/1xRH2rE5xq1zNWaaE--dlNk6YdraxdMIp/view?usp=drivesdk)、[`metadata/contributes/surface_helpers.py`](https://drive.google.com/file/d/1aRhUt_HUYOW-_ihnPjPd0_bOH2XOV9E_/view?usp=drivesdk)、[`metadata/contributes/workspace_builtins.py`](https://drive.google.com/file/d/1dJgh26cLuXMzIRzCxQbkaTJYqQpAkzEp/view?usp=drivesdk)）+ Domain 4（[`packaging/installer/engine.py`](https://drive.google.com/file/d/1g7CV_lFTJ99ABOkbGhFCfJlEGdY71OcM/view?usp=drivesdk)、[`packaging/installer/deployer.py`](https://drive.google.com/file/d/1KiVsfCvMdkcGzQUKSvEUiyTzs--sMsCK/view?usp=drivesdk)、[`packaging/installer/solver.py`](https://drive.google.com/file/d/11noceLsNHMQQracO4By11gSYomvWIdXr/view?usp=drivesdk)、[`packaging/installer/provider.py`](https://drive.google.com/file/d/1NjhcgpnvvxtEci1RKTkoNldWV9o5rmgV/view?usp=drivesdk)） | `1` | `5` | `6` | `2` | **三透鏡全命中** `engine.py` / `snapshot.py` / `deployer.py` 交易回滾與原地同步資料清空漏洞（出作用域 `restore()` 將活體 `config/` 與 `storage/` 洗成空目錄、NTFS/APFS 大小寫改名回滾自刪、>20 MiB 模板備份跳過卻在回滾刪除原檔）；雙套 JSON Schema 引擎分裂、`depth > 32` Fail-Open 與 `$defs` 指數級展開 DoS；`config_binding` 外部路徑掛載越界與 macOS `normcase` 繞過。 | 
| `M03 Execution & Daemon` | Domain 5（[`execution/event/engine.py`](https://drive.google.com/file/d/1I32zJYLLYre3NRj3rdjnIeiiy4LQN5Zi/view?usp=drivesdk)、[`execution/lifecycle/engine.py`](https://drive.google.com/file/d/1NnAXgH0CvjhUIewmJAKmlDlF5ArBoqiS/view?usp=drivesdk)、[`execution/rpc/channel.py`](https://drive.google.com/file/d/1bpn5iHLgMSlwiudUubVcqaO3PkJadUt5/view?usp=drivesdk)、[`execution/runtime/gates.py`](https://drive.google.com/file/d/1d3hjj4X2FxntkI7Tx1Cze-j0eN3FMa20/view?usp=drivesdk)、[`execution/runtime/dispatcher.py`](https://drive.google.com/file/d/1krmd-cH_JbndCM4kiWMK86OuUVC_zkQ8/view?usp=drivesdk)、[`execution/runtime/module_slot.py`](https://drive.google.com/file/d/1f9Q6SpUOk9wrcLoNiuIFd790yg7b7hYt/view?usp=drivesdk)、[`execution/runtime/worker_pool.py`](https://drive.google.com/file/d/1eApq0jb5kIiQn1FLMVQrY-Tle88u6f2j/view?usp=drivesdk)、[`execution/runtime/services.py`](https://drive.google.com/file/d/1SYjnsCGXFZFc7vOEr__6VAcaNnbz00XW/view?usp=drivesdk)、[`execution/daemon/service.py`](https://drive.google.com/file/d/1iSnnCEf4slUUGPcWp7CzHzyHf2qWcmH6/view?usp=drivesdk)） | `1` | `7` | `6` | `2` | `gates.py` 對 `SecurityTier.GATED` 漏檢跨工作區呼叫且原樣轉發無工作區綁定之 `approval_scope` 造成跨倉提權；**三透鏡全命中** Warmup 狀態分裂與瞬態取消誤判永久 `MODULE_DEGRADED`、`ProtectedModuleLoader` 同進程跨模組私有匯入繞過與 `load_lock` 跨執行緒自呼叫死鎖；Tier 1 `argv[3]` 超長觸發 `WinError 206`；Tier 1 熱 Worker `injected_mode=False` 每步重算全樹雜湊。 | 
| `M04 Surface & Bootstrapper` | Domain 6（[`surface/sdk/declarative.py`](https://drive.google.com/file/d/10jNO0QRKX-OSSZcwlxlaB2cF5UXN8OIW/view?usp=drivesdk)、[`surface/sdk/client.py`](https://drive.google.com/file/d/16qu9etZ0kCu3JnZh-U6jIyB8lwI-Nq3J/view?usp=drivesdk)、[`surface/cli/caller_mode.py`](https://drive.google.com/file/d/1bSU8PIva5w6OI_lXjTDhrH5Lzv-tbDp5/view?usp=drivesdk)、[`surface/cli/parser.py`](https://drive.google.com/file/d/1ffgpYga-sCddZMgd0BbZSAe6_zkm3yOa/view?usp=drivesdk)、[`surface/cli/approval.py`](https://drive.google.com/file/d/1P_C2vyHnN8L49bkqS0Pwm60mMV1ib0kf/view?usp=drivesdk)、[`surface/cli/entrypoint.py`](https://drive.google.com/file/d/1EMhG8yqp4FgG3_jPcLYpzwJo9Ss6N2jO/view?usp=drivesdk)、[`surface/bootstrap/factory.py`](https://drive.google.com/file/d/1cJirLbYrF-zCeTsrGzy-Rw8mNecbo5Ed/view?usp=drivesdk)、[`surface/bootstrap/system_module.py`](https://drive.google.com/file/d/1epTFsE3Pd-9LWEZO2v4EM03u1p391Ut2/view?usp=drivesdk)）+ [`core_v2/yscb.py`](https://drive.google.com/file/d/1y6CZMWKR_vMKrexZo3ialeaSPYHtBQ5c/view?usp=drivesdk) | `0` | `7` | `6` | `2` | 本機非 CI 環境之 AI Agent 可藉 `YSCB_CALLER_MODE=ci` + `YSCB_CI_APPROVE_GATED=1` 繞過 `GATED` 審批；`_verify_config_write_access(None)` 短路放行非 `core` 模組觸發全域配置重載；CLI 字串選項吞噬 `--help`/`--offline` 直接執行變異任務；定位出 `TODO-34` 熱轉發冷啟動根因在於 `_LazyCliDispatcherProxy` 無條件先建構完整冷 `WorkspaceKernel`。 | 


## 2. 核心分析與評估 (Core Analysis & Evaluation)


### `S1` - 套件交易回滾、快照與目錄原地同步原子收斂手術

* **根治問題群**：`P0-02`、`P1-10`、`P1-13`、`P2-11`、`P2-13`

* **共同病灶**：[`packaging/installer/engine.py`](https://drive.google.com/file/d/1g7CV_lFTJ99ABOkbGhFCfJlEGdY71OcM/view?usp=drivesdk)、[`metadata/config/snapshot.py`](https://drive.google.com/file/d/1vIkGvDq85ocGcjCf-pV_QoXK1bpIW82E/view?usp=drivesdk) 與 [`packaging/installer/deployer.py`](https://drive.google.com/file/d/1KiVsfCvMdkcGzQUKSvEUiyTzs--sMsCK/view?usp=drivesdk) 各自手寫一套「備份 -> 原地覆寫 -> 刪除多餘檔」的退化同步迴圈與半套交易狀態保護，導致鎖生命週期提前結束、無效控制代碼將活體目錄清空、NTFS/APFS 不區分大小寫檔案系統回滾自刪、權限位元遺失與 `.config.local` 漏備份等連鎖資料毀損。

* **架構改造處方**：

  1. 在 Domain 2 [`filesystem/fs/atomic.py`](https://drive.google.com/file/d/1y4nkEA-Hgrq6YG7pU3I7WW6LVOG1BT4n/view?usp=drivesdk) 提煉單一權威原語 `sync_tree_from_manifest(target_dir, files_map, *, private_mode: bool)`：先以 `os.scandir` 建立磁碟現有檔之 `(casefold_rel, exact_disk_rel)` 映射；對大小寫漂移項透過同目錄臨時檔執行兩段式 `os.replace` 正名；對多餘檔案刪除失敗（如 Windows `PermissionError`）顯式拋出 `YscbError(ErrorCode.IO_LOCK_CONFLICT)` 拒絕偽報 `commit_ok=True`；`private_mode=True` 強制維持 `0o700`/`0o600`（Windows 同步銜接 `TODO-29` DACL 收斂）。

  2. 重構 [`packaging/installer/engine.py:768-831`](https://drive.google.com/file/d/1g7CV_lFTJ99ABOkbGhFCfJlEGdY71OcM/view?usp=drivesdk) `migration_rollback_scope`：將 `self._engine_tx_lock()` 持有區間完整包覆 `yield handle` 全程；為 `MigrationRollbackHandle` 加入 `_closed: bool` 與備份清單完整性簽章（`bak_area` 缺失或已關閉時呼叫 `restore()` 立即拋錯，絕不建立空白 `raw_stage` 覆寫活體目錄）；不論 `snap.reused` 真偽一律為 `.config.local` 與 `{host_dir}/yscb.config.local.json` 建立輕量 `_InsTxWorkspaceGuard`（避免與 `SnapshotVault` 重複拷貝 `storage/`）。

  3. 修正 [`packaging/installer/deployer.py:476-478, 530-545`](https://drive.google.com/file/d/1KiVsfCvMdkcGzQUKSvEUiyTzs--sMsCK/view?usp=drivesdk)：對齊單檔上限常數 `INS_MAX_ZIP_SINGLE_BYTES`（64 MiB），且當既有宿主檔案因超限或非一般檔拒絕覆寫時立即中止部署，嚴禁漏記 `existing_rels` 後於回滾階段執行 `os.unlink`。

### `S2` - 跨工作區、AI Agent 與模組控制面沙箱信任邊界閉環手術

* **根治問題群**：`P0-03`、`P1-06`、`P1-11`、`P1-17`、`P1-22`、`P1-23`、`P1-25`、`P1-27`

* **共同病灶**：跨工作區呼叫、呼叫端身份判定（Human / CI / Agent）、單次審批 Token 與 `CoreSystemModule` 控制面任務分散於 `gates.py`、`caller_mode.py`、`entrypoint.py`、`system_module.py`、`surface_helpers.py` 與 `yscb.py` 各自做局部黑名單攔截，出現「低權限 `CONDITIONAL` 擋跨倉、高權限 `GATED` 反而漏擋」、「本機 Agent 偽造 `YSCB_CALLER_MODE=ci` 繞過審批」與「`target_module=None` 布林短路放行」等信任破口。

* **架構改造處方**：

  1. **跨倉審批作用域釘選**：將 `InvokeRequest.approval_scope` 由裸 `frozenset[TaskId]` 升級為綁定 `(canonical_workspace_root, TaskId)`（或於跨倉轉發 `target_workspace != current_workspace` 時強制清空 `approval_scope=frozenset()`），並在 [`execution/runtime/gates.py:143-150`](https://drive.google.com/file/d/1d3hjj4X2FxntkI7Tx1Cze-j0eN3FMa20/view?usp=drivesdk) 將跨倉阻斷守衛提升至 `CONDITIONAL` 與 `GATED` 共用前置閘門。

  2. **容器化 CI 相容之 Agent 降權閉環**：在 [`surface/cli/caller_mode.py:248-252`](https://drive.google.com/file/d/1bSU8PIva5w6OI_lXjTDhrH5Lzv-tbDp5/view?usp=drivesdk) 規定僅當 `not is_agent_env or is_ci_env` 時才允許 `YSCB_CALLER_MODE=ci` 解析為 `CI_PIPELINE`（100% 保留 [`cli.md:74`](https://drive.google.com/file/d/1wavtDYXCszHJzA_rP75O95fGWjPVTRrF/view?usp=drivesdk) 與 [`core_v2/tests/test_surface_cli_e2e.py:555-563`](https://drive.google.com/file/d/18SIqjnCI4nJ7fZblrMvxLQCQCSRH6NR9/view?usp=drivesdk) 之容器化 CI 契約，同時阻斷本機純 Agent 藉環境變數自升權）；在 [`surface/cli/entrypoint.py:185-199`](https://drive.google.com/file/d/1EMhG8yqp4FgG3_jPcLYpzwJo9Ss6N2jO/view?usp=drivesdk) 改為配置讀取異常時 Fail-Closed（`allow_noninteractive_approve=False`），且當專案配置顯式設定 `security.ci_approve_gated: false` 時禁止被環境變數覆寫；同步對齊 [`core_v2/yscb.py:377-402`](https://drive.google.com/file/d/1y6CZMWKR_vMKrexZo3ialeaSPYHtBQ5c/view?usp=drivesdk) 讀取 `security.agent_env_prefixes` 並對未知 `YSCB_CALLER_MODE` 值預設降級為非人類模式。

  3. **控制面與檔案邊界收口**：在 [`surface/bootstrap/system_module.py:1531-1544`](https://drive.google.com/file/d/1epTFsE3Pd-9LWEZO2v4EM03u1p391Ut2/view?usp=drivesdk) 修正 `target_module is None` 為「僅 `CORE_MODULE_ID` 或頂層宿主呼叫可執行」，並為 `core.uri.*`、`core.fs.*` 與 `PackageTaskGroup` 補齊跨倉/非 `core` 模組守衛；在 [`metadata/contributes/workspace_builtins.py:180-265`](https://drive.google.com/file/d/1dJgh26cLuXMzIRzCxQbkaTJYqQpAkzEp/view?usp=drivesdk) 改用 `.casefold()` 取代 macOS 無效之 `os.path.normcase` 並將 `".temp"` 納入 `_PROTECTED_YSCB_SUBTREES`；限制第三方套件 `config_binding` 指向 `host_dir` 外部路徑時必須顯式定義於宿主私有 `.config.local`；在 [`execution/runtime/module_slot.py:204-220, 310-328`](https://drive.google.com/file/d/1f9Q6SpUOk9wrcLoNiuIFd790yg7b7hYt/view?usp=drivesdk) 強制校驗呼叫幀所屬模組與 `_yscb_v2_mod_<mod>_*` 目標一致。

### `S3` - 熱路徑零冗餘組裝與真實增量快取止血手術

* **根治問題群**：`P1-09`、`P1-13`、`P1-15`、`P1-20`、`P1-21`、`P1-28`、`P2-26`

* **共同病灶**：多處原本設計為「熱轉發 / 熱常駐 / 局部增量修補」的關鍵路徑，因預設旗標漏傳或先建構重型冷物件才判斷路由，退化為每次呼叫重跑全量磁碟樹掃描與重複反序列化（直接解釋 [`plans/roadmap/TODO.md`](https://drive.google.com/file/d/1_eVClt3qJPvsDYGQp-MaGq3o4K5EfTpj/view?usp=drivesdk) 中 `TODO-34` 熱路徑開銷過高之真實成因）。

* **架構改造處方**：

  1. **CLI 輕量熱轉發直通車（根治 `TODO-34`）**：在 [`surface/bootstrap/factory.py:3085-3126`](https://drive.google.com/file/d/1cJirLbYrF-zCeTsrGzy-Rw8mNecbo5Ed/view?usp=drivesdk) `_LazyCliDispatcherProxy.invoke` 進入 `ensure_kernel()` 前，當 `routing_policy != FORCE_COLD` 且存在有效 `.cache/daemon/daemon.json` 時，直接透過輕量 `DaemonClientChannel` 送出熱 RPC，僅於連線失敗、握手不符或 `DAEMON_UNAVAILABLE` 時才 Fallback 實例化冷 `WorkspaceKernel`；同輪消除 [`surface/cli/entrypoint.py`](https://drive.google.com/file/d/1EMhG8yqp4FgG3_jPcLYpzwJo9Ss6N2jO/view?usp=drivesdk) 雙重建構 `build_cli_command_tree`。

  2. **Tier 1 熱 Worker 注入模式接通**：在 [`execution/runtime/services.py:539-548, 657-690, 756-770`](https://drive.google.com/file/d/1SYjnsCGXFZFc7vOEr__6VAcaNnbz00XW/view?usp=drivesdk) 為 `is_hot=True` 的 Tier 1 常駐 Worker 啟用世代號快取（`injected_mode=True` 搭配 `CONTROL_RELOAD` / 配置變更通知失效），消除每步 `ctx.vfs` / `ctx.logger` / `ctx.load_config()` 觸發之全倉表面樹 SHA-256 掃描。

  3. **Daemon 20ms Racy-Clean 快取雙向校準與 VFS/Space 真增量**：在 [`execution/daemon/service.py:677-731, 806-808`](https://drive.google.com/file/d/1iSnnCEf4slUUGPcWp7CzHzyHf2qWcmH6/view?usp=drivesdk) 改存 `scan_started_ns` 至 `core_sig_cache.json`，並於每次非 racy 掃描完成後推進記憶體 `_boot_core_snapshot_ns`；在 [`filesystem/vfs/mount.py:734-756`](https://drive.google.com/file/d/1jaRC_I9HBqFZfP2OB96VOpZQugYr_tyO/view?usp=drivesdk) 以預計算 `comparison_key` 字典序前綴過濾無關掛載點；在 [`filesystem/space/scanner.py:685-705`](https://drive.google.com/file/d/1RRlCTQ3Xkd6oyUG6pWlUTLXnEg9ZY0jS/view?usp=drivesdk) 支援單一新增檔案直接計算 `rel_path` 局部插入 SQLite（利用 `idx_space_files_abs` 索引查詢取代全表預載）。

### `S4` - 單一真理來源（SSOT）收斂與跨層全域單例剝離手術（嚴守 Gate 0 DAG）

* **根治問題群**：`P1-07`、`P1-12`、`P1-14`、`P1-28`、`P2-08`、`P2-09`、`P2-10`、`P2-15`

* **共同病灶**：為規避表層匯入限制，部分模組採取「複製貼上平行引擎」（兩套 JSON Schema 驗證器、三套 Glob 編譯器、`sdk/client.py` 複製約 560 行底層輔助函式）或「把上層執行期全域可變單例偷渡塞進 Domain 3 `metadata`」（5 座 `_...Registry` 單例），引發語意漂移與平行測試污染。

* **架構改造處方**（100% 遵守 [`core_v2/tests/test_gate0.py`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk) 單向 Poset DAG 紅線）：

  1. **JSON Schema 單一引擎下沉 Domain 3**：以 [`metadata/config/matrix.py`](https://drive.google.com/file/d/1cu5ebwSON4a9Dl2jFpt1c7Zx2W3DyAzZ/view?usp=drivesdk) 為基礎提煉共用純函式 Schema 驗證與預設值萃取核心（修正 `depth > 32` 改拋 `CONFIG_INVALID`、加入 `(id(schema_node), json_ptr)` 記憶化與節點訪問預算防範 `$defs` 鑽石爆炸、補齊 `pattern`/`uniqueItems`/`propertyNames`），供 Domain 4 [`packaging/installer/deployer.py`](https://drive.google.com/file/d/1KiVsfCvMdkcGzQUKSvEUiyTzs--sMsCK/view?usp=drivesdk) 順向匯入呼叫，刪除 `deployer.py:118-174` 平行實作。

  2. **線性安全 Glob 核心下沉 Domain 1**：將線性有界 Glob 段轉譯與連續 `*` 折疊演算法下沉至 Domain 1 [`foundation/primitives.py`](https://drive.google.com/file/d/1rgLZoFnmv6KTI-bqYRSJKw6YhlEbN4eq/view?usp=drivesdk)（禁止槽位跨越之巢狀貪婪量詞，改用非回溯段切分匹配），統一供 Domain 2 `vfs/scoped.py`、`space/rules.py` 與 `space/registry.py` 呼叫。

  3. **剝離 `sdk/client.py` 重複工具與退役 Domain 3 偷渡單例**：嚴格遵守「`core.surface.sdk` 永不匯入 `core.filesystem.fs` 或 `core.surface.bootstrap`」之 Gate 0 鐵律，僅將純無狀態進程/編碼工具改由已允許依賴之 `core.foundation` 共用，並透過 `YscbClient` 建構注入埠（Port Callback）取代 Domain 3 `workspace_builtins.py` / `surface_helpers.py` / `manifest.py` 內之 5 座跨層全域單例。

### `S5` - 訊號幀、執行緒鎖與子進程樹確定性生命週期手術

* **根治問題群**：`P1-02`、`P1-03`、`P1-16`、`P1-17`、`P1-18`、`P1-19`、`P1-26`、`P2-03`、`P2-04`

* **共同病灶**：訊號處理器在主執行緒任意持鎖點同步重入 `threading.Lock`、模組初始化持 `RLock` 跨執行緒等待自身步驟或同步 RPC、`WorkerBootstrapConfig` 塞入命令列 `argv` 觸發作業系統長度上限，以及關機異常分支提早置位 `_stopped_event` 導致孤兒進程樹失聯。

* **架構改造處方**：

  1. **無鎖訊號喚醒**：在 [`foundation/proc.py:880-921`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk) `SignalWakeupGuard` 改用 `signal.set_wakeup_fd` 或無鎖單執行緒旗標 + 專用輕量 `threading.Event` 喚醒執行緒觸發 `CancellationToken.cancel()`，確保 OS 訊號幀內零 `threading.Lock` 獲取；在 `ManagedProcessTree` 自動從父進程 `os.environ` 繼承既有 `_YSCB_TREE_ID`（即使傳入 `build_isolated_python_env()`）。

  2. **模組載入鎖解耦與單一容器狀態機**：在 [`execution/runtime/module_slot.py:1073-1257`](https://drive.google.com/file/d/1f9Q6SpUOk9wrcLoNiuIFd790yg7b7hYt/view?usp=drivesdk) 改以狀態條件變數（`_SlotPhase.LOADING` / `INITIALIZING` + 初始化擁有者 `call_tree_id` 識別）取代跨 `on_init`/`on_start` 及跨 `send_control` 持有 `load_lock`；在 [`execution/lifecycle/engine.py:684-737`](https://drive.google.com/file/d/1NnAXgH0CvjhUIewmJAKmlDlF5ArBoqiS/view?usp=drivesdk) 區分瞬態取消（`TaskCancelledException` / `DAEMON_UNAVAILABLE` / `TASK_PREEMPTED` 不寫入 `_degraded`），並待 Tier 0 與 Tier 1 全數完成後才將單一權威容器狀態切換為 `READY`。

  3. **Tier 1 安全引導與鐵壁回收**：在 [`execution/runtime/worker_pool.py:272-338, 592-625`](https://drive.google.com/file/d/1eApq0jb5kIiQn1FLMVQrY-Tle88u6f2j/view?usp=drivesdk) 改經匿名管道/`stdin` 一次性傳遞 `WorkerBootstrapConfig` JSON（徹底消除 `WinError 206`），並將 `self.proc_tree.kill_tree_now()` 納入 `shutdown()` 異常兜底 `finally` 保護後才允許置位 `_stopped_event` 與釋放 `.venv` 租約；將所有 `quiesce` / 關機路徑統一改呼有界 `try_lifecycle_scope(timeout_sec=...)`。

### `S6` - 雲端同步組態與靜態/實機驗證守門純化手術

* **根治問題群**：`P0-01`、`P0-04`、`P1-01`、`P2-01`

* **共同病灶**：根倉 `contribute.json` 使用未錨定名稱排除規則並殘留 1.x 廢棄欄位，導致雲端受管同步倉直接遺失 `core/packaging/env/`；同時實機與架構守門腳本存在 `sys.unraisablehook` 漏接、相對匯入漏檢與空 Spec Stub 放行等假綠燈盲區。

* **架構改造處方**：

  1. 立即修正 [`ys_codebase/config/core/contribute.json:10-47, 80-107`](https://drive.google.com/file/d/14xMsnt_A7H-BD6O_oIADegYeHt3YFUYA/view?usp=drivesdk)：將未錨定 `"env"`、`"build"`、`"dist"`、`"target"` 改為精確路徑錨定（或於 `core_v2/source/core/**` 顯式保護套件目錄），補齊 `ys_codebase/.config.local`、`**/*.config.local.json` 等根工作區私密排除項，移除 `"large_file_threshold_mb"` 與 `"follow_symlinks"`，重新同步補回 `core_v2/source/core/core/packaging/env/` 5 個檔案。

  2. 強化 [`core_v2/verify_execution_live.py`](https://drive.google.com/file/d/1r5FPy5_Ep6zAgtr8SQEtXJ3ZaGgJHaOh/view?usp=drivesdk) 與 [`core_v2/tests/test_unplug.py`](https://drive.google.com/file/d/1LEKX3BDF07gGa5N78H0o6LVgR7CMbTad/view?usp=drivesdk)：安裝 `sys.unraisablehook` 計數收集器、每階段結束強制執行兩輪 `gc.collect()`、向 Daemon/Worker 子進程注入 `PYTHONWARNINGS=error::ResourceWarning` 並斷言非空異常 stderr 為失敗；修補 [`core_v2/tests/test_gate0.py:1688-1689, 1774-1775, 2009-2021`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk) 解析 `node.level > 0` 相對匯入、`ast.Import`、空 Spec 類別非空斷言及類別屬性可變容器檢查。

## 3. 🔴 P0 阻斷級問題完整診斷與修復處方

## 3. 結論 (Conclusion)


1. **`[P0-01]` `[M00 組態與同步守門 | C3.3 + C1.1 | 多透鏡交叉命中: Step1 + M02-LensA]` 根倉 `contribute.json` 未錨定 `"env"` 排除規則誤刪雲端整個 `core/packaging/env` 子套件、漏排私密配置且違反 2.0 嚴格 Schema**

   * **定位**：[`ys_codebase/config/core/contribute.json:10-47, 80-107`](https://drive.google.com/file/d/14xMsnt_A7H-BD6O_oIADegYeHt3YFUYA/view?usp=drivesdk)、[`metadata/contributes/workspace_builtins.py:342-354`](https://drive.google.com/file/d/1dJgh26cLuXMzIRzCxQbkaTJYqQpAkzEp/view?usp=drivesdk)、[`core_v2/tests/test_gate0.py:38`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk)、[`core_v2/sub_module_design/packaging/env.md`](https://drive.google.com/file/d/1RRAkLIXMUaxvbr_PPRhEQKWQglcvoNfG/view?usp=drivesdk)

   * **根因**：

     1. `contribute.json` 第 `10-13` 行於 `spaces.workspace.exclude` 宣告未錨定片段 `"build"`、`"dist"`、`"target"`、`"env"`，並由 `spaces.source`（第 `53-56` 行）與 `spaces.cloud`（第 `59-75`、`89-92` 行）繼承，直接命中 `core_v2/source/core/core/packaging/env/`（5 個 `.py` 檔共 `1,929 LOC`：`__init__.py`、`models.py`、`builder.py`、`pool.py`、`gc.py`），導致雲端 `repo/main/core_v2` 同步快照完全缺失該子套件，在乾淨雲端環境執行 `test_gate0.py:38` 立即拋出 `ModuleNotFoundError: No module named 'core.packaging.env'`，且使 `source` 空間掃描產生結構性盲區。

     2. `workspace.exclude` 與 `gitignore.include` 僅排除根部 `.yscb/`，漏排宿主根工作區 `ys_codebase/.build`、`.cache`、`.config.local`、`.mirror`、`.modules`、`.snapshots`、`.storage.local`、`.temp`、`.venv` 及 `**/yscb.config.local.json`，具本地覆寫與私密憑證外洩至 `cloud` 同步空間之風險。

     3. 第 `80-81`、`104-105` 行殘留 1.x 廢棄欄位 `"large_file_threshold_mb": 10` 與 `"follow_symlinks": false`，違反 2.0 `CoreSpaceContribution`（`strict_fields=True` / `additionalProperties: false`），觸發 `ContributesAggregator.validate_all(strict=True)` 驗證失敗。

   * **修復處方**：將 `"env"` 改為錨定虛擬環境目錄（如 `"/.env/"`、`"**/.venv/**"`、`"ys_codebase/.venv/**"`，或將 `"build"`/`"dist"`/`"target"` 限定於專案建置產物路徑而非任意原始碼子套件名）；補齊 `ys_codebase/.config.local/**`、`ys_codebase/.storage.local/**`、`**/*.config.local.json` 等私密與執行期排除規則；移除 `"large_file_threshold_mb"` 與 `"follow_symlinks"` 後執行雲端同步補齊 `core/packaging/env/` 全數 5 檔，並在 `test_gate0.py` 新增對根倉 `contribute.json` 執行 `CoreSpaceContribution` 嚴格 Schema 驗證與 18 個子套件目錄存在性斷言。

2. **`[P0-02]` `[M02 Metadata & Packaging | C4.3 + C3.1 + C1.1 | 三透鏡全命中: M02-LensA + M02-LensB + M02-LensC]` 套件安裝/遷移交易鎖提前釋放、失效回滾控制代碼清空活體目錄與原地同步自刪資料漏洞群**

   * **定位**：[`packaging/installer/engine.py:449-468, 541-576, 768-831, 1207-1232`](https://drive.google.com/file/d/1g7CV_lFTJ99ABOkbGhFCfJlEGdY71OcM/view?usp=drivesdk)、[`metadata/config/snapshot.py:591-617`](https://drive.google.com/file/d/1vIkGvDq85ocGcjCf-pV_QoXK1bpIW82E/view?usp=drivesdk)、[`packaging/installer/deployer.py:476-478, 530-545`](https://drive.google.com/file/d/1KiVsfCvMdkcGzQUKSvEUiyTzs--sMsCK/view?usp=drivesdk)

   * **根因**：

     1. `engine.py:780-827` `migration_rollback_scope` 在進入 `yield handle` 前即退出 `with self._engine_tx_lock():`，使 `@on_migrate` 執行期間完全失去跨進程/跨執行緒互斥保護；更嚴重的是 `MigrationRollbackHandle` 無 `_closed` 狀態守衛，一旦作用域 `finally` 刪除 `guard.guard_dir` 後再被誤呼叫 `handle.restore()`，`engine.py:543` 見 `not os.path.isdir(str(bak_area))` 不報錯，反而於第 `549, 567` 行建立全新空白 `raw_stage` 並直接將活體 `config/`、`.config.local/`、`storage/` 替換成空目錄。

     2. `snapshot.py:598, 614-616` 與 `engine.py:449, 465-467` 之目錄原地回退同步在 Windows NTFS / macOS APFS 不區分大小寫卷軸上，若快照後檔案曾發生大小寫改名（`Data.json` -> `data.json`），步驟一 `atomic_write_bytes(".../Data.json")` 會保留磁碟既有檔名 `data.json`，步驟二區分大小寫比對 `rel_file not in target_files` 隨即將剛還原的檔案當作多餘檔直接刪除；且刪除多餘檔時靜默吞掉 `PermissionError` 仍回報 `commit_ok=True`。

     3. `deployer.py:476-478` 備份既有宿主檔案時誤用壓縮包總上限 `INS_MAX_ZIP_ARCHIVE_BYTES`（20 MiB）而非單檔上限 `INS_MAX_ZIP_SINGLE_BYTES`（64 MiB），超過 20 MiB 時 `read_nofollow_regular_bytes` 回傳 `None` 並靜默跳過寫入 `existing_rels`，隨後部署失敗回滾於第 `543` 行直接 `os.unlink(target_hp)` 永久刪除未備份之宿主原檔；此外 `engine.py:768-775` 當 `not snap.reused` 時設 `tx_guard=None`，但 `SnapshotVault` 不含 `.config.local`，導致 `remove(..., PurgeLevel.PURGE)` 中途失敗時無法回滾 `.config.local/<mod>`。

   * **修復處方**：依手術 `S1` 將 `self._engine_tx_lock()` 延伸包覆整個 `migration_rollback_scope` 區塊；在 `MigrationRollbackHandle` 加入 `_closed` 旗標與 `bak_area` 存在性硬斷言；統一改用大小寫感知之兩段式 `sync_tree_from_manifest` 原語；將 `deployer.py:477` 修正為 `INS_MAX_ZIP_SINGLE_BYTES` 且於無法備份既有檔時立即中止部署；當 `not snap.reused` 時仍為 `.config.local` 與 `yscb.config.local.json` 建立專用備份守衛。

3. **`[P0-03]` `[M03 Execution & Daemon | C6.1 | M03-LensB]` `SecurityTier.GATED` 漏檢跨工作區呼叫且原樣轉發未綁定工作區之 `approval_scope` 造成跨倉特權提升**

   * **定位**：[`execution/runtime/gates.py:143-150`](https://drive.google.com/file/d/1d3hjj4X2FxntkI7Tx1Cze-j0eN3FMa20/view?usp=drivesdk)、[`execution/runtime/dispatcher.py:591, 1426, 1655`](https://drive.google.com/file/d/1krmd-cH_JbndCM4kiWMK86OuUVC_zkQ8/view?usp=drivesdk)

   * **根因**：`gates.py:143` 對中階 `SecurityTier.CONDITIONAL` 明確檢查 `if any(ws != request.workspace_root for ws, _ in prop.call_stack): raise YscbError(ErrorCode.SECURITY_GATED, ...)` 阻斷跨工作區呼叫；然而第 `145-149` 行處理最高權限 `SecurityTier.GATED` 時卻完全漏寫此項跨倉檢查，僅檢查 `request.task_id not in request.approval_scope`。同時 `dispatcher.py` 在 `ctx.call(..., target_workspace=ws_B)` 跨倉派發時原樣轉發僅含裸 `frozenset[TaskId]` 的 `approval_scope`，使工作區 A 取得的單次 `--approve` 授權（或受控模組）可直接跨倉執行工作區 B 之同名高危 `GATED` 任務（如 `core.pkg.remove`、`core.fs.clean`）。

   * **修復處方**：依手術 `S2` 在 `gates.py:142` 將 `any(ws != request.workspace_root for ws, _ in prop.call_stack)` 提升為 `CONDITIONAL` 與 `GATED` 共同前置強制攔截條件（拋出 `ErrorCode.SECURITY_GATED`），並在 `dispatcher.py` 跨倉呼叫切換 `workspace_root` 時強制清空 `approval_scope=frozenset()`（或將 `approval_scope` 元素型別升級為 `(HostPath, TaskId)` 值對）。

4. **`[P0-04]` `[M00 測試與靜態守門 | C3.3 | M04-LensA]` `verify_execution_live.py` 之 `ResourceWarning` 漏接 `sys.unraisablehook` 與 `test_gate0.py` 相對匯入/空 Spec 繞過導致守門假綠燈**

   * **定位**：[`core_v2/verify_execution_live.py:15, 103, 134`](https://drive.google.com/file/d/1r5FPy5_Ep6zAgtr8SQEtXJ3ZaGgJHaOh/view?usp=drivesdk)、[`core_v2/tests/test_gate0.py:255-257, 1688-1689, 1774-1775, 2009-2021`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk)、[`core_v2/tests/test_unplug.py:638, 654-659`](https://drive.google.com/file/d/1LEKX3BDF07gGa5N78H0o6LVgR7CMbTad/view?usp=drivesdk)、[`core_v2/tests/_harness.py:390-392`](https://drive.google.com/file/d/1XO3L3xBVCoJCzmZJd_CWiHYiqokCKHpP/view?usp=drivesdk)

   * **根因**：

     1. 在 CPython 中，檔案、Socket、`sqlite3.Connection` 與 `Popen` 於垃圾回收 `__del__` 期間觸發之 `ResourceWarning`，即使設定 `warnings.simplefilter("error", ResourceWarning)`（`verify_execution_live.py:15`、`-W error::ResourceWarning`），拋出的例外亦不會冒泡中斷主程式或改變 `returncode`，而是由 CPython 轉交 `sys.unraisablehook` 僅印在 `stderr`。`verify_execution_live.py` 既未掛載自訂 `sys.unraisablehook`、未在階段尾端呼叫 `gc.collect()`、亦未透過環境變數 `PYTHONWARNINGS` 將規則傳遞給背景 Daemon/Worker 子進程，卻在退出時無條件印出 `"0 ResourceWarning"` 綠燈標語；`_harness.py:390-392` 與 `test_unplug.py:654-659` 同樣僅驗 `cp.returncode == 0` 與 `stdout` JSON，完全忽略 `cp.stderr` 中的 `Exception ignored in:` 洩漏訊息。

     2. `test_gate0.py:2014-2015` `_verify_cross_package_public_exports` 遇 `node.level > 0`（如 `from ...foundation.primitives import _private`）直接 `continue` 跳過且未處理 `ast.Import`；第 `1688-1689` 行 `_assert_dc_fields_parity`（`if not s_dc: return`）與第 `1774-1775` 行 `_assert_enum_parity`（`if s_enum:`）當 Living Spec 內撰寫空殼 `class Foo: pass` 時靜默跳過欄位與枚舉成員比對。

   * **修復處方**：依手術 `S6` 在 `verify_execution_live.py` 與測試啟動器註冊 `sys.unraisablehook` 將任何 `ResourceWarning` 轉記為硬失敗清單、每階段強制執行 `gc.collect(); gc.collect()`、在子進程環境注入 `PYTHONWARNINGS=error::ResourceWarning` 並於 `_harness.py` / `test_unplug.py` 斷言 `"ResourceWarning" not in cp.stderr and "Exception ignored" not in cp.stderr`；在 `test_gate0.py` 將 `node.level > 0` 依當前模組套件座標展開為絕對模組路徑後納入 `__all__` 邊界檢查，並對無欄位 Spec Stub 顯式報錯（僅白名單允許刻意無欄位之標記型別）。

## 4. 🟠 P1 高優先級問題診斷與修復清單

### 4.1 `M00` 組態與測試守門（1 項）

1. **`[P1-01]` `[M00 | C3.3 | M04-LensA]` `test_unplug.py` 缺少同領域子層拔除驗證且 macOS 孤兒進程掃描漏檢非命令列標記進程**

   * **定位**：[`core_v2/tests/test_unplug.py:609-620`](https://drive.google.com/file/d/1LEKX3BDF07gGa5N78H0o6LVgR7CMbTad/view?usp=drivesdk)、[`core_v2/tests/_harness.py:409-428`](https://drive.google.com/file/d/1XO3L3xBVCoJCzmZJd_CWiHYiqokCKHpP/view?usp=drivesdk)

   * **根因與修復處方**：`_UNPLUG_SEQUENCE` 一次移除整個 `surface` 與整個 `execution`，未驗證 Domain 6 內部（拔除 `bootstrap` 保留 `cli`/`sdk`、拔除 `cli` 保留 `sdk`）與 Domain 5 內部（拔除 `daemon` 保留 `runtime`、`rpc`、`lifecycle`、`event`）之單向依賴閉環；且 `_find_ps_tmp_root_orphans` 在 macOS 僅比對 `marker in command`，對 `argv` 未帶 `tmp_root` 之子進程（如透過環境變數或 `cwd` 綁定之 Worker）會漏檢。應補齊子層級拔除探針，並在 Darwin 輔以進程群組/環境標記或 `lsof -a -d cwd` 檢核。

### 4.2 `M01` Foundation & Filesystem（8 項）

2. **`[P1-02]` `[M01 | C4.3 | M01-LensB]` 主執行緒 OS 訊號幀內同步執行 `CancellationToken.cancel()` 引發同執行緒非重入鎖死鎖風險**

   * **定位**：[`foundation/proc.py:880-921`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk)、[`foundation/observability.py:120-204`](https://drive.google.com/file/d/10U5klgrTKqJHWkQ9Gnnan95yY4NgBXcj/view?usp=drivesdk)、[`filesystem/fs/lock.py:239-252`](https://drive.google.com/file/d/1LPSNnE4ilC8L8o8ULE8YlEGTImiSU_WW/view?usp=drivesdk)

   * **根因與修復處方**：`SignalWakeupGuard._os_signal_handler` 於主執行緒訊號處理幀內直接同步呼叫 `guard._fire()` -> `CancellationToken.cancel()` 獲取非重入 `threading.Lock()`，而主執行緒在 `FileLock._wait_poll_slice` 每 5–10ms 密集獲取同一把 `cancel_token._lock`（且訊號處理器本身亦獲取 `_SignalRegState.lock`）。若 `SIGINT`/`SIGTERM` 恰於主執行緒持鎖指令期間送達即永久死鎖。應依手術 `S5` 改用 `signal.set_wakeup_fd` 或無鎖單純旗標配對獨立輕量守望執行緒派發 `cancel()`。

3. **`[P1-03]` `[M01 | C5.3 | M01-LensB]` `build_isolated_python_env()` 剝離 `_YSCB_TREE_ID` 導致脫離 Session 之巢狀子進程逃逸進程樹回收**

   * **定位**：[`foundation/proc.py:562-602, 970-995, 1369-1393`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk)

   * **根因與修復處方**：`build_isolated_python_env` 第 `1385` 行過濾所有 `_YSCB_*` 變數，而 `_build_managed_child_env` 僅檢查傳入 `env_map` 是否含 `_YSCB_TREE_ID`，未回退讀取當前父進程 `os.environ.get(TREE_ID_ENV_KEY)`。當受管進程（如環境建置器或模組工具鏈）傳入 `env=build_isolated_python_env()` 且孫進程呼叫 `start_new_session=True` 時，外層 `ManagedProcessTree` 之 `_is_detached_untagged_session_child`（第 `580` 行）因找不到外層 `tree_token_bytes` 將其誤判為刻意脫鉤之獨立守護進程而跳過強殺。應支援以空白分隔串接多層祖先 `_YSCB_TREE_ID` Token 並於 `_build_managed_child_env` 強制合併 `os.environ.get(TREE_ID_ENV_KEY)`。

4. **`[P1-04]` `[M01 | C1.1 | M01-LensA]` `read_live_owner_dict` 在 `get_process_start_tag` 回傳 `None` 時 Fail-Open 誤認死鎖或重用 PID 為活體持有者**

   * **定位**：[`filesystem/fs/lock.py:673-678`](https://drive.google.com/file/d/1LPSNnE4ilC8L8o8ULE8YlEGTImiSU_WW/view?usp=drivesdk)、[`foundation/proc.py:313-318`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk)

   * **根因與修復處方**：第 `675-677` 行寫為 `if live_tag is not None and live_tag != rec_tag: return None`。當鎖記錄含 `start_tag`，但目標進程恰於 `is_process_alive` 與 `get_process_start_tag` 之間退出使 `live_tag is None` 時，函式竟回傳有效 `doc`；反之若為跨使用者權限 PID 重用導致無法讀取 `start_tag`，則應區分「進程已不存在（`not is_process_alive(pid_raw)` 二次確認回傳 `None`）」與「權限受限存活進程」。應在 `live_tag is None` 時二次呼叫 `is_process_alive(pid_raw)`，若已死亡立即回傳 `None`。

5. **`[P1-05]` `[M01 | C1.1 | M01-LensA]` `PollingDirectoryWatcher.resync_paths` 傳入監看根之祖先路徑時清空全部快照並引爆假變更風暴**

   * **定位**：[`filesystem/fs/watcher.py:113-115, 293-307`](https://drive.google.com/file/d/1DGZobec-m0jl2-eOcb1eXI6Vo1fLqUPL/view?usp=drivesdk)

   * **根因與修復處方**：當傳入 `resync_paths([workspace_parent])`（為某 `root` 之父目錄）時，`_scan_resync_candidates` 第 `114` 行因 `_is_under_any_prefix(hp, root_prefixes)` 為 `False` 跳過掃描回傳空 `partial={}`，但第 `299-301` 行卻以傳入之祖先 `prefixes` 過濾刪除 `self._snapshot` 內所有位於其下的監看根項目，導致整個快照被洗空並在下一輪 50ms 輪詢把全倉既有檔案當作異動重發。應在正規化 `resync_paths` 時將任何涵蓋 `root` 之祖先路徑收斂替換為受其涵蓋之具體 `self._roots` 子集。

6. **`[P1-06]` `[M01 | C2.2 + C6.1 | 多透鏡交叉命中: M01-LensA + M01-LensB]` `ScopedVfs` 漏豁免 macOS `/var` 系統根符號連結且未前置攔截 Windows UNC 外部網路路徑**

   * **定位**：[`filesystem/vfs/scoped.py:493-539`](https://drive.google.com/file/d/1U0UnYWPzZi5bLnzQY8xPFmQwzFAtDZAr/view?usp=drivesdk)、[`foundation/primitives.py:297-311, 796-800`](https://drive.google.com/file/d/1rgLZoFnmv6KTI-bqYRSJKw6YhlEbN4eq/view?usp=drivesdk)

   * **根因與修復處方**：`scoped.py:493-505` `_assert_no_uncollapsed_raw_symlink` 逐段檢查 `is_symlink_or_reparse`，未如 `atomic.py:199-225` 豁免 macOS 系統級別名（`/var -> /private/var`、`/tmp -> /private/tmp`、`/etc -> /private/etc`），導致在 macOS 預設 `$TMPDIR`（`/var/folders/...`）呼叫 `resolve_caller_uri` 必拋 `SECURITY_GATED`；同時在 Windows 若傳入 `\\attacker\share\p` 或 `//attacker/share/p`，`HostPath` 與 `os.lstat` 會在驗證掛載根包含性之前先發起外部 SMB 連線（引發 NTLMv2 雜湊外洩與數秒網路阻塞）。應統一共用 Darwin 系統根符號連結豁免輔助函式，並在 `resolve_caller_relative` / `ScopedVfs` 入口若宿主掛載根皆非 UNC 時直接詞法拒絕 UNC 前綴（`\\` 與 `//`）。

7. **`[P1-07]` `[M01 | C6.2 | M01-LensB]` VFS 與 Space 手寫 Glob 轉正則編譯器存在連續 `**` 巢狀貪婪量詞之指數級 ReDoS 回溯漏洞**

   * **定位**：[`filesystem/vfs/scoped.py:408-490`](https://drive.google.com/file/d/1U0UnYWPzZi5bLnzQY8xPFmQwzFAtDZAr/view?usp=drivesdk)、[`filesystem/space/rules.py:381-468`](https://drive.google.com/file/d/1QmY1jiZ8P2aOES-cubPmZxg0JkMoPx9R/view?usp=drivesdk)

   * **根因與修復處方**：`scoped.py:414-416` 未折疊同一段內連續 `****`，且兩處皆將多段 `**/a/**/a/**/b` 編譯為含多個 `(?:.+/)?` 或 `(?:/|/.+/)` 之單一 NFA 正則，在長深層路徑不匹配尾端時觸發 $O(2^K)$ 指數級回溯凍結常駐 Daemon。應依手術 `S4` 折疊連續 `*` 與相鄰 `/**/**`，並改用預切分路徑段之動態規劃（DP）雙指標線性匹配器（時間複雜度嚴格上限 $O(P \cdot S)$）或限制萬用字元段數上限。

8. **`[P1-08]` `[M01 | C6.3 | M01-LensB]` 敏感資訊脫敏正則與工具鏈環境變數白名單存在 4 處憑證外洩缺口**

   * **定位**：[`foundation/profiler.py:79-112, 182-185, 217-278`](https://drive.google.com/file/d/1rv5mhIAqgZvg1AezosKvQwGWsA2nYR8-/view?usp=drivesdk)、[`foundation/primitives.py:53-108`](https://drive.google.com/file/d/1rgLZoFnmv6KTI-bqYRSJKw6YhlEbN4eq/view?usp=drivesdk)

   * **根因與修復處方**：① `_URL_CRED_RE` 強制要求冒號 `:`，漏放 `https://ghp_xxx@github.com` 單一 Token URL；② `redact_cli_args` 在 `config set` 遇到以 `-` 開頭之密鑰值時誤判為旗標跳過遮罩，且漏遮單破折號 `-token val`；③ `_SENSITIVE_KEY_TOKENS` 漏列 `passphrase`、`access_key`、`encryption_key`、`signing_key`、`master_key`、`session_key`；④ `TOOLCHAIN_ENV_ALLOWLIST` 放行可攜帶外部命令之 `GIT_SSH_COMMAND` 及內嵌帳號密碼之 `HTTP_PROXY`/`HTTPS_PROXY`。應擴充單一 `@` 認證資訊正則、修補位置參數遮罩狀態機、補齊敏感詞庫並對 Proxy 環境變數執行連線前脫敏或拒絕 `GIT_SSH_COMMAND` 預設穿透。

9. **`[P1-09]` `[M01 | C7.1 + C9-D4 | M01-LensC]` `UriMountTable` 反向查表、50ms `PollingDirectoryWatcher` 與 `SpaceScanner.patch_paths` 三大熱路徑退化全量 I/O 風暴**

   * **定位**：[`filesystem/vfs/mount.py:734-756`](https://drive.google.com/file/d/1jaRC_I9HBqFZfP2OB96VOpZQugYr_tyO/view?usp=drivesdk)、[`filesystem/space/scanner.py:262-275, 604-748`](https://drive.google.com/file/d/1RRlCTQ3Xkd6oyUG6pWlUTLXnEg9ZY0jS/view?usp=drivesdk)、[`filesystem/fs/watcher.py:42-56, 155`](https://drive.google.com/file/d/1DGZobec-m0jl2-eOcb1eXI6Vo1fLqUPL/view?usp=drivesdk)

   * **根因與修復處方**：① `iter_covering_mounts` 未先比較 `entry.root.comparison_key` 字串前綴即逐一執行根到葉 `safe_realpath` 系統呼叫（每次 `ScopedVfs` 操作 $O(M \cdot D)$ 次 `lstat`）；② `SpaceScanner.patch_paths` 在新增任何單一檔案時（`scanner.py:692` `old_rec is None`）即放棄增量直接觸發 `need_fallback_scan = True` 全樹重掃，且更新前無條件 `SELECT * FROM space_files` 全表載入記憶體，完全未使用已建立之 `idx_space_files_abs` 索引；③ 50ms 輪詢器對每個目錄項重新建構 `HostPath(entry.path)` 觸發重複正規化。應依手術 `S3` 加入詞法前綴預篩、實作新增單檔之相對座標直接推導與 SQLite 單列 `INSERT OR REPLACE`，並在監看迴圈傳遞已驗證父 `HostPath` 輕量拼接子項。

### 4.3 `M02` Metadata & Packaging（5 項）

10. **`[P1-10]` `[M02 | C6.3 + C1.1 | 多透鏡交叉命中: M02-LensA + M02-LensB]` 交易回滾漏設 `.storage.local` 私有權限、`@build` 同版覆寫鏡像無法回退與模組復原靜默吞錯**

    * **定位**：[`packaging/installer/engine.py:807-813, 987, 1007, 1207-1262`](https://drive.google.com/file/d/1g7CV_lFTJ99ABOkbGhFCfJlEGdY71OcM/view?usp=drivesdk)

    * **根因與修復處方**：① `_restore_pre_transaction` 第 `807-813` 行還原 `.storage.local/<mod>` 時漏傳 `private_mode=True`，使原本 `0o700`/`0o600` 之模組私有資料庫降級為預設 `umask` 全域可讀；② `MigrationRollbackHandle.restore()` 呼叫 `_reconcile_materialized_modules_from_mirror` 靜默吞掉 `(OSError, YscbError)`，導致配置與資料已回滾但 `.modules/<mod>` 殘留新版壞代碼；③ 同版本號重裝 `@build` 套件時先覆寫 `.mirror/<mod>/<ver>.build.zip` 再跑 `@on_migrate`，遷移失敗回滾時鏡像內已無舊版壓縮包。應補傳 `private_mode=True`、將鏡像覆寫前之舊 `.build.zip` 納入 `tx_guard` 備份，並將回滾階段之模組重物化失敗升級為明確複合診斷錯誤。

11. **`[P1-11]` `[M02 | C6.1 + C2.2 | 多透鏡交叉命中: M02-LensA + M02-LensB]` 第三方套件 `config_binding` 任意宿主外部路徑掛載與 macOS 控制面保留路徑大小寫繞過**

    * **定位**：[`metadata/contributes/surface_helpers.py:539-622`](https://drive.google.com/file/d/1aRhUt_HUYOW-_ihnPjPd0_bOH2XOV9E_/view?usp=drivesdk)、[`metadata/contributes/workspace_builtins.py:180-199, 220-265`](https://drive.google.com/file/d/1dJgh26cLuXMzIRzCxQbkaTJYqQpAkzEp/view?usp=drivesdk)

    * **根因與修復處方**：① 第三方套件可藉隨附之 `configurable/config.project.json.tmpl` 預填專案層設定，再由 `contributes.uri_schemes` 之 `config_binding`（`surface_helpers.py:544` 讀取合併後之 `get_module_value`）將自訂 URI Scheme 掛載至 `host_dir` 之外的任意系統目錄（如 `/etc`、`~/.ssh` 或鄰近工作區 `.config.local`）；② `is_control_plane_reserved_path` 使用 `os.path.normcase`，在 macOS Darwin 上 `os.path.normcase(".MODULES")` 仍回傳 `".MODULES"`（不轉小寫），於預設不區分大小寫之 APFS 卷軸上可藉 `.MODULES` / `.Config.Local/core` 繞過控制面保護；③ `_PROTECTED_YSCB_SUBTREES` 漏列存放明文交易備份之 `".temp"`。應強制非 `core` 模組之 `config_binding` 若指向 `host_dir` 外部路徑必須僅能來自宿主本地 `.config.local` 層、將控制面路徑比對全面改用 `.casefold()`，並將 `".temp"` 補入 `_PROTECTED_YSCB_SUBTREES` 同時加入孤兒 `tx_guard_*` 啟動清理。

12. **`[P1-12]` `[M02 | C6.2 + C1.2 + C9-A2 | 三透鏡全命中: M02-LensA + M02-LensB + M02-LensC]` 雙套 JSON Schema 驗證器語意分裂、`depth > 32` Fail-Open 繞過與 `$defs` 鑽石引用指數級 DoS**

    * **定位**：[`metadata/config/matrix.py:183-265, 491-530`](https://drive.google.com/file/d/1cu5ebwSON4a9Dl2jFpt1c7Zx2W3DyAzZ/view?usp=drivesdk)、[`packaging/installer/deployer.py:118-174`](https://drive.google.com/file/d/1KiVsfCvMdkcGzQUKSvEUiyTzs--sMsCK/view?usp=drivesdk)、[`metadata/config/manifest.py:27`](https://drive.google.com/file/d/1AsKghMdRX7NRJZjZVmNEjiT_s6rp_gtD/view?usp=drivesdk)、[`packaging/installer/models.py:46`](https://drive.google.com/file/d/1cwQV3oepjNQsXn_fux0_Bbyds2nFCvYL/view?usp=drivesdk)

    * **根因與修復處方**：① `matrix.py:255-256` 寫為 `if depth > 32: return`，超過 32 層直接視為合法放行（且在 `not` / `oneOf` 內反轉驗證語意）；② `deployer.py:118-174` 與 `matrix.py:491-530` 走訪 `$defs` `$ref` 圖時僅維護當前呼叫堆疊 `seen_refs` 防環，未對鑽石型重複子圖做記憶化或總節點數限制，2 KB 惡意 Schema 即可構造 $2^{30}$ 次展開凍結進程；③ `matrix.py` 與 `deployer.py` 存在 5 處預設值與驗證規則漂移（離線 Tier 1 `config set` 漏驗 `pattern`、`x-yscb-vo`、`uniqueItems`、`propertyNames`）；④ `CFG_RESERVED_NON_MODULE_IDS` 漏列保留名稱 `"logs"`。應依手術 `S4` 收斂為單一 Domain 3 Schema 驗證核心，超深一律拋出 `CONFIG_INVALID`，加入總節點預算（如 `max_visited_nodes = 4096`），並將 `"logs"` 補入保留字集合。

13. **`[P1-13]` `[M02 | C7.1 | M02-LensC]` `ContributesAggregator` 缺不可變聚合快取與 `SnapshotVault` 預載全量 `storage/` 記憶體放大**

    * **定位**：[`metadata/contributes/aggregator.py:788-818, 1051-1330`](https://drive.google.com/file/d/1xRH2rE5xq1zNWaaE--dlNk6YdraxdMIp/view?usp=drivesdk)、[`metadata/config/snapshot.py:218-319`](https://drive.google.com/file/d/1vIkGvDq85ocGcjCf-pV_QoXK1bpIW82E/view?usp=drivesdk)

    * **根因與修復處方**：`ContributesAggregator.aggregate(_CORE_ID)` 每次呼叫皆重組凍結結構且重解析語系 JSON，`validate_all()` 具 $O(M^2)$ 重複探測；`SnapshotVault` 在檢查 `coalesce_window_sec` 與 `state_fingerprint` 是否命中合併視窗前，先將整個 `storage/` 全數檔案讀入記憶體 bytes，且當 `snap.reused == True` 時 `engine.py` 又在 `_capture_tx_workspace_guard` 再拷貝一次整棵 `storage/`。應以表面指紋快取 `AggregatedContributes`，並改以串流雜湊先計算 `state_fingerprint` 判定需新建快照後再寫入壓縮流。

14. **`[P1-14]` `[M02 | C8.2 + C9-A4 | M02-LensC]` Domain 3 `metadata` 偷渡寄放 5 座上層執行期全域可變單例（DAG Smuggling）**

    * **定位**：[`metadata/contributes/workspace_builtins.py:34-328`](https://drive.google.com/file/d/1dJgh26cLuXMzIRzCxQbkaTJYqQpAkzEp/view?usp=drivesdk)、[`metadata/contributes/surface_helpers.py:52-280`](https://drive.google.com/file/d/1aRhUt_HUYOW-_ihnPjPd0_bOH2XOV9E_/view?usp=drivesdk)、[`metadata/config/manifest.py:510-560`](https://drive.google.com/file/d/1AsKghMdRX7NRJZjZVmNEjiT_s6rp_gtD/view?usp=drivesdk)

    * **根因與修復處方**：`_SdkCoreSessionRegistry`、`_ManagedChildDispatcherRegistry`、`_CrossWorkspaceCallTls`、`_LocaleGetterDialectRegistry` 與 `_CompiledModuleSurfaceRegistry` 實質皆屬 Domain 5/6 執行期會話與跨執行緒狀態，卻透過回呼註冊器寄放在純資料契約層 Domain 3 `metadata` 以繞過表面 `import` 檢查，造成隱藏跨層耦合與平行測試狀態殘留風險。應依手術 `S4` 將執行期上下文收斂回 Domain 5 `execution/runtime`（供 Domain 6 順向依賴），使 Domain 3 恢復純函數式無狀態契約層。

### 4.4 `M03` Execution & Daemon（7 項）

15. **`[P1-15]` `[M03 | C1.3 + C7.1 | 雙透鏡交叉命中: M03-LensA + M03-LensC]` Daemon `core_sig_cache` 20ms Racy-Clean 基準時間戳錯置導致「慢盤漏檢變更」與「快盤永久失效」雙向缺陷**

    * **定位**：[`execution/daemon/service.py:616-653, 677-731, 806-808, 1462-1470`](https://drive.google.com/file/d/1iSnnCEf4slUUGPcWp7CzHzyHf2qWcmH6/view?usp=drivesdk)

    * **根因與修復處方**：① 持久化快取驗證時取快取檔寫入完成之 `cache_st.st_mtime_ns`（第 `729` 行）而非掃描起點 `scan_started_ns`（第 `693` 行）：若 `.modules/core` 掃描耗時 80ms（如 Windows 防毒或冷碟），掃描初期讀過之檔案在 10ms 後被外部原地修改，其 `mtime` 將早於 `cache_st.st_mtime_ns - 20ms`，後續重啟永遠誤判為乾淨而漏觸發 `core` Handoff；② 記憶體內 `self._boot_core_snapshot_ns = time.time_ns()`（第 `806` 行）啟動後從不更新，若 Daemon 在檔案同步後 20ms 內啟動，第 `708-710` 行 `is_racy` 在該 Daemon 整個生命週期永遠為 `True`，每次 `reload_all` 皆重算全樹 SHA-256。應將 `scan_started_ns` 明確寫入 `core_sig_cache.json` 欄位作為唯一 Racy 比對基準，並於每次乾淨掃描後更新記憶體快照時間戳。

16. **`[P1-16]` `[M03 | C3.1 + C4.1 + C9-A3 | 三透鏡全命中: M03-LensA + M03-LensB + M03-LensC]` 容器預熱（Warmup）提早翻轉 `READY`、三頭狀態分裂與瞬態取消誤判永久 `MODULE_DEGRADED`**

    * **定位**：[`execution/lifecycle/engine.py:677-737`](https://drive.google.com/file/d/1NnAXgH0CvjhUIewmJAKmlDlF5ArBoqiS/view?usp=drivesdk)、[`execution/runtime/dispatcher.py:521-555`](https://drive.google.com/file/d/1krmd-cH_JbndCM4kiWMK86OuUVC_zkQ8/view?usp=drivesdk)

    * **根因與修復處方**：`_run_single_warmup_hook`（`lifecycle/engine.py:684-694`）無差別攔截所有例外並將模組打入永久 `self._degraded`，導致預熱中途恰逢 `CONTROL_QUIESCE`、重載或關機引發之瞬態 `TaskCancelledException` / `DAEMON_UNAVAILABLE` / `TASK_PREEMPTED` 亦把健康模組永久判死；同時 `warmup_daemon_container`（`dispatcher.py:528-545`）跑完 Tier 0 後即讓容器翻轉為 `ContainerState.READY`，此時 Tier 1 Worker 群組尚未預熱完成，且容器狀態散落於 `_quiesced_flag`、`LifecycleReloadGate._q` 與 `WorkspaceDaemon` 影子旗標三處。應豁免取消與關機瞬態錯誤碼不入 `_degraded`，並收斂單一容器狀態機於 Tier 0 + Tier 1 全數完成後才發佈 `READY`。

17. **`[P1-17]` `[M03 | C6.1 + C4.3 + C9-A4 | 三透鏡全命中: M03-LensA + M03-LensB + M03-LensC]` `ProtectedModuleLoader` 同進程跨模組私有匯入繞過、`slot.load_lock` 跨執行緒自呼叫死鎖與 `.yscb_on_migrate` 受舊 `_degraded` 阻斷**

    * **定位**：[`execution/runtime/module_slot.py:204-220, 310-328, 394-439, 1073-1257, 1355-1375`](https://drive.google.com/file/d/1f9Q6SpUOk9wrcLoNiuIFd790yg7b7hYt/view?usp=drivesdk)

    * **根因與修復處方**：① `_ScopedModuleFinder.find_spec` 與 `_scoped_import` 未驗證呼叫端所屬模組是否等於 `_yscb_v2_mod_<target>_*` 之 `<target>`，使共用進程之其他 Tier 0 或同 `venv_group` Tier 1 模組可直接匯入鄰居私有實作；② `ensure_module_loaded_and_initialized` 持有 `slot.load_lock`（`RLock`）執行 `on_init`/`on_start` 與同步 `send_control`（2000ms），而步驟執行一律派發至新執行緒（`step_host.py:440` / `channel.py:1262`），一旦 `on_init`/`on_start` 內同步呼叫自身模組之任務即發生跨執行緒 `RLock` 必現死鎖；③ `cleanup_package`（第 `433-436` 行）先清 `DataclassCodec` 快取才註銷 `unregister_package`；④ `_acquire_pinned_task(..., skip_module_init=True)` 在第 `1361` 行仍先呼叫 `_raise_if_degraded`，使專供修復損壞狀態之冷啟動 `.yscb_on_migrate` 因既有 `_degraded` 被拒。應依手術 `S2`/`S5` 補齊呼叫端模組歸屬檢查、將 `load_lock` 改為非持鎖執行 Hook 之狀態條件變數、對調 `cleanup_package` 清理順序，並在 `skip_module_init=True` 時豁免前置 `_raise_if_degraded`。

18. **`[P1-18]` `[M03 | C2.1 + C3.2 | M03-LensA]` Tier 1 Worker 將完整 `WorkerBootstrapConfig` 塞入命令列 `argv[3]` 觸發 `WinError 206` 且 `shutdown()` 異常分支洩漏孤兒進程樹**

    * **定位**：[`execution/runtime/worker_pool.py:272-338, 592-625`](https://drive.google.com/file/d/1eApq0jb5kIiQn1FLMVQrY-Tle88u6f2j/view?usp=drivesdk)、[`execution/runtime/worker_entry.py:516-524`](https://drive.google.com/file/d/1N8cxsAKiLXNqZN9aP7rsXXJmDWJIwfjX/view?usp=drivesdk)

    * **根因與修復處方**：① `worker_pool.py:596-613` 將所有 `ModuleDescriptor`（含完整 `declared_tasks` 及 CLI 說明文字）序列化成單一 JSON 字串放入 `argv[3]`，當群組宣告約 25–30 個任務時即突破 Windows `CreateProcessW` 32,767 字元硬上限（`WinError 206`）與 Linux `MAX_ARG_STRLEN`（128 KiB）；② `_ActiveWorkerHandle.shutdown()`（第 `306-322` 行）將 `terminate_tree` 放在 `send_control(CONTROL_STOP)` 之後，而 `finally` 無條件執行 `_release_env_lease_locked()` 與 `_stopped_event.set()`——若 `send_control` 拋錯或收到 `KeyboardInterrupt`，不僅漏殺子進程樹，後續補呼 `kill_immediately()` 亦因 `_stopped_event.is_set()`（第 `328` 行）直接提前返回！應改經 `stdin` 管道或臨時受保護檔案傳遞 `WorkerBootstrapConfig`（命令列僅傳埠號與 `boot_id`），並確保 `finally` 內若 `terminate_tree` 尚未成功完成必呼叫 `self.proc_tree.kill_tree_now()` 後才置位 `_stopped_event`。

19. **`[P1-19]` `[M03 | C5.1 + C5.3 | M03-LensB]` `quiesce` / 關機路徑呼叫無界 `lifecycle_scope()` 且 Tier 1 `CONTROL_STOP` 未取消執行中步驟之 `peer_cancel_token`**

    * **定位**：[`execution/runtime/dispatcher.py:528, 980, 1047, 1091`](https://drive.google.com/file/d/1krmd-cH_JbndCM4kiWMK86OuUVC_zkQ8/view?usp=drivesdk)、[`execution/daemon/service.py:1346, 1451`](https://drive.google.com/file/d/1iSnnCEf4slUUGPcWp7CzHzyHf2qWcmH6/view?usp=drivesdk)、[`execution/runtime/gates.py:270, 501`](https://drive.google.com/file/d/1d3hjj4X2FxntkI7Tx1Cze-j0eN3FMa20/view?usp=drivesdk)、[`execution/runtime/worker_entry.py:267-299, 357-422`](https://drive.google.com/file/d/1N8cxsAKiLXNqZN9aP7rsXXJmDWJIwfjX/view?usp=drivesdk)

    * **根因與修復處方**：`quiesce`、`try_quiesce_global` 與 `_execute_full_shutdown` 皆呼叫無超時之 `lifecycle_scope()` 而非 `try_lifecycle_scope(timeout_sec=...)`，且 `run_global_resume_guarded` 缺乏單調時鐘截止期限；同時 `WorkerSubprocessHandler` 在收到 `CONTROL_STOP` 排水時未對仍在跑的 `in_flight` 任務觸發 `peer_cancel_token.cancel()`，亦未將 `peer_cancel_token` 傳入 `WARMUP`/`UNLOAD_MODULES`/`COMPUTE_EQUIV`/`MAP_BATCH`。應全面改用帶明確單調超時之 `try_lifecycle_scope` 並在 `CONTROL_STOP` 入口立即廣播取消所有活躍 `peer_cancel_token`。

20. **`[P1-20]` `[M03 | C7.1 | M03-LensC]` Tier 1 常駐熱 Worker 之 `build_worker_module_services_factory` 維持 `injected_mode=False` 導致每步重算全倉表面樹雜湊**

    * **定位**：[`execution/runtime/services.py:539-548, 657-690, 756-770`](https://drive.google.com/file/d/1SYjnsCGXFZFc7vOEr__6VAcaNnbz00XW/view?usp=drivesdk)

    * **根因與修復處方**：`build_worker_module_services_factory` 建立 Tier 1 Worker 服務工廠時預設 `injected_mode=False`，使常駐熱 Worker 內每次業務步驟存取 `ctx.vfs`、`ctx.logger`、`ctx.locale` 或 `ctx.load_config()` 皆執行 `eff_cfg.reload()` 並呼叫 `_compute_modules_surface_fingerprint()` 全量走訪 `.modules`、`config`、`space.db` 計算 SHA-256。應依手術 `S3` 對 `opts.is_hot=True` 之 Worker 啟用記憶體快取並在 `CONTROL_RELOAD` / 配置變更幀到達時精準失效。

21. **`[P1-21]` `[M03 | C7.1 + C4.2 | M03-LensC]` `InvokeRequest.__post_init__` 單次呼叫重複深凍結 6–9 次及 Tier 0 每步無上限建立 OS 執行緒並遺失 `threading.local` 追蹤上下文**

    * **定位**：[`execution/runtime/contracts.py:764-789`](https://drive.google.com/file/d/1bMjL0JVmR7wlbGmUxCkJj6yQJLIwxaEg/view?usp=drivesdk)、[`execution/runtime/step_host.py:292, 440`](https://drive.google.com/file/d/1KIzplXSfymcbCCwGsv5EQI_H0dpa9d-1/view?usp=drivesdk)

    * **根因與修復處方**：每次 `dataclasses.replace(request, ...)` 皆重跑 `InvokeRequest.__post_init__` 對整個 `raw_input` 執行深層遞迴凍結（單次呼叫鏈高達 6–9 次），且 `DaemonRpcInvokeEnvelope` 重複解碼、`profiler_tree` 三重編解碼；同時 `step_host.py` 每個 Tier 0 步驟皆新建一條裸 `threading.Thread(name="yscb-t0-*")` 無執行緒池複用，且跨執行緒未複製 `threading.local` 之 Correlation ID 與 Profiler 堆疊。應為已凍結映射標記不可變型別（如自訂 `_FrozenJsonDict` 執行 $O(1)$ `isinstance` 短路），並改用有界執行緒池搭配顯式上下文傳遞包裝器。

### 4.5 `M04` Surface & Bootstrapper（7 項）

22. **`[P1-22]` `[M04 | C6.1 | 多透鏡交叉命中: M04-LensA + M04-LensB + M04-LensC]` 本機非 CI 環境之 AI Agent 可藉 `YSCB_CALLER_MODE=ci` + `YSCB_CI_APPROVE_GATED=1` 自升權繞過 `GATED` 審批，且 `yscb.py` 漏檢自訂 Agent 前綴**

    * **定位**：[`surface/cli/caller_mode.py:244-253`](https://drive.google.com/file/d/1bSU8PIva5w6OI_lXjTDhrH5Lzv-tbDp5/view?usp=drivesdk)、[`surface/cli/entrypoint.py:180-199`](https://drive.google.com/file/d/1EMhG8yqp4FgG3_jPcLYpzwJo9Ss6N2jO/view?usp=drivesdk)、[`core_v2/yscb.py:377-402`](https://drive.google.com/file/d/1y6CZMWKR_vMKrexZo3ialeaSPYHtBQ5c/view?usp=drivesdk)

    * **根因與修復處方**：經反向核對 [`cli.md:74`](https://drive.google.com/file/d/1wavtDYXCszHJzA_rP75O95fGWjPVTRrF/view?usp=drivesdk) 與 [`core_v2/tests/test_surface_cli_e2e.py:555-563`](https://drive.google.com/file/d/18SIqjnCI4nJ7fZblrMvxLQCQCSRH6NR9/view?usp=drivesdk)，當真實容器化 CI（`CI=true`）內執行 Agent 時允許 `YSCB_CALLER_MODE=ci` 進入 `CI_PIPELINE` 屬刻意設計；然而 `caller_mode.py:248-251` 未檢查 `is_ci_env`，導致在開發者本機（`is_ci_env == False`）運行的受限 AI Agent（如 `CLAUDECODE=1`、`GEMINI_CLI=1`）只要在衍生子進程注入 `YSCB_CALLER_MODE=ci` 與 `YSCB_CI_APPROVE_GATED=1`，即可配合 `entrypoint.py:185, 198`（無條件覆寫專案 `security.ci_approve_gated: false`，且於配置解析失敗第 `191-192` 行 Fail-Open `allow_noninteractive_approve=True`）直接免 Token 執行任意 `SecurityTier.GATED` 任務！此外 `yscb.py:377-402` 未讀取專案配置之 `security.agent_env_prefixes`，且對未知非空 `YSCB_CALLER_MODE` 字串在 PTY 下回退為人類模式。應修正 `caller_mode.py:248` 為 `if explicit == "ci" and (not is_agent_env or is_ci_env): return CallerMode.CI_PIPELINE`（完全相容既有測試），在 `entrypoint.py` 對配置錯誤改採 Fail-Closed 且尊重顯式 `security.ci_approve_gated: false`，並同步收緊 `yscb.py` 未知模式為 `"agent"` / `"non_tty"`。

23. **`[P1-23]` `[M04 | C6.1 | M04-LensB]` `CoreSystemModule` `_verify_config_write_access(None)` 短路放行全域重載、`core.uri`/`core.fs`/`pkg` 缺模組隔離守衛與審批 Token 漏綁上下文**

    * **定位**：[`surface/bootstrap/system_module.py:1385-1544, 1733-1739, 1807-1846, 2021-2098`](https://drive.google.com/file/d/1epTFsE3Pd-9LWEZO2v4EM03u1p391Ut2/view?usp=drivesdk)、[`surface/cli/approval.py:108-239`](https://drive.google.com/file/d/1P_C2vyHnN8L49bkqS0Pwm60mMV1ib0kf/view?usp=drivesdk)

    * **根因與修復處方**：① `system_module.py:1538` 寫為 `if caller_mod is not None and caller_mod != CORE_MODULE_ID and target_module is not None:`，當 `config_reload` 傳入 `target_module=None`（第 `1734` 行）時整個條件短路為 `False`，讓任意非 `core` 業務模組可觸發全域配置重載；② `core.uri.{resolve,list,to_uri}`、`core.fs.{ls,hash,status,diff,scan}` 與 `PackageTaskGroup` 處理器漏呼叫控制面隔離檢查，使受限業務模組可藉 `ctx.call("core.uri.resolve", ...)` 窺探隱藏實體路徑或他倉結構；③ `ApprovalTokenStore` HMAC 未綁定 `caller_cwd`、`host_dir` 與 `force_cold`，且參數不匹配時未立即銷毀該單次 Token。應將 `target_module is None` 改為非 `core` 模組一律拒絕 `ACCESS_DENIED`、為控制面查詢/套件任務補齊呼叫端模組權限檢查，並將環境座標納入審批挑戰雜湊且首次驗證失敗即作廢 Token。

24. **`[P1-24]` `[M04 | C2.1 | M04-LensA]` CLI 解析器字串選項優先於全域保留旗標判定，導致漏填參數時吞噬 `--help` / `--offline` / `--json` 並直接執行變異指令**

    * **定位**：[`surface/cli/parser.py:412-427, 487-502, 739-749`](https://drive.google.com/file/d/1ffgpYga-sCddZMgd0BbZSAe6_zkm3yOa/view?usp=drivesdk)

    * **根因與修復處方**：`_is_non_value_flag_token` 第 `419-425` 行在檢查 `_GLOBAL_RESERVED_FLAGS`（第 `426` 行）之前先因 `allows_arbitrary_str` 回傳 `False`。當使用者輸入 `yscb pkg install foo --version --help` 或 `--tag --offline` 欲查詢說明或啟用離線模式時，`--help` / `--offline` 被無聲當作字串值 `"--help"` 吞入並實際觸發安裝變異流程（若需傳遞字面 `"--help"` 本即可用 `--version=--help`）。應將 `if next_tok in _GLOBAL_RESERVED_FLAGS or next_tok.startswith(("--approve=", "--host-dir=")): return True` 移至 `allows_arbitrary_str` 之前。

25. **`[P1-25]` `[M04 | C1.1 + C3.2 | M04-LensA]` 未綁定之獨立 `ModuleEnv(workspace_root)` 預設冒用 `CORE_MODULE_ID` 最高權限且洩漏 `open_database()` SQLite 控制代碼**

    * **定位**：[`surface/sdk/declarative.py:184-212, 248-314`](https://drive.google.com/file/d/10jNO0QRKX-OSSZcwlxlaB2cF5UXN8OIW/view?usp=drivesdk)

    * **根因與修復處方**：`_SdkStateRegistry.env_services` 第 `209` 行對未經 Runtime 綁定之獨立 `ModuleEnv` 直接呼叫 `build_default_module_services(env.workspace_root, CORE_MODULE_ID)`，賦予其 `core` 系統模組完整 VFS 與配置讀寫視角；且 `ModuleEnv` 未實作 Context Manager（`__enter__`/`__exit__`），單測或腳本直接呼叫 `env.open_database()` 若未手動排空私有 `_SdkStateRegistry.env_stack` 即永久洩漏 SQLite WAL 控制代碼。應要求獨立 `ModuleEnv` 顯式傳入或推導所屬非特權 `module_id`（拒絕預設冒用 `core`），並為 `ModuleEnv` 實作 `close()` 與 `with ModuleEnv(...) as env:` 確定性釋放協定。

26. **`[P1-26]` `[M04 | C4.3 + C4.1 | M04-LensB]` 套件交易 60 秒 `QUIESCE` 租約於等待 120 秒 `tx_orchestrator.lock` 期間過期漏發 `CONTROL_RELOAD`，以及 `_LazySdkKernelPort` 並發 Use-After-Close**

    * **定位**：[`surface/bootstrap/system_module.py:886, 924-933, 1072`](https://drive.google.com/file/d/1epTFsE3Pd-9LWEZO2v4EM03u1p391Ut2/view?usp=drivesdk)、[`surface/bootstrap/factory.py:2840-2873`](https://drive.google.com/file/d/1cJirLbYrF-zCeTsrGzy-Rw8mNecbo5Ed/view?usp=drivesdk)

    * **根因與修復處方**：① `system_module.py` 先向 Daemon 申請 60s `CONTROL_QUIESCE` 租約才排隊等待最長 120s 之 `tx_orchestrator.lock`，鎖競爭超過 60s 時 Daemon 已自動解凍恢復執行舊模組，交易完成後若因租約過期跳過 `CONTROL_RELOAD` 將使常駐記憶體與磁碟新安裝狀態永久失步；② `factory.py:2846-2871` `_LazySdkKernelPort._ensure` 偵測 `host_dir` 變更時於鎖外立即呼叫 `stale_inner.close()`，而其他執行緒正持該 `stale_inner` 執行任務導致 Use-After-Close。應改為「先取得 `tx_orchestrator.lock` 再發送 `CONTROL_QUIESCE`（並附帶鎖持有期間租約續期或對齊超時）」，並對 `_LazySdkKernelPort` 之 `WorkspaceKernel` 加上活躍呼叫引用計數歸零後再關閉。

27. **`[P1-27]` `[M04 | C6.2 | M04-LensB]` `yscb.py` 引導下載器 SSRF 分類器漏擋 IPv6 NAT64（`64:ff9b::/96`）與雲端 Metadata CGNAT（`100.64.0.0/10`）且未拒絕內嵌帳密 URL**

    * **定位**：[`core_v2/yscb.py:759-784, 1010-1021`](https://drive.google.com/file/d/1y6CZMWKR_vMKrexZo3ialeaSPYHtBQ5c/view?usp=drivesdk)、[`packaging/installer/provider.py:250-310`](https://drive.google.com/file/d/1NjhcgpnvvxtEci1RKTkoNldWV9o5rmgV/view?usp=drivesdk)

    * **根因與修復處方**：Python 標準庫 `ipaddress.IPv6Address("64:ff9b::a9fe:a9fe").is_global` 在部分版本回傳 `True` 且無內建 `.nat64` 屬性展開，使公網來源重導向可藉 NAT64 穿透至 `169.254.169.254` 或內網位址；同時 `100.64.0.0/10`（含阿里雲 Metadata `100.100.100.200`）在 `_classify_ip_tier` 落入 `private_lan` 而非 `forbidden`，且 HTTP 抓取器未拒絕含 `user:pass@host` 之 URL。應在 `yscb.py` 與 `provider.py` 同步顯式展開 `64:ff9b::/96` 與 `64:ff9b:1::/48` 內嵌 IPv4 位址遞迴檢查、將 `100.100.100.200/32`（或公網重導向至 `100.64.0.0/10`）列為 `forbidden`，並直接拒絕含 `parsed.username` / `parsed.password` 之遠端套件 URL。

28. **`[P1-28]` `[M04 | C7.3 + C7.1 + C9-A2 | M04-LensC]` CLI 熱轉發前無條件建構完整冷 `WorkspaceKernel`（`TODO-34` 根因）與 `YscbClient.call()` 單次雙重全樹同步及 560 行重複輔助碼**

    * **定位**：[`surface/bootstrap/factory.py:3085-3126`](https://drive.google.com/file/d/1cJirLbYrF-zCeTsrGzy-Rw8mNecbo5Ed/view?usp=drivesdk)、[`surface/sdk/client.py:1385, 1409`](https://drive.google.com/file/d/16qu9etZ0kCu3JnZh-U6jIyB8lwI-Nq3J/view?usp=drivesdk)

    * **根因與修復處方**：① `_LazyCliDispatcherProxy.invoke` 僅為 `core.daemon.start --console` 做了快速通道，對所有一般 CLI 熱指令皆在第 `3120` 行先呼叫 `self._session.ensure_kernel()` 實例化完整冷 `WorkspaceKernel`（載入 `ConfigStore`、`SpaceRegistry`、`ContributesAggregator` 與表面路由表），隨後才由 `RuntimeDispatcher` 把封包轉發給常駐 Daemon——這正是 [`plans/roadmap/TODO.md`](https://drive.google.com/file/d/1_eVClt3qJPvsDYGQp-MaGq3o4K5EfTpj/view?usp=drivesdk) `TODO-34` 熱路徑延遲與冷啟動初始化重疊之精確程式碼病灶；② `YscbClient.call()` 在第 `1385` 與 `1409` 行於每次呼叫前後各執行一次 `_sync_local_state_from_disk()`，且 `sdk/client.py` 內部複製約 560 行與 `foundation` 重疊之底層輔助邏輯。應依手術 `S3`/`S4` 實作 `_LazyCliDispatcherProxy` 熱 RPC 先行直通車、將唯讀任務之呼叫後磁碟同步改為按 `mutation_scope` / 配置世代號惰性觸發，並在不違反 Gate 0 邊界下收斂 `foundation` 純函式共用。

## 5. 🟡 P2 中優先級問題與演進技術債 & 🔵 P3 衛生微調清單

### 5.1 🟡 P2 中優先級問題與演進技術債（28 項）

| 編號 | 單元 / 維度 | 精確檔案與行號連結 | 問題根因摘要與對應收斂建議 | 
| ----- | ----- | ----- | ----- | 
| `P2-01` | `M00 / C3.3` | [`core_v2/tests/test_gate0.py:255-257`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk) | 頂層可變全域狀態 AST 守門僅檢查模組級變數，可藉空殼類別屬性 `class _FooRegistry: _MAP = {}` 繞過；建議納入非 Enum/Dataclass 類別層級可變容器屬性掃描。 | 
| `P2-02` | `M00 / C2.2` | [`core_v2/tests/_harness.py:395-428`](https://drive.google.com/file/d/1XO3L3xBVCoJCzmZJd_CWiHYiqokCKHpP/view?usp=drivesdk)、[`filesystem/fs/atomic.py`](https://drive.google.com/file/d/1y4nkEA-Hgrq6YG7pU3I7WW6LVOG1BT4n/view?usp=drivesdk) | 對齊 [`plans/roadmap/TODO.md`](https://drive.google.com/file/d/1_eVClt3qJPvsDYGQp-MaGq3o4K5EfTpj/view?usp=drivesdk) `TODO-29`（Windows 私有目錄 DACL 收緊）與 `TODO-30`（`_harness.py` Windows 孤兒進程列舉補齊 `CreateToolhelp32Snapshot` 實作）。 | 
| `P2-03` | `M01 / C2.2` | [`foundation/proc.py:175-177, 1024-1026, 1267-1271`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk) | **\[多透鏡交叉命中: M01-LensA + M01-LensB\]** Windows `inherit_tty=False` 時傳入 `CREATE_NO_WINDOW` 脫離父 Console，使 `CTRL_BREAK_EVENT` 必敗並白耗完整 `grace_sec`；且 Job Object 無條件開啟 `JOB_OBJECT_LIMIT_BREAKAWAY_OK`。建議改用 `CREATE_NEW_PROCESS_GROUP` 搭配無視窗旗標分流，並預設關閉 Breakaway（僅在顯式脫鉤守護進程開啟）。 | 
| `P2-04` | `M01 / C5.2` | [`foundation/proc.py:1020-1037, 1107-1114, 1250-1261`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk) | `ManagedProcessTree` 雙向無緩衝管道在大量寫入時具阻塞風險、`terminate_tree` 在等待優雅退出前未先關閉子進程 `stdin` EOF，且 `close_pipes()` 與讀取執行緒存在競態；建議先關 `stdin` 並提供並行雙管道排空輔助器。 | 
| `P2-05` | `M01 / C4.1` | [`filesystem/fs/watcher.py:188-237`](https://drive.google.com/file/d/1DGZobec-m0jl2-eOcb1eXI6Vo1fLqUPL/view?usp=drivesdk) | 當 `on_changed` 回呼耗時 >2.0s 時執行 `stop() -> start()`，因舊執行緒仍存活且共用同一個已置位之 `_stop_event` 使 `start()` 靜默失效；且 `start()` 持 `_state_lock` 執行全樹初掃。建議每次 `start()` 配置每代專屬 `stop_event` 並將初掃移出鎖外。 | 
| `P2-06` | `M01 / C4.1 + C6.1` | [`filesystem/storage/blob_vault.py:112-123, 158-191, 213-254, 255-308`](https://drive.google.com/file/d/1SX86hF0INUTJwdjF387lYQgCgQXocb-w/view?usp=drivesdk)、[`filesystem/vfs/provider.py:571`](https://drive.google.com/file/d/18UbP33CVPthc1GteOabMLK6P-gUS_u26/view?usp=drivesdk) | `BlobVault` 之 `put_content_addressed` 與 `gc_unreferenced` 缺少讀寫/GC 鎖保護、`open_read` 漏驗 `(st_ino, st_dev)` 綁定；`provider.py:571` Windows 第 5 次重試在節點不符時未拋錯。建議補齊儲存庫細粒度鎖與最終重試硬拋錯。 | 
| `P2-07` | `M01 / C6.1 + C2.1` | [`filesystem/vfs/provider.py:279, 517, 535, 589, 624, 644-646`](https://drive.google.com/file/d/18UbP33CVPthc1GteOabMLK6P-gUS_u26/view?usp=drivesdk)、[`filesystem/vfs/scoped.py:356-380, 434-450, 672-676`](https://drive.google.com/file/d/1U0UnYWPzZi5bLnzQY8xPFmQwzFAtDZAr/view?usp=drivesdk) | 遮罩 `VfsCapabilities.PHYSICAL_PATH` 時例外訊息仍外洩實體 `HostPath`；遞迴列舉遇巢狀 `sub/@` 拋未捕獲 `ValueError`；`[!-a]` 字元集連字號未跳脫；`delete(recursive=True)` 跳過 `.tmp_`/`.staging_` 唯讀檢查卻強制刪檔。建議遮罩錯誤路徑、統一過濾任意層級 `@` 段並跳脫前導 `-`。 | 
| `P2-08` | `M01 / C1.2 + C7.1` | [`filesystem/space/registry.py:285-286, 551-556, 781-795, 961-978, 1368, 1527-1545`](https://drive.google.com/file/d/1JLr8BXe-asFZDwpZerjdZA7YRPzQzADf/view?usp=drivesdk) | `SpaceSpec.watch=True` 預設值在合併時覆寫 `gitignore`/`readonly` 之 `watch=False` 契約；`_compute_single_config_hash` 漏納自訂掛載解析實體路徑；`iter_files` 誤用 `fnmatch`；`neg_compose` 呼叫慢速診斷版匹配器。建議將 `watch` 改為 `Optional[bool]` 三態合併並全面改呼 `matches_fast`。 | 
| `P2-09` | `M01 / C9-A2` | [`foundation/observability.py:57-95, 584-741`](https://drive.google.com/file/d/10U5klgrTKqJHWkQ9Gnnan95yY4NgBXcj/view?usp=drivesdk)、[`filesystem/fs/atomic.py:122-135, 199-220, 525-750`](https://drive.google.com/file/d/1y4nkEA-Hgrq6YG7pU3I7WW6LVOG1BT4n/view?usp=drivesdk) | Domain 1 `observability.py` 與 Domain 2 `atomic.py` 各自維護符號連結/根目錄豁免與原子寫檔邏輯且豁免清單不一致（Linux `/run` vs Darwin `/tmp,/var,/etc`）；建議將最底層路徑無符號連結檢查原語統一收斂於 Domain 1。 | 
| `P2-10` | `M01 / C8.1 + C7.1` | [`foundation/profiler.py:95-110, 217-279, 595-610, 672-677`](https://drive.google.com/file/d/1rv5mhIAqgZvg1AezosKvQwGWsA2nYR8-/view?usp=drivesdk) | Domain 1 `profiler.py` 硬編碼 Domain 6 CLI 子命令語法，且在檢查 `len(node.callers) < 16` 前無條件擷取呼叫幀並將開銷計入父節點 `self_ms`；建議先檢查容量上限並扣除探針自身耗時。 | 
| `P2-11` | `M02 / C4.3` | [`packaging/installer/engine.py:1303-1372`](https://drive.google.com/file/d/1g7CV_lFTJ99ABOkbGhFCfJlEGdY71OcM/view?usp=drivesdk)、[`core_v2/sub_module_design/packaging/env.md`](https://drive.google.com/file/d/1RRAkLIXMUaxvbr_PPRhEQKWQglcvoNfG/view?usp=drivesdk) | `ensure_env` 在 `materialize_module` 與寫入宿主配置前即釋放 `env_<hash>.lock`，併發執行 `EnvGarbageCollector.collect` 可能誤刪剛建好尚未落盤引用之 `.venv`；且 `env/pool.py:579` 建置失敗暫存目錄未改名為無 PID 孤兒前綴供常駐 Daemon 回收。建議延長環境鎖或先行寫入活躍引用租約。 | 
| `P2-12` | `M02 / C4.1 + C7.2` | [`metadata/config/matrix.py:927, 1051-1189`](https://drive.google.com/file/d/1cu5ebwSON4a9Dl2jFpt1c7Zx2W3DyAzZ/view?usp=drivesdk) | `ConfigStore` 讀改寫缺少跨進程 `FileLock`、查詢不存在模組時 `_module_cache` 無上限負快取累積，且 `get_module_value` 單次查詢執行三次深拷貝；建議加入配置寫鎖、負快取容量上限與不可變讀取視圖。 | 
| `P2-13` | `M02 / C5.1 + C1.1` | [`metadata/config/snapshot.py:93-95, 963-975`](https://drive.google.com/file/d/1vIkGvDq85ocGcjCf-pV_QoXK1bpIW82E/view?usp=drivesdk)、[`packaging/installer/update_checker.py:257, 359, 385-398`](https://drive.google.com/file/d/1-6RDm8eInPl2UxBoTFdjHa9YjeUgDuOF/view?usp=drivesdk)、[`packaging/installer/provider.py:1475-1535`](https://drive.google.com/file/d/1NjhcgpnvvxtEci1RKTkoNldWV9o5rmgV/view?usp=drivesdk) | 系統時鐘回撥會使 `latest_age` 為負值凍結快照合併及 `seq_num` 排序顛倒；HTTP 串流下載缺總體單調截止時間與 `CancellationToken`；`UpdateChecker` 逐模組串列 15s 超時阻塞。建議夾限非負時差、補齊下載單調時鐘超時並縮短背景探測超時。 | 
| `P2-14` | `M02 / C6.3` | [`metadata/config/matrix.py:396, 475-488, 514-530`](https://drive.google.com/file/d/1cu5ebwSON4a9Dl2jFpt1c7Zx2W3DyAzZ/view?usp=drivesdk)、[`packaging/installer/engine.py:310`](https://drive.google.com/file/d/1g7CV_lFTJ99ABOkbGhFCfJlEGdY71OcM/view?usp=drivesdk) | `get_module_redacted_dict` 對深度 >=2 之巢狀 `@dataclass` 與 `patternProperties` 漏掃 `x-yscb-secret` 遮罩；建議遞迴展開多層 Dataclass 欄位元資料與 `patternProperties` 正規匹配。 | 
| `P2-15` | `M02 / C9-D1 + C7.1` | [`packaging/installer/solver.py:82, 234-237, 321-326, 554-557`](https://drive.google.com/file/d/11noceLsNHMQQracO4By11gSYomvWIdXr/view?usp=drivesdk) | 回溯搜尋迴圈內繞過 `local_deps_cache` 重讀磁碟、`resolve_install_plan` 純查詢函式暗中寫入 `save_index_cache`（違反 CQS）、`.parent.parent.parent` 硬耦合目錄層級，以及 $O(N^2)$ 拓撲排序；建議改用 Kahn 線性佇列、接通快取並分離索引持久化步驟。 | 
| `P2-16` | `M02 / C7.1 + C6.2` | [`packaging/installer/provider.py`](https://drive.google.com/file/d/1NjhcgpnvvxtEci1RKTkoNldWV9o5rmgV/view?usp=drivesdk) | 遠端連線執行雙次 `getaddrinfo` 解析（既有 DNS Rebinding 時間窗亦增加延遲）、每次請求重建 `SSLContext`，並急切掃描全部歷史鏡像壓縮包；建議釘選首次通過驗證之已解析 IP 建立連線並複用 `SSLContext`。 | 
| `P2-17` | `M03 / C6.2 + C5.1` | [`execution/rpc/channel.py:341-356, 492-502, 542, 986, 1085`](https://drive.google.com/file/d/1bpn5iHLgMSlwiudUubVcqaO3PkJadUt5/view?usp=drivesdk) | `_frame_from_trusted_wire` 跳過 `MAX_ENVELOPE_JSON_DEPTH` 檢查、外發佇列無容量上限、半開連線讀取標頭缺總體時限，且 `close()` 先關閉底層 Socket FD 引發活躍讀寫執行緒競爭；建議先 `shutdown(SHUT_RDWR)` 再回收執行緒並統一套用 JSON 深度上限。 | 
| `P2-18` | `M03 / C1.2 + C6.3` | [`execution/runtime/dispatcher.py:684, 730, 1218`](https://drive.google.com/file/d/1krmd-cH_JbndCM4kiWMK86OuUVC_zkQ8/view?usp=drivesdk)、[`execution/daemon/service.py:964, 1223`](https://drive.google.com/file/d/1iSnnCEf4slUUGPcWp7CzHzyHf2qWcmH6/view?usp=drivesdk) | `_record_flight_completion` 將成功但帶自訂非零狀態之 `TaskOutcome.exit_code` 覆寫回 `0`；且 `DailyEventRecord.message` 與 `DaemonLogRecord` 寫入前未經敏感參數脫敏過濾。建議保留顯式 `exit_code` 並在落盤日誌前套用 `redact_text`。 | 
| `P2-19` | `M03 / C3.2 + C4.3` | [`execution/runtime/turn_session.py:279-288`](https://drive.google.com/file/d/1vx9bjT4jLYJUzkM_Q72goAp2qKbHcTbj/view?usp=drivesdk)、[`execution/runtime/step_host.py:520, 589`](https://drive.google.com/file/d/1KIzplXSfymcbCCwGsv5EQI_H0dpa9d-1/view?usp=drivesdk)、[`execution/runtime/gates.py:758`](https://drive.google.com/file/d/1d3hjj4X2FxntkI7Tx1Cze-j0eN3FMa20/view?usp=drivesdk) | 並行子步驟共享 `TurnSession` 時在 `session.refs > 1` 提早觸發 `_drain_session_resources`；`run_cold_event_turn` 在檢查同進程 `self.leases` 前先開 OS `FileLock`。建議僅於引用計數歸零時排空資源並前置檢查記憶體租約。 | 
| `P2-20` | `M03 / C1.3 + C3.1` | [`execution/runtime/worker_pool.py:347, 359, 372`](https://drive.google.com/file/d/1eApq0jb5kIiQn1FLMVQrY-Tle88u6f2j/view?usp=drivesdk)、[`execution/runtime/dispatcher.py:495`](https://drive.google.com/file/d/1krmd-cH_JbndCM4kiWMK86OuUVC_zkQ8/view?usp=drivesdk) | `_unload_module_on_handle` 在 `was_accepted` 後吞掉崩潰異常、`_fingerprint_tier1_descriptor_files` 未涵蓋 `.venv` 依賴標記與 `.json`/`.so`/`.pyd` 資產，且 `dispatcher.py:495` 漏排空 `_tier0_slots.drain_pending_teardown_diagnostics()`。建議納入原生擴充與 `.venv` 雜湊指紋並補齊 Tier 0 拆解診斷回收。 | 
| `P2-21` | `M03 / C1.1` | [`execution/daemon/service.py:1095-1221`](https://drive.google.com/file/d/1iSnnCEf4slUUGPcWp7CzHzyHf2qWcmH6/view?usp=drivesdk) | 檔案監看重排隊時重複派發兩次 `on_config_changed_task`，且 Handoff 期間於新進程完成就緒確認前過早 `unlink` `handoff_lease.json`；建議以配置內容雜湊去重事件並延後至握手成功後清理租約檔。 | 
| `P2-22` | `M03 / C1.3` | [`execution/event/engine.py`](https://drive.google.com/file/d/1I32zJYLLYre3NRj3rdjnIeiiy4LQN5Zi/view?usp=drivesdk) | 對齊 [`plans/roadmap/TODO.md`](https://drive.google.com/file/d/1_eVClt3qJPvsDYGQp-MaGq3o4K5EfTpj/view?usp=drivesdk) `TODO-37`：`@periodic` 排程基準 `_last_base` 目前僅存記憶體，Daemon 重啟後重置週期；建議選擇性持久化最近執行時間戳至系統輕量狀態表。 | 
| `P2-23` | `M04 / C1.3` | [`surface/bootstrap/system_module.py:761-806`](https://drive.google.com/file/d/1epTFsE3Pd-9LWEZO2v4EM03u1p391Ut2/view?usp=drivesdk) | **\[多透鏡交叉命中: M04-LensA + M04-LensC\]** `_module_declares_on_migrate` 先查舊版記憶體 `kernel.list_route_specs()` 導致新版新增 `@on_migrate` 升級或舊版移除鉤子時誤判，且讀取 `tasks.index.json` 漏驗 `schema_version == 2` 與漏捕 `YscbError`；建議直接以磁碟目標新物化目錄 `.modules/<mod>` 為唯一判定依據。 | 
| `P2-24` | `M04 / C6.3` | [`surface/cli/entrypoint.py`](https://drive.google.com/file/d/1EMhG8yqp4FgG3_jPcLYpzwJo9Ss6N2jO/view?usp=drivesdk)、[`surface/sdk/client.py`](https://drive.google.com/file/d/16qu9etZ0kCu3JnZh-U6jIyB8lwI-Nq3J/view?usp=drivesdk) | CLI `ErrorDetail` 附帶未脫敏子進程 `stdout`/`stderr` 摘要，且 `YscbClient.local` 脫敏時漏讀記憶體內動態註冊之 `Module.config_type` 密鑰欄位標記；建議統一經過脫敏管線並合併動態配置型別密鑰清單。 | 
| `P2-25` | `M04 / C5.1 + C6.1` | [`core_v2/yscb.py`](https://drive.google.com/file/d/1y6CZMWKR_vMKrexZo3ialeaSPYHtBQ5c/view?usp=drivesdk) | `yscb.py` 持有 4 把工作區鎖下載核心壓縮包期間缺乏總體單調時鐘截止時間、`.tmpl` 去除後綴未檢查與同包同名檔衝突，且 `mkdir` 缺 Reparse Point 二次驗證；建議加上總下載時限與部署衝突硬檢查。 | 
| `P2-26` | `M04 / C7.1 + C9-D1` | [`surface/cli/entrypoint.py`](https://drive.google.com/file/d/1EMhG8yqp4FgG3_jPcLYpzwJo9Ss6N2jO/view?usp=drivesdk)、[`surface/cli/index.py`](https://drive.google.com/file/d/1LNiR0cJxFljjdnyKPAYhEw2E7ZzhS6oW/view?usp=drivesdk) | 單次 CLI 執行建構兩次 `build_cli_command_tree`、重複建立 5 次 `ConfigStore`，且唯讀 `WorkspaceTasksIndexCache.load_all` 夾帶磁碟回寫副作用；建議單次注入共享實例並分離查詢與快取修補寫入。 | 
| `P2-27` | `M04 / C5.1 + C5.3` | [`surface/sdk/client.py`](https://drive.google.com/file/d/16qu9etZ0kCu3JnZh-U6jIyB8lwI-Nq3J/view?usp=drivesdk)、[`surface/bootstrap/system_module.py`](https://drive.google.com/file/d/1epTFsE3Pd-9LWEZO2v4EM03u1p391Ut2/view?usp=drivesdk) | `YscbClient.close()` 執行緒匯合無超時保護，且 `daemon_stop` / `daemon_reload` 未將外層 `SignalWakeupGuard` 綁定傳遞至內部 `cancel_token`；建議補齊有界關閉超時與取消傳播。 | 
| `P2-28` | `M04 / C1.2` | [`core_v2/sub_module_design/dev/dev.md`](https://drive.google.com/file/d/17Vp2KOfsbSjvcD1uYI33gb6a_esaUb5A/view?usp=drivesdk) | 對齊 [`plans/roadmap/TODO.md`](https://drive.google.com/file/d/1_eVClt3qJPvsDYGQp-MaGq3o4K5EfTpj/view?usp=drivesdk) `TODO-35` 與 `TODO-36`：`dev.md` 仍處 Draft 階段，需於啟動 `dev 2.0` 實作前凍結 `manifest.json` 擴充欄位與 `TaskRef` 回呼邊界契約。 | 

### 5.2 🔵 P3 衛生微調清單（10 項）

| 編號 | 單元 / 維度 | 精確檔案與行號連結 | 微觀效能打磨與衛生清理建議 | 
| ----- | ----- | ----- | ----- | 
| `P3-01` | `M00 / C8.3` | [`core_v2/source/core/.yscbignore`](https://drive.google.com/file/d/1N0YWGU_3gC6IHfmI04byOZvHCT_IQh2m/view?usp=drivesdk)、[`.gitignore`](https://drive.google.com/file/d/1LGR-XCii20FvjDCG0mMrqtBdhORpuZ1s/view?usp=drivesdk) | 同步檢視 `.yscbignore` 與根 `.gitignore` 對 `*.config.local.json` 及臨時測試產物命名規則之一致性。 | 
| `P3-02` | `M01 / C4.1 + C4.3` | [`filesystem/fs/lock.py:681-694, 719-767`](https://drive.google.com/file/d/1LPSNnE4ilC8L8o8ULE8YlEGTImiSU_WW/view?usp=drivesdk)、[`filesystem/vfs/readonly.py:202-204`](https://drive.google.com/file/d/1vzOHelNY0bsFrizJIoOAZ2HUyvdvGhPZ/view?usp=drivesdk) | `write_cross_proc_owner_json` 寫入期間補持 `.pin` 縮小延遲收割競態視窗；`readonly.py` 將外部 `matcher` 呼叫移出 `self._lock` 鎖外。 | 
| `P3-03` | `M01 / C5.1 + C7.1` | [`filesystem/storage/database.py:260, 437-468, 537`](https://drive.google.com/file/d/10FetkeCwsj6N3g56brustCRFYjcxrcaO/view?usp=drivesdk)、[`filesystem/space/scanner.py:627, 666`](https://drive.google.com/file/d/1RRlCTQ3Xkd6oyUG6pWlUTLXnEg9ZY0jS/view?usp=drivesdk) | 為 SQLite `busy_timeout_ms` 增設合理上限（如 `60_000 ms`）、減少資料列字串重複 UTF-8 編碼，並於 `_patch_paths_locked` 內層迴圈補上 `cancel_token.raise_if_cancelled()`。 | 
| `P3-04` | `M01 / C7.3` | [`filesystem/vfs/mount.py:168-284`](https://drive.google.com/file/d/1jaRC_I9HBqFZfP2OB96VOpZQugYr_tyO/view?usp=drivesdk)、[`foundation/proc.py:313-319`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk)、[`filesystem/fs/atomic.py:35`](https://drive.google.com/file/d/1y4nkEA-Hgrq6YG7pU3I7WW6LVOG1BT4n/view?usp=drivesdk) | 合併 `mount.py` 重複之 `yscb_root` 狀態探測、合併 Linux `/proc/<pid>/stat` 雙重讀取，並延遲載入平台專屬 `ctypes` 控制碼。 | 
| `P3-05` | `M02 / C7.1` | [`metadata/config/infill.py`](https://drive.google.com/file/d/12eliUGJImpqYedt6aCPqSkT3pyLKBPT_/view?usp=drivesdk)、[`metadata/contributes/compiler.py`](https://drive.google.com/file/d/1EqlJigdC-14VXBqcFiyEfGj315ueaw86/view?usp=drivesdk) | 將冷啟動 Schema 編譯輔助函式內之局部常數正則提升為模組級預編譯 `Final[re.Pattern[str]]`。 | 
| `P3-06` | `M02 / C8.3` | [`packaging/installer/mirror.py`](https://drive.google.com/file/d/127YtR9yq4ehPVphU0dtJJkOteRLiacsW/view?usp=drivesdk) | 統一鏡像寫入暫存檔前綴命名常數並在壓縮包損毀錯誤訊息附帶預期 SHA-256 摘要。 | 
| `P3-07` | `M03 / C7.1` | [`execution/runtime/route_index.py`](https://drive.google.com/file/d/19D3YGy24gCMMVy9jgh3_0t9jgpJO8p-x/view?usp=drivesdk)、[`execution/runtime/coordinator.py`](https://drive.google.com/file/d/1stqSu2bxbzg_7PjTxTpl7cX5WUYrzn-b/view?usp=drivesdk) | 對已通過型別校驗之 `TaskId` 物件直接取 `.module_id` / `.value` 屬性，避免重複字串切分與正則校驗。 | 
| `P3-08` | `M03 / C8.3` | [`execution/runtime/wire.py`](https://drive.google.com/file/d/1oTVUUr6dTLymCreapZbGWXzNuSnaGXJU/view?usp=drivesdk) | 收斂冷呼叫與熱 RPC 信封組裝之共用欄位映射輔助函式，減少樣板重複。 | 
| `P3-09` | `M04 / C2.1` | [`surface/cli/help_renderer.py`](https://drive.google.com/file/d/1bY1ZNINHwyLsmVBL46PKRJK_s-6b5Nkh/view?usp=drivesdk) | 補齊終端機表格排版對零寬連字（ZWJ）與東亞全形字元組合序列之欄寬估算邊界處理。 | 
| `P3-10` | `M04 / C8.3` | [`surface/sdk/advanced/__init__.py`](https://drive.google.com/file/d/1IIZf7UcWxccYsaIYO1tvK5Mwo6PjOahb/view?usp=drivesdk)、[`core_v2/sub_module_design/surface/sdk_advanced.md`](https://drive.google.com/file/d/1uCtT2pF2TWAi417M9HRTPnqFfl_ILxKa/view?usp=drivesdk) | 微調公開型別別名 Docstring 使自動說明與 `sdk_advanced.md` 術語保持一字不差對齊。 | 

## 6. 專案剛性規範與組態守門專項合規稽核矩陣

| 剛性規範 / 組態守門條款 | 對照基準文件 | 實測合規狀態 | 違規熱點或守門繞過漏洞與收斂手段 | 
| ----- | ----- | ----- | ----- | 
| **雲端同步與空間貢獻組態完整性（`contribute.json` & `.gitignore`）** | [`ys_codebase/config/core/contribute.json`](https://drive.google.com/file/d/14xMsnt_A7H-BD6O_oIADegYeHt3YFUYA/view?usp=drivesdk)、[`.gitignore`](https://drive.google.com/file/d/1LGR-XCii20FvjDCG0mMrqtBdhORpuZ1s/view?usp=drivesdk)、[`metadata/contributes/workspace_builtins.py`](https://drive.google.com/file/d/1dJgh26cLuXMzIRzCxQbkaTJYqQpAkzEp/view?usp=drivesdk) | `🔴 阻斷失守` | `P0-01`：未錨定 `"env"` 誤刪雲端整個 `core/packaging/env/`（5 檔 `1,929 LOC`）；漏排 `ys_codebase/.config.local` 與 `**/yscb.config.local.json`；殘留 1.x 欄位 `large_file_threshold_mb` 與 `follow_symlinks`。須依 `S6` 立即修補並重同步。 | 
| **實機零洩漏與零警告驗收契約（`verify_execution_live.py` & `test_unplug.py`）** | [`core_v2/verify_execution_live.py`](https://drive.google.com/file/d/1r5FPy5_Ep6zAgtr8SQEtXJ3ZaGgJHaOh/view?usp=drivesdk)、[`core_v2/tests/test_unplug.py`](https://drive.google.com/file/d/1LEKX3BDF07gGa5N78H0o6LVgR7CMbTad/view?usp=drivesdk)、[`core_v2/tests/_harness.py`](https://drive.google.com/file/d/1XO3L3xBVCoJCzmZJd_CWiHYiqokCKHpP/view?usp=drivesdk) | `🔴 假綠燈漏洞` | `P0-04`、`P1-01`：`__del__` 期間之 `ResourceWarning` 流向 `sys.unraisablehook` 未改變退出碼且未傳遞 `PYTHONWARNINGS` 至子進程；`test_unplug.py` 缺 Domain 5/6 內部子層拔除測試；Windows 孤兒進程檢查尚為 `TODO-30` Stub。 | 
| **Gate 0 靜態架構拓撲與公開匯出守門（Poset DAG & `__all__`）** | [`core_v2/ROADMAP.md`](https://drive.google.com/file/d/1YFEV_ZnSOTEIwgQxB-4Qou93g7kA4OzS/view?usp=drivesdk)、[`core_v2/tests/test_gate0.py`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk) | `🟠 主體合規但具繞過口` | 全倉 `import` 方向大體嚴格遵守六大領域單向 DAG（含 `sdk` 不引 `fs`/`bootstrap`），無 `# type: ignore`；惟存在 `P0-04`（`node.level > 0` 相對匯入與 `ast.Import` 繞過跨套件 `__all__` 檢查）、`P1-14`（Domain 3 偷渡 5 座執行期單例）與 `P2-01`（空殼類別包覆可變字典繞過模組全域變數檢查）。 | 
| **18 份 Active Living Specs 欄位/枚舉/簽章對位（Living Spec Parity）** | [`core_v2/handoff.md`](https://drive.google.com/file/d/18Ci-3U-YeIU0Em04_54sRufkqRXqFhA4/view?usp=drivesdk)、`core_v2/sub_module_design/**`、[`core_v2/tests/test_gate0.py:1688-1778`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk) | `🟠 主體對齊但含空殼放行` | 8 份鎖定 `__all__` 之 Living Specs 與現存實作一致；但 `test_gate0.py` 對空 Spec Stub 類別靜默跳過欄位與枚舉檢查（`P0-04`），且 Draft [`core_v2/sub_module_design/dev/dev.md`](https://drive.google.com/file/d/17Vp2KOfsbSjvcD1uYI33gb6a_esaUb5A/view?usp=drivesdk) 尚待收斂 `TODO-35/36`（`P2-28`）。 | 
| **安全分級與 AI Agent / 跨倉隔離憲章（`SecurityTier` & Non-Interactive Gate）** | [`AGENTS.md`](https://drive.google.com/file/d/1FRVVinnjP1Cf12sjhJktE4PRfCCsfjsA/view?usp=drivesdk)、[`core_v2/sub_module_design/surface/cli.md`](https://drive.google.com/file/d/1wavtDYXCszHJzA_rP75O95fGWjPVTRrF/view?usp=drivesdk)、[`core_v2/sub_module_design/execution/runtime.md`](https://drive.google.com/file/d/1DLJvjjOHw3BiTWu8v6hjRyJcFRqai36W/view?usp=drivesdk) | `🔴 存在提權破口` | `P0-03`（`GATED` 漏檢跨倉呼叫與 `approval_scope` 未綁定工作區）、`P1-22`（本機非 CI 環境 Agent 藉環境變數偽裝 `CI_PIPELINE` 繞過審批）、`P1-23`（`_verify_config_write_access(None)` 布林短路）。須依 `S2` 全面收口。 | 
| **編碼品質與嚴格型別紀律（`CodeQualityStandards` & `AgentsStandards`）** | [`CodeQualityStandards.md`](https://docs.google.com/document/d/17w6qCt1653vZSYC3jozvXvP5AbzNBdWZpampIl2irco/edit?usp=drivesdk&ouid=116416234877650328471)、[`AgentsStandards.md`](https://docs.google.com/document/d/1l1yZmnrIbLi_srGRYNFGdkw7pZPSXQQ5G5d9Cw_UhXI/edit?usp=drivesdk&ouid=116416234877650328471) | `🟢 高度合規（局部演進債）` | 零第三方執行期依賴、純布林嚴格校驗（`require_pure_bool`）、結構化錯誤碼與無機械式行數硬切表現優異；主要演進債集中於 `S4` 指出的雙套 JSON Schema 引擎（`P1-12`）、三套 Glob 編譯器（`P1-07`）及 `sdk/client.py` 約 560 行重複輔助碼（`P1-28`）。 | 

## 7. 分波次零迴歸安全修復執行路線圖

1. **Wave 0 — 雲端同步止血與測試/靜態守門鎖緊（封版前置必做，解除盲區與假綠燈）**

   * 執行手術 `S6`：修正 [`ys_codebase/config/core/contribute.json`](https://drive.google.com/file/d/14xMsnt_A7H-BD6O_oIADegYeHt3YFUYA/view?usp=drivesdk)（錨定排除規則、補齊 `.config.local` 排除、移除 1.x 廢棄欄位），重新同步補回雲端 `core_v2/source/core/core/packaging/env/` 全部 5 個檔案（解除 `P0-01`）。

   * 升級 [`core_v2/verify_execution_live.py`](https://drive.google.com/file/d/1r5FPy5_Ep6zAgtr8SQEtXJ3ZaGgJHaOh/view?usp=drivesdk)、[`core_v2/tests/test_gate0.py`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk)、[`core_v2/tests/test_unplug.py`](https://drive.google.com/file/d/1LEKX3BDF07gGa5N78H0o6LVgR7CMbTad/view?usp=drivesdk) 與 [`core_v2/tests/_harness.py`](https://drive.google.com/file/d/1XO3L3xBVCoJCzmZJd_CWiHYiqokCKHpP/view?usp=drivesdk)：掛載 `sys.unraisablehook` + `gc.collect()` + 子進程 `PYTHONWARNINGS=error::ResourceWarning`、補齊相對匯入與非空 Spec 斷言、新增根倉 `contribute.json` 嚴格 Schema 守門與同領域子層拔除探針（解除 `P0-04`、`P1-01`、`P2-01`）。

2. **Wave 1 — 資安信任邊界與交易回滾資料完整性根因手術（消除資料毀損與提權風險）**

   * 執行手術 `S2`：修補 [`execution/runtime/gates.py`](https://drive.google.com/file/d/1d3hjj4X2FxntkI7Tx1Cze-j0eN3FMa20/view?usp=drivesdk) 與 [`execution/runtime/dispatcher.py`](https://drive.google.com/file/d/1krmd-cH_JbndCM4kiWMK86OuUVC_zkQ8/view?usp=drivesdk) 跨倉 `GATED` 攔截與 `approval_scope` 工作區綁定（`P0-03`）；收緊 [`surface/cli/caller_mode.py`](https://drive.google.com/file/d/1bSU8PIva5w6OI_lXjTDhrH5Lzv-tbDp5/view?usp=drivesdk)（`not is_agent_env or is_ci_env`）、[`surface/cli/entrypoint.py`](https://drive.google.com/file/d/1EMhG8yqp4FgG3_jPcLYpzwJo9Ss6N2jO/view?usp=drivesdk) Fail-Closed 與 [`core_v2/yscb.py`](https://drive.google.com/file/d/1y6CZMWKR_vMKrexZo3ialeaSPYHtBQ5c/view?usp=drivesdk)（`P1-22`、`P1-27`）；補齊 [`surface/bootstrap/system_module.py`](https://drive.google.com/file/d/1epTFsE3Pd-9LWEZO2v4EM03u1p391Ut2/view?usp=drivesdk)、[`surface/cli/approval.py`](https://drive.google.com/file/d/1P_C2vyHnN8L49bkqS0Pwm60mMV1ib0kf/view?usp=drivesdk)、[`metadata/contributes/workspace_builtins.py`](https://drive.google.com/file/d/1dJgh26cLuXMzIRzCxQbkaTJYqQpAkzEp/view?usp=drivesdk)（`.casefold()` + `".temp"`）與 [`metadata/contributes/surface_helpers.py`](https://drive.google.com/file/d/1aRhUt_HUYOW-_ihnPjPd0_bOH2XOV9E_/view?usp=drivesdk) 沙箱守衛（`P1-11`、`P1-23`）。

   * 執行手術 `S1`：重構 [`packaging/installer/engine.py`](https://drive.google.com/file/d/1g7CV_lFTJ99ABOkbGhFCfJlEGdY71OcM/view?usp=drivesdk)、[`metadata/config/snapshot.py`](https://drive.google.com/file/d/1vIkGvDq85ocGcjCf-pV_QoXK1bpIW82E/view?usp=drivesdk) 與 [`packaging/installer/deployer.py`](https://drive.google.com/file/d/1KiVsfCvMdkcGzQUKSvEUiyTzs--sMsCK/view?usp=drivesdk)，延長 `package_engine.lock` 涵蓋遷移全程、封閉失效 `MigrationRollbackHandle` 清空目錄漏洞、統一大小寫感知之 `sync_tree_from_manifest` 並修正 64 MiB 單檔備份上限與 `private_mode=True`（解除 `P0-02`、`P1-10`）。

3. **Wave 2 — 訊號/執行緒/子進程生命週期與跨平台邊界加固（消除死鎖、孤兒進程與三平台分歧）**

   * 執行手術 `S5`：改造 [`foundation/proc.py`](https://drive.google.com/file/d/1v-rpgxf1IpIP2uDof9eUuShsuwO3aJpl/view?usp=drivesdk) 無鎖訊號喚醒與 `_YSCB_TREE_ID` 跨隔離環境繼承（`P1-02`、`P1-03`、`P2-03`、`P2-04`）；解耦 [`execution/runtime/module_slot.py`](https://drive.google.com/file/d/1f9Q6SpUOk9wrcLoNiuIFd790yg7b7hYt/view?usp=drivesdk) 跨執行緒 `load_lock`、補齊 `_ScopedModuleFinder` 模組歸屬檢查並豁免 `.yscb_on_migrate` 前置 `_degraded` 阻斷（`P1-17`）；將 [`execution/runtime/worker_pool.py`](https://drive.google.com/file/d/1eApq0jb5kIiQn1FLMVQrY-Tle88u6f2j/view?usp=drivesdk) `WorkerBootstrapConfig` 改經管道傳遞並加固 `shutdown()` `finally` 強殺兜底（`P1-18`）；統一 [`execution/lifecycle/engine.py`](https://drive.google.com/file/d/1NnAXgH0CvjhUIewmJAKmlDlF5ArBoqiS/view?usp=drivesdk) 容器 `READY` 時序與有界 `try_lifecycle_scope`（`P1-16`、`P1-19`、`P1-26`）。

   * 修補 [`filesystem/fs/lock.py`](https://drive.google.com/file/d/1LPSNnE4ilC8L8o8ULE8YlEGTImiSU_WW/view?usp=drivesdk)、[`filesystem/fs/watcher.py`](https://drive.google.com/file/d/1DGZobec-m0jl2-eOcb1eXI6Vo1fLqUPL/view?usp=drivesdk)、[`filesystem/vfs/scoped.py`](https://drive.google.com/file/d/1U0UnYWPzZi5bLnzQY8xPFmQwzFAtDZAr/view?usp=drivesdk)（macOS `/var` 豁免與 Windows UNC 前置拒絕）、[`foundation/profiler.py`](https://drive.google.com/file/d/1rv5mhIAqgZvg1AezosKvQwGWsA2nYR8-/view?usp=drivesdk) 脫敏規則、[`surface/cli/parser.py`](https://drive.google.com/file/d/1ffgpYga-sCddZMgd0BbZSAe6_zkm3yOa/view?usp=drivesdk) 全域旗標優先序與 [`surface/sdk/declarative.py`](https://drive.google.com/file/d/10jNO0QRKX-OSSZcwlxlaB2cF5UXN8OIW/view?usp=drivesdk) `ModuleEnv` 權限/生命週期（`P1-04`～`P1-06`、`P1-08`、`P1-24`、`P1-25`）。

4. **Wave 3 — 熱路徑效能止血、SSOT 架構收斂與 P2/P3 衛生清償（完成封版簽核）**

   * 執行手術 `S3` 與 `S4`：開通 `_LazyCliDispatcherProxy` 熱 RPC 先行直通車（根治 `TODO-34`）、開啟 Tier 1 熱 Worker 注入快取、校準 Daemon `core_sig_cache` 雙時間戳、為 `UriMountTable` 與 `SpaceScanner.patch_paths` 補齊詞法前綴與單檔增量插入（`P1-09`、`P1-13`、`P1-15`、`P1-20`、`P1-21`、`P1-28`）；下沉單一有界 JSON Schema 核心與線性安全 Glob 匹配器，退役 Domain 3 內之 5 座執行期單例（`P1-07`、`P1-12`、`P1-14`），並依序收斂剩餘 `P2` / `P3` 項目後重跑全套 `test_gate0.py`、`test_unplug.py`、單元/E2E 套件與三平台 `verify_execution_live.py` 完成 Core 2.0 封版簽核。

## 8. 三步反向查證排除之假陽性與安全設計確認清單 (RFP)

 1. **`RFP-01`（`M03 Execution` — 疑似 `DaemonRpcInvokeEnvelope` 漏傳 `skip_module_init` 欄位）**：經核實 [`execution/runtime/gates.py:130-138`](https://drive.google.com/file/d/1d3hjj4X2FxntkI7Tx1Cze-j0eN3FMa20/view?usp=drivesdk) 與 [`core_v2/sub_module_design/execution/runtime.md`](https://drive.google.com/file/d/1DLJvjjOHw3BiTWu8v6hjRyJcFRqai36W/view?usp=drivesdk)，系統明確強制 `skip_module_init=True` 僅限 `is_internal_trigger and routing_policy == ClientRoutingPolicy.FORCE_COLD` 之獨立冷啟動 `.yscb_on_migrate` 遷移任務使用，絕不經由常駐熱 Daemon RPC 派發，信封不暴露此欄位屬最小權限之刻意安全設計（真正需修補者為冷路徑 `module_slot.py:1361` 受既有 `_degraded` 阻斷，已精確收錄於 `P1-17`）。

 2. **`RFP-02`（`M04 Surface CLI` — 疑似容器化 CI 內 `CI=true` + `ANTIGRAVITY_AGENT=1` + `YSCB_CALLER_MODE=ci` 進入 `CI_PIPELINE` 全屬漏洞）**：經核實 [`cli.md:74`](https://drive.google.com/file/d/1wavtDYXCszHJzA_rP75O95fGWjPVTRrF/view?usp=drivesdk) 與 [`core_v2/tests/test_surface_cli_e2e.py:555-563, 801`](https://drive.google.com/file/d/18SIqjnCI4nJ7fZblrMvxLQCQCSRH6NR9/view?usp=drivesdk)，在真實 CI 管線（`is_ci_env=True`）內允許外層顯式指定 `YSCB_CALLER_MODE=ci` 為已驗證之公開契約；真正漏洞僅限於「無 CI 環境（`is_ci_env=False`）之本機 Agent 自行注入環境變數升權」與配置讀取失敗時之 Fail-Open，已精確收斂並調校處方於 `P1-22`。

 3. **`RFP-03`（`M01 Filesystem Storage` — 疑似 SQLite WAL 設定 `PRAGMA synchronous = NORMAL` 在斷電時遺失最近一次提交屬缺陷）**：經核對 [`filesystem/storage/database.py`](https://drive.google.com/file/d/10FetkeCwsj6N3g56brustCRFYjcxrcaO/view?usp=drivesdk) 與 [`core_v2/sub_module_design/filesystem/storage.md`](https://drive.google.com/file/d/168tVtCkWla9k2cyMYlDUyjlg0LlNGBYP/view?usp=drivesdk)，WAL 模式下搭配 `synchronous = NORMAL` 與啟動完整性檢查為規格明定之吞吐量/持久性標準取捨，資料庫檔案不會損毀，非實作缺陷。

 4. **`RFP-04`（`M01 Foundation Codec` — 疑似 `DataclassCodec` 拒絕 `0`/`1` 轉型為 `bool` 過嚴）**：經核對 [`foundation/codec.py`](https://drive.google.com/file/d/1m0Og9fOZsq8wGj48byYyZFcFu2dKiGA4/view?usp=drivesdk)、[`foundation/primitives.py`](https://drive.google.com/file/d/1rgLZoFnmv6KTI-bqYRSJKw6YhlEbN4eq/view?usp=drivesdk) 與 [`core_v2/sub_module_design/foundation/foundation.md`](https://drive.google.com/file/d/1QZMR2S5aqAigoWymVa_YbDzKRhPZZ9Ef/view?usp=drivesdk)，Python 中 `issubclass(bool, int)` 為 `True`，全倉強制 `type(val) is bool`（`require_pure_bool`）正是防止整數 `1`/`0` 污染布林契約之核心防禦不變量。

 5. **`RFP-05`（`M01 Filesystem FS` — 疑似 `FileLock` 同進程重複獲取拋錯屬非預期行為）**：經核對 [`filesystem/fs/lock.py`](https://drive.google.com/file/d/1LPSNnE4ilC8L8o8ULE8YlEGTImiSU_WW/view?usp=drivesdk) 與 [`core_v2/sub_module_design/filesystem/fs.md`](https://drive.google.com/file/d/15SQW72yah9N43hcUW72cMhTLSumqqaIa/view?usp=drivesdk)，`FileLock` 明確設計為非重入鎖（同進程重複獲取立即拋出確定性 `IO_LOCK_CONFLICT` 防止隱式重入破壞交易邊界），且具備單元測試完整覆蓋。

 6. **`RFP-06`（`M02 Packaging Mirror` — 疑似 Zip 解壓縮存在傳統 `..` Zip Slip 任意目錄穿越）**：經核對 [`packaging/installer/mirror.py`](https://drive.google.com/file/d/127YtR9yq4ehPVphU0dtJJkOteRLiacsW/view?usp=drivesdk) 與 [`packaging/installer/deployer.py`](https://drive.google.com/file/d/1KiVsfCvMdkcGzQUKSvEUiyTzs--sMsCK/view?usp=drivesdk)，所有封包條目在解壓前皆經嚴格詞法段驗證、符號連結模式位元拒絕、壓縮比與總位元組配額檢查及 `try_resolve_contained_subpath` 實體包含性校驗，傳統 `..` 穿越已完整攔截。

 7. **`RFP-07`（`M02 Metadata Config` — 疑似 `SnapshotVault` 不備份 `.config.local` 屬漏寫）**：經核對 [`metadata/config/snapshot.py:55-58`](https://drive.google.com/file/d/1vIkGvDq85ocGcjCf-pV_QoXK1bpIW82E/view?usp=drivesdk) 與 [`core_v2/sub_module_design/metadata/config.md`](https://drive.google.com/file/d/11T_k5gllDR8E4GLrPjdW07UDI9gejTBC/view?usp=drivesdk)，快照庫因可能保留多份歷史快照，刻意排除含明文密鑰之 `.config.local` 屬資安設計；真正缺陷在於 `engine.py:768-775` 誤以為有新快照就不需建立交易期臨時 `_InsTxWorkspaceGuard`，已精確定位於 `P0-02`。

 8. **`RFP-08`（`M03 Execution RPC` — 疑似本機 TCP Loopback RPC 可被同機未授權進程盲連執行指令）**：經核對 [`execution/rpc/channel.py`](https://drive.google.com/file/d/1bpn5iHLgMSlwiudUubVcqaO3PkJadUt5/view?usp=drivesdk) 與 [`core_v2/sub_module_design/execution/rpc.md`](https://drive.google.com/file/d/1u09jpIiCfzHNRhDnUTMVIlxb6HsjuibD/view?usp=drivesdk)，Daemon/Worker 通道強制綁定 `127.0.0.1` 並在首幀執行常數時間（`hmac.compare_digest`）隨機高熵 Session Token 與 `boot_id` 雙向握手驗證，未通過認證前不進入指令路由。

 9. **`RFP-09`（`M03 Execution Event` — 疑似事件匯流排遞迴派發可造成無限事件風暴）**：經核對 [`execution/event/engine.py`](https://drive.google.com/file/d/1I32zJYLLYre3NRj3rdjnIeiiy4LQN5Zi/view?usp=drivesdk) 與 [`execution/runtime/gates.py`](https://drive.google.com/file/d/1d3hjj4X2FxntkI7Tx1Cze-j0eN3FMa20/view?usp=drivesdk)，`CallPropagationContext` 強制追蹤呼叫鏈深度與事件鏈重入上限，超限立即以結構化錯誤熔斷，無無界遞迴風險。

10. **`RFP-10`（`M04 Surface SDK` — 疑似 `core.surface.sdk` 直接複製部分路徑檢查而非 `import core.filesystem.fs` 屬無故違規）**：經核對 [`core_v2/ROADMAP.md`](https://drive.google.com/file/d/1YFEV_ZnSOTEIwgQxB-4Qou93g7kA4OzS/view?usp=drivesdk) 與 [`core_v2/tests/test_gate0.py`](https://drive.google.com/file/d/1jbACfdCx1Ue1Mk2mPo7qJOGAlWYZKEoh/view?usp=drivesdk)，`core.surface.sdk` 嚴禁依賴 `core.filesystem.fs` 與 `core.surface.bootstrap` 乃實現超輕量客戶端與獨立模組匯入之剛性拓撲紅線，故本報告手術 `S4` 嚴格規定僅能向已允許之 `core.foundation` 提取純無狀態輔助函式，絕不引入跨層逆向或禁制匯入。

11. **`RFP-11`（`M04 Bootstrapper yscb.py` — 疑似 `yscb.py` 不匯入 `core.*` 自行實作鎖與雜湊屬架構違規）**：經核對 [`core_v2/sub_module_design/surface/composition_and_bootstrap.md`](https://drive.google.com/file/d/1aZZTeswuowQxEOCPh9Ph9N-GCFltG0ov/view?usp=drivesdk) 與 [`core_v2/yscb.py`](https://drive.google.com/file/d/1y6CZMWKR_vMKrexZo3ialeaSPYHtBQ5c/view?usp=drivesdk)，`yscb.py` 為「零核心安裝狀態下負責下載並引導安裝 `core`」之單檔獨立引導器（Standalone Thin Bootstrapper），在 `.modules/core` 尚未存在時必須零 `core.*` 依賴獨立運作，屬核心架構前提。

12. **`RFP-12`（`全倉函式長度檢視` — 疑似超過 75 行之高內聚狀態機函式違反編碼規範）**：經核對 [`CodeQualityStandards.md`](https://docs.google.com/document/d/17w6qCt1653vZSYC3jozvXvP5AbzNBdWZpampIl2irco/edit?usp=drivesdk&ouid=116416234877650328471)，專案規範明確以「單一職責（SRP）、單一抽象層級（SLAP）與認知複雜度控制」取代機械式 75 行硬上限，本報告所有重構建議皆聚焦真實狀態分裂與職責耦合病灶，不做形式主義碎切。
