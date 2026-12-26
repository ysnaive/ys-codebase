# 效能優化閉環總驗收報告 (Performance Loop Summary)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：本報告依 `code.perf-review` 規範呈遞全量 `--all-scopes` 回歸證據、測試斷言不變性稽核、Step 0 至最終實測之累計量化成果、80 筆保留之程式碼 `KEEP` Commit 清單與 Exit B 處置建議；§4 簽核方框維持未勾選待開發者拍板。

---

## 1. 最終全量回歸驗收證據 (Final Regression Verification)

- **全量回歸指令與結果**（於原生 Linux `tmpfs` 鏡像 `/tmp/yscb_perf_bench_ws`，對應 `HEAD=81fd7f65`，涵蓋全部 Logical + Contract + E2E + Stress + Performance 軌道）：
  - **指令**：`python yscb.py dev build core --cold && python yscb.py install core@build --force --cold && python yscb.py dev check --all --strict --cold && python yscb.py kdb docs check --strict --cold && python yscb.py dev test --all --all-scopes --cold`
  - **靜態合規全檢 (`dev check --all --strict --cold`)**：**7/7 PASS**（254 支 `.py` 檔，`core` 140、`dev` 29、`ast` 28、`agents-workflow` 28、`knowledge-db` 22、`agents-workflow-coding` 5、`workspace-launcher` 2；契約全數 `ok`，0 失敗、0 警告）。
  - **系統知識庫檢核 (`kdb docs check --strict --cold`)**：**25/25 託管文檔全綠**（0 違規、0 警告，已更新 `last_docs_check_gen`）。
  - **6 模組全軌道終檢 (`dev test --all --all-scopes --cold`)**：**371/371 全數通過（0 失敗、0 異常、0 略過，零 `ResourceWarning`）**：
    - `agents-workflow`：`passed=47`（46,990.5ms）
    - `agents-workflow-coding`：`passed=11`（55,715.3ms）
    - `ast`：`passed=57`（47,226.8ms）
    - `core`：`passed=163`（80,051.0ms）
    - `dev`：`passed=79`（40,095.1ms）
    - `knowledge-db`：`passed=14`（13,179.8ms）
  - **終檢修復紀錄**：首輪全軌道終檢揭露 3 項 E2E 邊界問題（`yscb.py` `--help` 快路徑斷管殘留緩衝、`PollingDirectoryWatcher` 長輪詢間隔下待去抖動變更喚醒延遲、Wave 6 新增之 `agents-workflow` E2E 測試誤覆寫 `core:project_root`），已於 `81fd7f65` 一併根治並重跑全 6 模組 `--all-scopes` 達 **371/371 全綠**。
- **測試斷言不變性與契約核查**（依簽核版 [perf_charter.md](./perf_charter.md) §2 特則：允許新增／放嚴斷言與去重測試輔助，嚴禁放寬、註解或刪除既有有效斷言）：
  - `git diff --shortstat 105696b9..HEAD -- '*/tests/*'`：`28 files changed, 3531 insertions(+), 1036 deletions(-)`；Logical 測試集自基準 **251/252** 擴增至 **287/287**（+35 項新增防回歸測試並修復基準既有 `test_surface_sdk.py:831` 失敗）。
  - 針對全部 28 份測試檔執行逐行 `assert` 刪除靜態掃描：僅 9 行負向差異，其中 8 行為 `assert_zero_live_stage_orphans(self.temp_dir)` 原樣抽入共用基底 `_e2e_fixture.py`（4 份 E2E 套件繼承後於每輪 `tearDown` 照常執行），1 行為 `test_l1_store_and_linker.py` 將 `SyncInput()` 放嚴為 `SyncInput(spaces=("project/source",))`；**既有有效斷言放寬或刪除計數為 0，外部 Public API 契約零破壞**。
- **隔離分支與差異摘要**：
  - 隔離實驗分支：`perf/sub04-v2-full-audit`（切自基準 `core_v2@105696b9`，當前程式碼 `HEAD=81fd7f65`，未合併至 `core_v2`/`main`、未執行 `git push`）。
  - 生產碼與測試差異摘要（`git diff --shortstat 105696b9..HEAD -- yscb.py scripts/ yscb/source/`）：**`146 files changed, 15991 insertions(+), 8338 deletions(-)`**。
  - 工作樹狀態：除專案既有未提交之 `.vscode/settings.json` 外，無任何未提交源碼或殘留剖析暫存檔。

---

## 2. 累計量化成果總覽 (Cumulative Quantitative Results)

- **迭代與收斂統計**：
  - **執行週期**：`2026-12-25 18:55 UTC` → `2026-12-26 08:09 UTC`（累計 **13 小時 14 分鐘**，於 14 小時上限前 46 分鐘完成全量終檢）。
  - **總輪次與提交**：共完成 **17 個多維盲審 Wave**（外加 1 筆 `code.perf-review` 終檢 E2E 根治提交），累計 **80 筆原子程式碼 `KEEP` Commit**、**0 次 `REVERT`**、**1 項反方駁回**（Wave 14 `W14-P2` `gc.disable()`）、**13 筆 Exit B 登記（`DA-01`..`DA-13`）**。
  - **三軸收斂態勢**：效能軸於 Wave 17 盲審宣告 `AUDIT_CONVERGED: 0 FINDINGS`（10/10 場景 Exit A 收斂）；潔淨度軸自 Wave 15 起連續三輪確認全倉 254 檔 Exit A 歸零；BUG 軸修畢跨 6 模組數十項 P0/P1/P2 實質缺陷後剩餘 0 項未解問題。

- **核心指標前後對比**（Step 0 [poc/preflight_baseline.json](./poc/preflight_baseline.json) vs. Wave 17 [poc/wave17_after.json](./poc/wave17_after.json)，Warmup 1× + N=5 中位數，Linux `tmpfs`）：

| Workload | Step 0 (ms) | Wave 17 Final (ms) | 淨變化 (%) | 累計倍數 | 備註 |
| :--- | ---: | ---: | ---: | ---: | :--- |
| `01_launcher_help_cold` | 696.52 | **238.86** | **-65.7%** | **2.92×** | 啟動器 `--help` 快路徑與 CLI 延遲匯入 |
| `02_core_status_cold` | 1245.00 | **606.02** | **-51.3%** | **2.05×** | 冷啟動微內核／契約編譯／`.pyc` 預編譯（歷史最低） |
| `03_dev_check_all_cold` | 11609.54 | **1083.08** | **-90.7%** | **10.72×** | 跨行程 `py_audit_cache` + AW/Core 驗證快取（歷史最低） |
| `04_ast_cold_index` | 4858.42 *(W1: 9008.35)* | **5206.33** | **-42.2% vs W1** | **1.73× vs W1** | W1-BUG-01 補齊漏索引之 `core/` 140 檔（+4000 符號）後仍降 42.2% |
| `05_daemon_warm_list` | 698.96 | **288.28** | **-58.8%** | **2.42×** | 拆離輕量 `cli_contracts`/`daemon_wire` 與熱直連 |
| `06_ast_grep_multi_warm` | 1676.08 | **380.57** | **-77.3%** | **4.40×** | POSIX 零 `HostPath` 單開 `read_bytes` + UTF-8 位元組快掃 |
| `07_ast_refs_warm` | 744.79 | **306.58** | **-58.8%** | **2.43×** | 熱路徑解耦 + 索引 v4 覆蓋查詢與快取 |
| `08_ast_impact_warm` | 699.92 | **292.62** | **-58.2%** | **2.39×** | 同上，暖查詢穩定壓入 300ms 內 |
| `09_kdb_docs_check_warm` | 1272.50 | **361.64** | **-71.6%** | **3.52×** | 兩階段型別預查 + `AST_RESOLVE_REF` + VFS-probe 實例快取（歷史最低） |
| `10_aw_compile_warm` | 673.78 | **281.29** | **-58.3%** | **2.40×** | `md_region_cache` + donor 疊加與驗證快取（歷史最低） |

- **保留之 KEEP Commit 清單（共 80 筆原子程式碼提交，按 Wave 順序列舉）**：
  - **Wave 1 (16 筆)**：`07190abc`（core SDK PEP 562 `__dir__`）、`b268d87a`（`module.source://` 收錄 `source/core`）、`9141cfbd`（kdb 掃描／dot-dir／GFM 圍欄修復）、`e3e78cbb`（ast noop 水位／泛型重載／md 圍欄修復）、`4d2027a6`（aw 子計畫插入位置／H2H3 反引號／p06 門禁放嚴）、`dcdef247`（core CLI 快路徑解耦）、`15699a06`（skip 未變 core tasks.index 重編）、`64182755`（ast 本地 `ctx.resolve_uri` 消 N+1 IPC）、`bac17ceb`（ast 重建 4-pass 移出 WriteTx + 批次寫入）、`4335cdb1`（core `contracts_compile_cache.json`）、`387f3f63`（dev `py_audit_cache.json`）、`70abed50`（aw `md_region_cache.json`）、`bd50dc7b`（kdb 兩階段型別預查）、`d133aec9`（清理死事件緩衝與 14 死符號）、`18646b90`（88L mount/space 去重）、`7bb864a4`（5 路 PEP 503/440 pip 解析合併）。
  - **Wave 2 (9 筆)**：`42413bf0`（修 `persist_core_disk_index` 死路徑）、`ba751138`（DataclassCodec 預編譯計畫與 O(1) 聯集分派）、`25b44c0a`（`SpaceRegistry.iter_files` 復用 SQLite 雜湊快取）、`73c365a2`（修 SQL IN 999 上限與 L0/L1 儲存優化）、`8935517e`（Tree-sitter C 層語意雜湊）、`9e561a69`（kdb 同步中止／frontmatter 註解修復與 `AST_RESOLVE_REF`）、`a44237b7`（AST 緩存指紋守門、編譯快取與 CommonMark 圍欄修復）、`ef40f1bd`（core 多處克隆去重與死碼清除）、`19b5c4f5`（跨模組去重與異常收窄）。
  - **Wave 3 (8 筆)**：`0d9aabcd`（5 項確認 BUG 修復 W3-BUG-01..05）、`96b56ec5`（消除 VFS 重複 symlink 遍歷與零拷貝 `executemany`）、`fc8bed34`（ast 單行 span／預正規化雜湊／預連重建）、`1b70d79f`（aw donor-overlay 等價快取與 dev 延遲匯入）、`3d9880d3`（kdb 水位 no-op 與非碼黑名單預熱）、`13469651`（core 統一快空間匹配與組態層落盤）、`3cd37ed1`（跨模組潔淨去重）、`11e85f28`（aw donor 快取規範 JSON 與插入序修復）。
  - **Wave 4 (6 筆)**：`d6943fb4`（core 批次 diff 門檻調優）、`226a0c1f`（aw 跳過重複 tasks.index 比對並清過期 steps/wfs）、`f884c89b`（ast MRO 優先查詢與 `param_types` 篩選修復）、`eb54d921`（ast 零拷貝 `outgoing_edges`／目錄 URI 快取／安全 noop）、`1bff114f`（dev 尾斜線修剪與多段 `dir_only` glob 修復）、`e2b98096`（全倉審計輔助／vfs／launcher 前導去重）。
  - **Wave 5 (2 筆)**：`e4b1fdbb`（ast `load_body_only_context` 讀 `outgoing_edges` 與切片參數去重）、`151ce8c7`（aw 讀 `YSCB_AGENT_MODEL` 與 `eval_macro_path` `donor_uri_remap` 修復）。
  - **Wave 6 (2 筆)**：`b79e58bf`（ast 多段型別鏈解析與符號列去重）、`7dba8547`（aw 追蹤即時組態指紋、多貢獻者鏈剝離與 `include @/` 守衛）。
  - **Wave 7 (5 筆)**：`fdb4eb79`（core 循環 dataclass `dc_plans` 記憶化）、`f22a3324`（launcher `--help` 走 PEP 562 快路徑）、`37b14c14`（core `env_repair` 關 scandir 與多處輔助去重）、`f4c40f0b`（ast 組態漂移強制全重建與 kdb `watermark_stamped` 修復）、`4924f752`（aw 獨立巨集詞綴與檔名對齊修復）。
  - **Wave 8 (4 筆)**：`dee8129d`（ast barrel IMPORTS 狀態同步、`.ts/.tsx` 隔離與後綴選擇器修復）、`4517fcbd`（aw `non_cacheable` 透傳與 `py_audit` 快取去重）、`b98f4557`（core 拆離輕量 `cli_contracts`/`daemon_wire` 脫鉤 event）、`d2266930`（core 暖 CLI 路徑移出 `ConfigStore`/`matrix`/`fs.lock`）。
  - **Wave 9 (4 筆)**：`139e8c5f`（core 模組物化時預編譯 opt=0/1 `.pyc`）、`69805c7e`（core DDL LIKE 跳脫與 `finally return` 修復）、`42a7c979`（ast 鏈式欄位型別 body-only 解析與完整 `LanguageSpec` 雜湊）、`88fda408`（aw-coding 抽出 `_verify_single_doc`）。
  - **Wave 10 (3 筆)**：`8deb55bc`（core 保留 CLI 快索引優先序／別名衝突並清理 `update_check` 快取）、`26b68c83`（core 啟動器協定／worker 啟動／E2E 夾具去重）、`c73164fe`（aw 跳過已消耗 `on_resume` 步階防誤報）。
  - **Wave 11 (2 筆)**：`71863796`（core 損毀安全 JSON 層 fail-closed 與 `space_sync` `None` RPC 防護）、`cd2aa23f`（core flight trace／zip 驗證／CLI 錯誤／空間過濾／RPC 中止去重）。
  - **Wave 12 (3 筆)**：`679f678a`（core 共用別名 `[GATED]` 規範化與輔助去重）、`39ce8519`（ast `match_extension` 單向展開與 L1 查詢前導去重）、`3739f9f4`（aw 持久化純診斷驗證快取與強引用 `base_state` 記憶化）。
  - **Wave 13 (4 筆)**：`781ed372`（aw 磁碟驗證快取記憶化與 donor locale 疊加修復）、`211ce759`（core `WorkspaceKernel` 契約磁碟快照與兄弟 manifest 快取）、`f0df5f9f`（ast 裸檔名 `#include`/SPICE/Markdown 連結解析與同語言副檔名優先序）、`d6de6978`（ast 單次融合 span 查詢、無註解 O(1) `arg_count` 與延遲重建 v4 15 索引）。
  - **Wave 14 (4 筆)**：`113f9baa`（ast UTF-8 位元組快掃、完整 `edge_fingerprint` 與 `config_drifted` 0 髒檔守衛）、`d453e0fd`（core POSIX 零 `HostPath` 單開 `read_bytes` 快路徑）、`0dca7ab6`（core `ConfigStore` 3 層合併與 SQLite authorizer 去重）、`7f79d7e3`（core/tests 測試輔助去重）。
  - **Wave 15 (3 筆)**：`8d943b40`（core contributes 非聯集早退與循環安全 `unique` 子樹剪枝）、`a12834ee`（core 空間掃描與 codec 父目錄 `HostPath` 正規化快取）、`ab59b846`（ast 純非碼增量快路徑精確重連符號名／FQN 引用者）。
  - **Wave 16 (3 筆)**：`d25d005b`（core 非 `bool`/`str` 安全組態全域 fail-closed 並保留 `CI_PIPELINE` 契約）、`5c496e4b`（ast 括號平衡簽名參數提取、子空間 `clean` 重連與 `extract_call_arg_count` 去重）、`5f089fde`（kdb 有界 VFS-probe 覆驗 `docs_check` 實例快取）。
  - **Wave 17 (1 筆)**：`6120f294`（ast `clean -s /union` 連帶重設所屬 owned space 水位／游標，與 `sync -s /union --rebuild` 展開對齊）。
  - **`code.perf-review` 終檢 E2E 修復 (1 筆)**：`81fd7f65`（`yscb.py` `--help` 斷管排空緩衝、`PollingDirectoryWatcher` 待去抖動喚醒加速、修正 Wave 6 `agents-workflow` E2E 測試目標鍵為 `ast:auto_sync_max_dirty_files`）。

---

## 3. Deferred Audit (Exit B) 審計處置清單 (Exit B Disposition)

全閉環共登記 **13 筆** 觸及 Public API／公開門面 `__all__`／架構白名單或需改既測之 Exit B 項目（詳見 [deferred_audit.md](./deferred_audit.md)），建議處置分類如下：

| 分組與編號 | 項目摘要 | 預估效益 / 風險 | 建議處置方向 |
| :--- | :--- | :--- | :--- |
| **高收益冷啟動組合：`DA-04` + `DA-07`** | 放寬 `test_core_architecture.py` PEP 562 白名單至 `core.foundation` 與 `installer`/`env`/`daemon`/`bootstrap` | 每次 CLI 再降 55–65ms、`--cold` 再降 220–280ms | **推薦另立獨立 `code.full`／`aw.revision` 小計畫併案評估** |
| **高收益 AST SDK 擴容：`DA-08` + `DA-09` + `DA-11`** | `QueryNodesInput.names` 下推、`SyncOutput` 已掃空間清單、Core SDK 託管平行解析原語（2-thread） | `09_kdb` 再降 ~110ms、`04_ast_cold_index` 再降 ~8.6% | **推薦記入 `TODO.md` / 路線圖，於 Core/AST 2.1 SDK 擴容時採納** |
| **孤立死碼清理：`DA-10` + `DA-13`** | 移除 0 生產引用之 `agents_workflow/_byte_patch.py`（68L）與 `dev/testing/worker.py::_case_matches_filter`（1L）並同步更新對應孤立單測 | 零效能收益；微幅提升潔淨度 | **建議記入 `TODO.md`，於常規維護另立 `aw.revision` 清理** |
| **維持現狀建議：`DA-01`、`DA-02`、`DA-03`、`DA-05`、`DA-06`、`DA-12`** | 公開門面便利轉發、零引用公開符號 `detect_caller_mode`、跨模組／跨子包受 `__all__` 鎖定之微克隆（收益已為 Exit A 吃滿或小於門面膨脹成本） | 零或極低收益 vs 破壞相容性／擴大公開門面 | **建議暫不處理、維持架構與門面邊界純淨** |

---

## 4. 開發者驗收簽核 (Developer Acceptance Sign-Off)

> **嚴禁代理自行簽核**：請呈現 §1~§3 回歸證據、量化成果與 Exit B 清單給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [x] `[驗收通過]`：確認全量回歸全綠、三不變性未破且量化成果達標，通過 `code.perf-review` 驗收（不含自動合併實驗分支或 `aw.close` 授權）。
- [ ] `[退回重修]`：驗收未通過，退回補齊回歸證據或修正效能／合規缺口。
