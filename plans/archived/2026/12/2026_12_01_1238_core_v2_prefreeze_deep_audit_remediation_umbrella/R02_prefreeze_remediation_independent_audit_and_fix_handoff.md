# 專題調研與分析報告：遠端預封版深度審計修復之獨立覆核與接手修復交接清單 (R02_prefreeze_remediation_independent_audit_and_fix_handoff.md)

> 調研主題：Core 2.0 封版前深度審計修復（`sub_01`～`sub_04`）獨立逐檔覆核、缺陷清單與遠端接手修復交接  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 調研狀態：Concluded  
> 模型：Gemini 4 Neon (XHigh)  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：本傘型計畫於遠端完成 `sub_01`～`sub_04` 實作並經 `gdrive sync` 同步回本地工作區（62 檔變更、`+3,176 / -1,079` 行，含 45 支生產 `.py`、5 份活規格、5 支測試／驗證檔、根倉 `contribute.json`、`.gitignore`、`CHANGELOG.md`、`ROADMAP.md`、`handoff.md`、`TODO.md`；另註：`.vscode/settings.json` 為同步前即存在之本地未提交差異，非遠端拉入）。儘管既有全 9 大套件於 Linux `-B -W error::ResourceWarning` 實機通過（`436.21s`, `0 ResourceWarning`），但初步差異盤點顯示 6 支核心領域／E2E 測試檔全為 0 行異動，亟需獨立逐檔實證覆核以防止未測缺陷與假完成項混入封版基線。
- **調研目標與範疇**：
  1. 以 4 路正交獨立唯讀審計（Domain 1-2 + 組態、Domain 3-4、Domain 5-6 + `yscb.py`、測試守門 + 計畫合規）對全部 62 支異動檔執行逐 Hunk 查驗與關鍵 P0/P1 源碼直讀複證。
  2. 區分「應保留的高價值正向改進」與「必須修復的 P0/P1/P2 缺陷、漏實作規格、測試覆蓋缺口及文檔／SOP 失真」，產出可直接交付遠端接手修復的精準處方與驗收門檻。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 值得保留的高價值正向改進（Keep）

| 面向 | 實質成果與佐證位置 |
| :--- | :--- |
| **雲端排除錨定 (`P0-01`)** | [`ys_codebase/config/core/contribute.json`](../../ys_codebase/config/core/contribute.json#L10-L13) 將 `build/dist/target/env` 改為 `project://` 錨定，使雲端同步不再誤排除 `core_v2/source/core/core/packaging/env/`（註：`__init__/gc/probe/spec.py` 原即在 Git HEAD，本次僅 `pool.py` 有 `+8/-1` 差異）；[`.yscbignore`](../../core_v2/source/core/.yscbignore#L13) 新增 `*.config.local.json`。 |
| **跨倉 `GATED` 與控制面隔離** | [`gates.py`](../../core_v2/source/core/core/execution/runtime/gates.py#L145-L156) 與 [`dispatcher.py`](../../core_v2/source/core/core/execution/runtime/dispatcher.py#L1426) 阻斷跨工作區 `SecurityTier.GATED`（含 `A->B->A` 彈跳）並清空跨倉 `approval_scope`；[`system_module.py`](../../core_v2/source/core/core/surface/bootstrap/system_module.py#L1554-L1559) 封堵 `target_module=None` 越權寫組態；[`entrypoint.py`](../../core_v2/source/core/core/surface/cli/entrypoint.py#L706-L716) 將 `caller_cwd`/`force_cold`/`host_dir` 綁入 `--approve` 雜湊。 |
| **SSRF / UNC / 交易本地層防護** | [`provider.py`](../../core_v2/source/core/core/packaging/installer/provider.py#L108-L168) 與 [`yscb.py`](../../core_v2/yscb.py#L800-L822) 封鎖 NAT64 `64:ff9b:1::/48`、CGNAT、阿里雲中繼資料與 URL 憑證；[`scoped.py`](../../core_v2/source/core/core/filesystem/vfs/scoped.py#L959-L971) 前置攔截混合斜線與跨分享 UNC；[`engine.py`](../../core_v2/source/core/core/packaging/installer/engine.py#L828-L907) 全跨度持有 `package_engine.lock` 並納入 `yscb.config.local.json` 與 `.mirror` 回滾日誌。 |
| **熱路徑、DP Glob 與生命週期修正** | [`mount.py`](../../core_v2/source/core/core/filesystem/vfs/mount.py#L538-L586) 前綴預篩、[`registry.py`](../../core_v2/source/core/core/filesystem/space/registry.py#L995-L1066) 零配置快速比對、[`primitives.py`](../../core_v2/source/core/core/foundation/primitives.py#L1241-L1333) 跨段 `**` DP 匹配、[`turn_session.py`](../../core_v2/source/core/core/execution/runtime/turn_session.py#L279-L296) 依 `refs <= 1` 延後釋放資源、[`lifecycle/engine.py`](../../core_v2/source/core/core/execution/lifecycle/engine.py#L682-L700) 區分暫態取消不誤判 `MODULE_DEGRADED`、[`declarative.py`](../../core_v2/source/core/core/surface/sdk/declarative.py#L216) 將獨立 `ModuleEnv` 回退降權為 `ModuleId("standalone")`。 |

### 2.2 已實證 P0 致命缺陷（遠端接手必解，共 4 項）

| 編號 | 檔案與行號 | 實證根因與失敗情境 | 必須修復處方 |
| :--- | :--- | :--- | :--- |
| **R02-P0-01** | [`declarative.py`](../../core_v2/source/core/core/surface/sdk/declarative.py#L204-L209)（對照 [`lifecycle/engine.py`](../../core_v2/source/core/core/execution/lifecycle/engine.py#L135)） | `_SdkStateRegistry.close_env()` 呼叫 `stack.close_all()`，但 `LifoResourceStack` 僅定義 `close_all_lifo()`。任何使用 `with ModuleEnv(ws) as env:` 並開啟 DB/Blob 或註冊 closer 的程式必然拋 `AttributeError` 並洩漏句柄。 | 改為 `stack.close_all_lifo()`（並妥善處理回傳診斷或例外），於 `test_surface_sdk.py` 補測 `with ModuleEnv(ws) as env:` 開啟 SQLite/Blob 並驗證關閉後 `0 ResourceWarning`。 |
| **R02-P0-02** | [`deployer.py`](../../core_v2/source/core/core/packaging/installer/deployer.py#L438-L448), [`L547-L550`](../../core_v2/source/core/core/packaging/installer/deployer.py#L547-L550), [`L630-L632`](../../core_v2/source/core/core/packaging/installer/deployer.py#L630-L632) | `_backup_existing_files` 改為遇符號連結／不可讀／超限檔案直接拋例外，卻仍位於 `try:` 內且 `existing_rels`/`existing_dirs` 尚為空 `set()`；`except BaseException:` 呼叫 `_restore_files_from_backup(..., set(), set(), seq)` 會將 `target_raw` **全部既有活檔案與子目錄視為多餘項全數清空**。 | 將 `_backup_existing_files` 移至 `try:` 之前（或追蹤 `backup_complete = False`，僅在 `backup_complete` 為真且已開始寫入 `target_raw` 後才於 `except` 執行 `_restore_files_from_backup`），於 `test_metadata_packaging.py` 補測備份拋錯時原活體模組檔案 100% 無損保留。 |
| **R02-P0-03** | [`engine.py`](../../core_v2/source/core/core/packaging/installer/engine.py#L513-L521), [`L603-L606`](../../core_v2/source/core/core/packaging/installer/engine.py#L603-L606) | `_restore_contained_dir_from_backup` 在 `private_mode=True` 時對 `HostPath(live_hp.path.parent)` 呼叫 `ensure_private_dir`。當 `_restore_single_tx_guard_area` 還原 `<yscb_root>/.config.local` 時，`.parent` 為 **`<yscb_root>` 本身**（當 `yscb_root == host_dir` 即整個專案根目錄），於 POSIX 誤設 `0o700`、於 Windows 剝除繼承 ACL 鎖死整個工作區。 | 移除無差別鎖 `live_hp.path.parent`，僅於明確參數（如 `private_parent: bool = False`，僅針對 `.storage.local/<mod>` 還原 `.storage.local` 且確認 `parent != yscb_root`）時收緊父目錄；於 `test_metadata_packaging.py` 補測回滾 `.config.local` 後 `yscb_root` 權限／ACL 完全未變。 |
| **R02-P0-04** | [`caller_mode.py`](../../core_v2/source/core/core/surface/cli/caller_mode.py#L248-L249)（對照 [`yscb.py`](../../core_v2/yscb.py#L398)） | 本機 AI Agent 偽造 `YSCB_CALLER_MODE=ci` 補丁僅落實於 `yscb.py`，真正的 CLI 分類器 `detect_caller_environment()`（`caller_mode.py` 0 diff）仍無條件放行 `explicit_raw in ("ci", "ci_pipeline")`，使本機 Agent 搭配 `YSCB_CI_APPROVE_GATED=1` 仍可繞過 `GATED` 審批。 | 於 `caller_mode.py:248` 補齊 `if explicit_raw in ("ci", "ci_pipeline") and (not is_agent_env or is_ci_env):`（與 `yscb.py:398` 語意 1:1 對齊），並於 `test_surface_cli_e2e.py` 補測本機 Agent + `YSCB_CALLER_MODE=ci` 遭降回 `AGENT` 且受 `GATED` 阻斷、容器 CI + Agent 環境仍維持 `CI_PIPELINE`。 |

### 2.3 已實證 P1 嚴重缺陷、安全漏洞與死代碼（遠端接手必解，共 11 項）

| 編號 | 檔案與行號 | 實證缺陷與失敗情境 | 必須修復處方 |
| :--- | :--- | :--- | :--- |
| **R02-P1-01** | [`factory.py`](../../core_v2/source/core/core/surface/bootstrap/factory.py#L3217-L3390)（對照 [`rpc/channel.py`](../../core_v2/source/core/core/execution/rpc/channel.py#L51)、[`entrypoint.py`](../../core_v2/source/core/core/surface/cli/entrypoint.py#L800)） | **`TODO-34` `try_fast_hot_invoke` 為 100% 不可達死代碼**：(1) L3247 檢查錯誤檔名 `"daemon_endpoint.json"`（實為 `DAEMON_ENDPOINT_FILENAME = "daemon.json"`）；(2) `cli.main()` 恆傳 `external_flight_owner=True` 與非空 `active_profiler`，L3236-3237 必退回 `None`；(3) 標準 `.yscb/`/`ys_codebase/` 版面 `host_dir != ws_root`，L3233 必退回 `None`；(4) 若啟用，L3371 在 `was_accepted=True` 且空載荷時返回 `None` 會重複冷執行，L3373 丟棄 `profiler_tree`，且 L3090 複製了 `DaemonRpcInvokeEnvelope`。 | **二擇一徹底收斂**：(A) 真正打通——改用 `DAEMON_ENDPOINT_FILENAME`、複用 `DaemonRpcInvokeEnvelope`、支援 `host_dir != ws_root`、`external_flight_owner` 與 `profiler_tree` 合併、禁 `was_accepted=True` 回退重跑，並於 `test_surface_cli_e2e.py` 補測熱轉發真的命中且 `WorkspaceKernel.__init__` 0 次呼叫；或 (B) 誠實移除死代碼並重開 `TODO-34`。 |
| **R02-P1-02** | [`atomic.py`](../../core_v2/source/core/core/filesystem/fs/atomic.py#L666-L720) | `ensure_private_dir` 在 Win32 有 4/6 個錯誤分支（`GetTokenInformation` 兩次、`ConvertSidToStringSidW`、`ConvertStringSecurityDescriptorToSecurityDescriptorW`）靜默 `return`（Fail-Open），且 `_extract_sid_pointer_from_token_user` 漏出裸 `OSError`。 | 全面改為 Fail-Closed：任一 Win32 API 失敗一律拋 `YscbError(ErrorCode.ACCESS_DENIED, ...)`（與 `_windows_owner_only_sd` 一致），並補單元測試（含 monkeypatch Win32 失敗分支）。 |
| **R02-P1-03** | [`proc.py`](../../core_v2/source/core/core/foundation/proc.py#L900-L918), [`L968-L1029`](../../core_v2/source/core/core/foundation/proc.py#L968-L1029) | `SignalWakeupGuard` 非主執行緒 `close()` 後收到 `SIGTERM`（`SIG_DFL`）因無對應分支遭靜默吞掉、進程無法被終止；自訂 `fallback_h` 在背景執行緒經 `invoke_observer_safely` 呼叫會吞掉 `SystemExit`；主執行緒 `close()` 於 `join` 後才設 `active=False` 仍會誤觸過期回調；`registered == 0` 時洩漏 `yscb-sig-wakeup` 執行緒。 | (1) 進入 `close()` 先將 `active = False` 再復原 handler 與 `join`；(2) `registered == 0` 時立即送 `-1` 並 `join` 清理執行緒；(3) 非 `SIGINT` 之 `SIG_DFL` 切回 OS `SIG_DFL` 並 `signal.raise_signal(sig_num)`；(4) 補齊 `SIGTERM` 與非主執行緒 `close()` 實機測試。 |
| **R02-P1-04** | [`profiler.py`](../../core_v2/source/core/core/foundation/profiler.py#L137-L147), [`L264-L284`](../../core_v2/source/core/core/foundation/profiler.py#L264-L284) | `redact_cli_args` 遇 `yscb config set mymod key --local=true SECRET` 或夾帶 `--approve=tok` 時，因 `_KNOWN_NON_VALUE_CONFIG_FLAGS` 漏列 `--local=`/`--approve=`/`--workspace`/`--locale`/`--cwd`，誤將旗標當值脫敏並把 **`SECRET` 明文落盤**。 | 改以結構化旗標判斷（跳過所有 `--local=*`、`--approve=*` 及帶值／布林全域旗標）再判定位置參數，於 `test_foundation_fs.py` 補齊 `--local=true` 與穿插旗標之防洩漏測試。 |
| **R02-P1-05** | [`atomic.py`](../../core_v2/source/core/core/filesystem/fs/atomic.py#L826-L971) | `sync_tree_from_manifest` 在 `exists=True` 靜默吞掉 `os.rmdir` `OSError`；僅刪 `is_file` 而漏刪 FIFO/Socket；`exists=False` 當 `target_dir` 為一般檔時未刪除；L952 `os.path.samefile` 未捕獲 `OSError`；`os.rmdir` 欠缺 Windows 退避重試；未攔截 manifest 內 `a` 與 `a/b` 檔／目錄衝突。 | 補齊上述 6 項邊界（失敗一律 fail-closed、`rmdir` 加 Windows 重試、檢查 file/dir 衝突、清理非一般檔與 `exists=False` 同名檔），於 `test_foundation_fs.py` 補測 `exists=True`、大小寫改名與 `private_mode=True`。 |
| **R02-P1-06** | [`surface_helpers.py`](../../core_v2/source/core/core/metadata/contributes/surface_helpers.py#L571-L588) | 倉外 `config_binding` 必須源自 `config.local.json` 的安全檢核豁免了 `owner == "project"`，惡意 git 倉庫可透過 `config/core/contribute.json` + `config/foo/config.project.json` 指向 `/home/victim/.ssh` 繞過。 | 僅豁免 `owner == "core"`（或同樣對 `owner == "project"` 之倉外 `config_binding` 強制驗證值來自 `config.local.json`），於 `test_metadata_packaging.py` 補測惡意 `project` 倉外綁定遭拒。 |
| **R02-P1-07** | [`aggregator.py`](../../core_v2/source/core/core/metadata/contributes/aggregator.py#L1175-L1224), [`L1363-L1367`](../../core_v2/source/core/core/metadata/contributes/aggregator.py#L1363-L1367) | (1) 僅在 `cache_entry is not None` 時驅逐 `_disk_bundles`：交錯呼叫 `get_schema_bundle`/`aggregate(strict=False/True)` 後修改 `_schema.json` 會將舊 Schema 結果永久快取於新 `post_sig` 下；(2) 釋鎖後未比對 `_reload_gen` 存在併發世代錯位；(3) `walk_nonsymlink_dir_tree` 跳過符號連結目錄，命中快取反使 `locales` 符號連結逃過安全檢查；(4) 大小寫敏感 `.endswith(".json")` 漏偵測 `.JSON`。 | 無論 `cache_entry` 是否存在，簽章異動一律驅逐 `_disk_bundles[target_module]`；比對 `_reload_gen` 防併發寫回舊世代；簽章雜湊納入符號連結目錄存在性（強制失效重驗）並改用 `.lower().endswith(...)`（或直接追蹤宣告之 locale 相對路徑）；補測快取失效與符號連結拒斥。 |
| **R02-P1-08** | [`services.py`](../../core_v2/source/core/core/execution/runtime/services.py#L547-L611), [`L738-L744`](../../core_v2/source/core/core/execution/runtime/services.py#L738-L744) | `_stat_surface_sig` 無 Racy-Clean 保護：同 mtime tick 原地等長改寫組態時跳過 `eff_cfg.reload()`，隨後 `eff_cfg.fingerprint()` 讀內容產生新 `cfg_fp`，將**舊記憶體組態永久快取於新 `base_fp`**；頂層目錄用 `.exists()` 跟著符號連結逃逸出 `yscb_root`；走訪 `.modules/` 全部檔案反降效能。 | 頂層與子項一律 `is_symlink_or_reparse` 攔截；僅掃描 `config/`、`.config.local/` 與 `.modules/<mod>/{manifest.json,contributes/**}` 且對 `now_ns - st_mtime_ns < 20ms` 視為 Racy-Clean 強制 reload，於 `test_runtime_daemon.py` 補測同 tick 更新與符號連結安全。 |
| **R02-P1-09** | [`engine.py`](../../core_v2/source/core/core/packaging/installer/engine.py#L1333-L1353), [`L1398-L1441`](../../core_v2/source/core/core/packaging/installer/engine.py#L1398-L1441) | (1) `restore_snapshot` 與 `_restore_tx_workspace_guard` 共用同一 `try...except: pass`，`restore_snapshot` 失敗會跳過 `.config.local`/`yscb.config.local.json` 回滾；(2) `_hold_shared_env_leases` 寫死 `.cache/locks` 忽略 `env_pool.cache_dir`，且在 `ensure_env` 釋鎖後才加租約、未複核 `is_env_ready()`（具多組部署 GC TOCTOU）、未依 hash 排序加鎖且 `_materialize_desired_from_mirror_impl` 缺租約保護。 | 拆分獨立 `try/except` 確保兩者必各自回滾並記錄診斷；委派 `env_pool` 自有 `acquire_env_shared_lease`（複用其 `cache_dir`）並依排序後 `env_hash` 持鎖、加鎖後複驗 `is_env_ready()`（若遭 GC 則重建）並覆蓋 mirror 還原路徑。 |
| **R02-P1-10** | [`system_module.py`](../../core_v2/source/core/core/surface/bootstrap/system_module.py#L928-L938)（對照 [`daemon/service.py`](../../core_v2/source/core/core/execution/daemon/service.py#L1669-L1672)） | `daemon/service.py` 對 `CONTROL_RESUME` 從未回傳 `"reloaded"` 鍵，導致 `elif reply.get("reloaded") is False:` 永久為死分支，quiesce 租約逾時自動恢復後永不補發 `CONTROL_RELOAD`。 | 讓 `daemon/service.py` 在 `CONTROL_RESUME` 明確回傳 `"resumed_from_quiesce": bool`（或 `"reloaded": bool`），並於 `system_module.py` 據以補發 `CONTROL_RELOAD`；補測 quiesce 逾時後仍能觸發重載。 |
| **R02-P1-11** | [`_harness.py`](../../core_v2/tests/_harness.py#L414-L536) & [`verify_execution_live.py`](../../core_v2/verify_execution_live.py#L57-L100) | (1) `_harness.py` Windows `powershell.exe`/`lsof`/`taskkill` 未捕獲 `subprocess.TimeoutExpired` 且未設 UTF-8 編碼（中文 Windows CP950 易拋 `UnicodeDecodeError`），亦缺 8.3 短路徑比對；(2) `verify_execution_live.py` 的 `_UnraisableResourceWarningTrap` 與 `PYTHONWARNINGS` 未傳遞至 `--daemon-entry`/`--cli-oneshot`/`_boot.py` 子進程，且在非可重入鎖內格式化 `!r` 具 GC 重入死鎖風險。 | `_harness.py` 捕獲 `(OSError, subprocess.SubprocessError, UnicodeError)`、PowerShell 強制 UTF-8 輸出並同時比對 `safe_realpath` 長短路徑；`verify_execution_live.py` 在鎖外格式化 `repr`、全域設定 `PYTHONWARNINGS=error::ResourceWarning` 並於 daemon/worker 測試入口掛載 unraisable trap。 |

### 2.4 P2 源碼邊界、活規格衝突與靜態清理清單

1. **強引用快取洩漏未洗淨 `caller_env` 與繞過 Gate 0**（[`contracts.py`](../../core_v2/source/core/core/execution/runtime/contracts.py#L716-L777)）：`@lru_cache` / 模組全域字典長期留存最後 64 筆 `raw_input` 與未洗淨 `caller_env`（含密鑰），應改為實例無狀態輕量不可變包裝（或對小字典直接建構 `MappingProxyType(dict(...))`），避免全域強引用與 Gate 0 旁路。
2. **JSON Schema 校驗 Fail-Open 與 Secret 漏脫敏**（[`matrix.py`](../../core_v2/source/core/core/metadata/config/matrix.py#L365-L496), [`L645-L702`](../../core_v2/source/core/core/metadata/config/matrix.py#L645-L702)）：`not`/`anyOf`/`oneOf` 吞掉循環 `$ref`、`$ref` 深度超限與無效 regex（Fail-Open）；`len > 512` 之 `patternProperties` 靜默跳過會造成 Secret 漏脫敏；`_cfg_collect_schema_secret_paths` 缺 `seen_refs` 循環偵測與節點預算上限。
3. **非布林 `ci_approve_gated` Fail-Open 與 `core.uri.{list,check}` 路徑洩漏**（[`entrypoint.py`](../../core_v2/source/core/core/surface/cli/entrypoint.py#L204-L212)、[`system_module.py`](../../core_v2/source/core/core/surface/bootstrap/system_module.py#L1845-L1906)）：`security.ci_approve_gated: "false"` 遇 `YSCB_CI_APPROVE_GATED=1` 會退為 `True`（應對非 `bool` 一律 Fail-Closed）；`core.uri.list` 須過濾私密掛載、`core.uri.check` 須依 `PHYSICAL_PATH` 遮蔽實體路徑；`reload_workspace`（L1376/1378）重複呼叫 `_verify_control_plane_mutation_access` 兩次應去重。
4. **Glob 邊界與括號字元類誤改**（[`primitives.py`](../../core_v2/source/core/core/foundation/primitives.py#L1254-L1306)、[`rules.py`](../../core_v2/source/core/core/filesystem/space/rules.py#L388-L401)）：`preserve_leading_slash=True` 在 pattern 無前導 `/` 時誤放行 `"/foo/bar"`；`"/"`/`"/**"` 快速路徑略過 `type(candidate) is str`；`_normalize_gitignore_caret_classes` 未前進索引導致 `"[[^a]"` 遭改寫為 `"[[!a]"`。
5. **POSIX 併發原子讀取、`SnapshotVault` 時鐘回撥與其他邊界**：
   - [`vfs/provider.py`](../../core_v2/source/core/core/filesystem/vfs/provider.py#L602-L614)：`open_read` 僅在 Windows 重試 inode 替換，POSIX 併發 `write_bytes_atomic` 立即拋 `ACCESS_DENIED`（應雙平台有限重試），且 `_physical_move`/`_physical_mkdir`/`_physical_delete` 補齊 `expose_path=False` 遮罩。
   - [`blob_vault.py`](../../core_v2/source/core/core/filesystem/storage/blob_vault.py#L225-L257)：`open_read` 之 `os.lstat` 補 Windows `PermissionError` 重試，並避免持鎖 `sleep`。
   - [`snapshot.py`](../../core_v2/source/core/core/metadata/config/snapshot.py#L877-L944)：`_prune_locked` 同步處理時鐘回撥、修正 `_cfg_snapshot_sort_key`、先檢 coalesce 視窗避免多餘整樹 I/O，且 [`sync_tree_from_manifest`](../../core_v2/source/core/core/filesystem/fs/atomic.py#L920-L941) 對非私有區保留跳過 `.tmp_*` 防止與 `ConfigStore` 寫入互刪。
   - [`engine.py`](../../core_v2/source/core/core/packaging/installer/engine.py#L542-L544) `_copy_private_tree_to_stage` 遇不可讀備份檔改為 Fail-Closed；[`pool.py`](../../core_v2/source/core/core/packaging/env/pool.py#L599-L606) `.staging_orphan_*` 加 `uuid4().hex[:8]` 避跨進程同名碰撞並覆蓋 L410/L850；[`deployer.py`](../../core_v2/source/core/core/packaging/installer/deployer.py#L325) 原地同步保留 POSIX 可執行位；[`yscb.py`](../../core_v2/yscb.py#L417-L438) `_read_boot_agent_env_prefixes` 改讀解析後 `yscb_root` 並補大小上限與平鋪鍵支援；[`services.py`](../../core_v2/source/core/core/execution/runtime/services.py#L80) 補入 `"logs"` 至 `_RESERVED_NON_MODULE_IDS`；清除零呼叫死函式 `SpcCapturedRegistryView.derive_single_file_rel_path`（[`registry.py`](../../core_v2/source/core/core/filesystem/space/registry.py#L1818-L1828)）。
6. **活規格與實碼直接衝突**：[`dev.md`](../../core_v2/sub_module_design/dev/dev.md#L82) 宣稱 `manifest.json` 頂層 `"dev"` 鍵被 M02 驗證忽略，但 [`manifest.py`](../../core_v2/source/core/core/metadata/config/manifest.py#L28-L43) 並未列入 `_CFG_MANIFEST_ALLOWED_KEYS` 而會直接拋 `CONFIG_INVALID`（須二擇一對齊）；另補齊 [`runtime.md`](../../core_v2/sub_module_design/execution/runtime.md#L24)（跨倉 `GATED` 阻斷）與 [`cli.md`](../../core_v2/sub_module_design/surface/cli.md#L88)（`ci_approve_gated: false` 覆蓋環境變數）文件說明。

### 2.5 原計畫規格漏實作與文檔／SOP 失真清理清單

1. **5 項 `sub_02`／`sub_03` `P01-05` 承諾規格實際未落地（須擇一真正實作或明確移出並誠實記錄）**：
   - `P1-22` [`caller_mode.py`](../../core_v2/source/core/core/surface/cli/caller_mode.py#L248-L249)（見 `R02-P0-04`，必補）。
   - `P1-23` [`approval.py`](../../core_v2/source/core/core/surface/cli/approval.py)（0 diff；`sub_02/P07:32` 虛報已修改）：單次 `--approve` 權杖首次錯配即作廢。
   - `P1-24` [`parser.py`](../../core_v2/source/core/core/surface/cli/parser.py#L412-L427)（`_is_non_value_flag_token` 未改）：字串選項值防吞噬 `--help`/`--offline` 等保留旗標。
   - `P1-18` [`worker_pool.py`](../../core_v2/source/core/core/execution/runtime/worker_pool.py#L618) / `worker_entry.py`（0 diff）：`WorkerBootstrapConfig` 仍走 `argv[3]`，未改 `stdin` 管道消除 `WinError 206`。
   - `P1-17` [`module_slot.py`](../../core_v2/source/core/core/execution/runtime/module_slot.py)：仍持 `slot.load_lock` 執行 `on_init`/`on_start`，且 `_ScopedModuleFinder` 未實作跨模組私有匯入歸因。
2. **測試守門與潔淨室邊界清理**：
   - [`test_gate0.py`](../../core_v2/tests/test_gate0.py#L259-L266), [`L2025-L2083`](../../core_v2/tests/test_gate0.py#L2025-L2083)：類別層可變容器禁令應複用 `_is_mutable_global_expr`（封堵 `dict()`/`Lock()`/`@lru_cache` 旁路）；修補相對 `from ... import foundation` 漏網；移除對 1.x `../ys_codebase/config/core/contribute.json` 的硬耦合與 `if root_contrib.is_file():` 靜默放行。
   - [`test_unplug.py`](../../core_v2/tests/test_unplug.py#L617-L660)：新增 5 階段目前僅有 import-walk 空殼，應補真實行為探針並補 `issubclass(args.exc_type, ResourceWarning)` 檢查。
3. **文檔、日誌與 `TODO.md` 清理（必做）**：
   - [`CHANGELOG.md`](../../CHANGELOG.md#L3-L19)：刪除重複連貼的 2 份副本，並統一改回既有慣例標題 `## 2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella (Completed)`（待全數修復驗收通過後再更新）。
   - [`umbrella_overview.md`](../../plans/2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella/umbrella_overview.md#L5), [`L23-L24`](../../plans/2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella/umbrella_overview.md#L23-L24) 與 `sub_01`～`sub_04` 之 `P06_test_plan.md` / `P07_walkthrough.md` / `changelog.md`：修正 `sub_03`/`sub_04` 狀態與 `FT-01: Pending` 矛盾、修正 `P06` 非法指令 `--all` -> `--suite all`、移除虛報之 `approval.py`/`test_runtime_daemon.py`/`test_rc_e2e.py` 及「18 項已納入回歸」不實宣稱、補齊標準 `changelog.md` 標頭。
   - [`plans/roadmap/TODO.md`](../../plans/roadmap/TODO.md#L7)：還原遭覆寫之既有 `> 模型：Gemini 4 Neon (XHigh)`，並於 `handoff.md`／`ROADMAP.md` 誠實區分 `TODO-35`/`TODO-36`（仍開啟於 `TODO.md`，待 Wave 1.3 閉環）與 `TODO-34`（依 `R02-P1-01` 處置結果決定開關），同步更新 `handoff.md` 過期日期與 `15 階段物理拔除` 字樣。

### 2.6 測試覆蓋率缺口與遠端接手必補回歸測項清單

本次 `+2,733` 行生產異動在 6 支核心領域／E2E 測試套件完全 0 更新。遠端接手修復後，**嚴禁僅靠既有套件或一次性臨時腳本宣稱通過**，必須將以下永久自動化測試落盤至對應套件：

- `test_surface_sdk.py`：`with ModuleEnv(ws) as env:` 開啟 DB/Blob 與 `register_closer` 正常關閉零 `AttributeError`／`0 ResourceWarning`；獨立 `ModuleEnv` 權限為 `standalone` 非 `core`。
- `test_metadata_packaging.py`：`deployer.py` 備份遇符號連結／不可讀檔拋錯時原活模組 100% 完整保留；`engine.py` 回滾 `.config.local` 時 `yscb_root` 權限/ACL 未遭修改且 `restore_snapshot` 失敗時仍回滾 `.config.local`；`surface_helpers.py` 阻斷 `owner=="project"` 惡意倉外 `config_binding`；`aggregator.py` 交錯 `strict` 呼叫無快取毒化且 `locales` 符號連結必拒；`matrix.py` `not`/`anyOf`/`oneOf` 不吞 schema 錯誤與長 regex Secret 必脫敏；`env_pool` 自訂 `cache_dir` 共享租約對齊。
- `test_foundation_fs.py`：`ensure_private_dir`（含 Win32 失敗分支 Fail-Closed）；`sync_tree_from_manifest`（`exists=True/False`、大小寫改名、`private_mode=True`、不吞 `rmdir` 錯）；`SignalWakeupGuard` 非主執行緒 `close()` 後 `SIGTERM` 可正常終止且無過期回調／執行緒洩漏；`redact_cli_args` 覆蓋 `--local=true` 與穿插 `--approve=`；`compile_posix_glob_matcher` 覆蓋 `preserve_leading_slash` 與 `"[[^a]"`。
- `test_runtime_daemon.py`：跨工作區 `SecurityTier.GATED`（含 `A->B->A`）阻斷與跨倉 `approval_scope` 清空；`_stat_surface_sig` 同 tick 原地改寫無快取毒化與符號連結攔截；`CONTROL_RESUME` quiesce 逾時後補發 `CONTROL_RELOAD`。
- `test_surface_cli_e2e.py`：本機 Agent + `YSCB_CALLER_MODE=ci` + `YSCB_CI_APPROVE_GATED=1` 遭降回 `AGENT` 並攔截 `GATED`；非布林 `security.ci_approve_gated: "false"` Fail-Closed；`TODO-34` 若保留須實證命中熱快徑且 `WorkspaceKernel.__init__` 呼叫次數為 0（並合併 `profiler_tree`）；`core.uri.list`/`check` 不洩漏私密掛載實體路徑；`approval.py`/`parser.py` 對應回歸測項。

---

## 3. 結論 (Conclusion)

### 3.1 核心結論

遠端本輪預封版修復在雲端排除錨定（`P0-01`）、跨倉 `GATED` 邊界、SSRF/UNC 防線與部分熱路徑最佳化上具有明確價值，但因幾乎未補任何永久自動化回歸測試，導致導入 **4 項 P0 致命缺陷**、**11 項 P1 嚴重缺陷／死代碼**、**5 項宣稱完成卻未實作的規格**，以及嚴重的文檔與 Walkthrough 失真。**當前狀態嚴禁直接提交或封版**，應在保留正向改進的基礎上由遠端接手執行本報告所列之根因修復與測試補齊。

### 3.2 遠端接手修復與驗收放行標準（Exit Gate）

1. **缺陷清零**：`R02-P0-01`～`R02-P0-04`（4 項）與 `R02-P1-01`～`R02-P1-11`（11 項）100% 根因修復，並針對 §2.5 之 5 項漏實作規格逐一完成實作或明確移出規格與紀錄。
2. **回歸測試落盤**：§2.6 所列永久回歸測試全數納入 `core_v2/tests/`（禁止以臨時腳本取代），並在 **Linux `-B` / `-O -B` 雙模**與 **Windows 11 `-O`** 通過 `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all`（`0 ResourceWarning`）。
3. **文檔與計畫誠實對齊**：完成 §2.4 活規格衝突修補與 §2.5 `CHANGELOG.md`、`TODO.md`、`handoff.md`、`ROADMAP.md` 及傘型計畫／子計畫檔案修正，且全傘型計畫與各子計畫皆通過 `python yscb.py agents-workflow plan verify`（`0 Failed, 0 Warnings`）後方可提交與封版。
