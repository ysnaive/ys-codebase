# 專題調研與分析報告 (Research Report)

> **調研主題**：Core 2.0 多波次全倉優化閉環（`sub_04` + `sub_05`）實證複盤與方法論總結  
> **建立日期**：2026-12-26  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  在完成 `core_v2` 根目錄切換（`sub_01`）、系統知識庫扶正（`sub_02`）與下游 UX 文檔守門（`sub_03`）後，團隊於隔離分支 `perf/sub04-v2-full-audit`（切自 `core_v2@105696b9`）啟動了長達 13 小時 14 分鐘的 17 波次全倉多面向優化閉環（[sub_04](../sub_04_v2_full_perf_bug_hygiene_loop/perf_summary.md)），隨後以 [sub_05](../sub_05_exit_b_polish_and_cleanup/P07_walkthrough.md)（`code.full`）收尾已拍板之 Exit B 項目並根治 `/workspace`（`virtiofs`）自置換權限鎖。
  本調研旨在對整段優化閉環（`105696b9..64903a6a`，共 **103 筆提交**、**82 筆原子程式碼交付**）進行客觀實證複盤，回答三個核心命題：
  1. **成效溯源**：各波次量化加速與品質提升的真正槓桿點為何？邊際收益遞減拐點落於何處？
  2. **方法論評估**：本次「Profiling → 三路盲審（效能／BUG／潔淨度）→ 假陽性反方複審 → 原子提交 → 波後回歸」的協作流在何處發揮最大威力、又在何處存在盲區？
  3. **可複用資產與後續收斂**：哪些工程模式應沉澱為 Core 2.0／`workflow-code-perf-loop` 標準實踐？合併 `core_v2` 前與後續路線圖應如何排序？

- **調研範疇與約束條件**：
  - **純唯讀零修改**：嚴格遵守 `aw.research` 紅線，不異動任何正式源碼與組態，所有數據均取自 `git log/diff`、`sub_04/poc/*.json`、`sub_04/perf_summary.md`、`sub_05/P06_test_plan.md` / `P07_walkthrough.md` 與 `plans/roadmap/TODO.md`。
  - **四個分析分片**：(A) 跨 17 波次＋`sub_05` 之量化演進與三階拐點；(B) 82 筆程式碼交付之工程模式與六模組異動剖析；(C) 多路盲審與反方守門之方法論實證；(D) 反向反詰（盲點、雜訊與收斂邊界）。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 量化演進全貌與「三階效能斷崖」

自 `105696b9` 至 `64903a6a`，總計產生 **103 筆提交**（`perf` 37、`fix` 31、`refactor` 13、`chore` 13、`docs` 9），核心源碼與測試異動涵蓋 6 模組＋根目錄啟動器（淨增測試檔 +2,832 行，Logical 測試集自基準 `251/252` 增至全軌道 **374 筆實測零失敗**，`core` 單模組 `--all-scopes` 達 **165/165**）。

回溯 `sub_04/poc/*.json`（Linux `tmpfs`，Warmup 1× + N=5 中位數，ms）與 `sub_05` 冷啟動實測，10 項工作負載的收斂並非線性平滑下降，而是呈現清晰的 **三階結構性斷崖 + 長尾精雕**：

| Workload | Step 0 | W1 | W2 | W8 | W9 | W13 | W17 Final | `sub_05` 延伸 | 累計倍數 | 主導拐點 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :--- |
| `01_launcher_help_cold` | 696.5 | 444.1 | 427.0 | 342.5 | 237.0 | 241.5 | 238.9 | **219.1** | **3.18×** | W1/W7/W9 + `sub_05` PEP 562 |
| `02_core_status_cold` | 1245.0 | 1104.0 | 1033.0 | 1135.3 | **620.2** | 622.7 | **606.0** | — | **2.05×** | W9 預編雙階 `.pyc` |
| `03_dev_check_all_cold` | 11609.5 | **2113.9** | 2051.8 | 2043.6 | **1238.1** | 1142.2 | **1083.1** | — | **10.72×** | W1 跨行程磁碟快取 + W9 `.pyc` |
| `04_ast_cold_index` | 4858.4* | **9008.4** | **6827.0** | 6632.5 | **5287.4** | 5260.9 | **5206.3** | — | **1.73× vs W1** | W1 補齊漏索引 140 檔後 W2/W9 雙降 |
| `05_daemon_warm_list` | 699.0 | 462.6 | 441.1 | 427.3 | **284.7** | 288.3 | **288.3** | — | **2.42×** | W8 輕量 wire + W9 `.pyc` |
| `06_ast_grep_multi_warm` | 1676.1 | **713.9** | 669.0 | 562.1 | 414.4 | 417.4 | **380.6** | — | **4.40×** | W1 消 N+1 IPC + W14 單開位元組掃 |
| `07_ast_refs_warm` | 744.8 | 504.7 | 471.9 | 448.2 | **311.4** | 311.1 | **306.6** | — | **2.43×** | W8 熱路徑解耦 + W9 `.pyc` |
| `08_ast_impact_warm` | 699.9 | 471.6 | 450.0 | 433.8 | **291.3** | 292.6 | **292.6** | — | **2.39×** | 同上（穩定壓入 <300ms） |
| `09_kdb_docs_check_warm` | 1272.5 | 1539.2 | **782.9** | 663.1 | 494.5 | 494.1 | **361.6** | — | **3.52×** | W2 兩階段+Resolve + W16 探針快取 |
| `10_aw_compile_warm` | 673.8 | 560.3 | 455.4 | 441.3 | **292.3** | 282.5 | **281.3** | — | **2.40×** | W1/W3/W12 快取 + W9 `.pyc` |

> *註：`04_ast_cold_index` 與 `09_kdb_docs_check_warm` 於 W1 表面上升，是因為 `W1-BUG-01`（`b268d87a`）修復了 `module.source://` 靜默漏收 `yscb/source/core` 全部 140 檔（+4,000 符號）的重大缺陷；在索引量倍增的正確基線上，W1→W17 仍淨降 42.2% 與 76.5%。

**三大斷崖的架構意涵**：
1. **斷崖一（W1–W2：消滅重複計算與 N+1 跨界成本）**：跨行程指紋快取（`py_audit_cache`、`contracts_compile_cache`、`md_region_cache`）與本地 `ctx.resolve_uri` 消滅 N+1 IPC，兩波內即收割全部效能總收益的 **~65%**。
2. **斷崖二（W8–W9：Python 匯入圖與位元組碼冷啟動重塑）**：拆離 `cli_contracts`/`daemon_wire`（使暖 CLI 不再牽動 `ConfigStore`/event/lock 樹）與模組物化期預編譯雙階 `.pyc`（`139e8c5f`），單靠基礎設施層一次讓 **10/10 場景同步再降 20%–45%**；`sub_05` 將剩餘 5 處核心門面轉為 PEP 562 惰性匯入後，`--help` 更降至 0 個重型子模組載入（219.1ms）。
3. **斷崖三（W10–W17：長尾熱點精雕 + 隱蔽正確性深挖）**：效能增幅自 W10 起顯著收斂（僅 `06_ast_grep` 與 `09_kdb_docs_check` 仍有 >15% 局部突破），但 **BUG 軸卻持續產出高價值深層缺陷**（W11/W16 安全組態損毀 fail-closed、W13 `#include`/Markdown 裸檔名消歧、W15 純文檔增量重連、W17 `/union` 空間 `clean` 與 `sync --rebuild` 水位對齊），證明中後期閉環的核心價值已由「提速」自然轉移至「極端邊界正確性加固」。

### 2.2 六模組異動結構與可複用工程模式

按 `git diff --numstat 105696b9..64903a6a` 統計各模組生產與測試代碼異動規模：

| 範圍 | 異動檔數 | 增行 (+) | 刪行 (-) | 淨變動 | 主要演化焦點 |
| :--- | :---: | ---: | ---: | ---: | :--- |
| `source/core`（含測試 16 檔） | 90 | +7,989 | -6,095 | +1,894 | 啟動快路徑、PEP 562 惰性門面、安全組態 fail-closed、`.pyc` 預編譯、`deployer` `virtiofs` 鎖回退與輔助去重 |
| `source/ast`（含測試 5 檔） | 23 | +3,886 | -1,115 | +2,771 | Tree-sitter C 層雜湊、4-Pass 外移 WriteTx、v4 覆蓋索引、位元組快掃、`/union` 水位對齊與 `QueryNodesInput.names`/`scanned_spaces` |
| `source/agents-workflow`（含測試 3 檔） | 22 | +3,212 | -1,147 | +2,065 | `md_region_cache`、donor 疊加驗證快取、`on_resume` 防偽跳過、`aw plan status` 樹狀排版與 `_byte_patch` 清除 |
| `source/knowledge-db`（含測試 2 檔） | 8 | +1,194 | -101 | +1,093 | 兩階段型別預查（含 `names` 下推）、`AST_RESOLVE_REF`、VFS 探針快取與精確 `scanned_spaces` 去重 |
| `source/dev`（含測試 1 檔） | 8 | +383 | -165 | +218 | 跨行程 `py_audit_cache`、多段 `dir_only` glob 修正與死碼清理 |
| `source/agents-workflow-coding`（含測試 1 檔） | 2 | +370 | -256 | +114 | `_verify_single_doc` 抽出五路單檔門禁去重、H2/H3 反引號與 P06 門禁放嚴 |

從 82 筆原子交付中可歸納出 **五項 Core 2.0 通用工程鐵律**：
1. **快取必須內建「結構指紋＋失效守衛」**：`py_audit_cache`（綁定引擎版號）、`contracts_compile_cache`、`md_region_cache`、`docs_check` VFS 探針快取與 `ast_config_hash` 漂移重建均遵循「寧可冷 Miss 絕不讀陳舊」原則；W2/W6/W10/W14 四度補齊的也正是組態或檔案指紋邊界漏洞。
2. **冷啟動優化是「匯入圖減法」，而非微調熱迴圈**：透過 `-X importtime` 實測追獵 `cli_contracts.py`、`daemon_wire.py`、`core.foundation` 等單一頂層匯入點，搭配頂層 `import core.<pkg> as _alias` + PEP 562 門面，以極低代碼複雜度換取全指令族 2×–3× 冷啟動加速。
3. **跨模組通訊優先批次與下推，嚴禁預設內部狀態共享**：AST/KDB 合作從 N+1 IPC 演進為批次 `AST_QUERY_NODES_REF(names=...)` + `AST_RESOLVE_REF`；而 `sub_05` Pre-UX 盲審及時揭露 `SpaceScanner` 對 union 與 owned 空間各自維護 `target_key`，確立「去重掃描僅採精確鍵命中、絕不跨層推斷」的契約底線。
4. **安全組態層採全域 Fail-Closed**：W11 與 W16 確立任一安全 JSON 層損毀、型別非法或含無效正則時，必須全局清空所有白名單並降級至 `NON_TTY`，同時嚴格保留既有 `CI_PIPELINE` 錯誤契約。
5. **跨平台檔案系統不能假設純 POSIX 語意**：`sub_05` 實機驗證 Windows 宿主掛載之 `virtiofs` 在任一唯讀句柄開啟時即對目錄 `os.replace` 回報 `EACCES (Errno 13)`；所有對 `.modules/` 的目錄置換皆須具備「鎖碼退避重試 → 可寫探針確認 → 就地原子同步回退 → `finally` 殘餘容錯」四層防線。

---

### 2.3 多路盲審＋反方複審方法論實證

本次在原 `workflow-code-perf-loop` 基礎上導入的 **「Profiling → 三路獨立盲審（效能／BUG／潔淨度）→ 假陽性反方複審 → 逐項實證修復 → 波後 Profiling」** 流程，呈現明確的結構性優勢：

- **零 `REVERT` 紀律（80 KEEP / 0 REVERT）**：因每波發現先經獨立盲眼反方複審過濾假陽性（如 W14 反方直接駁回具隱性副作用之 `W14-P2` `gc.disable()`），再由主代理逐項讀碼核實與靶向測試，徹底消除了「先改再爆、來回回滾」的上下文浪費。
- **三軸異步收斂與交叉增益**：
  - **潔淨度軸**於 W1–W14 集中消除跨檔克隆、薄轉發與死代碼，並於 **W15 起連續三波歸零收斂**，同時為後續效能與 BUG 審計大幅降低閱讀雜訊。
  - **效能軸**於 W10–W11 首次宣告收斂，但在 W12–W16 改由剖析熱點帶路後仍挖出 5 筆實質加速，最終於 **W17 宣告 `AUDIT_CONVERGED: 0 FINDINGS`**。
  - **BUG 軸**與效能軸高度互補：W1-BUG-01（漏索引 140 檔）若無 BUG 軸同步進場，基準測試會一直在錯誤縮小的工作集上自我陶醉；而 `sub_05` 的 Pre-UX 盲審同樣在合併前攔下 `coordinator.py` union→owned 漏掃風險。
- **Exit A / Exit B 雙軌閘門成功護盤**：13 筆涉及 Public API／架構白名單的項目（`DA-01`..`DA-13`）在 `sub_04` 嚴格禁止越界，結案後逐項交由開發者裁決——僅高 ROI 的 7 項進入 `sub_05` 落地、2 項進 `TODO-43/44`、4 項維持現狀，完整兼顧「長程自治推進」與「人類架構主權」。

---

### 2.4 反向反詰：盲點、成本與改進邊界

由成果反向檢視整段閉環，亦暴露出 **四個必須正視的真實盲區與侷限**：

1. **測試環境與宿主真實環境的落差（`tmpfs` vs. `virtiofs`）**：
   - `sub_04` 全程於 `/tmp/yscb_perf_bench_ws`（Linux `tmpfs`）壓測與驗證，雖將單波回歸速度提升數倍且支援原生 symlink，卻完全屏蔽了 `/workspace`（Windows `virtiofs`）上的兩大現實問題：① `deployer.py` Step 2 目錄置換唯讀句柄 `EACCES` 競態（直到 `sub_05` 實機熱部署才炸出並根治）；② 宿主 Dev Container 尚未將 `tmpfs` mount 從舊 `ys_codebase/.cache` 改指 `yscb/.cache`（已登錄 `TODO-42`），導致目前直接於 `/workspace` 跑全量 `dev test --all-scopes` 會受限於 `virtiofs` 慢速 I/O 與無 symlink 能力。
2. **延後 `--all-scopes` E2E 至總收尾的潛在累積風險**：
   - 單波禁跑 `--all-scopes` 確實節省了大量輪次耗時，但也使 3 筆 E2E 邊界問題（`yscb.py` `--help` 斷管緩衝、`PollingDirectoryWatcher` 喚醒延遲、Wave 6 測試覆寫 `project_root`）一路累積至 Wave 17 終檢才一次暴露（`81fd7f65`）。較佳折衷為：**凡異動啟動器、Daemon Watcher、IPC/鎖或 `deployer` 時，該波強制靶向補跑對應 E2E 檔**，而非一律押後至最終收尾。
3. **長波次中後期的 Token / 時間 ROI 遞減**：
   - 前 9 波（約前 6 小時）已收割 **>90% 的總體效能收益**與大部分中大型結構缺陷；W10–W17（約後 7 小時）的效能收益主要集中在 2 個場景的局部微調，剩餘價值幾乎全由深水區 BUG 審計貢獻。未來執行同類多波閉環時，若**連續 2 波 Perf 軸已收斂且無 >5% 新熱點**，可將三路盲審動態收縮為「單路 BUG／邊界壓力盲審」或提前轉入終檢，顯著提升成本效益。
4. **基準測試需綁定「工作量不變量」**：
   - W1-BUG-01 讓 `04_ast_cold_index` 工作集暴增 140 檔卻沿用同一個指標名，易在自動化比較中造成誤判。未來 `perf_bench.py` 應對每個索引／掃描類 Workload 同步輸出 `item_count`（如 `indexed_files`、`checked_docs`），以「耗時 + 每單位吞吐」雙指標監控。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. `sub_04`（17 波次自治閉環）＋`sub_05`（Exit B 精準落地與 `virtiofs` 根因修復）已使 Core 2.0 達成 **2.05×～10.72× 全指標加速**（`--help` 219.1ms 零重型匯入、`dev check --all` 10.72×、`ast grep` 4.40×、`kdb docs check` 3.52×）、**363+/371+ 全軌道回歸 100% 通過且零斷言放寬**、全倉靜態與 25 篇託管文檔零錯誤，並在 `/workspace` 實機消除 `core@build` 自置換鎖障，**`perf/sub04-v2-full-audit` 分支整體技術成熟度已具備併回 `core_v2` 條件**。
  2. 「Profiling + 三路盲審 + 反方假陽性過濾 + Exit A/B 邊界守門」獲實證為高信噪比模式（80 KEEP / 0 REVERT），後續可透過「波間動態裁減已收斂審計軸、核心底座異動即時觸發靶向 E2E、基準腳本加記 `item_count` 吞吐量」進一步消除本次暴露的四項盲區。

- **後續建議（供開發者拍板優先序）**：
  1. **收斂併回 `core_v2`**：審閱確認本報告後結案 `sub_06`，將隔離分支 `perf/sub04-v2-full-audit` 併回 `core_v2`（並刪除實驗分支），同步推進 `2026_12_25_1619_core_v2_grand_migration` 傘計畫收尾或清理母帳本重複列。
  2. **方法論回灌（選配小計畫或待辦）**：視需要將 §2.4 總結之 3 項閉環經驗（已收斂軸動態縮編、核心底座靶向 E2E 守門、基準吞吐量伴隨指標）沉澱回 `workflow-code-perf-loop` 指引。
  3. **既有路線圖接續**：依既有規劃與 `plans/roadmap/TODO.md` 推進後續模組與基建（優先處理宿主 Dev Container `TODO-42` `yscb/.cache` tmpfs 掛載，接續 `vscode-support` 遷移 → `gdrive-support` 重構 → CI 接線，並擇期安排 `TODO-32`/`43`/`44`）。

- [x] 確認開發者對調研結論與後續方向之拍板（2026-12-26 開發者拍板：於本計畫 `sub_06` 原地追加 `code.iterate`，將五拍 Wave 閉環、三軸策略矩陣含「禁用 `ast`/`kdb` 裸讀」與「Profiling 埋點完善」、以及 `AGENTS.md` `YSCB_TEMP_LOOP_GOAL` 暫態錨定＋`gate_perf_review` 硬守門落地至 `workflow-code-perf-loop`）
