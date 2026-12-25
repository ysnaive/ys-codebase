# 效能閉環與 2.0 首次大修掃蕩總結報告 (`perf_summary.md`)

> 計畫名稱：sub_02_v2_hardening_and_perf_loop  
> 建立日期：2026-12-24  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：Completed  
> 模型：Gemini Neon (High)  
> 獨立分支：`feat/v2-hardening-and-perf`（起點 `core_v2 @ ca03ba2`）  
> 執行時段（UTC）：`2026-12-23T19:50:45Z` ～ `2026-12-24T02:35Z`（歷時約 6h 45m，於完成 Round 48 後依開發者指示進入收尾）  

---

## 1. 執行總覽 (Executive Summary)

- **總輪次與保留率**：階段 1 確定性修復（`P1`）＋ 階段 2/3 共 **48 輪實驗（R1–R48）**，合計 **48 筆原子 commit**（`P1` + **47 輪 `KEEP`** + **1 輪 `REVERT` (R22)**，最終連續非 `KEEP` 計數 `0/5`）。
- **覆蓋範疇**：完整涵蓋 `core_v2/yscb.py` 與全 6 大核心模組（`core`、`dev`、`ast`、`knowledge-db`、`agents-workflow`、`agents-workflow-coding`），嚴守 1.x 主線零觸碰（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`/`.agents/**`/`CHANGELOG.md` 零修改）。
- **核心成果**：
  - **工具鏈吞吐突破**：`dev check --all --strict` 由 `32,714.3ms` 降至 **`1,522.5ms`**（**21.5×**；低負載峰值 `1,373.2ms` / **23.8×**）；`aw compile` 由 `5,298.8ms` 降至 **`872.1ms`**（**6.08×**；低負載峰值 `781.7ms` / **6.78×**）。
  - **大倉前景檢索與治理破秒級**：於 `/workspace/_yscb_ABTest/v2/`（`yslib.net` 50,211 symbols / 172 managed docs / 6 spaces），`kdb_docs_check_dirty1_md` 由 `13,694.8ms` 降至 **`1,309.4ms`**（**10.46×**）、`kdb_docs_check_clean` 由 `8,593.2ms` 降至 **`1,093.6ms`**（**7.86×**，低負載峰值 `976.3ms` / **8.80×**）、`kdb_search_dirty1_cs` 由 `7,640.0ms` 降至 **`1,100.1ms`**（**6.94×**）。
  - **微內核與熱 RPC 瘦身**：`OpenSession` 降至 `0.14ms`、`Daemon/ast.status` 由 `146.3ms` 降至 `26.6ms`（`ReadSnap` `100.7 → 0.22ms`）、`CreateKernel` 由 `245.4ms` 降至 `112.2ms`（`SpaceDb` `90.2 → 3.3ms`）。
  - **確定性缺陷清零**：修復 6 項 `_meta` 明定之確定性 Bug（含 `virtiofs` SQLite WAL `SIGBUS`、平行 `kdb search` 搶佔、`kdb.on_close()` 洩漏、`space_sync` 過期欄位、`OneShotVenvHost` 冷回合熱更失效與 `ast` 空邊重寫），4 項涉及 Public API 或未定語意議題零改碼登記於 [`deferred_audit.md`](./deferred_audit.md)（`EXIT-B-01`～`04`）。

---

## 2. Step 0 vs Final 量化基準對照表

> 註：Final 欄位採收尾全套件 5 輪中位數（`final_after.json`，當下宿主 `Launcher` 約 `594ms`，較低負載時段 `~500–520ms` 高約 `~80–100ms`），同步附上本分支實測最低中位數紀錄供跨負載參考。

### 2.1 `yslib.net` 大倉基準（`/workspace/_yscb_ABTest/v2/`，50,211 symbols / 172 docs）

| 基準項目 | Step 0 (ms) | Final 5 輪中位數 (ms) | 降幅 / 倍率 | 低負載峰值中位數 (ms) |
| :--- | :---: | :---: | :---: | :---: |
| `kdb_docs_check_dirty1_md` | 13,694.8 | **1,309.4** (min 1,261.0) | **-90.4% / 10.46×** | 1,199.6 (R43, **11.42×**) |
| `kdb_docs_check_clean` | 8,593.2 | **1,093.6** (min 1,070.7) | **-87.3% / 7.86×** | 976.3 (R43, **8.80×**) |
| `kdb_search_dirty1_cs` | 7,640.0 | **1,100.1** (min 1,080.3) | **-85.6% / 6.94×** | 1,100.1 (Final 新低) |
| `kdb_search_clean` | 4,062.0 | **1,108.5** (min 1,051.3) | **-72.7% / 3.66×** | 937.2 (R36, **4.33×**) |
| `kdb_search_md` | 3,920.3 | **1,034.3** (min 1,018.6) | **-73.6% / 3.79×** | 952.3 (R38, **4.12×**) |
| `ast_sync_dirty1_md` | 2,974.9 | **1,030.6** (min 989.6) | **-65.4% / 2.89×** | 895.8 (R43, **3.32×**) |
| `ast_sync_dirty1_cs` | 2,541.0 | **1,007.7** (min 986.5) | **-60.3% / 2.52×** | 881.7 (R43, **2.88×**) |
| `kdb_status` | 1,296.0 | **869.9** (min 862.3) | **-32.9% / 1.49×** | 757.5 (R46, **1.71×**) |
| `ast_status` | 1,203.7 | **888.4** (min 842.2) | **-26.2% / 1.35×** | 729.2 (R46, **1.65×**) |
| `ast_refs` | 1,157.9 | **853.4** (min 839.0) | **-26.3% / 1.36×** | 754.5 (R36, **1.53×**) |
| `ast_outline` | 1,134.3 | **841.0** (min 838.4) | **-25.9% / 1.35×** | 752.9 (R36, **1.51×**) |
| `ast_find` | 1,200.3 | **900.1** (min 898.3) | **-25.0% / 1.33×** | 794.7 (R36, **1.51×**) |
| `ast_slice` | 1,080.4 | **846.1** (min 835.0) | **-21.7% / 1.28×** | 732.1 (R38, **1.48×**) |
| `daemon_status` *(冷啟動)* | 1,340.0 | **1,300.8** (min 1,272.6) | **-2.9%** *(受宿主 Launcher 影響)* | 1,126.2 (R46, **-16.0%**；`CreateKernel` **2.19×**) |

### 2.2 `core_v2` 開發工具鏈基準（3 輪熱態中位數）

| 指令 | 優化前 (ms) | Final 3 輪中位數 (ms) | 降幅 / 倍率 | 低負載峰值中位數 (ms) |
| :--- | :---: | :---: | :---: | :---: |
| `dev check --all --strict` | 32,714.3 *(pre-R8)* | **1,522.5** (min 1,463.5) | **-95.3% / 21.49×** | 1,373.2 (R46, **23.82×**) |
| `aw compile` | 5,298.8 *(pre-R8)* | **872.1** (min 870.0) | **-83.5% / 6.08×** | 781.7 (R46, **6.78×**) |
| `dev build core --no-check` | 1,410.9 *(pre-R16)* | **1,130.9** (min 1,121.9) | **-19.8% / 1.25×** | 1,130.9 (Final 新低) |

---

## 3. 關鍵高槓桿優化分組摘要 (Top-Impact Rounds)

1. **`dev check` / `aw compile` 21.5×–24.9× 躍進（R8, R9, R10, R11, R16, R31, R33, R35, R40, R45）**：
   - `ast` 區段預編譯 `ts.Query` + 有界 LRU 快取（R8）與 `agents-workflow` 精確 7 種區段請求 + 實例級跨調用區段快取（R9：`ast.query_regions` 25.4×）。
   - `core` `WorkspaceKernel` 源碼指紋快取 `compile_module_source_contracts`（R11：重複子行程編譯 69.1×）。
   - `dev` 單次直訪 AST 規則引擎、內容定址 `_py_audit_cache` 與預編譯忽略樣式（R10/R16/R31/R33/R40：`dev.check Self` 11.1×）。
   - `agents-workflow` 實例級唯讀 `ModuleVfsCache`、純字串 `_apply_char_edits` 與 `()`/單字串巨集快解析（R26/R35/R45）。
2. **大倉增量同步與前景治理 6.9×–11.4× 提速（R2, R3, R4, R6, R12, R14, R19, R21, R24, R28, R30, R32, R37, R43）**：
   - `knowledge-db` 增量 `file_spaces`、O(|delta|) `WM_TOTAL_TERMS`、增量修補 50k×512 向量矩陣（R3）、`apply_stage1_delta` 同符號原位更新＋詞項級 `postings` 差分（R19/R21：`WriteTx` 1,506→15.4ms / 1,334→5.3ms，252.6×）。
   - `knowledge-db` `docs_check` 信任已掃描索引路徑＋本地 SQLite 零 RPC 符號查詢（R4/R14/R37/R43：`kdb_docs_check_clean` 8,593→1,094ms / 峰值 976ms）。
   - `ast` 非程式碼定向重鏈、O(1) `ast_stats_cache`、單趟視窗 `query_nodes`、兩段式 `since_gen` 查詢、精準化 `body_only` 型別 BFS 與內建解析器進程內自派發（R2/R12/R24/R28/R32/R43）。
3. **Core VFS / Space / Codec / Logging / 啟動底座全面瘦身（R1, R5, R7, R13, R15, R17, R18, R20, R23, R27, R29, R34, R36, R38, R39, R41, R42, R44, R46, R47, R48）**：
   - `FastHotCliSession` ＋ 12h 更新快取 ＋ 單模組 `tasks.index` 解碼（R1/R38：`OpenSession` 降至 `0.14ms`）。
   - `HostPath` / `resolve_contained_subpath` / `_walk_nonsymlink_path` POSIX 單趟 `realpath` 驗證＋均勻可讀子樹 `iter_entries`（10.7×）＋零配置覆蓋掛載配對（13.8×）＋ `SpaceScanner` 2.72×（R5/R7/R15/R17/R23/R27/R34/R39/R41/R42/R46）。
   - `DataclassCodec` ＋ 線路 JSON 零配置校驗（R13/R18/R44：編碼 7.76×、線路校驗 6.74×）、`LogRotator` 消滅 `virtiofs` 重複 `fstat`/`lstat`（R36）、`CreateKernel` 免無主 WAL 檢查點與複用 `tasks.index`（R29/R47：`SpaceDb` 26.1×、`CreateKernel` 2.19×）、`ContributesAggregator` 目標 stat 簽名去重（R48：2.04×）。

---

## 4. 確定性 Bug 修復與 Exit B 待審計清單

### 4.1 已修復之 `_meta` 明定確定性缺陷（全數附回歸驗證）
1. **P1 (`38fb26b`) — `core` `database.py`**：根治 `virtiofs` 上 SQLite WAL `SIGBUS (rc=-7)`（無主 `-shm` 跨進程鎖清理 ＋ 殘留 WAL 截斷重開 ＋ `close()` 清理）。
2. **P1 (`38fb26b`) — `core` `worker_pool.py`**：`transport_lost` 附帶子行程退出碼與 POSIX 訊號名診斷。
3. **P1 (`38fb26b`) — `ast` + `knowledge-db`**：`kdb` 改呼 `AST_CATCH_UP_SYNC_REF` 根治平行 `kdb search` 自相搶佔；補齊 `KnowledgeDbModule.on_close()` 釋放 DB；擴充 `ast outline -k properties`/csv 與 `ast find -k/-l` csv。
4. **R1 (`81bbb65`) — `core` `space_sync.py`**：移除過期 `_SpaceNotifyRpcEnvelope` 非法欄位，修復冷寫 `core.space.on_dynamic_mutated` 通知熱 Daemon 失敗。
5. **R2 (`26cd872`) — `ast` `store.py`**：修復 `write_edges_diff` 對 440 個空邊檔無謂 `DELETE`。
6. **R25 (`0fb0a79`) — `core` `worker_pool.py`**：修復 `OneShotVenvHost._acquire_turn_handle` 遺失磁碟指紋檢核導致冷回合 Tier 1 源碼中途修改未熱更之確定性 Bug。

### 4.2 Exit B 處置狀態（詳見 [`deferred_audit.md`](./deferred_audit.md)）
- `[EXIT-B-01]` **[RESOLVED]**（決議不做長旗標別名系統避免歧義，改於 `parser.py` 補上 `Unknown option` 之 `Did you mean` 糾錯提示與回歸測試）。
- `[EXIT-B-02]`（容器內 `core_v2/yscb/.cache` 位於 Windows `virtiofs` 之環境限制，symlink / `chmod` 測試於 Linux `/tmp` tmpfs 實跑 9/9 全過，留待 devcontainer / CI 調整）。
- `[EXIT-B-03]` **[RESOLVED]**（經開發者核准於 8 個上層門面 `__init__.py` 導入受控 PEP 562 `__getattr__` 白名單與活規格相容稽核；熱 CLI `Launcher` 593.9→**484.3ms**，`ast_status` 888.4→**724.0ms**、`ast_slice` 846.1→**725.5ms (min 703.7ms)**、`kdb_search_clean` 1,108.5→**991.6ms**、`kdb_docs_check_dirty1_md` 1,309.4→**1,198.2ms (11.43×)**、`aw compile` 872.1→**828.8ms**）。
- `[EXIT-B-04]` **[RESOLVED]**（經開發者確認屬測試斷言滯後，已更新 `_cli_e2e_suite.py` 對齊 `matrix.py` 語意，實跑 `test_surface_cli_e2e_obs` 1/1 PASS）。

---

## 5. 最終驗收與沙盒潔淨度查驗 (Final Gate Verification)

- **靜態與元數據守門**：
  - `python3 -O -B core_v2/yscb.py dev check --all --strict`：**6/6 PASS**（0 fails, 0 warns）
  - `python3 -O -B -W error::ResourceWarning core_v2/_meta/verify_repo_meta.py`：**PASS**（launcher 稽核 + living-spec 1:1 簽名對齊全過）
  - `python3 -O -B core_v2/yscb.py aw compile`：**PASS**（`artifacts=91, skills=27, warnings=0`）
- **全 6 模組最終回歸測試**：
  - `agents-workflow`：**35/35 PASS**
  - `agents-workflow-coding`：**9/9 PASS**
  - `dev`：**75/75 PASS**
  - `ast` (`-j 1`)：**41/41 PASS**
  - `knowledge-db` (`-j 1`)：**30/30 PASS**
  - `core`：**23/23 PASS**（`test_core_architecture` + `test_foundation_fs` + `test_surface_cli_e2e_{launcher,bootstrap}`）＋ Linux `/tmp` tmpfs 實跑 `test_foundation_fs` 2/2 symlink 案例 PASS（且本分支全 17 測試檔於 R47–R48 期間地毯掃蕩含 9/9 tmpfs symlink/chmod 案例皆全綠，僅 `[EXIT-B-04]` 既有 `test_surface_cli_e2e_obs` 登記待裁決）。
- **部署與沙盒收口**：
  - 全 6 模組源碼與 `core_v2/yscb/.modules/`、`ab_v2/yscb/.modules/` `.py` 雜湊 100% 一致；`core_v2/yscb.py` 與 `/workspace/_yscb_ABTest/v2/yscb.py` 100% 一致。
  - `/workspace/_yscb_ABTest/v2/` 已完成 `kdb index`（0 髒檔）、停 daemon、`wal_checkpoint(TRUNCATE)` 並更新 `/workspace/_yscb_ABTest/harness/_db_baselines/v2/`，`WAL_SHM_LEFTOVERS=0`，Phase 1 臨時探針目錄全數清除。
  - 1.x 主線零觸碰；獨立分支 `feat/v2-hardening-and-perf` 保留完整提交鏈待開發者驗收合併（零 `merge`、零 `push`、零 `bump`/`release`）。
