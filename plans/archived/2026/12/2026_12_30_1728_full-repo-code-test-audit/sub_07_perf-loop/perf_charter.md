# 不變性效能優化閉環契約書 (Performance Loop Charter)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 專案前置自檢 (Pre-Flight Readiness Audit)

- [x] **測試防護網完備**：全倉 10 目標 `python yscb.py dev check --all --strict` 10/10 PASS（374 檔、0 fails/0 warns）、`python yscb.py doctor` `[OK]`（Core + 7/7 模組）、9 模組 `dev test -j 2` 於 `sub_01`–`sub_06` 合計 **524/524 100% 通過**（`core` 201、`dev` 84、`ast` 61、`kdb` 25、`aw` 63、`awc` 12、`gcp` 15、`gdws` 36、`vscode` 27）。
- [x] **可重現效能分析與量測能力**：已建置可重用基準腳本 `scratch/perf_bench.py`（1 次預熱 + 5 次正式量測取中位數，記錄 wall median / min–max / `--profile` span 樹與 `item_count`），涵蓋 B1–B7（`cli_cold_status` 470.23ms、`cli_warm_status` 497.70ms、`ast_grep_warm` 281.35ms / 703 檔、`ast_outline_warm` 168.44ms、`kdb_docs_check` 210.62ms / 48 篇、`aw_compile` 155.23ms / 109 產物、`dev_check_all` 573.46ms / 374 檔、`doctor_cold` 1557.57ms / 7 模組）。
- [x] **Git 隔離與乾淨工作樹**：已切出獨立實驗分支 `refactor/full-repo-audit-20261230`，基準 Commit `74845c7e`，`git status --short` 確認 100% 乾淨，每輪皆可獨立原子 `KEEP` Commit 或乾淨 `REVERT`。

---

## 2. 優化範圍、策略選項與雙出口不變性紅線 (Scope, Strategy & Invariant Boundaries)

- **In-Scope（允許優化標的）**：全倉 9 大第一方模組（`yscb/source/{core,dev,ast,knowledge-db,agents-workflow,agents-workflow-coding,gcp-support,gdrive-workspace,vscode-support}/`）與根目錄啟動器 `yscb.py`；指標涵蓋 B1–B7 延遲／吞吐與 Phase 2 原始碼閱讀發現之合規 Bug／潔淨度／測試強化。
- **Out-of-Scope（排除區域）**：編譯產物（`.agents/skills/`、`yscb/.modules/`、`storage.local/agents-workflow/published/`）、第三方套件、Track B 正式發版（`dev bump`）與 `git push`。
- **探索策略**：兩階段動態切換——**Phase 1：`profiling-hotspot`**（依 `--profile` 實測熱點與黑盒 span 單項攻堅）；當 `profiling-hotspot` 顯著收斂後，**Phase 2 切換至原始碼深度閱讀（`module-deep-audit` / `repo-wave-audit`）**，以 `/code-audit`（`D1–D5`/`S1–S6`）與 `/test-audit`（`T-01`–`T-06`）標準為標竿排查深層 Bug 與潔淨度。
- **探路工具模式（防探索閉路）**：`hybrid-cross-check`（常規快搜＋審計 `ast`/`kdb` 或 Phase 2 原始碼閱讀時採直接檔案裸讀防自指閉路）。
- **審計維度**：**效能優化（必選）＋ Zero-overhead Profiling 埋點完善 ＋ Phase 2 BUG 修復／程式碼潔淨度／測試強化**。
- **執行架構**：`single-loop` 搭配 `/swarm`（**嚴守一次一項目循序實驗**：每輪僅針對單一項目由專責 worker 落地＋獨立唯讀 `perf-verifier` 反方驗真與回歸／基準檢核，絕不同時多點修改互擾）。
- **測試異動口徑**：`tests-strengthen-only`（Phase 1 盡量零改動既有測試；Phase 2 及新增邊界僅允許新增測試或放嚴斷言，**嚴禁放寬或刪除任何既有有效斷言**）。
- **長任務暫態目標錨定（選配）**：不啟用（Off；由 `plans/` 帳本與 `experiment_log.md` 單源追蹤，避免污染 `AGENTS.md`）。
- **三不變底線**：外部業務行為不變、Public API 簽名與契約不變、既有有效測試斷言零放寬。
- **Exit A（合規內部等價優化與零開銷埋點）**：內部演算法／延遲匯入／快取／批次化、零開銷 Profiling Scope、不變契約下之深層 Bug 修復與潔淨度／測試強化。
- **Exit B（觸及不變性立即分流）**：任何需更動語意契約、Public API 或放寬既有測試之候選項，零改碼轉記 `deferred_audit.md`。

---

## 3. 停止條件與 KEEP/REVERT 保留門檻 (Stop Conditions & Keep Thresholds)

- [x] **時間上限**：**10 小時**（閉環起點 `2026-12-30T21:16Z`，上限 `2026-12-31T07:16Z`；不預留收尾時間，達條件後即啟動 `code.perf-review`）。
- [ ] **輪次上限**：不啟用（開發者明確授權無波數上限）。
- [x] **連續收斂停機**：**連續 2 輪無 `KEEP`**（含 `REVERT` 或獨立反方複審後無有效 Exit A 項目；Phase 1 `profiling-hotspot` 顯著收斂時先切換至 Phase 2 原始碼閱讀，於全維度連 2 輪無 `KEEP` 即停機）。
- [ ] **目標達標停機**：不啟用（持續壓榨至收斂或達時間上限）。

- **KEEP / REVERT 保留門檻**：
  - **Phase 1 效能類**：目標基準中位數實測加速 **>= 5%**（且無其他基準顯著退化）、`dev check --all --strict` 10/10 PASS、受影響模組 `dev test -j 2` 100% PASS（動及 `core` 底座須加跑靶向 E2E）。
  - **Phase 1 Profiling 埋點類**：解除實測高耗時黑盒（> 40ms）、非剖析路徑零退化、100% 回歸通過。
  - **Phase 2 Bug／潔淨度／測試類**：通過獨立反方驗真確屬真實缺陷／`D1–D5`／`T-01`–`T-06` 實質改善（零湊指標、零過設）、零效能退化、100% 回歸通過且既有斷言零放寬。
- **量測建置與剖析參數**：`scratch/perf_bench.py`（Track A `@build` 熱部署後執行，1 次預熱 + 5 次正式量測取中位數，併記 `item_count`）。

---

## 4. 開發者啟動簽核 (Developer Launch Sign-Off)

- [x] `[授權啟動]`：確認 §1 三項前置自檢全過與 §2~§3 策略契約無誤，依 2026-12-30 開發者於母計畫 [batch_blueprint.md](../batch_blueprint.md) 與對話中明確授權，啟動 `code.perf-run` 一次一項目閉環實驗。
- [ ] `[自檢未過／中止]`：前置自檢未通過或開發者決定中止，不進入效能閉環實驗。
