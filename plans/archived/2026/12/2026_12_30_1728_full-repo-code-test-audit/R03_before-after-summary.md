# 專題調研與分析報告 (Research Report)

> **調研主題**：主計畫全量治理 Before / After 總結與 Post-Audit 必要性評估（`before-after-summary`）  
> **建立日期**：2026-12-31  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 全倉實證 Before/After 剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與 Post-Audit 拍板建議）；`§2` 採實測數據與 git 差異直算，不臆測、不湊數。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：主計畫 `2026_12_30_1728_full-repo-code-test-audit` 自 `main` 基線出發，先後完成全倉純唯讀深度審計（[R01_code-audit.md](./R01_code-audit.md)、[R02_test-audit.md](./R02_test-audit.md)）及 8 個連續子計畫（`sub_01`–`sub_08`，共 31 筆原子 Commit 於本機隔離分支 `refactor/full-repo-audit-20261230`），目前已收官至 `aw.batch-review`。本報告旨在以 `main..HEAD` 實測證據系統性總結整個主計畫的 **Before / After 實質轉變**，並客觀回答：**在簽核合併／發版前，是否仍有必要執行一次 Post-Audit？若需要，最具投資報酬率的粒度為何？**
- **調研範疇與約束條件**：
  - **比對基線**：`Before` = `main` 分支快照（或效能基準 Step 0 `74845c7e`，標註於各表）；`After` = `refactor/full-repo-audit-20261230` 最新提交 `0ae51c8f`（31 Commits，涵蓋 9 大第一方模組＋根目錄 `yscb.py`＋`docs/`＋`yscb/config/`）。
  - **評量維度**：（1）缺陷／安全／跨版本可靠性止血、（2）架構潔淨度與巨石檔量化拆解、（3）測試覆蓋與 Linux／Windows 雙平台健壯度、（4）端到端實測效能收益、（5）雙層文檔對齊，以及（6）反向反詰與 Post-Audit 覆蓋盲區分析。
  - **零突變紀律**：本調研 100% 唯讀，不更動任何生產碼、測試碼或持久化組態。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 全倉宏觀量化 Before / After 總表（`main` → `0ae51c8f`）

全倉差異總量：`360 files changed, +84,613 / -67,945 lines`（31 筆原子 Commit，含 8 個子計畫全量規格與回歸紀錄；`docs/` 30 篇＋`core/README.md`＋`yscb/config/dev/config.project.json` 同步）。

| 評估維度 | 指標項目 | Before (`main`) | After (`0ae51c8f`) | 變化幅度與實質意義 |
| :--- | :--- | :---: | :---: | :--- |
| **生產碼結構** | 第一方生產 `.py` 檔數（含 `yscb.py`） | 243 檔 | **298 檔** | `+55 檔`（18 檔巨石依正交軸拆解為專責子模組） |
| **生產碼結構** | 生產總行數 / 平均檔長 | 159,338L / 655.7L | **166,199L / 557.7L** | 平均檔長 **`-14.9%`**（增行含新共用原語、批次 RPC 與防護邏輯） |
| **生產碼結構** | 超大生產檔 `>2,000L` / `>1,500L` | 17 檔 / 33 檔 | **6 檔 / 21 檔** | `>2,000L` **`-64.7%`**；`>1,500L` **`-36.4%`** |
| **生產碼結構** | 單一最大生產檔 | `space/registry.py` (3,799L) | **`yscb.py` (2,946L)** | 單檔峰值 `-22.5%`；`core` 最大檔降至 `codec.py` (2,819L) |
| **測試套件** | 測試 `.py` 檔數 / 平均檔長 | 64 檔 / 1,050.4L | **80 檔 / 936.7L** | `+16 檔`（1:1 歸位＋Windows `-j 2` 餘裕拆檔），均長 **`-10.8%`** |
| **測試套件** | 單一最大測試檔 | `_cli_e2e_suite.py` (11,735L) | **`test_packaging_installer.py` (5,442L)** | 測試巨石峰值 **`-53.6%`**；3 支私有巨石套件全數解構 |
| **測試套件** | 測試方法數（`def test_`） | 455 支 | **550 支** | **`+95 支（+20.9%）`**（0 條有效 `T-06` 覆蓋流失） |
| **缺陷與安全** | 核准生產 `P0` / 測試 `P0` | 76 項 / 26 項 | **0 項 / 0 項** | 100% 結清；`sub_07` Phase 2 再額外挖除 **7 筆**真實高危 Bug |
| **跨倉合規** | `dev check --all --strict` | 存在 `dev` 範本漏項等隱患 | **10/10 PASS** | `fails=0, warns=0`；零新增 `rule_overrides` |
| **知識庫治理** | `kdb docs check --strict` | 存在 D4 FP/FN 與水位污染 | **48/48 PASS** | `gen=1888, errors=0, warns=0`；30 篇 `docs/` 全同步 |
| **雙平台回歸** | Windows 全 9 模組 `--all-scopes` | 存 Reparse 誤攔、300s/30s 超時 | **571 PASS / 0 FAIL** | 5 筆預期無 `SYMLINK` skip；Linux 端全量零失敗零跳過 |

### 2.2 六大系統性根因（`S-1`–`S-6`）與架構決策（`DR-01`–`DR-03`）演進

| 系統性問題 / 決策 | Before 痛點現況 | After 治理結果 |
| :--- | :--- | :--- |
| **`S-1` Windows Reparse Point** | 7 檔 9 處裸檢 `0x400`，誤攔 OneDrive / WOF 檔案 | 收斂至 `core.foundation.primitives.is_stat_symlink_or_reparse(st)` 單一 SSOT 驗證 `st_reparse_tag` |
| **`S-2` 無鎖共享快取與單例** | 5 模組在 `lock=None` 並發下無鎖讀寫／逐出共享容器 | 全數收斂為明確鎖界、不可變快照替換或單任務實例（如 `gdws` 每任務獨立 `GcpTransport`） |
| **`S-3` 跨版本與跨平台可靠性** | `yscb.py` `rmtree(onerror=)` 跨版必炸；`virtiofs` 直連 SQLite；`TimeoutError`/Win32 盤符／語系／`lib64` 漂移 | 改寫後序迭代防 symlink 刪樹、`ModuleDatabase.open_readonly_connection`、統一 `onexc`/`onerror` 分派與路徑正規化 |
| **`S-4` `b"\n"` vs `splitlines()`** | `ast` 與 `agents-workflow` 3 檔遇 `\r`/`\u2028` 全檔偏移錯位 | 統一改採 `splitlines(keepends=True)` 或一致位元組掃描，消除錯位 |
| **`S-5` 基礎原語碎片化** | 5 份 `rmtree`、5 份 CommonMark fence、3 份 CI/Agent env、4 份全域旗標、3 份 `strict_parse_json_value` | 全數下沉並收斂至 `core` 原語與 `agents-workflow` 單一 CommonMark SSOT；同步封堵 `awc/gates.py` 圍欄簽核繞過 |
| **`S-6` 跨模組契約斷裂與安全** | `compile_contracts`/`doctor` 漏 `cross_ws` 攔截、`gdws` 漏拆 `SystemResultView.data` 與誤判 410、`kdb` 吞錯清庫 | 全數封堵跨倉權限、對齊解包契約、強化 `kdb` 水位與 D4 雙錯修復，並解除 `aw` 三方循環依賴 |
| **`DR-01`–`DR-03` 拍板收斂** | 死契約 `is_sub_plan`、0-caller `GCP_*_REF`、`core` 3 組過時別名／假類 | `DR-01` 已刪除 `is_sub_plan`；`DR-02` 保留 2 支 `GCP_*_REF` 並補測；`DR-03` 收斂 `DaemonRunState`/`iter_raw_files`/`DeepInfiller` |

### 2.3 18 檔巨石生產檔 `D1/S6` 正交軸拆解對照（含新浮現觀測）

| 模組與目標檔案 | Before (LOC) | After (LOC) | 縮減幅度 | 拆解結果與說明 |
| :--- | :---: | :---: | :---: | :--- |
| `core/filesystem/space/registry.py` | 3,799 | **761** | **-80.0%** | 正交拆出 `walker`／`snapshot`／`queries` 等子模組，保留核心表介面 |
| `core/foundation/profiler.py` | 2,057 | **套件化**（最大 790L） | **-61.6%（峰值）** | 拆為 `profiler/{__init__,session,flight_log,redaction,rss}.py`，移除逆向 CLI 旗標 |
| `core/foundation/observability.py` | 1,297 | **套件化**（最大 600L） | **-53.7%（峰值）** | 拆為 `observability/{__init__,rotator,cancel,streams,locale}.py` |
| `core/metadata/contributes/aggregator.py` | 2,897 | **955** | **-67.0%** | 拆分圖組裝與路徑／來源輔助層 |
| `core/execution/runtime/module_slot.py` | 2,401 | **959** | **-60.1%** | 拆離生命週期與反射驗證輔助 |
| `core/surface/sdk/client.py` | 1,950 | **772** | **-60.4%** | 保留 `YscbClient` 雙鎖狀態機內聚，抽離查詢／路徑輔助 |
| `core/execution/rpc/channel.py` | 2,590 | **1,094** | **-57.8%** | 拆分編碼／傳輸／連線管理職責 |
| `core/metadata/config/matrix.py` | 2,562 | **1,343** | **-47.6%** | 拆分解析／求值／診斷輔助 |
| `core/execution/runtime/worker_pool.py` | 2,539 | **1,400** | **-44.9%** | 嚴守 `parents[3]` 並抽離啟動與清理子模組 |
| `core/surface/cli/entrypoint.py` | 2,042 | **1,128** | **-44.8%** | 拆解 732L `main()` 並對齊啟動資源順序 |
| `core/execution/daemon/service.py` | 2,718 | **1,944** | **-28.5%** | 抽離獨立輔助並保留主守護狀態機（No-Split Gate） |
| `core/packaging/installer/engine.py` | 2,552 | **1,837** | **-28.0%** | 抽離校驗／環境準備並保留交易安裝核心 |
| `core/metadata/contributes/validator.py` | 1,772 | **1,394** | **-21.3%** | 抽離規則驗證輔助 |
| `ast/ast_engine/engine.py` / `store.py` | 1,584 / 1,916 | **248 / 656** | **-84.3% / -65.8%** | 清除 19 個無狀態假方法；`sub_07` 再拆解 `execute_space_grep` 與 `sync_index` |
| `knowledge-db/governance/checker.py` / `module_entry.py` | 1,938 / 1,330 | **731 / 639** | **-62.3% / -52.0%** | 刪除 310L v4 遺留 SQL 死路徑並拆離規則與鉤子 |
| `agents-workflow/compiler.py` | 2,082 | **859** | **-58.7%** | 3 軸拆解並打破 `plan_engine`↔`vscode_providers`↔`backlog` 三方循環 |
| `gdrive-workspace/reconciler.py` | 2,097 | **1,351** | **-35.6%** | 抽離 `scanner`／`status_projector` 並保留三方對帳核心 |
| *【實測新觀測】`dev/dev/checker.py`* | *2,308* | ***2,903*** | ***+25.8%*** | *原未列 `R01` 必拆清單；因 `sub_07` R06–R09 新增 `DevCheckWarmCache`、`os.scandir` 與階段輔助函式而躍居模組檔第 1 大（屬純結構債，非功能缺陷）* |

### 2.4 效能基準與 Exit B 架構升級 Before / After（`sub_07` → `sub_08`）

基準工具：`perf_bench.py --warmup 1 --runs 5`（Step 0 基線 `74845c7e` 為 `sub_01`–`sub_06` 修復完成態）。

| 基準指標 | Step 0 (`74845c7e`) | After `sub_07` (`a5c49108`) | Final After `sub_08` (`0ae51c8f`) | 累計幅度 | 核心優化來源 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **`B6 dev_check_all`** | 573.46 ms | 308.02 ms (-46.3%) | **294.33 ms** | **-48.7%** | `DevCheckWarmCache`＋`os.scandir` 快路徑（`CheckWalkAndAudit` `-83.8%`） |
| **`B7 doctor_cold`** | 1557.57 ms | 1358.30 ms (-12.8%) | **1053.61 ms** | **-32.4%** | `gdws`/`aw` `health_check` 短路 ＋ **`DA-02`** Tier-1 子行程與單軌 Tier-0 並行重疊（`-304.7 ms`） |
| **`B3a ast_grep_warm`** | 281.35 ms | 236.47 ms (-16.0%) | **206.12 ms** | **-26.7%** | VFS 綁定無鎖有界 `GrepCache` ＋ **`DA-01`** `core.space.files_batch` typed fast path |
| **`B4 kdb_docs_check`** | 210.62 ms | 217.00 ms (+3.0%) | **199.25 ms** | **-5.4%** | **`DA-01`** 6× 序列空間 IPC 收斂為 1× `scan_batch` + 1× `diff_batch` ＋ `resolve_uris` 批次化 |
| **`B5 aw_compile`** | 155.23 ms | 146.45 ms (-5.7%) | **~146 ms** | **-5.7%** | `_VfsGenState` 基底編譯與 `config.inspect` 記憶化（`24× → 0×`） |
| **`B1` / `B3b`（冷/快取）** | 470.23 / 168.44 ms | 479.38 / 171.59 ms | 雜訊範圍零退化 | **0 退化** | 維持既有冷啟動語意與零開銷 Profiling 埋點 |

- **關鍵實證取捨**：`DA-02` 實測證實同時並行 4 條 Tier-0 Python 模組載入會觸發 GIL 與 `importlib` 鎖爭用（使 `agents-workflow LoadModule` 由 94ms 膨脹至 193ms），因此改採「無 GIL 競爭之 Tier-1 子行程探針」與「單軌順序 Tier-0 批次」並行重疊，既達成 `-304.7 ms` 真實加速，又 100% 保持 `(donor_id, check_key)` 確定性輸出排序。

### 2.5 測試安全網與雙平台（Linux / Windows）健壯度演進

- **各模組測試方法數（`def test_`）Before → After**：`core` `170 → 200`（+30）、`dev` `90 → 100`（+10）、`agents-workflow` `65 → 77`（+12）、`ast` `57 → 63`（+6）、`gdrive-workspace` `24 → 40`（+16）、`knowledge-db` `14 → 22`（+8）、`vscode-support` `17 → 23`（+6）、`gcp-support` `7 → 11`（+4）、`agents-workflow-coding` `11 → 14`（+3）；合計 **`455 → 550`（+95 支，+20.9%）**。
- **假綠與污染徹底清零**：修復 `_e2e_fixture.py` 先殺孤兒再斷言之永久假綠並推廣至全部 CLI E2E；清零 12 處 `sys.modules` 永久注入、`importlib.reload` 分裂、4 處 `if isinstance` 漏 `assertIsInstance`、`encode_typed` descriptor 污染、活躍 WAL 直連 SQLite 與 `os.symlink` 靜默吞錯；補齊 `core.doctor` 真實 E2E、HTTP 401、CSRF、圍欄簽核繞過與 `Barrier(2)` 並行 TLS 測試。
- **Windows 全軌道實機加固（`sub_08` `REV-03`–`REV-05`）**：無損拆分 `test_compiler_and_releaser.py`（→ 3 檔）與 `test_surface_cli_e2e_core_b.py`（→ `b` + `c`）並為 7 支 NTFS/Defender 高密度測試補齊 `@test_timeout(90_000)`，達成 Windows 全 9 模組 `--all-scopes` **571 PASS / 0 FAILED / 0 ERRORS**。同時釐清「容器內 Linux Daemon 與宿主 Windows Daemon 共用 `virtiofs` `storage.local/`」之跨 OS SQLite WAL 鎖衝突運維邊界（雙邊共存時 Windows 單次命令需 `daemon stop` + `--cold`）。

### 2.6 反向反詰與殘留盲區評估：是否需要執行 Post-Audit？

依實證將全倉 360 筆變更拆成三層風險區，檢視重跑審計的真實邊際報酬（ROI）：

| 風險分層 | 覆蓋範圍 | 已受獨立盲審狀態 | 殘留風險評估 |
| :--- | :--- | :---: | :--- |
| **L1：既審主體（`sub_01`–`sub_07` R18）** | 全倉 298 生產檔 ＋ 77 測試檔（`main..edfda093`） | **已於 `sub_07` R19 + R20 完成雙正交全倉盲審（0 有效 Exit-A 候選）** | **極低**。再跑一次全倉 4 波 `/code-audit` + `/test-audit` 屬高度重複覆蓋，時間與 token 成本高、預期發現趨近於 0。 |
| **L2：R20 後增量區（`sub_08_exit-b-perf`）** | `edfda093..0ae51c8f`（39 檔，+3,253 / -1,843L）：`DA-01` 4 支批次空間 RPC ＋ `DA-02` `run_parallel_with_inherited_tls` ＋ 3 支測試拆分 | **僅經 `P06` 自審與實測回歸，尚未經獨立盲審子代理對抗審查** | **中（高槓桿安全／併發接縫）**。核心接觸點集中在 `core` 跨倉權限對稱性、`files_batch` typed fast path 與 `ThreadPoolExecutor` TLS／異常取消／Profiler 合併邊界；僅需 **1 支輕量盲審（~15 支生產檔 diff）** 即可完全覆蓋。 |
| **L3：靜態結構債與多版直譯器矩陣** | ① `dev/checker.py` (2,903L) 結構膨脹；② Python 3.11 / 3.13 / 3.14 實跑行為（本機為 3.12.3） | ① 屬純 `S6` 可維護性債（零缺陷）；② 待 CI 矩陣實跑驗證 | **低（不適合靠靜態 Post-Audit 解決）**。① 可記 `/todo` 擇期拆檔；② 應交由 GitHub CI 多版本矩陣實跑驗證，而非在單一 3.12 環境紙上重複推演。 |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：本主計畫（`main` → `0ae51c8f`，31 Commits / 8 子計畫）已將全倉 76 生產 `P0`＋26 測試 `P0`＋Phase 2 額外 7 筆 Bug 100% 清零，並落地全部 2 筆 Exit B 架構升級（`DA-01`/`DA-02`）；結構上 `>2,000L` 生產巨石減少 **64.7%**（17→6 檔）、測試巨石峰值砍半 **-53.6%**、測試方法數成長 **+20.9%**（455→550 支），實測效能於 `dev check`（**-48.7%**）、`doctor --cold`（**-32.4%**）、`ast grep`（**-26.7%**）與 `kdb docs check`（**-5.4%**）皆達顯著收益，且已通過 Linux 與 Windows（571 PASS / 0 FAIL）雙平台全量回歸與 `kdb docs check --strict` 48/48 零誤差驗收。
- **對「是否執行 Post-Audit」之明確建議**：
  1. **不建議重跑「全倉」Post-Audit**：`sub_07` R19/R20 才剛完成全倉 298 生產檔＋77 測試檔之雙正交盲審並收斂至 0 候選，重跑全倉邊際效益極低。
  2. **推薦選項 A — 執行「輕量 Delta Post-Audit（僅審 `sub_08` 增量 diff）」**：派 1 支唯讀盲審子代理專審 `edfda093..0ae51c8f`（`DA-01` 批次 RPC 安全／權限對稱性＋`DA-02` TLS 並行取消／異常隔離），耗時僅數分鐘即可封堵 R20 後唯一未盲審之高槓桿增量；通過後即無死角簽核 `batch_summary.md`。
  3. **推薦選項 B — 直接跳過 Post-Audit 進入 `aw.batch-review` 簽核結案**：若認可 `sub_08` 已通過 `P06` 全量測試＋雙平台 571/571 回歸，可直接簽核 `R03` 與 `batch_summary.md` 封存計畫、合併分支並交由 CI 多版 Python 矩陣做最終把關（並視意願將 `dev/checker.py` 2,903L `S6` 拆檔登錄 `/todo`）。

- [x] 確認開發者對 R03 Before/After 總結與 Post-Audit 策略之拍板（2026-12-31 核准執行 `sub_08` 輕量 Delta Post-Audit，並將所發現之 Profiler 修正、母倉 Day-0 冷自舉修復與模組生命週期指令 `COLD_ONLY` 化納入 `sub_09` 落地）
