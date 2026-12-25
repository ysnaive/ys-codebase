# 不變性效能優化閉環契約書 (Performance Loop Charter)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：`python3 yscb.py aw plan check` 將嚴格核驗 ① §1 三項專案前置自檢全部實機確認勾選 `- [x]` ② §3 至少勾選一項停止條件 `- [x]` ③ §4 獲開發者確認後勾選單一二元裁決（`[授權啟動]` 或 `[自檢未過／中止]`）。

---

## 1. 專案前置自檢 (Pre-Flight Readiness Audit)

- [x] **測試防護網完備**：於基準 `core_v2@105696b9` 實機驗證 `python3 -O -B yscb.py dev check --all --strict --cold` **7/7 PASS**（6 模組 + `workspace-launcher`，0 fail / 0 warn）與 `kdb docs check --strict` **25/25 PASS**；於 `/tmp/yscb_perf_bench_ws` 原生 Linux `tmpfs`（零 `virtiofs` `os.symlink`/`SIGBUS` 干擾）跑完 6 模組全量 Logical 測試（不含 `--all-scopes`）：`dev` **73/73**、`ast` **42/42**、`knowledge-db` **11/11**、`agents-workflow` **26/26**、`agents-workflow-coding` **4/4**、`core` **95/96**（合計 **251/252 PASS**；唯一失敗為既有 PEP 562 延遲匯出測試順序問題 `core/tests/test_surface_sdk.py:831`，已列入 Wave 1 BUG 候選核驗）。
- [x] **可重現效能分析與量測能力**：已建置 [poc/bench_suite.py](./poc/bench_suite.py) 並實機產出 [poc/preflight_baseline.json](./poc/preflight_baseline.json)（`/tmp` tmpfs 隔離鏡像、`python3 -O -B`、Warmup 1× + N=5 中位數/IQR + `--profile`/`--profile-mem`），10 大場景全綠：`01_launcher_help_cold` **696.52ms**、`02_core_status_cold` **1245.00ms**、`03_dev_check_all_cold` **11609.54ms**、`04_ast_cold_index` **4858.42ms**、`05_daemon_warm_list` **698.96ms**、`06_ast_grep_multi_warm` **1676.08ms**、`07_ast_refs_warm` **744.79ms**、`08_ast_impact_warm` **699.92ms**、`09_kdb_docs_check_warm` **1272.50ms**、`10_aw_compile_warm` **673.78ms**。
- [x] **Git 隔離與乾淨工作樹**：基準分支 `core_v2`（`105696b9`），`git status --short` 除本機既定未提交之 `.vscode/settings.json` 與本 `sub_04` 計畫檔外零生產碼髒檔；獲授權後自 `core_v2` 切出獨立實驗分支 **`perf/sub04-v2-full-audit`**，全程採路徑限定 `git add` / `git checkout -- yscb/ yscb.py` 確保 `.vscode/settings.json` 零污染且每筆實驗可原子 `REVERT`。

---

## 2. 優化範圍與雙出口不變性紅線 (Scope & Invariant Boundaries)

- **In-Scope（2.0 全倉擴大閉環）**：`yscb.py`、`scripts/bootstrap_cabin.py` 與 `yscb/source/{core,dev,ast,knowledge-db,agents-workflow,agents-workflow-coding}/`，涵蓋三軸：
  1. **效能優化**：消除熱點瓶頸、降低延遲與記憶體配置。
  2. **BUG 修復**：凡能自 `docs/` 2.0 設計規格與程式碼實證確認預期行為之缺陷，均直接納入修復範圍（已知預檢線索：`test_surface_sdk.py:831`、`aw plan new --parent` 於 `aw.close` 後追加 `sub_XX`、`project/module_source` 未收錄 `yscb/source/core/` 原因排查）。
  3. **程式碼潔淨度**：清除 copy-paste 重複邏輯、死代碼、無意義薄轉發與違反專案最高原則之實作（嚴守 `Honest-but-Buggy`，嚴禁反向增補過度防禦）。
- **測試斷言特則（開發者明示授權）**：**允許新增或放嚴測試斷言，且審查斷言時須順帶檢查既有斷言是否過於寬鬆**；**嚴禁放寬、註解或刪除任何既有有效斷言**。
- **測試節奏紅線（禁中途 `--all-scopes`）**：
  - 單 Wave 修復中（Step 4）：**禁止 `--all-scopes`**，僅跑靶向測試、受影響模組 Logical 測試與 `dev check --all --strict`。
  - 兩 Wave 之間（Step 5）：於 `/tmp` tmpfs 跑一次全 6 模組 Logical 測試（~3 分鐘）。
  - 最終總收尾（`code.perf-review`）：全閉環**僅於最終結案前執行 1 次 `--all-scopes`** 全量回歸。
- **Out-of-Scope & 雙出口紅線**：
  - 禁止更動 Public API 簽名／外部破壞性契約、不動 `.vscode/settings.json`、不觸碰 `main` / `legacy/1.x`、不 `git push`。
  - **Exit A**：符合規格與契約之效能／BUG／潔淨度修復，逐項原子 Commit 記錄於 `experiment_log.md`。
  - **Exit B**：規格模糊、需改 Public API 或超出不變性邊界之發現，零改碼登記至 `deferred_audit.md`。
- **多 Wave 執行協議（全程獨立盲眼子代理，不使用 Swarm）**：
  - **Step 1**：執行 `bench_suite.py` 建立本 Wave 效能基線與 `--profile` 熱點剖析。
  - **Step 2**：平行派發 **3 路獨立唯讀盲眼子代理**（`invoke_subagent(typeName="research")`），分別審計「效能」「BUG」「程式碼潔淨度」，僅投餵本 Wave 基線、`docs/` 規格與已確認／已登記待審計清單避免重複。
  - **Step 3**：彙整三路回報，交由 **1 路獨立唯讀盲眼子代理** 執行假陽性審批與去重定級。
  - **Step 4**：對通過審批之真實項目逐項最終核實與原子修復（`KEEP` 1 Commit / `REVERT` 還原並留紀錄）。
  - **Step 5**：執行修復後 `bench_suite.py`（兼作下一 Wave 基線）＋ 全 6 模組 Logical 測試回歸。
  - **Step 6**：檢核停機條件，決定開啟下一 Wave 或進入 `code.perf-review`（1 次最終 `--all-scopes`）。

---

## 3. 停止條件與 KEEP/REVERT 保留門檻 (Stop Conditions & Keep Thresholds)

- [x] **時間上限**：14 小時（自授權啟動 `code.perf-run` 起算）
- [ ] **輪次上限**：不啟用
- [x] **連續收斂停機**：連續 2 個 Wave 無任何有效 KEEP（或三路盲審經假陽性審批後剩餘 0 項真實可修問題）即停機
- [ ] **目標達標停機**：不啟用

- **KEEP / REVERT 保留門檻**：
  - **效能項**：核心目標中位數淨加速 ≥ 5%（且超出基線 IQR 雜訊帶）或峰值記憶體顯著下降，且他項無顯著退步、回歸 100% 通過；否則 `REVERT`。
  - **BUG 修復項**：具 `docs/` 規格實證與可重現故障證據，修畢測試全綠（允許新增／放嚴斷言）且效能不倒退即 `KEEP`。
  - **程式碼潔淨度項**：行為 100% 等價、零 Public API 破壞、`dev check --all --strict` 7/7 PASS、測試全綠且效能不倒退即 `KEEP`。
- **量測建置與剖析參數**：`/tmp/yscb_perf_bench_ws`（Linux `tmpfs`）、`python3 -O -B`、Warmup 1× + N=5（冷索引 3×）中位數與 IQR、`--profile --profile-mem` 剖析樹。

---

## 4. 開發者啟動簽核 (Developer Launch Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 自檢實證與契約給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [x] `[授權啟動]`：確認 §1 三項前置自檢全過與 §2~§3 契約無誤，授權切出隔離分支 `perf/sub04-v2-full-audit` 啟動 `code.perf-run` 多 Wave 閉環。
- [ ] `[自檢未過／中止]`：前置自檢未通過或開發者決定中止，不進入效能閉環實驗。
