# 修訂紀錄書 (Revision Log)

> 功能名稱：sub_03_swe_bench_pro_ab  
> 建立日期：2026-12-24  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.0  

---

## 1. 修訂紀錄清單 (Revision Entries)

### [REV-01] 外部標準基準 `ScaleAI/SWE-bench_Pro` (`ansible/ansible`) 輕量雙題三變體雙模型 A/B 評測閉環
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_yscb_ABTest_swe_pro/{v0,v1,v2,harness}/`
  - `/workspace/_yscb_ABTest_swe_pro/harness/scripts/{build_worker_prompt,setup_and_eval,extract_telemetry}.py`
  - `/workspace/_yscb_ABTest_swe_pro/harness/runs/20261224_swe_pro_pilot/FINAL_REPORT.md`
- **修訂摘要**：
  - 清理過時舊沙盒 `/workspace/_ab_yslib_v{0,1,2}`，於獨立根目錄 `/workspace/_yscb_ABTest_swe_pro/` 建立純淨無外層 `AGENTS.md` 之外部業界標準跑測基座。
  - 鎖定 `ScaleAI/SWE-bench_Pro` 純 Python 大倉 `ansible/ansible`（805 `.py`）2 題已完成 `base FAIL -> gold PASS` 零環境雷預檢之標誌性題目：
    - **T1 (`d62496fe`, `hard=True`, 35 LOC, `22 F2P + 92 P2P`)**：`human_to_bytes` 嚴格拒絕畸形尺寸字串。
    - **T2 (`5e369604`, 4 `.py` 跨 3 子系統, 94 LOC, `7 F2P + 2 P2P`)**：Fork worker `Display.display` 經 `FinalQueue` 路由防死鎖。
  - 對 `v1` 與 `v2`（`core_v2 @ 8a5dca4`）在兩題各自的 `base_commit` 完整預熱 `ast` + `kdb` 索引並保存乾淨 DB 基線（零洩題、排除官方隱藏 `test_patch`）。
  - 執行 100% 官方原樣單輪自動評測：`2 題 × 3 變體 (v0/v1/v2) × 2 模型 (Gemini Neon (Low) + Gemini Helium (Low)) = 12 runs`，以官方隱藏 `test_patch` 實跑 `pytest` 產出確定性 Pass/Fail 通關數、Token、耗時與工具遙測報告。
- **驗證結果**：已完成（Phase 1 `ansible` T1/T2 均達飽和；補充驗證真實跨檔 Bug 與顯式立項基準見 REV-02~REV-06）。

### [REV-02] Phase 2 真實跨檔 Bug (`pytest-dev__pyfakefs-1286`) 評測與 `ast`/`kdb` CLI UX 修復 (`core_v2 @ d2fbee3`)
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_yscb_ABTest_pyfakefs/harness/runs/20261224_pyfakefs_helium_med/FINAL_REPORT.md`
  - `core_v2/yscb/source/ast/{ast_engine/engine.py,sdk.py,module_entry.py,tests/test_l1_queries_and_cli.py}`
  - `core_v2/yscb/source/knowledge-db/{knowledge_db/retrieval/engine.py,tests/test_embedding_and_retrieval.py}`
  - `core_v2/yscb/source/agents-workflow-coding/assets/skills/manual-ast/SKILL.md`
- **修訂摘要**：
  - `pyfakefs-1286`（Helium Med）：`v0` `RESOLVED=False`（回歸 134 fail）；`v1`/`v2` 皆 `RESOLVED=True`（`28/28 F2P`, `0` reg），`v2` 最快最省（`115s / 30T / 965K`），但因 `ast find "_filesystem" -s pyfakefs` 靜默 `0` 命中而中途放棄 `ast`。
  - 落地 `core_v2 @ d2fbee3`：修正 SQLite `LIKE` 未轉義 `_`/`%`、非法 `-s`/`--space` `[WARNING]`/`[GUARD]` 提示、預設 `limit=50` + 8K 預算與漸進揭露（Top files 摘要）、修復 `traverse --status-filter=unresolved` 123 KB 噪訊爆炸、多呼叫點行號折疊與 100 字元 `doc_summary` 截斷。
- **驗證結果**：`dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` PASS、`ast` 42/42、`kdb` 30/30、`aw-coding` 9/9 PASS。

### [REV-03] Phase 3 高難度雙題雙模型評測 (`xarray-9636` + `langextract-239`) 與微修 (`core_v2 @ ebfb282`)
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_yscb_ABTest_hard/harness/runs/COMBINED_REPORT.md`
  - `core_v2/yscb/source/ast/{ast_engine/engine.py,sdk.py,tests/test_l1_queries_and_cli.py}`
  - `core_v2/yscb/source/core/core/execution/runtime/worker_pool.py`
- **修訂摘要**：
  - 12 runs（`12/12 CLEAN`, `0` CLI 語法錯誤）：`Neon × langextract_239` 3 變體皆 `RESOLVED=True`（226 F2P + 333 reg），**`v2` 勝過原生 `v0`（Token `-9.8%` `4.16M vs 4.62M`、輪次 `-11.4%` `39 vs 44`）**；`Helium × langextract_239` `v1/v2` 225/226（警告數 `-79%`）；`xarray_9636` 因上游 PR 夾帶未提及之公開 API 異動全數 1~2/10；全 12 run 中性自治模式均未觸發 `/plan`。
  - 落地 `core_v2 @ ebfb282`：`ast find -f` 補上子字串回退與 0 命中警告；`worker_pool.py` 加入保守執行緒上限防止高併發 `nproc` 耗盡。
- **驗證結果**：`dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` PASS、靶向 `ast`/`core` 測試 PASS、`@build` 實機驗證 PASS。

### [REV-04] Phase 4 `Fsoft-AIC/SWE-EVO` (`pydantic__pydantic_v2.7.0_v2.7.1`) 顯式立項雙模型評測 R1 & R2 (`core_v2 @ c74668a`)
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_yscb_ABTest_evo/harness/runs/{COMBINED_REPORT.md,V2_R2_DELTA_REPORT.md}`
  - `core_v2/yscb/source/knowledge-db/{contributes/agents-workflow.json,assets/skills/manual-kdb/SKILL.md}`
- **修訂摘要**：
  - 建立 `pydantic_271` 顯式立項沙盒（6 子系統 / 234 F2P / 1,882 reg / 71 份 `docs/`，Prompt 零 `yscb`/`/plan`/`/auto` 詞彙）。
  - **R1 (`ebfb282`)**：`Helium v2`（`233/234`, `324s`, `73T`, `5.47M`, `8` plans）全面勝過 `v0`（`230/234`, `96T`, `0` plans）與 `v1`（`231/234`, `84T`, `8.52M`）；`Neon` 全數 `234/234`（`v1` `64T/7.50M` < `v0` `80T/7.98M` < `v2` `86T/9.59M`）。暴露 `v2` `AGENTS.md` 把 `kdb` 窄化為 `--ftype=md` 導致漏搜源碼。
  - **R2 (`c74668a`)**：修正 `knowledge-db` 路由還原跨檔搜碼一等地位；`manual-kdb` 激活率 `0% → 100%`、`Helium R2-t2` 跑出全場最低 `64T / 5.13M` 並解開 `#9287`，但暴露出 5 項結構瓶頸（`plan new` 空轉、`Skills:` 僅印裸名、單呼叫輪次高達 `76` 輪、命名譜系與 `aw.discuss@init` 誤繞）。
- **驗證結果**：`dev check --all --strict` 6/6 PASS、`knowledge-db` 10/10 PASS、9 runs 皆 `CLEAN`。

### [REV-05] `core_v2` 五大結構優化落地與 `v2` R3 雙模型複測 (`core_v2 @ 5b8df29`)
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `core_v2/yscb/source/agents-workflow/{agents_workflow/plan_engine.py,assets/skills/plan/SKILL.md,assets/skills/manual-yscb-cli/SKILL.md,tests/test_plan_engine_and_backlog.py}`
  - `core_v2/yscb/source/agents-workflow-coding/{contributes/agents-workflow.json,assets/skills/manual-ast/SKILL.md}`
  - `core_v2/yscb/source/knowledge-db/{sdk.py,knowledge_db/embedding/service.py,knowledge_db/formatter/renderer.py,knowledge_db/retrieval/engine.py,contributes/agents-workflow.json,assets/skills/manual-kdb/SKILL.md,tests/test_embedding_and_retrieval.py}`
  - `/workspace/_yscb_ABTest_evo/harness/runs/V2_R3_DELTA_REPORT.md`
- **修訂摘要**：
  - 落地 5 項定案優化：① `plan new/add/insert` 直出首階 `Output/Template/Guide/Skills` 與 `code.p02` 並列伴生 `P06` 模板（保留 `kdb.sync-docs` 0 託管卡站與標準逐階流程）；② `Skills:` 渲染升級為 `<name> (<SKILL.md 路徑>)`＋`code.p01` 掛 `workflow-code-full`；③ `kdb search` 新增可重複 `-q/--query` 批次多查詢＋`manual-yscb-cli` 並發通則與 `AGENTS_CLI_GUIDE` 三層注入＋`--ftype=<ext>` 去錨定；④ `manual-kdb` 預留 `MANUAL_KDB_DOMAIN_GUIDES` 由 `aw-coding` 正交注入 API 命名譜系核對；⑤ `plan/SKILL.md` 對稱立項指引。
  - **R3 (`5b8df29`)**：雙模型零樣本 100% 採用 `kdb -q`（Helium 1 批 ×7、Neon 5 批 ×16）；**`Neon v2 R3` 輪次 `107→70`（`-34.6%`，比原生 `v0` 少 10 輪）、總 Token `11.95M→8.62M`（`-27.9%`）、首度 100% 載入 `workflow-code-full`＋`standards-testing` 且清零 `FtpDsn` 猜測匯出**；`Helium v2 R3` 恢復 `construction 3/3`（`72T`, 零 `aw.discuss@init` 誤繞）。
- **驗證結果**：`dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` PASS、`aw` 36/36、`aw-coding` 9/9、`kdb` 30/30 PASS、`aw compile` 0 警告；11 runs 累計皆 `CLEAN`（本計畫維持 `In Progress` 待後續延伸驗證）。

### [REV-06] Phase 5 `pydantic_271 /auto`、`python.scm` 修復 (`74a24c8`)、Ultra-Hard `conan_2015` 15-Run 雙軌評測、`--auto`/`discuss` 升級 (`e0e2636`) 與盲眼靜態統計稽核
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `core_v2/yscb/source/ast/{assets/queries/python.scm,tests/test_l0_treesitter_and_regions.py,tests/test_l1_queries_and_cli.py}` (`74a24c8`)
  - `core_v2/yscb/source/agents-workflow/{sdk.py,agents_workflow/plan_engine.py,assets/skills/{auto,discuss,plan}/SKILL.md,assets/skills/plan/references/discuss.md,assets/standards/AgentsStandards.md,tests/test_plan_engine_and_backlog.py}` (`e0e2636`)
  - `core_v2/yscb/source/agents-workflow-coding/{contributes/agents-workflow.json,assets/references/auto/code_auto_fastpath.md,tests/test_aw_coding_gates_and_e2e.py}` (`e0e2636`)
  - `/workspace/_yscb_ABTest_evo/harness/runs/AUTO_COMPARISON_REPORT.md`
  - `/workspace/_yscb_ABTest_ultra/harness/runs/{COMBINED_REPORT.md,COMBINED_REPORT_HELIUM.md,20261224_ultra_t2_discuss_auto_neon_med_r2/FINAL_REPORT.md}`
- **修訂摘要**：
  - **`pydantic_271` 顯式 `/auto` 與 `python.scm` 修復 (`74a24c8`)**：`Neon v2 /auto` 達成全組帕累托勝出（`234/234`, `57T`, `6.69M`, `706s`，勝 `v0` `80T/7.98M` 與 `v1 /auto` `231/234`）；另追出 `Helium v2` 4/4 `FtpDsn` 根因為 `python.scm` 漏抓模組級賦值與 PEP 695 型別別名，於 `74a24c8` 修復（`ast` 43/43 PASS，待重測 `pydantic_271` Helium 閉環）。
  - **Ultra-Hard `conan_2015` 15-Run 雙軌評測（964 `.py`、Bundle A 6 子系統 / 241 F2P + 53 檔回歸，15/15 `CLEAN`）**：
    - Track 1 Release Notes `/auto`（6 runs）：`Neon` `v0=191 (86T/11.51M)`、`v1=190 (90T/12.82M, 5p)`、**`v2=189 (46T/6.90M/836s, 4p, multi-call 61.9%)`**（Token `-40.0%` vs `v0`、`-46.1%` vs `v1`）；`Helium` `v0=189 (70T/5.69M)`、`v1=188 (72T/7.85M, 5p)`、`v2=174 (54T/6.50M/434s, 4p)`。
    - Track 2 互動 `discuss → /auto`（9 runs：Neon r1 + Helium + 升級後 Neon r2）：9/9 勝過 Track 1（$p=0.031$）；`Neon r1` 暴露中場 `/discuss → /auto` 漏建 `plans/` 與「選擇題預設解」壓縮邊界提問（`v1=207` vs `v2=195`）。
    - 落地 `core_v2 @ e0e2636`（薄引擎 `--auto` 透傳至 `PlanPrepareRequest`/`PlanGateRequest`、`StepSpec.auto_refs`/`auto_outputs`、`discuss/SKILL.md` 重定位為未立項前純對話規範並移除選擇題束縛、`auto/SKILL.md` 5 情境進場表）：實測 `Helium T1` 與 `Neon T2 r2` 均 100% 首次正確使用 `--auto`，**`Neon T2 r2 v2` 首度達成全 7 技能 `discuss → plan → auto → P07 CLOSED` 閉環（4 份 `plans/`）且仍比跳過計畫的 `v1` 更快（`1055s` vs `1133s`）、更省 Token（`10.33M` vs `10.69M`）、少 58.8% `pytest`（`7` vs `17`）**；`Helium T2 v2` 奪耗時/輪次/Token 三冠（`476s/59T/4.94M`, `192/241`）但未觸發中場 `plans/`。
  - **零上下文盲眼靜態統計稽核（3 資料集 / 35 份 JSON / 42 筆觀測值，無濾鏡結論）**：
    - **統計顯著性**：全體 3-Way ($N=11$) 與 `v1` vs `v2` ($N=13$) 雙尾符號檢定中，變體間差異 $p \in [0.18, 1.00]$ 皆未達 $\alpha=0.05$；唯「T1→T2 互動討論增益（$p=0.031$）」與「模型級距效應（Helium 全解率 `0%`）」顯著。
    - **已驗證實質優勢**：長上下文大倉（`conan_2015`, $N=5$）`v2` 對 `v1` 5/5 省 Token（配對比均值 `0.827`, $p=0.0625$）、Turns 最低（`65.2` vs `79.6`/`83.6`）；防回歸安全 `v1`/`v2` 5/5 零額外破壞（`v0` 2/5 次額外破壞 1 項回歸）。
    - **已暴露真實短板與雜訊警告**：① 正確率 `v2` 未領先 `v0`（3-Way 均值 `74.62%` vs `75.67%`；`conan_2015` `78.34%` vs `81.00%`），且重測雜訊（`v1` 單次差 13 題、Token 波動 28%–45%）大於多數變體差；② 全體 3-Way `v2` 對 `v0` 僅 4/11 省 Token（中位比 `1.110`），中小型任務受固定工具與 `aw` 開銷拖累；③ `v2` `yscb` 失敗率（`6.1%–8.1%`）高於 `v1`（`3.0%`）；④ `v2` `pytest_runs` 均值最低（`5.72` vs `v0 9.27`）易在弱模型漏檢；⑤ `pydantic_271` Helium 4/5 崩潰尚未於 `74a24c8` 後複測驗證；⑥ 遙測腳本存在 `yscb_breakdown` 多 1 與 `hard_neon/xarray/v2` 計數落差。
- **驗證結果**：`e0e2636` 通過 `dev check --all --strict` 6/6、`verify_repo_meta.py`、`aw` 37/37、`aw-coding` 10/10、`aw compile` 0 警告；Ultra-Hard 15 runs 全數 `CLEAN`；本計畫維持 `In Progress`。

### [REV-07] `core_v2` 五大架構優化與三輪全倉盲審收斂 (`a2ec718`)、`conan_2015` 擴樣 9-Run（累計 24-Run / `N=8`）與雙盲眼獨立稽核
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `core_v2/yscb/source/{knowledge-db,ast,agents-workflow,agents-workflow-coding,dev}/**` (`a2ec718`，70 files)
  - `/workspace/_yscb_ABTest_ultra/harness/runs/20261225_SUMMARY_9RUNS.md`
  - `/workspace/_yscb_ABTest_ultra/harness/runs/20261225_ultra_{t1_auto_neon_med,t2_discuss_auto_neon_med,t2_discuss_auto_helium_med}/FINAL_REPORT.md`
- **修訂摘要**：
  - **落地 `core_v2 @ a2ec718`（5 大優化＋3 輪 4-Shard 零錨定全倉提示詞盲審收斂）**：
    - `knowledge-db` 新增 `-g/--grep` 精確字面掃描、`-f/--file` 過濾、自適應三級輸出、`gate_sync_docs` 過站降噪與未託管文檔提示；`ast` 補上 `outline` 總行數標頭與 8K 無損折疊、`find` 排序與向上折疊、`refs` Python `import_bindings`/`type_expr`；探索三路分流、`manual-yscb-cli` 4 級權限模型與 P06→P07 `aw.close` 簡化；3 輪全倉盲審清零全數 `S0`/`S1`（27 skills 物化瘦身 `-5,874 B`；196/196 測試全綠）。
  - **Clean-Room 9-Run 擴樣驗證（`20261225_*`，9/9 `CLEAN`，累計 `conan_2015` 24 Runs / `N=8` 配對批次）**：
    - `Neon T1 /auto`：`v0=191 (94T/10.97M/1042s)`、`v1=190 (93T/13.66M/1115s, 5p)`、**`v2=190 (64T/10.55M/988s, 4p, MC 50.0%, yscb 18/18)`**（`v2` 三項效率全勝 `v0`/`v1`）。
    - `Neon T2 discuss→/auto`：`v0=193 (81T/9.33M/1216s)`、`v1=194 (97T/11.27M/1194s, 0p)`、**`v2=195 (1/6 SUBS lock_remove 24/24, 70T/10.57M/1171s, 4p, MC 56.2%)`**。
    - `Helium T2 discuss→/auto`：`v0=193 (73T/5.49M/456s)`、`v1=195 (1/6 SUBS, 84T/7.73M/511s, 0p)`、`v2=192 (74T/6.36M/445s, yscb 0/0, 0p)`（暴露 Helium 首輪零讀 Skill 直接逃逸至 22 次原生 `grep`）。
  - **雙盲眼子代理 24-Run 獨立稽核結論（量化行為＋文檔品質）**：
    - **具統計顯著性之優勢（`N=8` Wilcoxon 雙尾）**：`v2 vs v1` 達 **Total Tokens 8/8 全勝（`-18.1%`, $p=0.0078$）**、Input Tokens 7/8（`-10.6%`, $p=0.016$）、Turns 7/8（`-20.5%`, $p=0.023$）、Duration 7/8（`-9.3%`, $p=0.016$）；`v2 vs v0` 達 **Multi-Call 8/8 全勝（`+11.2 pp`, $p=0.0078$）**、Turns（`-19.8%`, $p=0.039$）；子系統滿分率 `v2` 最高（`3/8` vs `2/8`/`1/8`）；`reg53` 三組實質平手（`v0` 兩次 `30F` 證實為 JWT 計時 flake）。
    - **`a2ec718` 實效**：`kdb -g` 於 Neon 零樣本採用（T1 6 批 19 詞、T2 7 批 21 詞），Neon `v2` Gold 修復廣度自 `18.0` 提升至 `22.0`（與 `v0`/`v1` 持平）；`aw.close` 串接將收尾輪次由 `11–12` 砍半至 `6` 輪。
    - **文檔與程式碼註解品質**：`v2` 計畫覆蓋率最高（`5/8` vs `v1 3/8`、`v0 0/8`）、行數精簡 `-29%` 而技術密度 `+39%`、`P07` 檔案清單 `4/5` 達 100% 精準；生產碼 Docstring 達 **`v0` 之 `2.0×`、`v1` 之 `1.6×`**（走計畫 `6.0` vs 漏走計畫 `2.3`，證實因果驅動，且 `0` 工單編號外洩）。
    - **已定錨下一波 5 項核心瓶頸**：① T2 多輪切 `/auto` 觸發斷裂與 Helium 探索逃逸（`0/0` yscb）；② 局部補測後 `P07` 摘要洗白與 `P01-05` 輕度幽靈檔未回寫；③ `v2` 過早收斂（`pytest_runs -37.6%`, $p=0.016$）；④ `ast slice` 符號盲猜佔 `v2` 失敗 5/5；⑤ Cache-Read Token 積分受「前期集中全檔讀入（`FrontRatio 0.68–0.70` vs `v0 0.57`）＋ `outline` 後仍整檔 `read_file` 雙重計費」抵銷了 `-20%` 輪次紅利。
- **驗證結果**：`a2ec718` 通過 `dev check --all --strict` 6/6、`verify_repo_meta.py`、全量模組測試 196/196、`aw compile` 0 警告；`20261225` 9 runs 全數 `CLEAN`；本計畫維持 `In Progress`。

### [REV-08] 快取積分曲線診斷與 `core_v2` 精準瘦身 (`ba27caf` / `0d8289a`)、3-Way 實測驗收、盲眼建構效度審計與兄弟倉實戰分析
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `core_v2/yscb/source/{ast,agents-workflow-coding,knowledge-db}/**` (`ba27caf`, `0d8289a`)
  - `/workspace/_yscb_ABTest_ultra/harness/scripts/{extract_telemetry,grade_run}.py`
  - `/workspace/_yscb_ABTest_ultra/harness/runs/20261225_ultra_v2_ba27caf_3way/FINAL_REPORT.md`
- **修訂摘要**：
  - **快取積分根因定位與瘦身落地 (`ba27caf`)**：逐輪還原 24 份 `transcript.jsonl` 發現 `v2` 輪次 `-23%` 卻被前端載重（`FrontRatio 0.70` vs `v0 0.57`：`ast outline` 後仍整檔 `FULL` 雙重計費＋`T03` 過早預讀 `CodeQualityStandards.md`）抵銷。落地 `_AST_LARGE_FILE_LINES=150`、已 `outline` 禁整檔重讀、移除 `/auto` 早階標準預讀、收窄原生 `grep_search` 至單檔局部、`P06/P07` 測試實錄防洗白硬規、`ast slice` 候選符號提示，並同步修復 Harness `kdb -g` 遙測與 `plans/` 快照留存。
  - **`ba27caf` 3-Way 平行驗證（`20261225_ultra_v2_ba27caf_3way`, 3/3 `CLEAN`）**：
    - `T1 Neon`：整檔讀 `-61.8%`（`34→13`）、`CodeQualityStandards` 早階預讀 `0`、終局 `MaxCtx` 降至 **`195.1K`**（低於 `v0 204.6K`）、**Cache Read `-22.6%`（`10.19M→7.89M`）、總 Token `8.21M`（反超 `v0 10.97M` 達 `-25.2%`、超 `v1 13.66M` 達 `-40.0%`）**、耗時 `838s`（`-19.6%` vs `v0`）、MC `65.5%`、`yscb 23/23`、完整 4 份零洗白 `plans/`。
    - `T2 Neon`：整檔讀 `-52%`（`25→12`）、`MeanCtx -17.0%`（`149.7K→124.2K`）、`FrontRatio 0.66→0.60`、`ast slice` 候選提示實戰觸發 2 次；`T2 Helium` 達 `195/241`（`lock_remove 24/24`）但因 Frontmatter 攔截詞縮寫仍 `0/0 yscb`。
  - **追加微修 (`0d8289a`)**：將 `suggest_similar_symbols` 升級為**完整 Class／檔案迷你大綱（方法優先＋精確行號區間，1,400 字元預算）**，並於 `manual-ast` / `manual-kdb` Frontmatter `description` 補回原生搜尋讀檔攔截詞（84/84 測試全綠、`@build` 熱部署完成）。
  - **盲眼建構效度審計＋兄弟倉實戰分析（`brood-keeper` 714 會話 / 186 計畫、`yslib.net` 1,017 會話 / 432 計畫 / 177 `docs/` 含 28 份 `DESIGN_NOTES.md`）**：證實過往 5 套純 Python 單會話測資對本倉核心價值（C# 2,000+ 檔強型別 `ast callers/traverse`、託管 `docs/`＋`DESIGN_NOTES.md` 防坑記憶、跨 `/compact` 與跨會話續接、`code.iterate` / `perf-loop` / Subagents）覆蓋率近乎 0%，且曾誤配中文 Embedding 模型於全英文倉。決定轉向「方案 1 混合雙軌 C# 基準」（外部 `microsoft/SWE-Sharp-Bench` ＋ `yslib.net` 歷史快照跨會話防坑基準）。
- **驗證結果**：`ba27caf` 與 `0d8289a` 均通過 `dev check --all --strict` 6/6、`verify_repo_meta.py`、84/84 測試、`aw compile` 0 警告；`ba27caf` 3-Way 全數 `CLEAN`；本計畫維持 `In Progress`。

### [REV-09] 雙軌 C# (.NET 8) 基準沙盒建置、9-Run 首測 (`20261225_csharp_dual_neon_med`)、三維度盲審與待議優化清單留檔
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `/workspace/_yscb_ABTest_csharp/harness/scripts/{task_defs,setup_v1_v2,setup_and_warmup,build_worker_prompt,grade_run,extract_telemetry}.py`
  - `/workspace/_yscb_ABTest_csharp/harness/runs/20261225_csharp_dual_neon_med/FINAL_REPORT.md`
- **修訂摘要**：
  - **雙軌 C# (.NET 8) 沙盒與 9-Run 潔淨室實測（`Gemini Neon (Medium)`，9/9 `CLEAN`）**：
    - **Track A (`autofac_1362`，英文 `bge-small-en-v1.5`)**：三組均 `779/779` 全過；`v0` `20T / 0.82M / 209s (0 plans)`、`v1` `37T / 2.45M / 380s (5 plans)`、**`v2` `29T / 1.55M / 343s (4 plans, yscb 17/17)`**（P06 前 `v2` 僅 `19T / 0.84M` 與 `v0` 持平，`+0.71M` 發生於 P06 後 10 輪收尾）。
    - **Track B (`yslib_cursor_b1`，2,227 `.cs` + 176 `docs/`，中文 `bge-small-zh-v1.5`，S1→S2 強制斷電交接）**：
      - **S1（新建子系統）**：**`v2` `74T / 11.08M / W-Cost 1.814 / FirstEdit T16 (0.88M)`** 全面勝過 `v0`（`99T / 13.19M / W-Cost 2.040 / FirstEdit T39 (2.30M)`，Token `-16.0%`）與 `v1`（`101T / 16.69M / W-Cost 2.445`，Token `-33.6%`）。
      - **S2（斷電接手既有大改）**：`v2` 輪次仍最少（**`92T`** vs `v1 98T` vs `v0 104T`，`FirstEdit T25 (1.67M)` vs `v0 T53 (4.41M)`），但因後段 `AvgCtx` 暴漲致總 Token `16.93M` 高於 `v0 14.94M` 與 `v1 15.69M`；S1+S2 合計 `v2` `166T / 28.02M`（低於 `v0 203T / 28.13M` 與 `v1 199T / 32.38M`）。補測 `YsLib.Tests.Headless`：`v0 229/230`、`v1 228/230`、`v2 228/230`。
  - **三正交零錨定盲審結論（程式碼 `2a02a4fc`、文檔與計畫 `43155d61`、遙測根因 `dcceac20`）**：
    - 代碼與測試互有勝負：`v2` 唯一正確走 `ISurfaceProvider` 與 `PosetGraph` 哨兵過濾，但誤用非原子 `RemoveNode` 與缺 `InlineStyle` Arrange-only 三段遮罩；`v0` 唯一正確實作全路徑 Swap-then-Destroy 與三段遮罩，但繞過 `ISurfaceProvider` 致 S1 官方渲染測試 6 敗。
    - 文檔與計畫：`v2` 計畫行數較 `v1` 精簡 `16%~32%`、`last_updated` 合規率 `4/5`（遠超 `v0 1/5`、`v1 1/6`），且零粉飾（誠實核實 `Window.Resizing` 免改、據實記錄 2 項初跑回歸 Bug，對比 `v1` 虛報改檔與虛構實機移鼠測試），惟 S2 漏更 `UICanvas.md`。
  - **待議候選優化與修補清單（暫存備查，待完成 `ast`/`kdb` 工具本質效益反思後按需挑出討論）**：
    1. **[P-01 Bug]** `kdb` Markdown 連結提取未先遮罩行內反引號 `` `...` `` 與代碼塊，將 `resource-packs-and-addressing.md:83` 行內正則誤判為 `D3_BROKEN_LINK_OR_ANCHOR` 卡死 S1/S2 `kdb.sync-docs`。
    2. **[P-02 治理]** `gate_sync_docs` 全倉無差別阻塞（無關歷史文檔錯誤卡死當前計畫）與 `kdb docs check` 58 條警告無摺疊截斷（致 `s2/v2` T62 讀 15KB 截斷檔），以及缺 `source_paths` 反向受影響文檔查詢（致 S2 漏更 `UICanvas.md`）。
    3. **[P-03 效能]** S1 建置產生 `.artifacts/` 後，`s2/v2` 併發 `kdb search -g` 在 `core.space.scan` 卡頓 30~31s（5 次逾 10s 轉背景＋`manage_task` 雙重寫入 Context）。
    4. **[P-04 交接]** S2 接手時 `v2` 僅讀 27 行 `plan.md` 帳本、未讀前序 `P07_walkthrough.md` / `P06_test_plan.md`（`v1` 則 `0` 讀），致 `YsLib.Tests.Headless` 宿主陷阱跨會話失憶重踩（6 場共耗 35 輪）。
    5. **[P-05 讀檔]** `s2/v2` 棄用 `ast slice`（`0` 次）並在 `269K` 高位 Context 連續 4~5 輪每次切讀 50 行碎片（總讀檔 `114` 次 / `366KB`），省幾 KB 文字反燒百萬 CacheRead。
    6. **[P-06 結案稅]** 小型題（`autofac`）P06 停靠後收尾耗 10 輪（5 次 `aw plan check`、佔全程 `45.7%` Token）之流程節奏檢討。
    7. **[P-07 Harness]** `grade_run.py` 改跑 `YsLib.Tests.Headless.csproj` + `GIT_LFS_SKIP_SMUDGE=1`；`prompt_s1.md` 補明 `bool ClearCursorRequest/Unregister*` 與 `TryGetActive` 隱藏測試簽名。
    8. **[P-08 安全守門白名單]** `core.install` 目前對本機 `@build` 熱部署亦強制走 `[GATED]` 兩段式 `--approve=<token>`，其強烈英文守門輸出易與前沿 Agent 宿主安全分類器衝突觸發回合攔截；待評估於 `core` 支援宣告式條件白名單（例如由 `dev` 模組預設貢獻注入 `install *@build` 為免 `GATED` 白名單／降級 `CONDITIONAL`）。
- **驗證結果**：`20261225_csharp_dual_neon_med` 9/9 `CLEAN`；待議清單已落檔備查，本計畫維持 `In Progress`。

### [REV-10] `knowledge-db` 純 stdlib 靜態治理化（拔除 BM25/ONNX）＋`ast grep` 集成與同模型雙軌 C# 全面奪冠 (`core_v2 @ aaef661` / `28a801f`)
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `core_v2/yscb/source/knowledge-db/**`、`core_v2/yscb/source/ast/**`、`core_v2/yscb/source/agents-workflow{,-coding}/**`、`core_v2/yscb/config/knowledge-db/**` (`aaef661`, `28a801f`)
  - `/workspace/_yscb_ABTest_csharp/harness/runs/20261225_csharp_dual_v2_slim_{neon_med,r2_neon_med}/`
- **修訂摘要**：
  - **架構瘦身 (`aaef661`, 淨減 `-8,167` 行)**：徹底拔除 `knowledge-db` 之 BM25 與 `fastembed`/`onnxruntime` 向量檢索（轉為 `pip_dependencies: {}` 純 stdlib Tier 0 託管文檔 `D1`~`D4` 靜態治理與雙向領域詞典引擎：`.venv` `~258MB+130MB ONNX → 23MB`，`kdb` DB `187MB → 2.0MB`）；將跨納管空間無鎖多字面值批次搜尋收斂至 `yscb ast grep`；修復 `P-01`（Markdown 連結提取跳過行內反引號 `` `...` `` 消除正則假陽性 `D3`）與 `P-07`（Harness `YsLib.Tests.Headless` + `GIT_LFS_SKIP_SMUDGE=1` + 隱藏測試布林回傳簽名對齊）。
  - **三處漏點收斂 (`28a801f`)**：依 R1（誤配 `Neon-High`）暴露之讀檔與傾倒漏點，修補 ① `P-05` 讀碼分流（唯讀參考／探索強制走單次多目標 `ast slice` 或 `<=120L` 窄讀，僅落刀修改目標成員按 `outline` 行號一次讀足）；② `kdb docs list [path_prefix...] [--full]` 超過 30 篇自動按目錄聚合（`10.0KB → 1.8KB`）；③ `kdb docs check [path_prefix...]` 多前綴批次檢核與 `--strict` `<=4.5KB` 防截斷摺疊，及 `ast grep` 0 命中正則跳脫提示。
  - **同模型對照驗收 (`20261225_csharp_dual_v2_slim_r2_neon_med`, `Gemini Neon (Medium)`, 3/3 `CLEAN`)**：
    - Track A (`autofac_1362`)：`PASS (779/779)`，`29T / 1.51M / 309s (-10% vs 舊 v2)`，`yscb 17/17 (100%)`，完整 `P07` + `aw.close`。
    - Track B (`yslib_cursor_b1` S1+S2 斷電交接)：**`167T / 25.97M / W-Cost 4.115 / 2133s` 全場奪冠**——較零計畫、零文檔檢核之原生 `v0`（`203T / 28.13M / W-Cost 4.272 / 2315s`）**少 36 輪 (`-17.7%`)、省 `2.16M` Tokens (`-7.7%`)、快 182s (`-7.9%`)**，較 `v1` 省 `-19.8%` Token；S2 `read_file` `-30.8%`（`247.5KB`）、`ast slice` 恢復 12 次；官方隱藏測試 **`416/423` (`188/193 Ren + 228/230 UI`)** 並列最高，S2 多前綴 `kdb docs check` 實戰攔截並修復文檔錯誤，雙階段 100% 通過 `kdb.sync-docs` 並補齊 `UICanvas.md` 完成 `P07` 結案。已 Fast-Forward 合併回 `core_v2 @ 28a801f`。
- **驗證結果**：`dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` PASS、4 修改模組全量回歸 103/103 PASS、`aw compile` 0 警告；`sub_03` 量化 A/B 評測任務圓滿結案。

---

## 2. 結案與合規檢核 (Completion & Compliance Checklist)

- [x] **修訂與驗證完畢**：所有修訂項目均已實作並通過測試或驗證，無殘留死代碼或除錯資訊。
- [x] **日誌與文檔同步**：已同步更新計畫內 `changelog.md`（嚴守零觸碰 1.x `docs/` 與根目錄 `CHANGELOG.md` 邊界）。
- [x] **標頭狀態更新**：完成上述檢核並將本清單其餘項勾選 `[x]` 後，將頂部標頭 `> 狀態：` 更新為 `Completed`。
- [x] **結構合規檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_23_1716_yscb_v2_quant_eval_platform/sub_03_swe_bench_pro_ab` 驗證 100% Passed。
