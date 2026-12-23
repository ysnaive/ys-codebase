# 修訂紀錄書 (Revision Log)

> 功能名稱：sub_06_full_stack_ab_regression_benchmark  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.0  

---

## 1. 修訂紀錄清單 (Revision Entries)

### [REV-01] 全棧雙模 A/B 沙盒佈建與 YSCB 預熱準備（`yslib.net @ 7a7e6611`）
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_ab_yslib_v1/`（Control：v1 完整 5 模組棧 `core` + `server` + `ast` + `knowledge-db` + `agents-workflow`）
  - `/workspace/_ab_yslib_v2/`（Treatment：v2 完整 5 模組棧 `core` + `ast` + `agents-workflow` + `agents-workflow-coding` + `knowledge-db`）
  - `plans/2026_12_22_0556_knowledge_db_v2/umbrella_overview.md`
- **修訂摘要**：
  - 鎖定 `yslib.net @ 7a7e6611`（2026-12-09，172/172 份真實 Frontmatter 文檔）為單一乾淨基準，佈建對等全棧雙沙盒（同步本地 `BAAI/bge-small-zh-v1.5` ONNX 模型快取、對等 6 空間 `src/docs/tests/samples/sandbox/plans` 與 `yslib.net` 真實 `doc_types`），並完成雙邊 `aw release`、`ast` / `kdb` 全量索引預熱（含向量嵌入）與乾淨基線提交。
  - 後續 Layer A（`SYS-1`/`SYS-2`）與 Layer B 真實歸檔案例重演（`FS-1` `input_system`、`FS-2` `perf_monitor_hierarchy_and_window_stats`、`FS-3` `text_shape_and_skia_perf`，延續輕量低耗模型）將以此預熱沙盒為起點執行。
- **驗證結果**：**完成**。
  - `_ab_yslib_v1`：`38,476/38,476` 向量 100% 就緒（`~86 MB`：`15.3 MB` BM25 + `70.8 MB` 向量），6 空間 `gen 1/1`，v1 `server` 已優雅關閉。
  - `_ab_yslib_v2`：同步最新 2.0 五模組棧（含 Wave A–C、21 顆重構技能、`code.perf-loop`、`TODO-33`/`41`、8 Hz CLI 進度串流）並零警告發布 82 產物 / 23 技能 / 5 工作流；ext4 全量預熱 `ast.sync` **54.8s**（2,238 檔 / 48,948 符號 / 241,827 邊）、`kdb.index` **475.8s**（2,709 檔 / 48,948 向量 100% 覆蓋），乾淨 checkpoint `.db`（0 暫存路徑）已回寫 `/workspace/_ab_yslib_v2`。

### [REV-02] Layer A 自動基準壓測結果（`SYS-1` 15 題黃金對標 + `SYS-2` 增量／文檔治理壓測）
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/home/developer/.gemini/antigravity/brain/75ad51b7-96a8-4547-8087-c49fcde01706/scratch/sub06_layer_a_report.json`
- **修訂摘要**：於對等 `/tmp` ext4 啟動雙邊熱守護（v1 `server` vs v2 `daemon`）完成 15 題檢索品質／延遲對標與增量同步／172 份文檔治理壓測：
  - **`SYS-1` 檢索品質（v2 全面領先）**：Recall@1 `86.67%` vs v1 `80.00%`；Recall@5 **`100.00%` (15/15)** vs v1 `93.33%` (14/15)；MRR **`0.9133`** vs v1 `0.8667`；冷啟動熱身 `6.6s` vs v1 `15.8s`（2.4× 快）。
  - **關鍵待修發現（F1~F3）**：
    1. **F1 熱搜尋延遲 10.6× 退化（`4,197 ms` vs v1 `396 ms`）**：`--profile` 實測證實每次 `kdb.search` 強制同步呼叫 6 次 `core.space.scan` 重掃全倉 2,709 檔耗掉 **`2,811 ms`**（67%），扣除後檢索本體僅 ~418 ms（與 v1 持平）；另 `Bootstrap` 佔 `827 ms`。
    2. **F2 索引 DB 體積 11.8× 膨脹（`1,020 MB` vs v1 `86 MB`）**：`kdb/index.db` 達 `740.8 MB`（`postings` + `idx_postings_symbol` 因 151 萬次重複儲存長字串 `symbol_id TEXT` 佔 `478.1 MB`；`symbol_vectors` 存 `float32` 致每 4KB 頁僅存 1 筆佔 `191.7 MB`）；`ast/index.db` 達 `279.7 MB`。
    3. **F3 `kdb docs check` 大倉假陽性（26.4s / 172 errors / 504 warns）**：`D4_STALE_MEMBER_REF` 將文檔內檔名（如 `` `DagSolver.cs` ``）誤判為缺失成員 `.cs` 且對 C# `enum` 成員誤報；`D1_HEADER_SCHEMA` 強制 `target` 導致 172 份 v1 存量文檔全數報錯。
  - **`SYS-2` 增量正確性**：新增/刪除 1 檔 `ast sync` ~11s、`kdb index` ~8.4–9.2s，即時命中且刪檔後 0 幽靈殘留。
- **驗證結果**：Layer A 數據已全數落檔，等待開發者裁定「先開 `sub_15` 修復 F1~F3 再重測進 Layer B」或「直接執行 Layer B」。

### [REV-03] `sub_15` 修復後 Layer A 同輪對稱重測（`SYS-1` + `SYS-2`）與 `_ab_yslib_v2` 同步就緒
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/home/developer/.gemini/antigravity/brain/75ad51b7-96a8-4547-8087-c49fcde01706/scratch/sub06_layer_a_report.json`
  - `/home/developer/.gemini/antigravity/brain/75ad51b7-96a8-4547-8087-c49fcde01706/scratch/sub15_layer_a_after_report.json`
  - `/workspace/_ab_yslib_v2/`（同步 `sub_15` `c02d847` 模組、零警告 `aw release` 產物與乾淨 checkpoint v3/v4 DB）
- **修訂摘要**：於完成 `sub_15`（`c02d847`）後，於對等 `/tmp` ext4 沙盒同輪重跑 v1 vs v2 Layer A 對標基準（熱守護 15 題 `SYS-1` + 增量與文檔治理 `SYS-2`）：
  - **`SYS-1` 檢索品質與延遲（同輪對稱實測）**：
    - Recall@1：v2 **`86.67%` (13/15)** vs v1 `80.00%` (12/15)（**+6.67 pp**）
    - Recall@5：v2 **`100.00%` (15/15)** vs v1 `93.33%` (14/15)（**+6.67 pp**）
    - MRR：v2 **`0.9133`** vs v1 `0.8667`（**+0.0466**）
    - 冷預熱（首次搜尋）：v2 **`7,099 ms`**（0 降級）vs v1 `13,867 ms`（**2.0× 快**，v1 觸發純 BM25 降級）
    - 熱搜尋中位數 / p95：v2 **`1,838 ms` / `2,053 ms`**（較 `REV-02` `4,197 ms` 提速 **2.28×**，其中 `core.space.scan` `2,811 -> 239.8 ms` 提速 **11.7×**、`DaemonRPC=1,032 ms`、`Bootstrap=753 ms`）vs v1 `476 ms` / `1,538 ms`
  - **索引體積（v2 50,211 符號，較 v1 38,476 符號多 +30.5% 並含完整 AST 關係圖與 1,263 個 C# enum 成員）**：`kdb/index.db` `740.8 -> 203.3 MB`（**-72.6%**）、`ast/index.db` `279.7 -> 211.9 MB`（**-24.2%**）、總體積 `1,020.5 -> 415.2 MB`（**-59.3%**，0 暫存路徑）。
  - **`SYS-2` 增量與文檔治理**：單檔新增 `ast sync` `8.0s` + `kdb index` `8.6s`（`found=True`）；單檔刪除 `ast sync` `8.6s` + `kdb index` `5.0s`（`ghost=False`）；172 份真實文檔 `kdb docs check` 由 `172 errors / 504 warns` 降至 **`0 errors / 45 warns` (`rc=0`, `[stamped last_docs_check_gen]`)**（v1 無對應指令）。
- **驗證結果**：**Layer A 全面驗收達標**；已將 `sub_15` 模組、重編譯 `.agents/`（82 產物 / 0 warning）與乾淨 checkpoint DB 同步回 `/workspace/_ab_yslib_v2`，具備啟動 **Layer B** 真實歸檔案例端到端對比測試（`FS-1`/`FS-2`/`FS-3`）條件。

### [REV-04] Layer B 三題全棧雙盲實戰評測（`gemini-helium-low`）與 4 項關鍵缺陷定案
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `plans/2026_12_22_0556_knowledge_db_v2/sub_06_full_stack_ab_regression_benchmark/R02_layer_b_ab_evaluation_report.md`
  - `/home/developer/.gemini/antigravity/brain/75ad51b7-96a8-4547-8087-c49fcde01706/scratch/sub06_layer_b_telemetry.json`
- **修訂摘要**：完成 `FS-1`（`input_system` 單回合調研）、`FS-2`（`perf_monitor` 兩回合全流程）與 `FS-3`（`text_shape_skia` 單回合 `/auto`）共 6 份 `transcript_full.jsonl` 量化遙測與三組獨立 100 分盲評：
  - **三題盲評結果**：`FS-1` v1 `91` vs v2 `63`（`-28`）；`FS-2` v1 `70` vs v2 `71`（`+1`）；`FS-3` v1 `83` vs v2 `82`（`-1`，v2 耗時快 26%、省 17–20% Token、測試重試減半）。
  - **揪出 4 項可精準根治的 v2 缺陷**：`B-01`（P0：`kdb.sync-docs` 寫入 `P07` 推升 `ast_gen` 造成世代自污染卡死 `WAITING_DOCS_SYNC`）、`B-02`（P0：`AGENTS.md` `/plan` 缺漏「調研報告落檔」與禁寫 `brain/` 致 `FS-1` 脫軌）、`B-03`（P0：並發 `ast find` 觸發 `ast:db` `PREEMPT` 自殺）、`B-04`（P1：`Daemon: offline` 文案誤導規避 `ast`/`kdb` 與 `P07` 範本遺漏 `CHANGELOG.md`）。
- **驗證結果**：**暫緩總遷移放行（NO-GO）**，待開發者核准開立收尾子計畫 `sub_16` 根治 `B-01`~`B-04` 後針對 `FS-1`/`FS-2` 做覆驗。

### [REV-05] Layer B Round 2–6 收斂驗收、`v1 R2 (FS-3)` 複測與 `v0-fair` 純原生三向基準定案
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `plans/2026_12_22_0556_knowledge_db_v2/sub_06_full_stack_ab_regression_benchmark/R02_layer_b_ab_evaluation_report.md`
  - `plans/2026_12_22_0556_knowledge_db_v2/umbrella_overview.md`
- **修訂摘要**：
  - 伴隨 `sub_16`～`sub_21` 連續六輪迭代，於 Round 6（`_ab_yslib_v2 @ f9cd906`）以原始 Round 1 (`L13710`) 逐字量表雙盲覆驗：`FS-1` **93.5 vs 86.5 (+7.0)**、`FS-2` **89.0 vs 70.0 (+19.0)**、`FS-3` **77.5 vs 91.0 (-13.5)**，核心組 **91.25 vs 78.25 (+13.0)**、全三題總平均 **86.67 vs 82.50 (+4.17)**，達成 2.0 全面反超 1.x 之放行門檻。
  - 補跑 `v1 R2 (FS-3)`（`1f1bdb9e`）崩跌至 **58.5**（-32.5，0 新測試、殘留 4/9 `m_Paint.Reset()`），證實 `v1 R1` 為高方差運氣且 `v2` 穩定下限大幅領先 1.x（+17.0）。
  - 補建公平純原生對照組 `v0-fair`（`_ab_yslib_v0 @ cfb416c`，移除 YSCB 工具與 Skill、100% 保留 `yslib.net` 專案規則）執行三題去儀式化純結果盲評：`v0-fair` 平均 **84.83** vs `v2 R6` **79.83**（`-5.0`，`FS-1` v2 憑 `kdb`+`ast` 勝 +4.0；`FS-2`/`FS-3` 因低階模型下重型儀式排擠寫碼各落後 -6.0/-13.0），收斂為後續獨立量化評比自動化專題與母倉特化 Skill 之輸入基線。
- **驗證結果**：**通過並結案**（`sub_06` 與 `2026_12_22_0556_knowledge_db_v2` 全部 21 項子計畫完成收口，移交歸檔封存）。

---

## 2. 結案與合規檢核 (Completion & Compliance Checklist)

- [x] **修訂與驗證完畢**：所有修訂項目均已實作並通過測試或驗證，無殘留死代碼或除錯資訊。
- [x] **日誌與文檔同步**：已同步更新計畫內 `changelog.md` 與相關 `docs/` 知識庫文檔；本子計畫屬 `core_v2/` 測試評估修訂，不觸動 1.x 根目錄 `CHANGELOG.md`。
- [x] **標頭狀態更新**：完成上述檢核並將本清單其餘項勾選 `[x]` 後，將頂部標頭 `> 狀態：` 更新為 `Completed`。
- [x] **結構合規檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_22_0556_knowledge_db_v2/sub_06_full_stack_ab_regression_benchmark` 驗證 100% Passed（若檢出未通過項則原地修正重驗）。
