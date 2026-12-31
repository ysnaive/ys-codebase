# 效能優化閉環實驗日誌 (Performance Experiment Log)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. Step 0 基線盤點與熱點表 (Baseline & Hotspot Inventory)

- **實驗隔離分支與基準 Commit**：分支 `refactor/full-repo-audit-20261230`、基準 Commit `74845c7e`；暫態目標錨點：未啟用；閉環啟動時間：`2026-12-30T21:16Z`（10 小時上限 `2026-12-31T07:16Z`）。
- **量測環境與組態**：`/home/developer/.gemini/antigravity/brain/2ce0c12f-c037-4f5c-a5d1-e72664f42ed1/scratch/perf_bench.py`（1 次預熱 + 5 次正式量測取中位數，Track A `@build` 全模組）。
- **Step 0 基線數據（`74845c7e`）**：
  - **B1 `cli_cold_status`**：`470.23 ms`（458.63–492.37 ms，`modules=9, spaces=18`）
  - **B2 `cli_warm_status`**：`497.70 ms`（487.74–502.66 ms，`COLD_ONLY`）
  - **B3a `ast_grep_warm`**：`281.35 ms`（278.86–308.42 ms，`files_scanned=703, matches=108`）
  - **B3b `ast_outline_warm`**：`168.44 ms`（161.89–175.13 ms，`symbols=38, lines=79`）
  - **B4 `kdb_docs_check`**：`210.62 ms`（203.97–221.97 ms，`managed_docs=48, unmanaged=182`）
  - **B5 `aw_compile`**：`155.23 ms`（150.18–162.71 ms，`artifacts=109, skills=31`）
  - **B6 `dev_check_all`**：`573.46 ms`（459.28–750.49 ms，`targets=10, total_files=374`）
  - **B7 `doctor_cold`**：`1557.57 ms`（1540.23–1565.39 ms，`module_checks=7`）
- **Top 熱點排序（`--profile` 實證）**：
  1. `Bootstrap.Launcher` (`from core.surface.cli import main` 61.65ms) ＋冷啟動 `from core.surface.bootstrap import WorkspaceKernelFactory` (160.40ms) — 影響全部 B1–B7。
  2. `B7 doctor_cold`：`gdrive-workspace.health_check` 218.80ms（`HashMiss` 111.35ms + 16× `match_spaces` 41.74ms）與 `agents-workflow.health_check` 115.94ms（96.5% 黑盒）。
  3. `B6 dev_check_all`：`Dev.CheckExternalValidators` 141.00ms（8× `Aw.DevValidateDryCompile` 92.16ms 含 24× `core.config.inspect` 27.10ms）＋ `Dev.CheckWalkAndAudit` 96.31ms。
  4. `B3a ast_grep_warm`：`Ast.GrepScanFiles` 78.34ms（703 次序列讀檔）＋ `Ast.GrepCollectFiles` 47.89ms（20.54ms self + 3× `space.files` IPC）。
  5. `B4 kdb_docs_check`：`Kdb.SyncAst` 41.12ms（6 次序列 worker callback ~17.1ms 純 IPC 開銷）。

---

## 1. 迭代紀錄總表 (Iteration Summary Table)

| 輪次 | UTC 時間 | 類型 | 目標模組 / 符號 | 假設摘要 | 關鍵指標 (Before -> After) | 回歸守門 | 裁決 | Commit |
| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| R01 | 21:39 | Exit A | `core/surface/cli/` | 延遲載入 CLI 非熱路徑匯入以縮減 `Bootstrap.Launcher` 61.65ms | B1 470.2→465.9ms (-0.9%), B3b 168.4→164.9ms (-2.1%), B4 210.6→205.1ms (-2.6%), B7 1557.6→1534.5ms (-1.5%) | Passed (141/141 + 3 E2E) | **REVERT** | — |
| R02 | 21:56 | Exit A | `gdrive-workspace/{scanner,status_projector,_space_matcher}.py` | 唯讀離線 `health_check` 跳過無基線檔案 SHA-256 並批次取代 16× `core.space.match_spaces` | **B7 `doctor_cold` 1557.57→1441.67ms (-7.4%)**；`gdws.health_check` 218.80→46.83ms (-78.6%, 4.67×) | Passed (38/38 + 10/10 check) | **KEEP** | `db0143e8` |
| R03 | 22:13 | Exit A | `agents-workflow/{dev_validator,compiler*,_vfs_cache}.py` | 綁定 `ScopedVfs` 強參照代際快取基底編譯狀態並消除 24× 重複 `core.config.inspect` | **B6 `dev_check_all` 573.46→427.96ms (-25.4%)**；**B5 `aw_compile` 155.23→144.96ms (-6.6%)**；`Aw/DevValidateDryCompile` 92.16→21.32ms (-76.9%) | Passed (65/65 + 12/12 + 10/10 check) | **KEEP** | `3511fb81` |
| R04 | 22:32 | Exit A + Profiling | `agents-workflow/{releaser,_config_inspect,compiler*,packaging_cli}.py` | 埋點並以 `fast_meta_fingerprint`/`watched_dirs` + 2s racy-clean 優化 `health_check` 發布新鮮度檢查 | **`aw.health_check` 115.94→29.48ms (-74.6%, 3.93×)**；**B7 `doctor_cold` 1441.67→1367.13ms (-5.2%；累計 vs Step 0 -12.2%)**；解除 96.5% 黑盒 | Passed (66/66 + 12/12 + 10/10 check) | **KEEP** | `e3c264c3` |
| R05 | 22:44 | Exit A | `ast/ast_engine/grep_service.py` | 加入綁定 `ScopedVfs` 之有界無鎖 `GrepCache`（4096 檔 / 32MiB + 2s racy-clean）並精簡 URI 收集 | **B3a `ast_grep_warm` 281.35→218.55ms (-22.3% vs Step 0 / -25.2% vs R04)**；`Ast/GrepScanFiles` 78.34→7.70ms (-90.2%, 10.17×) | Passed (62/62 + 10/10 check) | **KEEP** | `cb808ac0` |
| R06 | 23:00 | Exit A + Profiling | `dev/dev/checker.py` | 埋點並加入綁定 `ScopedVfs` 之 `DevCheckWarmCache` + `os.scandir`/`lstat` 防 symlink 暖走訪快取 | **B6 `dev_check_all` 427.96→306.73ms (-28.3%；累計 vs Step 0 -46.5%)**；`Dev/CheckWalkAndAudit` 96.31→15.58ms (-83.8%, 6.18×) | Passed (85/85 + 10/10 check) | **KEEP** | `5d3161bd` |

---

## 2. 逐輪／逐波詳細紀錄 (Per-Round / Per-Wave Detailed Notes)

### R01：`core/surface/cli/` 延遲匯入實驗（REVERT）
- **剖析依據／反詰結論**：Step 0 顯示 `from core.surface.cli import main` 佔 61.65ms；實作後 `Bootstrap/Launcher` 降至 17.71ms，但獨立 `perf-verifier` `--profile` 證實絕大部分模組僅平移至 `SecurityPolicy`/`CliIndexAndRoute`/`DaemonRPC`/`OpenSession`，實質端到端收益僅 0.6%–3.0%，不符 `>= 5%` 門檻且新增 18 條 `_CLI_LAZY_IMPORT_ALLOWLIST`。
- **裁決理由**：**REVERT**（已還原 `yscb/source/core/` 並重裝原 `core@build`）；洞察確認後續應專攻「真正可消除之執行期重複工作」而非匯入平移。

### R02：`gdrive-workspace` 離線 `health_check` 雜湊短路與空間比對批次化（KEEP，`db0143e8`）
- **剖析依據／反詰結論與變更內容**：Step 0 `B7 doctor_cold` 中 `gdws.health_check` 耗 218.80ms（`HashMiss` 111.35ms + `BaselineUnion` 16× `match_spaces` 41.74ms）。在 `scanner.py` 對唯讀離線且無基線檔案短路跳過 VFS SHA-256（保留 mtime-only touch / 同長度修改 / A→B→A 完整雜湊等價），並新增 `_space_matcher.py` 以單次 `core.space.list`（1.31ms）取代 16× `match_spaces`（經反方驗真補齊單檔 `SpaceSpec.entries` 與 `yscb/` 控制面保守回退）。
- **量測數據**：`B7 doctor_cold`（`module_checks=7`）`1557.57 → 1441.67 ms`（`-115.90 ms / -7.4%`）；`gdws.health_check` `218.80 → 46.83 ms`（`-78.6%`）；`HashMiss` `111.35 → 0.91 ms`；`BaselineUnion` `41.74 → 4.21 ms`；`B1`–`B6` 零退化。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test gdrive-workspace -j 2` 38/38 PASS、`kdb docs check --strict` 48 份 0 errors/0 warns。
- **裁決理由**：**KEEP**（原子 Commit `db0143e8`）。

### R03：`agents-workflow` `dev_validator` 基底編譯與 `config.inspect` 快取（KEEP，`3511fb81`）
- **剖析依據／反詰結論與變更內容**：Step 0 `B6 dev_check_all` 中 `Dev/CheckExternalValidators` 耗 141.00ms（8× `Aw/DevValidateDryCompile` 92.16ms、24× `core.config.inspect` 27.10ms）。以強參照 `vfs_ref` 綁定 `_VfsGenState`（Core 任何 config/模組/語系異動皆鑄造新 `ScopedVfs`，零 ABA／過期風險），並先做即時 JSON 樹等價檢查（`donor_meta_equiv`）搭配 2s racy-clean `donor_source_hashes` 共享基底編譯與 config inspect。
- **量測數據**：`B6 dev_check_all`（`targets=10, total_files=375`）`573.46 → 427.96 ms`（`-145.50 ms / -25.4%`）；`B5 aw_compile`（`109 artifacts, 31 skills`）`155.23 → 144.96 ms`（`-10.27 ms / -6.6%`）；`core.config.inspect` `24× (27.10ms) → 0×`；其餘基準零退化。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test agents-workflow -j 2` 65/65 PASS、`dev test agents-workflow-coding -j 2` 12/12 PASS。
- **裁決理由**：**KEEP**（原子 Commit `3511fb81`）。

### R04：`agents-workflow` `health_check` 發布新鮮度埋點與快速短路（KEEP，`e3c264c3`）
- **剖析依據／反詰結論與變更內容**：Step 0 `agents-workflow.health_check` 耗 115.94ms（111.84ms self，96.5% 黑盒）。在 `releaser.py` 新增零開銷 `prof_scope`（`Aw/HealthLoadManifest`、`Aw/HealthFastShortCircuit` 及 5 子段），並加入相容 v1 回退之 `fast_meta_fingerprint` 與 `watched_dirs`（保留 `orphans > error_last_release > missing > stale > fresh` 優先序、`entry_inject` 必做 SHA-256 及 2s racy-clean 防護），抽離共用 `_config_inspect.py`。
- **量測數據**：`agents-workflow.health_check` `115.94 → 29.48 ms`（`-86.46 ms / -74.6%`, `3.93×`）；`B7 doctor_cold`（`module_checks=7`）`1441.67 → 1367.13 ms`（累計 vs Step 0 `-190.44 ms / -12.2%`）；`B6` 進一步降至 `413.22 ms`；`aw release --dry-run` 等價無異動。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test agents-workflow -j 2` 66/66 PASS、`dev test agents-workflow-coding -j 2` 12/12 PASS。
- **裁決理由**：**KEEP**（原子 Commit `e3c264c3`）。

### R05：`ast` `grep_service` 有界 VFS 快取與 URI 收集優化（KEEP，`cb808ac0`）
- **剖析依據／反詰結論與變更內容**：Step 0 `B3a ast_grep_warm`（`708` 檔）中 `Ast/GrepScanFiles` 耗 78.34ms、`Ast/GrepCollectFiles` 耗 47.89ms。加入綁定 `ScopedVfs` 強參照之有界無鎖 FIFO `GrepCache`（上限 4096 檔 / 32 MiB、2s racy-clean 防護、TOCTOU 長度檢查、`clear_caches()`/`clean()` 連動清空）並精簡 URI 收集。
- **量測數據**：`B3a ast_grep_warm`（`files_scanned=708, matches=108`）`281.35 → 218.55 ms`（`-22.3%` vs Step 0 / `-25.2%` vs R04）；`Ast/GrepScanFiles` `78.34 → 7.70 ms`（`-90.2%`, `10.17×`）；`Ast` worker 總耗時 `126.23 → 51.64 ms`（`-59.1%`）；其餘基準零退化。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test ast -j 2` 62/62 PASS。
- **裁決理由**：**KEEP**（原子 Commit `cb808ac0`）。

### R06：`dev` `CheckWalkAndAudit` 埋點與 `ScopedVfs` 綁定 `scandir` 暖快取（KEEP，`5d3161bd`）
- **剖析依據／反詰結論與變更內容**：Step 0 `B6 dev_check_all` 中 `Dev/CheckWalkAndAudit`（9×）耗 96.31ms 且 100% 黑盒。新增零開銷子段埋點（`WalkTree`/`AuditEntries`/`CheckManifest`）與綁定 `ScopedVfs` 強參照之無鎖有界 `DevCheckWarmCache` + `os.scandir`/`os.lstat` 防 symlink 快路徑（對齊 Core 過濾規則、根目錄符號連結回退 `ctx.vfs.stat`、虛擬 VFS 完整回退、2s racy-clean）。
- **量測數據**：`B6 dev_check_all`（`targets=10, total_files=376`）`427.96 → 306.73 ms`（`-28.3%` vs R03；累計 vs Step 0 **`-266.73 ms / -46.5%`**）；`Dev/CheckWalkAndAudit` `96.31 → 15.58 ms`（`-83.8%`, `6.18×`）；其餘基準零退化。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test dev -j 2` 85/85 PASS。
- **裁決理由**：**KEEP**（原子 Commit `5d3161bd`）。

> **Phase 1 → Phase 2 動態切換（23:00Z）**：Phase 1 `profiling-hotspot` 全部 4 大可消除熱點（`gdws.health_check` -78.6%、`aw.dev_validator` -76.9%、`aw.health_check` -74.6%、`ast.grep_scan` -90.2%、`dev.walk_and_audit` -83.8%）皆已顯著收斂，剩餘延遲為 Python 啟動／匯入下限與兩筆 Exit B 架構擴充（`DA-01`、`DA-02`，已登錄 `deferred_audit.md`）。依 `perf_charter.md` §2 授權，自 R07 起正式切換至 **Phase 2 原始碼深度閱讀（`/code-audit` + `/test-audit` 標竿，一次一項目）**。

### R07：`core` `HotWorkerPool` 複用 `_GroupBootFlight` 指紋與 SDK 目錄消除雙重雜湊與 TOCTOU（KEEP，`93729a6c`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀發現 `core/execution/runtime/worker_pool.py` 於 `_try_spawn_under_group_lock()` 已計算 `target_fp`、`target_meta` 與 `cur_sdk_cat`，但 `_spawn_hot_worker()` 未沿用而重複全樹磁碟 SHA-256 掃描（啟動＋崩潰隔離重試 2–4×），且兩次掃描間檔案異動會引發 `spawned.boot_fingerprint != flight.target_fp` TOCTOU 失配。於 `_GroupBootFlight` 增補 `target_meta` 與 `sdk_catalog` 並由所有內部呼點透傳 `flight=flight`；強化 `test_execution_core.py` 既有關鍵斷言並新增毒丸隔離＋TOCTOU＋epoch 輪替回歸測試。
- **量測數據**：全項零退化，且 `B7 doctor_cold`（`module_checks=7`）順帶自 `1352.03 → 1323.52 ms`（`-28.51 ms`；累計 vs Step 0 `-234.05 ms / -15.0%`）；`B6` `300.93 ms`、`B3a` `208.65 ms`、`B5` `149.87 ms`。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test core -j 2` 142/142 PASS、`dev test core --e2e -k "test_runtime_daemon_a or test_runtime_daemon_b"` 28/28 PASS。
- **裁決理由**：**KEEP**（原子 Commit `93729a6c`）。

### R08：`dev/checker.py` 實體 `scandir` 補齊 `S_ISREG` 過濾與 Win32 `st_ino == 0` 快取對齊（KEEP，`1c1c3398`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀發現 `dev/checker.py` `os.scandir` 快路徑未過濾非一般檔（FIFO/socket 會觸發 `open_read` 拒絕或阻塞），且 Win32 `DirEntry.stat().st_ino == 0` 與 `os.lstat` 非零 NTFS FileIndex 不對齊。補齊 `stat.S_ISREG(st.st_mode)` 過濾（0 額外 syscall）與 `_resolve_memo_ino` / `_stat_sig_matches`（POSIX 0 額外 syscall、Win32 僅冷 miss 補一次 `os.lstat` 並 fail-closed 拒收 `memo_ino == 0`，達成 `scandir` ↔ `vfs.stat` 雙向對齊，同步收斂 `.py` 支線改用 `_store_stat_memo_entry()`）；於 `test_checker.py` 補齊 POSIX 實體 `os.mkfifo`＋合成 `S_IFIFO`/`S_IFSOCK` 與 Win32 `st_ino == 0` 全情境回歸測試。
- **量測數據**：`B6 dev_check_all`（`targets=10, total_files=376`, 7 runs）`300.93–306.73 → 297.52 ms`（零退化，累計 vs Step 0 **`-275.94 ms / -48.1%`**）；其餘基準零退化。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test dev -j 2` 87/87 PASS。
- **裁決理由**：**KEEP**（原子 Commit `1c1c3398`）。

### R09：`dev/checker.py` 拆分 `check_single_module` 巨函式、收斂 5× 非 `.py` 暖快取骨架與補齊 `T-06` 測試（KEEP，`f3020df0`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀檢出 `check_single_module` 膨脹至 615 行（巢狀 8 層）且 `README.md`/`configurable`/`docs`/`contributes`/`locales` 5 處重複非 `.py` 暖快取骨架。抽出 `_audit_cached_non_py_entry`（62L）與線性階段輔助函式，將 `check_single_module` 壓降至 **126 行、巢狀 4 層**，100% 保留 7 項 `prof_scope` 與 R08 `S_ISREG`/`Win32 st_ino==0` 語意；於 `test_checker.py` 補齊 `schema_memo`（編輯／刪除）與非 `.py` 暖快取失效 2 支 `T-06` 測試。
- **量測數據**：`B6 dev_check_all`（7 runs）`301.02 ms`（零退化），`Dev/CheckWalkAndAudit` `12.49 ms`；7 項 `prof_scope` 名稱與層級完全一致。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test dev -j 2` 89/89 PASS。
- **裁決理由**：**KEEP**（原子 Commit `f3020df0`）。

### R10：`core` `contract_compiler.py` 收斂 11× `cache_lock` 重複分支與壓平 `_build_compile_sdk_catalog`（KEEP，`ea01ce2f`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀檢出 `contract_compiler.py` 含 11 處 `if cache_lock is not None: with cache_lock: ... else: ...` 重複樣板與 `_build_compile_sdk_catalog` 巢狀深度 9。引入 `_cache_guard(cache_lock)`（`nullcontext()`，迴圈外複用）與 `_put_bounded_cache_entry`、拆出 `_load_sibling_manifest_cached` / `_merge_source_sibling_manifests`，重複鎖分支降至 `0`、最大巢狀深度 `9 → 2`；於 `test_surface_bootstrap.py` 新增有鎖／無鎖滿槽驅逐（`MAX=32/64`）等價回歸測試。
- **量測數據**：`B1` `462.71 ms`、`B6` `315.64 ms`、`B7` `1398.42 ms`（零退化）。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test core -j 2` 143/143 PASS。
- **裁決理由**：**KEEP**（原子 Commit `ea01ce2f`）。

### R11：`agents-workflow` 修復同 `ScopedVfs` 組態突變 `_VfsGenState` 中毒與 `release` 假新鮮鎖死（KEEP，`eea0eadb`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀揭露 `packaging_cli.py:run_target_mutate` 於 `RELEASE_LOCK` 同 `ctx.vfs` 內呼叫 `core.config.set` 後緊接 `materialize_workspace_bundle`，`compiler.py` 見 `vfs_gen.vfs_ref is ctx.vfs` 重用舊 `aw_cfg` 與舊 `bundle`；隨後 `releaser.py` 將中毒的 `active_targets` 寫入 `release_manifest.json` 且短路線未驗證 `active_targets == tuple(dict.fromkeys(aw_cfg.release_targets))`，導致永久假 `fresh`。改為即時讀 `aw_cfg` 偵測異動即重置 `_VfsGenState`、提供 `invalidate_active_compile_vfs_gen()` 供 `run_target_mutate` 呼叫，並於快／慢兩條 short-circuit 補齊 `active_targets` 守衛；於 `test_compiler_and_releaser.py` 新增 3 支脫離 20ms racy 視窗與中毒 manifest 回歸測試。
- **量測數據**：`B5` `151.37 ms`、`B6` `296.34 ms`、`B7` `1354.33 ms`（零退化）；`aw release --dry-run` `written=0, unchanged=109, warnings=0`。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test agents-workflow -j 2` 69/69 PASS、`dev test agents-workflow-coding -j 2` 12/12 PASS。
- **裁決理由**：**KEEP**（原子 Commit `eea0eadb`）。

### R12：`gdrive-workspace` 修復 `SyncSpaceFastMatcher` 空 `include`、`YscbError`、Win32 大小寫與 `yscb/` 控制面精準守衛（KEEP，`46fe0e20`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀檢出 `_space_matcher.py` 四處語意／跨平台缺陷：非 `gitignore` 空 `include=()` 未補預設 `("*",)` 導致離線漏算本地刪除、`try_get_physical_path` 未捕獲 `YscbError` 與 `None` 靜默 `continue`、`_UNIVERSAL_GLOBS` 誤納 `*/**` 及 Win32 `_normcase` 遺漏；首版全面回退 `in_yscb` 遭反方基準攔截 `+39ms`（`Gdws/Status/BaselineUnion` `4.21 → 42.04 ms`），隨即精準對齊 Core 控制面子樹（保留 `module.source://` 顯式納管之 `source/core` 快路徑）收回回退；於 `test_reconciler.py` 新增 3 支覆蓋測試。
- **量測數據**：`B7 doctor_cold` `1367.67 ms`、`gdrive-workspace.health_check` `52.40 ms`、`Gdws/Status/BaselineUnion` **`4.08 ms`**（`0× core.space.match_spaces`），零效能退化。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test gdrive-workspace -j 2` 41/41 PASS。
- **裁決理由**：**KEEP**（原子 Commit `46fe0e20`）。

### R13：`ast` `_GrepCacheState.put_blob` 覆寫膨脹 FIFO 孤兒鍵與並發 `_approx_bytes` 漂移修復（KEEP，`ae3b6635`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀檢出 `_GrepCacheState.put_blob` 覆寫既有鍵膨脹超限時，驅逐迴圈遇 `old_k == key: continue` 未重新排隊，使該鍵淪為脫離 `_blob_order` 的孤兒鍵並在下次寫入誤觸 `IndexError` 整表清空（含剛寫入鍵）；並發非原子 `_approx_bytes` 正向漂移亦觸發同樣整表誤清。補上 `requeue_key` 迴圈後補回 `_blob_order`，並於 `except IndexError` 冷路徑以 `.copy()` 安全重算 `_approx_bytes`、僅驅逐非 `key` 條目並重建 `_blob_order`；於 `test_l1_queries_and_cli.py` 新增 4 情境邊界回歸測試。
- **量測數據**：`B3a ast_grep_warm` **`210.98 ms`**、`B3b ast_outline_warm` `172.44 ms`（零退化）。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test ast -j 2` 63/63 PASS。
- **裁決理由**：**KEEP**（原子 Commit `ae3b6635`）。

### R14：`gdrive-workspace` 改採單任務 `GcpTransport` 消除 Warm Daemon 跨任務舊憑證殘留（KEEP，`f780390c`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀檢出 `GdriveWorkspaceModule.__init__` 建立單例長壽命 `GcpTransport()`，於 Warm Daemon 切帳（`gcp auth login`）、撤銷（`gcp auth revoke`）或異動 `quota_project_id` 後仍持續沿用舊 `_cached_grant` 長達 ~59 分鐘。改存 `self._custom_transport` 保留測試注入相容，預設於 `_make_drive()` 每次任務建立獨立 `GcpTransport()`（單任務內仍共享 `_cached_grant`）；於 `test_module_entry_cli.py` 補齊單任務重用、切帳、撤銷與自訂注入回歸測試。
- **量測數據**：`B7 doctor_cold` **`1344.73 ms`**（零退化）。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test gdrive-workspace -j 2` 42/42 PASS。
- **裁決理由**：**KEEP**（原子 Commit `f780390c`）。

### R15：`gdrive-workspace` `poll_remote_periodic` 補齊 `enforce_rebind_fence` 封堵舊 Drive 輪詢與游標污染（KEEP，`e5aef371`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀盤點全模組 `read_watermarks_snapshot` / `_make_drive` 呼點，確認唯獨 `poll_remote_periodic` 漏檢 `enforce_rebind_fence(cfg.root_folder_id, wm)`，導致未 `--rebind` 或孤兒 baselines 狀態下仍輪詢舊 Drive 並推進 `changes_page_token`。於讀取 `wm` 後補齊 1 行 `enforce_rebind_fence(cfg.root_folder_id, wm)`；於 `test_module_entry_cli.py` 補齊 mismatch、正向對照與孤兒 baselines 三情境回歸測試。
- **量測數據**：`B7 doctor_cold` `1384.46 ms`（結構性零退化）。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test gdrive-workspace -j 2` 43/43 PASS。
- **裁決理由**：**KEEP**（原子 Commit `e5aef371`）。

### R16：`gdrive-workspace/tests/_fake_drive.py` 修復 Python 3.11 `shutil.rmtree(onexc=...)` 跨版本不相容（KEEP，`faef64fd`）
- **剖析依據／反詰結論與變更內容**：Phase 2 跨版本稽核檢出全倉唯一一處 `shutil.rmtree(..., onexc=...)`（Python 3.12+ 專屬參數），於 Python 3.11 CI 會拋 `TypeError`。抽出 `_rmtree_readonly` 依 `sys.version_info >= (3, 12)` 分流 `onexc` / `onerror`（3.12+ 零 `DeprecationWarning`、3.11 完全相容且不追隨 symlink）；於 `test_reconciler.py` 補齊唯讀 `.git/` 清除與模擬 3.11/3.12+ 分流驗證測試。
- **量測數據**：純測試檔修復，零生產碼異動，結構性零效能退化。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test gdrive-workspace -j 2` 44/44 PASS。
- **裁決理由**：**KEEP**（原子 Commit `faef64fd`）。

### R17：`ast` `grep_service.py::execute_space_grep` 階段拆分與潔淨度重構（KEEP，`cddda455`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀檢出 `execute_space_grep` 膨脹至 306 行（最大巢狀 7 層）。拆出 `_collect_grep_targets`、`_read_file_bytes_cached`、`_scan_file_patterns`、`_build_grep_results` 等私有階段函式（全檔函式 `<= 75L`、最大巢狀 `<= 4`；`execute_space_grep` 降至 **75L / 3 層**），100% 保留 `Ast/GrepCollectFiles` 與 `Ast/GrepScanFiles` `prof_scope` 及 R05/R13 快取不變量；於 `test_l1_queries_and_cli.py` 新增階段邊界回歸測試。
- **量測數據**：`B3a ast_grep_warm` **`218.35 ms`**、`B3b ast_outline_warm` **`167.96 ms`**（零退化）。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test ast -j 2` 64/64 PASS。
- **裁決理由**：**KEEP**（原子 Commit `cddda455`）。

### R18：`ast` `sync_engine.py::sync_index` 階段拆分與潔淨度重構（KEEP，`a5c49108`）
- **剖析依據／反詰結論與變更內容**：Phase 2 原始碼直讀檢出 `sync_index` 膨脹至 474 行（最大巢狀 6 層）。拆出 `_SpaceDeltaCollection` 與 18 個線性階段輔助函式（全數 `<= 79L`、最大巢狀 `<= 3`；`sync_index` 降至 **132L / flat `elif` depth=2**），100% 保留 11 處 `prof_scope` 埋點、SQLite 事務邊界與 `relink_mode` 語意；於 `test_l1_store_and_sync.py` 補齊 `_collect_space_deltas`、`_is_body_only_eligible` 與 `_plan_non_code_fast_referrers` 正負邊界測試。
- **量測數據**：`B3a ast_grep_warm` `217.46 ms`、`B3b ast_outline_warm` `168.60 ms`、`B4 kdb_docs_check` `216.27 ms`（零退化）。
- **回歸驗證**：`dev check --all --strict` 10/10 PASS、`dev test ast -j 2` 65/65 PASS、`kdb docs check --strict` 48/48 0 errors。
- **裁決理由**：**KEEP**（原子 Commit `a5c49108`）。

### R19：Phase 2 二階全倉收斂直讀（R07–R18 反查＋298 生產檔系統掃描）（NO_FINDING，`consecutive_no_keep = 1`）
- **剖析依據／反詰結論**：盲檢偵察員對 R07–R18 全部 12 筆 Commit（9 生產檔＋1 測試夾具）與全倉 298 支生產 `.py`／77 支測試 `.py` 進行系統性掃描：Python 3.11–3.14+ 雷區 0 筆、資源／交易／Win32 `st_ino`／無鎖 FIFO 漂移 0 筆，全倉僅餘 6 支 `>300L`（熱路徑掃描器／工廠閉包／線性 lexer）與 3 支 `<100L` 之必要守衛巢狀，無任何高信噪比無損拆解或缺陷修復項。
- **裁決理由**：**NO_FINDING**（零程式碼異動，`consecutive_no_keep = 1`，轉入 R20 正交測試與跨模組接縫盲檢確認收斂）。

### R20：Phase 2 正交收斂盲檢（全倉 77 支測試檔 `/test-audit`＋跨模組契約接縫）（NO_FINDING，`consecutive_no_keep = 2`）
- **剖析依據／反詰結論**：盲檢偵察員對全倉 77 支測試檔進行 AST＋關鍵直讀審計（`T-03` 重複測試／墓碑／skip=0、`T-01` 空殼／假綠=0、`T-02/T-05` 狀態與資源洩漏=0、跨版本 Py 3.11–3.14 與 Win32/POSIX guard 缺漏=0），並核對全倉 40 組 `TaskRef`、11 事件／10 `@on_event`、9 份 `manifest.json`、33 份 `contributes/*.json` 與 9 份 `config.project.json` 跨模組接縫 0 死引用、0 型別漂移。
- **裁決理由**：**NO_FINDING**（零程式碼異動，`consecutive_no_keep = 2`，正式觸發契約停機條件）。

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

- **觸發之停機條件**：**連續 2 輪無 `KEEP`（R19 + R20 雙正交盲檢皆為 `NO_FINDING`，`0 valid Exit-A candidates`）**。
- **閉環執行時段**：`2026-12-30T21:16Z` → `2026-12-31T00:55Z`（總耗時 **3 小時 39 分**，於 10 小時時限內自然收斂）。
- **累計結算**：共執行 **20 輪**（Phase 1 `profiling-hotspot` 6 輪：5 `KEEP` / 1 `REVERT` / 2 `Exit B`；Phase 2 原始碼直讀 14 輪：12 `KEEP` / 2 `NO_FINDING`），合計 **17 `KEEP` / 1 `REVERT` / 2 `NO_FINDING` / 2 `Exit B`（`DA-01`、`DA-02`）**。
- **下一步**：進入 `code.perf-review` 執行全倉 9 模組最終回歸、最終基準量測、不變性核查並產出 `perf_summary.md`。
