# 修訂紀錄書 (Revision Log)

> 功能名稱：sub_01_joint_ab_harness_and_first_loop  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.0  

---

## 1. 修訂紀錄清單 (Revision Entries)

### [REV-01] 新世代 YSCB (`aw`+`kdb`+`ast`) 聯合量化跑測架構建置與乾跑驗收（特別授權修訂模式）
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_yscb_ABTest/harness/ORCHESTRATOR_SOP.md`
  - `/workspace/_yscb_ABTest/harness/scripts/{build_worker_prompt,snapshot_and_reset,extract_telemetry}.py`
  - `/workspace/_yscb_ABTest/harness/cases/chain_input_then_cursor/{brief_s1,oracle_s1,brief_s2,oracle_s2,rubric}.md`
  - `/workspace/_yscb_ABTest/{v0,v1,v2}/`（對稱 `yslib.net @ 7a7e6611` 乾淨沙盒與 `_db_baselines/`）
- **修訂摘要**：
  - **Step 1 跑測架構定案並落地**：建立無根目錄 `AGENTS.md` / `.agents/` 之獨立沙盒 `/workspace/_yscb_ABTest/`；透過 `build_worker_prompt.py` 原樣注入 `v0`（0 skills、`v0-fair` 專案規則）、`v1`（23 skills）、`v2`（28 skills）之 `<user_rules>` 與 `<skills>`；`ORCHESTRATOR_SOP.md` 採真實開發者口語風格與封閉式 Oracle（問到才答、不主動救援、範疇外僅給一般開發者方向性提示、跨對話銷毀記憶接力）；`snapshot_and_reset.py` 支援乾淨基線還原與隨機匿名化 `candidate_A/B/C` 雙盲包匯出；`extract_telemetry.py` 提取遙測並自動稽核跨目錄越界污染。
  - **Step 2 實戰劇本定案並落地**：採 `yslib.net` 晚於 `7a7e6611` 之兩段連續跨對話史詩 **`S1 (input_system) -> 銷毀記憶 -> S2 (cursor + IDrawable)`**，由歸檔原話還原為自然模糊起手與封閉式 Oracle，搭配去儀式化純結果 100 分雙盲量表（50+50）。
  - **Step 3 模型矩陣定案**：高低配雙模型對照 **`Gemini Helium (Low)` × `Gemini Neon (Medium)`**，三變體 **`v0` × `v1` × `v2`**，每組 **`N = 1`**（共 6 條 `S1 -> S2` 跨對話鏈）。
- **驗證結果**：**架構建置與乾跑驗證通過**（`v0`/`v1`/`v2` 三組 `git status` 乾淨、`v1` `38,606/38,606` 與 `v2` `50,211/50,211` 100% 向量就緒且 `docs check` `0 errors`，基線 DB 快照與重置腳本就緒）。

### [REV-02] 第一次閉環雙模型全量跑測、遙測腳本修復與根因診斷定論
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_yscb_ABTest/harness/scripts/extract_telemetry.py`
  - `/workspace/_yscb_ABTest/harness/runs/20261223_helium_low/{FINAL_REPORT.md,blind_judge_report.md,unblind_map.json,telemetry_verified.json}`
  - `/workspace/_yscb_ABTest/harness/runs/20261223_neon_medium/{FINAL_REPORT.md,blind_judge_report.md,unblind_map.json,telemetry.json,telemetry.md}`
- **修訂摘要**：
  - **遙測腳本修復**：修正 `extract_telemetry.py` 以適配 Antigravity 實際 `transcript_full.jsonl` 結構（頂層 token 鍵、`PLANNER_RESPONSE.tool_calls` 與後續 `GENERIC` 配對、`SYSTEM_MESSAGE` 非同步 task exit code 還原），於 Batch 1 與 Batch 2 全數驗證通過（12/12 Session 零越界污染 `CLEAN`）。
  - **Batch 1 (`Gemini Helium (Low)`, `N=1`) 雙盲揭盲**：`v2` **72 (#1)** (`35+37`, `4.86M tok`, `667s`, 0 skills / 0 `yscb`) > `v0` **66 (#2)** (`30+36`, `3.80M tok`, `606s`) > `v1` **63 (#3)** (`37+26`, `4.01M tok`, `622s`, 2 skills / 5 `yscb`)。低配模型幾乎未觸發條件技能路由。
  - **Batch 2 (`Gemini Neon (Medium)`, `N=1`) 雙盲揭盲**：`v2` **88 (#1)** (`43+45`, `40.99M tok`, `3,672s`, 13 skills / `78/93` `yscb`) > `v0` **86 (#2)** (`44+42`, `30.41M tok`, `3,059s`) > `v1` **85 (#3)** (`46+39`, `43.20M tok`, `3,590s`, 10 skills / `57/60` `yscb`)。中高配模型在零 `/context-init` 提示下自主觸發全套 `v2` 工具鏈，文檔衛生 **16/16 滿分**且測試零退化 **22/24**，但承受 `+35%` token 溢價。
  - **根因深挖定論（移交 `sub_02` 與 `sub_03`）**：
    1. `v2` S1 開場連續 7 次 `kdb` `transport_lost` 根因為 `database.py` 開啟既有已遷移 WAL 庫未執行 `wal_checkpoint(TRUNCATE)`，搭配 `snapshot_and_reset.py` 打包殘留 `-wal`/`-shm` 觸發 `virtiofs` `SIGBUS`。
    2. `v2` S2 平行 `kdb search` 報 `task_preempted: Superseded in queue on 'ast:db'` 根因為 `knowledge-db` `coordinator.py:764` 誤呼 `ast.sync`（`PREEMPT`）而非 `ast.catch_up_sync`（`SERIALIZE`）。
    3. `ast outline -k` 未涵蓋 C# `properties` / 逗號多值、`ast find` 未支援 `--kind` 別名造成 3 次參數摩擦。
    4. `v2` 實戰 `perf/2026-12-23.jsonl` 揭露三大效能熱點：`core.watcher` 背景鏈路 876.8s（`WriteTx` 579.8s、`core.space.files` 168.3s）、前景查詢 3.3–21.7s、`Launcher`+`OpenSession` ~900ms/call，轉入 `sub_03` `code.perf-loop` 閉環攻克。
- **驗證結果**：**雙模型 6 條跨對話鏈（12 Sessions）100% 閉環與雙盲評審完成**，0 跨界污染、0 禁改檔案違規。

---

## 2. 結案與合規檢核 (Completion & Compliance Checklist)

- [x] **修訂與驗證完畢**：所有修訂項目均已實作並通過測試或驗證，無殘留死代碼或除錯資訊。
- [x] **日誌與文檔同步**：已同步更新計畫內 `changelog.md`（本計畫屬 2.0 量化跑測基座，嚴守零觸碰 1.x `docs/` 與根目錄 `CHANGELOG.md` 邊界）。
- [x] **標頭狀態更新**：完成上述檢核並將本清單其餘項勾選 `[x]` 後，將頂部標頭 `> 狀態：` 更新為 `Completed`。
- [x] **結構合規檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_23_1716_yscb_v2_quant_eval_platform/sub_01_joint_ab_harness_and_first_loop` 驗證 100% Passed。
