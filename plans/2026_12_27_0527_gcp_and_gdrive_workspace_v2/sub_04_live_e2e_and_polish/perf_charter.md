# 不變性效能優化閉環契約書 (Performance Loop Charter)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：`python yscb.py aw plan check` 將嚴格核驗 ① §1 三項專案前置自檢項目全部實機確認勾選 `- [x]` ② §3 至少勾選一項停止條件 `- [x]` ③ §4 獲開發者確認後勾選單一二元裁決（`[授權啟動]` 或 `[自檢未過／中止]`）。

---

## 1. 專案前置自檢 (Pre-Flight Readiness Audit)

- [x] **測試防護網完備**：實機執行 `python yscb.py dev check gdrive-workspace --strict` 通過（18 files, 0 fails, 0 warns），且 `python yscb.py dev test gdrive-workspace --all-scopes -j 2` 通過 **16 / 16**（0 failed, 0 skipped, `-W error::ResourceWarning` 零洩漏, 4.70s），完整覆蓋 5-Rule 狀態機、並發帳本、Model B+、Sparse Overlay、零預設 `/gdws_sync` 與 `module.source://` 唯讀保護。
- [x] **可重現效能分析與量測能力**：實機採集 `--profile` 基線並確認雙軌量測可用：① 實機工作區（`item_count=611`）：`gdrive-workspace status --profile` 總耗時 `192.18ms`（Task `106.12ms` / 黑盒 Self `85.26ms` = 80.3%）、`gdrive-workspace sync --dry-run --profile` 總耗時 `60,738ms`（Task `60,655ms` / 黑盒 Self `60,392.72ms` = 99.6%），單路徑 `sync <path>` 同樣耗時 ~60s；② 零網路抖動合成基準：於 `FakeDriveClient` 模擬 80 資料夾 / 611 檔樹進行 1 次預熱 + 5 輪中位數（P50）量測並記錄 `item_count` 吞吐量與 `network_calls` 計數。
- [x] **Git 隔離與乾淨工作樹**：已將 `TODO-42` 與 `[REV-04]` 單獨提交至基準分支 `core_v2`（commit `bf7c583b`），並切出隔離實驗分支 `perf/gdrive-workspace-loop`；依開發者指示僅保留 `.vscode/settings.json` 本機 IDE 設定未暫存（任何實驗 `REVERT` 皆精準還原模組目錄，嚴禁觸碰 `.vscode/settings.json`）。

---

## 2. 優化範圍、策略選項與雙出口不變性紅線 (Scope, Strategy & Invariant Boundaries)

- **In-Scope（允許優化標的）**：`yscb/source/gdrive-workspace/` 全模組（`gdrive_workspace/*.py`、`module_entry.py`、`sdk.py` 及授權補強之 `tests/*.py`）。Wave 1 優先納入：① 單路徑 `sync <path>` 遠端掃描剪枝、② 大批量同步 `ctx.report_progress` 細粒度進度回報、③ 關閉態零開銷 `_prof.py` 剖析埋點；Wave 2–3 依實機 `--profile` 熱點（含 `status` 85ms 與全倉遠端 60s 掃描）與多軸審計深度收斂。
- **Out-of-Scope（排除區域）**：`yscb/source/{core,dev,ast,knowledge-db,agents-workflow,agents-workflow-coding,vscode-support,gcp-support}/`、`yscb/config/`、`yscb/config.local/` 與 `.vscode/settings.json`；任何跨模組 Public API 簽名或 CLI 契約變更。
- **探索策略**：`module-deep-audit`（錨定 `gdrive-workspace` 單模組分波深度審計）
- **探路工具模式（防探索閉路）**：`no-ast-kdb`（禁用 `ast` 與 `kdb` CLI，由盲眼子代理直接裸讀全模組 18 支檔案與實機 `--profile` 證據防探索閉路）
- **審計維度**：**效能優化 ＋ Profiling 埋點完善 ＋ BUG 修復 ＋ 程式碼潔淨度**
- **執行架構**：`wave-subagent`（每波五拍：實機剖析 → 平行盲眼子代理探路 → 獨立盲眼反方假陽性複審 → 主代理落地與單測 → 波後遙測與 `@build` 實機驗證）
- **測試異動口徑**：`tests-strengthen-only`（授權新增回歸測試與強化斷言，嚴禁放寬或刪除既有有效斷言）
- **長任務暫態目標錨定（選配）**：不啟用（單模組上限 3 Waves，聚焦短中程收斂）
- **三不變底線**：外部業務行為不變、Public API 簽名與契約不變、既有有效測試斷言零放寬。
- **Exit A（合規內部等價優化與零開銷埋點）**：內部演算法、掃描剪枝、網路往返壓縮、快取與進度回報、真實 BUG／潔淨度修復，及針對實測黑盒補齊關閉態零開銷 Profiling Scope。
- **Exit B（觸及不變性立即分流）**：凡須更動底層業務語意、跨模組 Public API、新增外部組態契約或放寬既有測試者，**嚴禁修改代碼**，立即登記至 `deferred_audit.md` 後切往下一個熱點。

---

## 3. 停止條件與 KEEP/REVERT 保留門檻 (Stop Conditions & Keep Thresholds)

> 請至少勾選一項停止條件（可複選組合）；達任一已勾選條件即自動進入收官宣告。

- [ ] **時間上限**：不啟用
- [x] **輪次上限**：第一輪埋點化與實機體感優化（Wave 1：`_prof.py` 埋點＋單路徑剪枝＋`report_progress`）不計入上限 3 Waves；其後最多執行 **3 個優化審計 Waves（Wave 2 / Wave 3 / Wave 4）**，合計上限 **4 Waves**
- [x] **連續收斂停機**：於 Wave 2+ 任一優化審計 Wave 經盲眼探路與反方假陽性複審後 **無 P0 且無 P1（`P0 == 0` 且 `P1 == 0`）** 立即停機進入 `code.perf-review` 收官
- [ ] **目標達標停機**：不啟用

- **KEEP / REVERT 保留門檻**：
  1. 效能優化須於實機 `--profile` 或合成樹 5 輪 P50 基準展現可量化下降（或網路往返次數顯著下降），且非剖析模式零退化；
  2. Profiling 埋點須解除實機黑盒（`Self ms` 佔比顯著下降）且關閉態零開銷（單次 `ctx.profiler.enabled` 短路）；
  3. BUG／潔淨度修復須具實證根因並通過反方複審，並補齊回歸測試；
  4. 每輪必過 `dev check gdrive-workspace --strict`（0 fails/warns）與 `dev test gdrive-workspace --all-scopes -j 2`（100% PASS, 0 ResourceWarning），未過即精準回滾模組異動記 `REVERT`。
- **量測建置與剖析參數（選填）**：每波落地後以 `dev build gdrive-workspace && install gdrive-workspace@build --force` 熱部署並還原 `yscb.config.json` 時間戳，實機量測 `status --profile`、`sync <path> --dry-run --profile` 與 `sync --dry-run --profile`，輔以 1 預熱 + 5 輪中位數記憶體合成樹基準。

---

## 4. 開發者啟動簽核 (Developer Launch Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 自檢實證與策略契約給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [x] `[授權啟動]`：確認 §1 三項前置自檢全過與 §2~§3 策略契約無誤，授權切出隔離分支啟動 `code.perf-run` 效能閉環實驗。
- [ ] `[自檢未過／中止]`：前置自檢未通過或開發者決定中止，不進入效能閉環實驗。
