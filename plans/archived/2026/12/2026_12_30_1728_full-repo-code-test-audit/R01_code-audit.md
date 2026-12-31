# 專題調研與分析報告 (Research Report)

> **調研主題**：全倉程式碼深度審計（`code-audit`，Mode A）  
> **建立日期**：2026-12-30  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；`§2` 採完全自由格式排版，依主題性質客觀呈現實證與分析，嚴禁硬湊無意義陪跑方案。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：承接 YSCB 2.0 正式釋出與近期下游跨版本反射缺陷排查經驗，針對全倉第一方生產程式碼進行一次全面且純唯讀的靜態與架構審計。本次審計將三大面向列為同等核心目標：**（1）程式碼抽象潔淨度（`D1–D5`／`S1–S6`）**、**（2）潛在 Bug 與資源／併發風險**、**（3）跨版本可靠性（Cross-version reliability）**，產出具實碼座標與反證驗證的診斷處方，供後續修復閉環排程依據。
- **調研範疇與約束條件**：
  - **涵蓋範圍（`Project ⊃ Module ⊃ File`）**：全倉 9 個第一方模組（`core`、`dev`、`ast`、`knowledge-db`、`agents-workflow`、`agents-workflow-coding`、`vscode-support`、`gcp-support`、`gdrive-workspace`）＋根目錄啟動器 `yscb.py`（共 242 個生產檔、約 158.7k LOC）。對應測試套件另於同計畫 `R02_test-audit.md` 併行盤點。
  - **生命週期模式**：**`Mode A`（破壞性徹底清理）**——允許標記並規劃移除過時相容別名、1 行轉發殼、廢棄回退分支與冗餘公開／內部契約，須同步列出全倉（含 `tests/`）需連動更新之呼叫方清冊。
  - **執行軌道與波次分片（`/swarm` 分批盲審＋獨立反證器）**：嚴守 100% 唯讀（零修改生產碼與測試碼）與反過度設計四紀律（`P0=0` 且 `P1=0` 須誠實標記 Pass）。因 `core` 規模佔全倉逾六成（114 生產檔、97.1k LOC），採 4 波分批喚醒控制並行量：
    - **Wave 1（`core` 生產碼專屬波次）**：`core-found-fs`（`core/foundation` + `core/filesystem` + `core/__init__.py`）、`core-meta-pkg`（`core/metadata` + `core/packaging`）、`core-exec`（`core/execution`）、`core-surface`（`core/surface`）＋獨立 `verifier`。
    - **Wave 2（`core/tests` 專屬波次 + `dev` 與 `yscb.py`）**：`core-test-unit`、`core-test-e2e`（供 `R02`）、`dev-launcher`（`dev` 生產＋測試與 `yscb.py`）＋ `verifier`。
    - **Wave 3（分析與工作流層）**：`ast-auditor`（`ast`）、`kdb-auditor`（`knowledge-db`）、`aw-auditor`（`agents-workflow` + `agents-workflow-coding`）＋ `verifier`。
    - **Wave 4（整合外掛層與全倉宏觀彙整）**：`ext-gdrive`（`gdrive-workspace`）、`ext-vscode-gcp`（`vscode-support` + `gcp-support`）＋ `verifier` 跨倉邊界／重複工具／死碼總反證。
  - **嚴重度與驗證門檻**：依 `CodeQualityStandards.md` 與 `diagnostic-matrix.md` 分級（`P0`／`P1`／`P2`）；所有 `D2` 死碼刪除與高風險 `S3`/`S6` 拆分須通過 `ast refs` + `ast grep` 雙軌驗證與獨立反證器覆核。
  - **環境限制**：本機容器僅有 Python 3.12.3，跨版本可靠性問題以靜態代碼分析、標準庫／語言契約核對與實證邏輯推演為主，不改動任何檔案。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

本次全倉純唯讀審計（`Mode A`）覆蓋 **9 大第一方模組＋根目錄啟動器 `yscb.py`（共 242 支生產檔／~158.7k LOC）**，採 4 波分批盲審並由獨立反證器 `verifier` 逐項實碼驗證（共降級 **10 項過度標註 `P0` 為 `P1`**、修正多處行號偏移，並以 `ast refs` + `ast grep` 雙軌驗證所有 `D2` 死碼／轉發殼與跨模組呼叫端）。

### 2.1 全倉優先修復熱點矩陣（Verified Full-Repo Hotspot Matrix）

| 優先級 | 模組 / 範圍 | 生產檔數 / LOC | 核准生產 `P0` | 對應 `R02` 測試 `P0` | 核心紅區摘要 |
| :---: | :--- | :---: | :---: | :---: | :--- |
| **Tier 1** | `core`（4 生產 Shards） | 114 檔 / 97.1kL | **33** *(20 Bug + 13 S6)* | 13 | 跨倉權限繞過（`compile_contracts`/`doctor`/4 處 `CORE_MODULE_ID`）、Windows Reparse 5 檔 7 處、`DN-07` `daemon.lock`、`coordinator`/`gates` 死鎖鎖序、`pool.py:418` `exc.code` 必炸、`virtiofs` SQLite、13 檔巨石 `S6` |
| **Tier 1** | `gdrive-workspace` + `gcp-support` | 23 檔 / 8.6kL | **14** *(9 gdws + 5 gcp)* | 5 | 安全黑名單大小寫繞過、同 `next_seq` 併發遺失刪除、`HTTPError` socket 洩漏、401 寫入卡死、`_upload_resumable` 無窮迴圈、`oauth_loopback` 永久卡死、`watcher` `TRANSPORT_LOST` 風暴、`core.daemon.status` 錯配 |
| **Tier 1** | `agents-workflow` + `agents-workflow-coding` | 33 檔 / 16.7kL | **13** *(11 Bug + 2 結構)* | 1 | Tier-0 三層快取全無鎖、P06/iterate 圍欄簽核繞過＋漏繁中失敗詞、`archive` 先刪 `handoff.md`、`releaser` 異常鎖死父目錄、Windows 盤符路徑／`frontmatter` 跳脫／`splitlines` 錯位、三方循環依賴 |
| **Tier 2** | `ast` + `knowledge-db` | 42 檔 / 19.4kL | **12** *(6 ast + 6 kdb)* | 5 | `id(ts_language)` ABA、無鎖 `_region_cache`、SQLite 1,000 綁參超限、`grep` 多空間同名檔覆蓋、`kdb` 吞 `list_files` 清庫、`ast_sync_ok=False` 仍落 watermark、聯集 `/docs` 簽章失配、D4 FP/FN 雙錯、4 檔 `S6` |
| **Tier 2** | `yscb.py` + `dev` | 22 檔 / 14.8kL | **4** | 2 | `dev` 專案範本漏 `FORBIDDEN_UNMANAGED_THREAD` 必敗、`yscb.py` `shutil.rmtree(onerror=)` 跨版本必炸＋懶驗證 3 連錯、`fixtures.py` 違規 `shutil.rmtree` 回退 |
| **Tier 3** | `vscode-support` | 9 檔 / 2.8kL | **0** *(Pass 4 檔)* | 0 | 全倉體質最潔淨（僅 8 項 `P1` 結構與邊界強化；`extension_src` TS 端介面已核對一致） |
| **合計** | **全倉 10 目標** | **243 檔 / 159.4kL** | **76** | **26** | 含 57 項實質 Bug／安全／併發／資源／跨版本缺陷 ＋ 18 檔 `D1/S6` 正交軸拆檔 ＋ 1 組三方循環依賴 |

### 2.2 全倉六大系統性同源根因（Cross-Repo Systemic Root Causes）

1. **[S-1 / 跨倉 P0] Windows Reparse Point 全面誤攔 OneDrive/WOF（7 檔 9 處）**：`core` 5 檔（`fs/atomic.py:62`、`foundation/observability.py:623`、`vfs/provider.py:596,618,1016`、`space/registry.py:1391`、`surface/sdk/client.py:191`）＋ `dev` 2 檔（`dev/testing/sandbox.py:132`、`worker.py:42`）均裸檢 `FILE_ATTRIBUTE_REPARSE_POINT`/`0x400`，全倉 **0 處**驗證 `st_reparse_tag`（違反 `core.md` §4-4）。應於 `core.foundation.primitives` 建立單一原語 `is_stat_symlink_or_reparse(st)` 並經 SDK 統一收斂。
2. **[S-2 / 跨倉 P0] 無鎖共享快取與單例狀態併發競態（5 模組）**：`core/surface/bootstrap/{space_sync,lazy_sessions}.py`、`ast/ast_engine/{l0_service,hashing}.py`、`agents-workflow/{ast_adapter,_vfs_cache,compiler}.py`（三層單例全無鎖）、`gcp-support/sdk.py::GcpTransport._cached_grant`、`gdrive-workspace/module_entry.py`（6 欄位）——皆在 `lock=None` 並發 SAFE 任務或背景執行緒間無鎖讀寫／逐出共享可變容器。
3. **[S-3 / 跨版本與跨平台可靠性熱點]**：
   - **已移除／棄用標準庫 API**：`yscb.py:678-707` `shutil.rmtree(..., onerror=...)` 在新版直譯器移除（必拋 `TypeError`）且舊版 Windows 會穿透 NTFS Junction。
   - **例外繼承／型別反射／venv 版型漂移**：`gcp-support/oauth_loopback.py:232` 漏捕 `TimeoutError` 擊穿 `revoke`；`core/surface/{sdk/declarative,cli/index_compiler}` 漏拆 `TypeAliasType` 與全堆疊 `inspect.currentframe()`；`core/execution/{contracts,module_slot}` `Callable[[Any], int]` 漏驗與 `Protocol in __mro__` 誤拒具體子類；`core/packaging/env/pool.py:175` 宿主 pip `<22.3` 不支援 `--python`、`provider.py:277` `url2pathname` 跨版漂移；`dev/testing/sandbox.py:300` 與 `vscode-support/stub_bridge.py:131` 硬寫 `lib/pythonX.Y`（`lib64`/free-threaded 失配）。
   - **Windows / `virtiofs` 邊界缺陷**：`core/filesystem/space/registry.py:2591` 直呼 `sqlite3.connect` 缺 `PRAGMA query_only=ON` 與 `-wal/-shm/-journal` symlink 驗證（`virtiofs` `SIGBUS`）；`core/metadata/config/locale_chain.py:42` Windows CRT 語系名含空白括號遭 `isalnum()` 拒絕；`aw/{builtins_macros,markdown_verifier}` Windows 盤符大小寫／跨磁碟產出 `../../../D:/...`；`gdws/classifier.py:164` 安全黑名單大小寫繞過與 `clean --days` 負 epoch `gmtime` 崩潰；`kdb/checker.py:205` 漏攔 Windows UNC `\\server\share`。
4. **[S-4 / 跨倉 P0] `b"\n"` 行偏移對照 `str.splitlines()` 錯位（2 模組 3 檔）**：`ast/ast_engine/parsers/custom_parsers.py`、`agents-workflow/{markdown_verifier,builtins_plan_hooks}.py` 皆以 `b"\n"` 建表卻配 `splitlines()`，遇 `\r`/`\u2028` 全檔位元組偏移失效。
5. **[S-5 / 基礎原語與常數跨模組碎片化]**：防 symlink `rmtree`（5 份：`core` 4 + `yscb.py` 1）、CommonMark fence 狀態機（5 份：`aw` 4 + `awc` 1，且 `awc/gates.py` 漏用導致簽核繞過）、Agent/CI env 與 `YSCB_CALLER_MODE`（3 份：`core/execution` + `core/surface` + `yscb.py`，且 `JENKINS_URL`/`BITBUCKET_BUILD_NUMBER` 真值語意漂移）、CLI 全域旗標（4 份且逆向滲透 `foundation/profiler.py`）、`SCALAR_VO_TYPES`（4 份）、`_TYPE_ALIAS_TYPES`（3 份）、`strict_parse_json_value`（3 份）、`vscode_dtos.py` fallback DTO（2 份各 ~150L：`aw` + `gdws`）。
6. **[S-6 / 跨模組契約斷裂與死契約]**：`gdws/module_entry.py:408` 漏拆 `core.daemon.status` `SystemResultView.data`；`gdws/watcher.py:121` 誤把 `gcp-support` `TRANSPORT_LOST` 當 410；`kdb/module_entry.py` 忽略 `ast_sync_ok=False` 仍落 `WM_LAST_DOCS_CHECK_SIG` 污染 `aw plan check` fast-pass；`aw/sdk.py::VerifyMarkdownInput.is_sub_plan` 跨模組死契約（3 處傳入 0 處讀取）；`yscb.py:1456` 硬嵌 6 個 `core` 私有路徑符號；`core/execution/daemon/service.py` `_READONLY_CORE_RPC_TASKS` 列入 `core.compile_contracts` 與 `core.doctor` 直接連動兩項跨倉安全 P0。

### 2.3 Wave 1：`core` 生產碼審計明細（114 檔／97.1kL；核准 33 P0）

- **底線不變量確認**：六域單向無環 DAG 零違規；PEP 562 `_LAZY_EXPORTS == sorted(__all__)` 一致；Zero Ticket ID 註解 Pass；高內聚狀態機（`storage/database.py`、`YscbClient` 雙鎖核心等）遵守 No-Split Gate 保留。Clean/Pass 檔案共 26+ 檔（`foundation/{errors,health,dag,primitives}.py`、`filesystem/vfs/{capabilities,echo,readonly}.py`、`storage/database.py`、`space/rules.py`、`metadata/contributes/{spec,compiler}.py`、`packaging/env/{gc,probe}.py` 等）。
- **核准 20 項實質 `P0`（Bug / 安全 / 資源 / 併發 / 跨版本）**：
  1. `fs/atomic.py:62`、`foundation/observability.py:623`、`vfs/provider.py:596,618,1016`、`space/registry.py:1391`、`surface/sdk/client.py:191`（跨核心 `D5` / Compat）：Windows Reparse Point 未檢 `st_reparse_tag` 誤攔 OneDrive/WOF（同 S-1）。
  2. `space/registry.py:2591-2605`（`D5` / Bug）：繞過 `storage/database.py` 直呼 `sqlite3.connect(raw_db)`，缺 `?mode=rw` + `PRAGMA query_only = ON`、缺 `-wal/-shm/-journal` symlink 驗證與 `cur.close()`。
  3. `execution/daemon/spawn_probe.py:187-218,299-305`（Bug / `DN-07`）：外部用戶端獨占試探 `daemon.lock` 與啟動中 Daemon 競態並誤觸 `REAP_THRESHOLD=2` 熔斷。
  4. `packaging/env/pool.py:418`（Bug）：`except YscbError as exc: if exc.code == ...` 必炸 `AttributeError`（`YscbError` 僅有 `.detail.code`）。
  5. `metadata/config/snapshot.py:847-879`（Bug）：`_cfg_execute_atomic_restore_swap` 捕獲 `BaseException` 後把 `KeyboardInterrupt`/`SystemExit` 轉包為 `YscbError(CONFIG_INVALID)`。
  6. `metadata/config/matrix.py:539-554`（Bug）：`not` 組合器 `matched_not` 與 `saw_not_cycle` 互斥，吞沒 `_CfgUnproductiveCycleError` 並靜默誤放。
  7. `execution/runtime/coordinator.py:484-503`（Bug）：`_release_holder_if_active` 未用 `try...finally` 保護 `lock_file.release()`，拋 `OSError` 即永久死鎖等待者。
  8. `execution/runtime/gates.py:870-900`（Bug）：`run_cold_event_turn` 未持 `cur.op_lock` 即於 `reentry_lock` 下遞增 `cur.shared_refs` 並放 OS 鎖，破壞鎖序。
  9. `execution/runtime/turn_session.py:333-349,537-549` & `worker_pool.py:1629-1643`（Bug）：拆卸與 Worker 關閉迴圈缺異常隔離，前置拋錯導致後續冷槽或 Tier 1 子進程變孤兒。
  10. `execution/runtime/contracts.py:890-946`（Bug）：`run_process` 正常結束（`rc==0`）仍截短 `join_cap` 至 `0.02-0.15s` 即關 pipe 與 join，造成靜默截斷與 `BufferedReader` 重入 `RuntimeError`。
  11. `execution/runtime/worker_pool.py:988-1064` & `daemon/service.py:1191-1210,1864`（Bug）：回呼/執行緒啟動置 `try` 外洩漏；`run_forever` `finally` 停機步驟未分層保護；`L1864` 無鎖遍歷 `self._watchers`。
  12. `surface/bootstrap/factory.py:1381-1404`（`D5` / `core.md` §1）：`spawn_or_run_daemon(ttl_override_sec=...)` 內聯複製 spawner 遺漏 `YSCB_FORCE_DAEMON` 覆寫。
  13. `surface/bootstrap/factory.py:465-496`（Bug）：`WorkspaceKernel.__init__` 建出 `_dispatcher` 後失敗漏關 `_dispatcher`、未解綁 locale owner，且 `_space_db.close()` 未隔離保護 `_flight_log_router.close()`。
  14. `surface/bootstrap/lazy_sessions.py:386-411,467-513`（Bug / `S3`）：`ChildKernelPool` 指紋失敗漏關 `built_child`；`_SdkChildDispatcherPool.resolve_child` 持全域 `_lock` 建核、失敗漏關 `built` 且永不回收 `_retired`（與前者重複 80%）。
  15. `surface/bootstrap/space_sync.py:172-182`（Bug）：`_get_ro_specs` 先寫 `last_specs_ref[0]` 再更新 `cached_ro_specs[0]`，併發讀可拿空/舊 tuple 繞過唯讀保護。
  16. `surface/bootstrap/space_sync.py:756-766`（Bug）：`teardown_kernel_resources` `finally: unbind_hooks_fn()` 未捕錯，拋錯即中斷後續清理。
  17. `surface/bootstrap/system_access.py:551-565`（Bug）：`filter_caller_diff_batch._is_rel_visible` 無條件納入 `host_dir`/`yscb_root`，標準 `yscb/` 版型跨倉 `batch.deleted` 恆遭誤殺。
  18. `surface/bootstrap/system_access.py:125,200,327` & `system_groups.py:726`（Security）：4 處守衛未檢 `not cross_ws` 即賦予 `CORE_MODULE_ID` 本倉特權。
  19. `surface/bootstrap/system_module.py:301-333`（`compile_contracts`）& `system_pkg_ops.py:1055-1254`（`doctor`）（Security，2 項）：兩支 `SAFE` + `_READONLY_CORE_RPC_TASKS` 任務零 `cross_ws` 攔截；前者可跨倉觸發編譯與寫快取，後者洩漏警告/venv 路徑並跑全體 donor `health_checks`。
  20. `surface/bootstrap/system_pkg_ops.py:615-635` & `surface/cli/entrypoint.py:1555-1580,1888-1985`（Bug / Resource，2 項）：遷移回滾 `finally` 4 同步呼叫無保護且漏清 `env_verify_stamp.json`；CLI `flight_router` 未即時納 `try...finally` 且關閉順序置於 `session.close()`/`snapshot()` 後導致句柄洩漏。
- **核准 13 檔 `P0` `D1/S6` 正交軸拆分**（皆保留核心狀態機不拆碎）：`space/registry.py` (3,799L)、`foundation/profiler.py` (2,057L，含移除逆向 CLI 旗標)、`foundation/observability.py` (1,297L)、`metadata/config/matrix.py` (2,562L)、`metadata/contributes/aggregator.py` (2,897L)、`metadata/contributes/validator.py` (1,772L)、`packaging/installer/engine.py` (2,552L)、`runtime/module_slot.py` (2,401L)、`rpc/channel.py` (2,590L)、`daemon/service.py` (2,718L)、`runtime/worker_pool.py` (2,539L，守 `parents[3]`)、`sdk/client.py` (1,950L)、`cli/entrypoint.py` (2,042L，含 732L `main()`)。
- **核准高價值 `P1` 摘要**：`packaging/env/pool.py:175`（pip `<22.3` `--python`）、`config/locale_chain.py:42`（Windows 語系名）、`installer/provider.py:277,1456`（`url2pathname` 與空字串 SHA）、`execution/runtime/{contracts,module_slot}`（`Callable`/`Protocol` 反射）、`surface/{sdk/declarative,cli/index_compiler}`（`TypeAliasType` 與 `inspect.currentframe()`）、`foundation/proc.py:286,781,1056`（`NaN` 與 `ps` `TimeoutExpired`）、`fs/lock.py:124`（吞致命 `OSError`）、`codec.py:1415`（`Literal` `True==1` 碰撞）、`space/registry.py:3337`（`".config.local"` 拼錯）、`contributes/aggregator.py:1958`（前導斜線繞過）、`installer/engine.py:1100`（健康檢查漏 symlink/`core/__init__.py`）、`contributes/validator.py:314`（漏 `SnapshotGen`）、`runtime/daemon_wire.py:83`（非 `str` 鍵放行）、`runtime/services.py:1133`（`locale_getter()` 二次呼叫）、`runtime/dispatcher.py:576`（`_local_bg_thread` 競態）、`bootstrap/system_groups.py:883`（`fs_hash` 預設全掃）、`cli/progress.py:303`（鎖內 I/O）、`cli/fast_session.py:466`（例外漏關 `built`）。
- **重構連動紅線**：拆動 `surface/bootstrap/system_*.py` 或 `surface/cli/` 時，**必同步更新** `bootstrap/contract_compiler.py:362-370` 硬編碼 mtime 清單、`tests/test_core_architecture.py`（`_ALLOWED_CORE_IMPORTS_BY_PREFIX` 與 `_CLI_LAZY_IMPORT_ALLOWLIST`，並清 `L770-772` 過期 3 條）、以及 `tests/_cli_e2e_suite.py:1540,10213` monkey-patch 路徑。

### 2.4 Wave 2：`yscb.py` 與 `dev` 生產碼審計明細（22 檔／14.8kL；核准 4 P0）

- **核准 4 項 `P0`（嚴守 `yscb.py` 單檔純 stdlib 不變量）**：
  1. `yscb/source/dev/configurable/config.project.json.tmpl:4-25`（`D5` / `dev.md` §1-2）：`rule_overrides["dev"]` 僅列 5 條，漏列 `FORBIDDEN_UNMANAGED_THREAD`（`sdk.py:140` 有 6 條），新工作區安裝 `dev` 後 `dev check dev` 必敗。
  2. `yscb.py:2632,2656-2678,2760-2773`（Bug / Security）：① `_ensure_deterministic_core_present` 回寫 `yscb.config.json` 後仍傳舊 `base_cfg` 致假漂移；② 自動呼叫 `[GATED]` `restore` 時重導 `stdout->stderr` 且 `json_mode=False`，失敗回 `rc=4` 且 `--json` `stdout` 全空破壞封套；③ `first_cmd` 未跳過 `--approve <tok>` 值位，導致 `yscb --approve <tok> restore` 無法命中繞過表。
  3. `yscb.py:678-707`（Cross-Version / Security）：`_rmtree_safe` 呼叫 `shutil.rmtree(target, onerror=_on_rm_error)`——新版直譯器移除 `onerror` 參數必拋 `TypeError`，且舊版 Windows 會穿透 NTFS Junction；應改為無 `shutil.rmtree` 之後序迭代安全刪樹。
  4. `yscb/source/dev/dev/testing/fixtures.py:148-150`（Security / `dev.md` §4）：`LogicalTestFixture.run` 於 `safe_rmtree_sandbox` 失敗時回退 `shutil.rmtree(path_dir, ignore_errors=True)`，具穿透影子 `.venv` symlink/junction 風險。
- **核准關鍵 `P1` 與接縫**：`releaser.py:1104-1149` + `sdk.py:720-729`（`dev bump --dry-run --sync-launcher` 靜默 `rc=1` 空輸出）；`testing/sandbox.py:132` & `worker.py:42`（Windows Reparse `0x400` 同 S-1）；`sandbox.py:300-337`（`sys.executable` 取代 `sys._base_executable` 且硬寫 `lib/pythonX.Y`）；`worker.py:482`（多重錯誤覆蓋根因）；`checker.py:154,285-318`（`_PKG_DISTS_CACHE` 暖 Daemon 永不失效且 Tier 0 漏 Tier 1 異名套件）；`discovery.py:128,240`（OS `fnmatch` 大小寫分歧與孤立 `]` 拋 `ValueError`）；`builder.py:209`（先刪舊 `.build` 再寫新檔）；`fixtures.py:178`（覆寫私有 `TestCase._callTestMethod`）；`yscb.py:1456`（硬嵌 6 個 `core` 私有路徑符號）、`yscb.py:2221`（協定版本缺失 Fail-Open）、`yscb.py:66,2324`（`_BOOT_VALUE_PREFIX_FLAGS` 漏 `dev` 帶值旗標）。

### 2.5 Wave 3：`ast`、`knowledge-db`、`agents-workflow` + `agents-workflow-coding`（75 檔／36.1kL；核准 25 P0）

- **`ast`（22 檔／13.8kL，全程防自審盲區直接讀碼；核准 6 P0）**：
  - **4 項 Bug / 併發 / SQLite P0**：`ast_engine/grammar_registry.py:29-30,375-407`（以 `id(ts_language)` 當快取鍵無強引用致 GC ABA 污染且全域快取無上限）；`ast_engine/l0_service.py:430-432`（`lock=None` 並發下無鎖 `pop(next(iter(self._region_cache)))`）；`ast_engine/store.py:1667-1671`（`is_pure_non_code_delta` 綁 1,000 參數違 `SQLITE_IN_CHUNK_SIZE=500` 與 SQLite 999 上限）；`ast_engine/grep_service.py:147`（多空間僅按 `rel` 去重靜默丟棄跨空間同名檔）。
  - **2 檔 `D1/S6` P0**：`ast_engine/store.py`（1,916L，4 軸＋消 19 個無狀態假方法）、`ast_engine/engine.py`（1,584L，5 軸）；尊重 No-Split Gate 保留 `sdk.py` 與 `linker.py`。
  - **關鍵 P1**：`treesitter_driver.py:599-963`（365L/nest=8 `S1/S3/S4`）、`engine.py:418`（硬寫 `INDEXED BY`）、`custom_parsers.py`（同 S-4）、`sync_engine.py:177`（吞錯＋先 `ack_cursor` 後寫 `tx_wm`）、`hashing.py:51`（無鎖快取）、`store.py:250`（`GLOB` metachar 與 `[:64]` 截斷）、`l0_service.py`（漏檢 `max_batch_size`）、`_get_ts()` 5 檔重複。
- **`knowledge-db`（20 檔／5.6kL；核准 6 P0）**：
  - **4 項 Bug P0**：`sync/coordinator.py:168-190,261-266,323-326`（吞 `list_files` 錯致全空間誤判 `vanished` 清庫；吞 `read_bytes` 仍推 watermark）；`module_entry.py:820-838,937-1105`（`ast_sync_ok=False` 仍落 `WM_LAST_DOCS_CHECK_SIG` 且 `gate_sync_docs` 丟棄警告污染 fast-pass）；`module_entry.py:1314-1324`（聯集空間盲取 `scan_batches[0]` 簽章永不匹配）；`governance/checker.py:585-609,1218-1236,1459-1480`（單檔同名型別覆寫致 **D4 False Positive**；目錄 `source_paths` 未按 `n.id` 去重致 **D4 False Negative**）。
  - **2 檔 `D1/S6` P0**：`governance/checker.py`（1,938L，3 軸）、`module_entry.py`（1,330L，4 軸）。
  - **最高優先 P1**：`checker.py` ~310L Schema v4 遺留不可達 SQL 路徑（0 外部引用；保留活體 `KdbRepository.list_indexed_files()`）；`module_entry.py:332`（漏 `VfsStat.exists` 與 2s racy-clean）；`checker.py:205,1242`（掃 `snippet` 誤報 `file:///`、漏 UNC、漏 Rust `::`）。
- **`agents-workflow` + `agents-workflow-coding`（33 檔／16.7kL；核准 13 P0）**：
  - **11 項 Bug / 安全 / 併發 P0**：① `ast_adapter.py`/`_vfs_cache.py`/`compiler.py`/`module_entry.py` Tier-0 三層快取全無 `RLock`；② `_vfs_cache.py:81-95` 命中 `json_cache` 漏記依賴與 `root_key`；③ `compiler.py:622-792` `_merge_donor_overlay` 未依 `provenance` 剝舊資產致 `dev check` 刪檔漏報；④ `_validation_cache.py:241-294` 誤用 `now_ns` 致 2s 後永久盲信；⑤ `releaser.py:286,614-647` 寫入持久化 `readonly` 缺 `try...finally` 拋錯永久鎖死父目錄；⑥ `builtins_macros.py:534` + `markdown_verifier.py:147` Windows 盤符大小寫／跨磁碟毀損路徑；⑦ `builtins_macros.py:86-99` `_is_module_installed` 忽略 `donor_uri_remap`；⑧ `frontmatter.py:56-63` 跳脫順序錯損毀 `"C:\\new"` 且未先剝 `#` 註解；⑨ `markdown_verifier.py:100` + `builtins_plan_hooks.py:117` 同 S-4；⑩ `plan_engine.py:1492-1519` `archive` 複製前先刪 `handoff.md` 且回滾不完整；⑪ `agents-workflow-coding/gates.py:29-32,103-106,542-574,723-724,982-983` **圍欄程式碼塊繞過 `P06`/iterate 簽核門禁**，且漏繁中失敗詞（`失敗`/`未通過`/`待執行`）與單列通過忽略其餘列。
  - **2 項結構 P0**：三方循環依賴（`plan_engine` ↔ `vscode_providers` ↔ `backlog`，5 處延遲匯入＋5 處跨私有呼叫）與 `compiler.py`（2,082L，3 軸 `S6`；尊重 No-Split Gate 保留 `plan_engine.py` 與 `markdown_verifier.py`）。

### 2.6 Wave 4：`gdrive-workspace`、`gcp-support`、`vscode-support`（32 檔／11.4kL；核准 14 P0）

- **`gdrive-workspace`（16 檔／6.7kL；核准 9 P0）**：① `classifier.py:164-197` `HARD_SECURITY_EXCLUDES` 缺大小寫不敏感比對（`.ENV`/`SERVER.PEM` 繞過上傳）；② `remote_state.py:431-470` 併發同 `next_seq` 合併丟本地突變後重寫 `expected_sha` 假成功並清 `PENDING_DELETED_SENTINEL`；③ `watcher.py:121-130` 將 `TRANSPORT_LOST` 與寬鬆 `"410" in msg` 誤判 cursor 過期引發全量對帳風暴；④ `module_entry.py:408-412` 漏拆 `core.daemon.status` `SystemResultView.data` 恆誤報離線；⑤ `module_entry.py:244-277,613-633,745-795` 6 欄位無鎖併發讀寫與 `_seen_large_warnings` 無界成長；⑥ `module_entry.py:488-516` `init --rebind` 先清 DB 基線再寫 config 致分裂鎖死；⑦ `reconciler.py:1-2097`（`D1/S6` 3 軸，保留核心三方對帳機內聚）；⑧ `reconciler.py:1839-1846` Sparse Overlay 蒸發未回收空子夾永不 GC；⑨ `reconciler.py:631-633,654,716-722` 重複頂層夾僅取 `next(...)` 第一筆靜默遺失檔案。
- **`gcp-support`（7 檔／1.9kL；核准 5 P0）**：① `sdk.py:178-188` & `oauth_loopback.py:224-229` `HTTPError` 漏 `exc.close()` 洩漏 socket；② `sdk.py:290-328,382,435-505,594` `GcpTransport` 單例無鎖 `_cached_grant` 且 `POST`/`PATCH`/upload 無 401 換票重試致永久卡死；③ `sdk.py:397-516` `_upload_resumable` 漏捕 `(URLError, TimeoutError, OSError)` 且檔案截斷產生反轉 `Content-Range` 陷入無窮迴圈；④ `oauth_loopback.py:124-200` `_CallbackHandler` 缺 socket `timeout` 瀏覽器空閒預連線永久卡死；⑤ `oauth_loopback.py:232,346` `_post_form_token` 漏捕 `TimeoutError`/`OSError` 擊穿 `revoke`。
- **`vscode-support`（9 檔／2.8kL；核准 0 P0 / 8 P1，4 檔 Pass）**：全倉最潔淨；僅收斂 `_paths.py:143` 吞錯恐誤刪 mirrored SDK、`stub_bridge.py:131,230` 硬編 `lib/` 與旁路 `cache://`、`workspace_sync.py:111,195` 裁切與 `UnicodeDecodeError`、`ext_synthesizer.py:179-446` 268L 與未降級 `ValueError`，及內部 0-read dataclass 欄位（保留 JSON 鍵 `"package_json_sha256"`）。

### 2.7 雙軌驗證確認之 `D2` Mode-A 清理清單與反證降級紀錄

- **已雙軌驗證（`ast refs` + `ast grep`）之主要 Mode-A 清理目標**：
  - **`core`（19 組）**：0-ref 死碼（`SpcCapturedRegistryView.iter_raw_files`、`vfs/provider.py:767-804` 不可達 POSIX 分支、`YscbClient._retired_bundles`、`contract_compiler.py::contracts_cache`、`_scrub_space_spec_for_caller`、`approval.py:459-466` 不可達 `CI_PIPELINE`、`context_vars.py::_ActiveServicesEntry` 外露）；重複／別名／轉發殼（`SpaceRegistry.iter_raw_files` 4 處改 `iter_files(..., include_hashes=False)`、`CtbWorkspaceProvenanceGraph._yscb_root`、`parse_locale_chain_tokens` 重匯出別名改走 `metadata.config`、`ins_materialize_module`、`env_resolve_venv_root`/`ins_is_provider_offline`/`ins_get_default_provider` 改 `@property`、`MirrorStore.verify_zip_integrity`、`DeepInfiller` 候選純函式、`DaemonRunState` 別名改 `ContainerState`、`rt_abort_gate_for_shutdown`/`rt_active_slot_modules`、`_BootModuleProviderAdapter`、`cli/{entrypoint,fast_session}.py` 過時鴨子相容分支、`cli_load_index_for_argv`）。
  - **`dev`**：`checker.py::_collect_own_top_names`、`py_audit_disk_cache`/`dirty` 死參鏈、`_thaw_json` 重複、`checker.py:266-272` 7 組 `_X->X` 別名（唯一外部端 `releaser.py:21-28`；拆檔須同步 `checker.py:1167`）、`ast_rules.py:1419` 殘留 `core` 符號。
  - **`ast` / `kdb` / `aw` / `gdws` / `gcp` / `vscode`**：`ast`（`GrammarRegistry.{from_contributes,query_cache_size}`、4 組 0-caller 死參數與 3 支 1 行殼）；`kdb`（310L v4 遺留 SQL 死路徑、`MeansOutput.query`、`LexiconEntry.contributors`、單數 `path_prefix`）；`aw`/`awc`（`BuiltinMacroContext.locale_dialect_keys`、`run_roadmap_list(status=None)`、`VerifyMarkdownInput.is_sub_plan` 決議、33+ `_cli_dtos` 重匯出殼與 `packaging_cli.RELEASE_LOCK`、5 份 fence 狀態機收斂）；`gdws`（`DriveClient.drive_id`、`WM_LAST_ACTIVE_BRANCH`、`classify_eligibility`、`compute_status`、`vscode_dtos` 2 個未用符號）；`gcp`（`GCP_REST_CALL_REF`/`GCP_POLL_OPERATION_REF` 0-caller 需與文件同步決議）；`vscode`（6 個 0-read 內部 dataclass 欄位與固定空回傳槽）。
- **獨立反證器降級紀錄（防止過度工程，共 10 項 P0 降為 P1）**：`core` 5 項（`installer/engine.py:1567` 微秒級 TOCTOU 依 `Honest-but-Buggy` 降 P1、`manifest.py:620` 77L 側表降 P1、`contract_compiler.py:214` 僅併發熱編修觸發降 P1、`factory.py:169,651,797` 降 P1、`system_groups.py` 無狀態薄門面不以 LOC 升格；另保留 `DependencySolver` DI 注入點）；`ast` 1 項（`treesitter_driver.py:599` 365L 降 P1 `D3`）；`kdb` 1 項（310L 遺留死路徑降最高優先 P1 `D2`）；`aw` 2 項（`is_sub_plan` 死契約、`run_roadmap_promote` 降 P1）；另 1 項測試降級詳見 `R02_test-audit.md`。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：全倉 9 大第一方模組＋`yscb.py`（243 檔／159.4k LOC）已完成 4 波盲審與獨立反證，共核准 **76 項生產碼 `P0`**（57 項實質 Bug／安全／併發／資源／跨版本缺陷 ＋ 18 檔 `D1/S6` 正交軸拆檔 ＋ 1 組三方循環依賴）與 **6 大跨倉系統性同源根因（`S-1`–`S-6`）**；僅 `vscode-support` 達 `P0 = 0`（Pass 4 檔）。底線架構 DAG 與 PEP 562 門面整體穩固，但**跨倉安全邊界、無鎖並發共享快取、Windows Reparse Point / 路徑邊界、跨版本 stdlib 演進與巨石檔正交軸混雜**構成明確高風險區，建議以「先修 P0 缺陷與跨倉共用原語、再分模組收斂 `S6`/`D2`」分階段落地，切勿單次大爆改。
- **後續建議（供拍板選用）**：
  1. **建議主軌道 — `aw.batch` 分批批次修復（搭配 `R02_test-audit.md` 同步淨化測試安全網）**：按優先熱點矩陣切為 **5–6 個子計畫**順序推進：
     - `sub_01`：**跨倉基礎原語與緊急跨版本/安全止血**（`S-1` Reparse 原語 + `yscb.py` `rmtree`/懶驗證 + `core` 跨倉權限/`pool.py:418`/`virtiofs` SQLite + `dev` 範本同步）。
     - `sub_02`：**`core` 執行期併發與啟動資源閉環**（`DN-07`、`coordinator`/`gates`/`contracts`/`worker_pool`/`factory`/`lazy_sessions`/`entrypoint` 資源與鎖序修復 + `core/tests` E2E 孤兒偵測假綠修復）。
     - `sub_03`：**`agents-workflow` + `agents-workflow-coding` + `knowledge-db` + `ast` 閉環**（`S-2` 無鎖快取、`S-4` `splitlines`、`awc/gates.py` 簽核繞過、`kdb` 清庫/watermark/D4 雙錯、`ast` ABA/1,000 參數/grep 覆蓋）。
     - `sub_04`：**`gdrive-workspace` + `gcp-support` 雲端同步與憑證止血**（大小寫安全繞過、`HTTPError` socket 洩漏、401 寫入卡死、無窮迴圈、loopback 逾時、`watcher` 風暴、`core.daemon.status` 錯配）。
     - `sub_05`：**`Mode A` 結構潔淨度收斂（`S6` 拆檔、`S-5` 重複原語收斂、`D2` 死碼刪除與測試 1:1 淨化）**，可依模組單獨開子計畫或轉接 **`code.perf-loop` 多軸閉環**做效能＋潔淨度驗證。
  2. **替代輕量軌**：若只想先出一個緊急 patch 版本（如 `2.0.0.2`），可先挑 `sub_01` + `sub_04` 高危 Bug 走 `code.full`，其餘 `S6`/`D2` 轉入 `/roadmap` 分期消化。

- [x] 確認開發者對調研結論與後續方向之拍板（2026-12-30 核准全包走 `aw.batch` 7 子計畫＋尾部 `code.perf-loop`；爭議 3 項拍板：`1` 刪 `is_sub_plan`、`2` 保留 `GCP_REST_CALL_REF`/`GCP_POLL_OPERATION_REF` 並補測、`3` `core` 三組別名／假類全依 Mode A 收斂）
