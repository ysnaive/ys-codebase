# 不變性效能優化閉環契約書 (Performance Loop Charter)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：`python yscb.py aw plan check` 將嚴格核驗 ① §1 三項專案前置自檢項目全部實機確認勾選 `- [x]` ② §3 至少勾選一項停止條件 `- [x]` ③ §4 獲開發者確認後勾選單一二元裁決（`[授權啟動]` 或 `[自檢未過／中止]`）。

---

## 1. 專案前置自檢 (Pre-Flight Readiness Audit)

- [x] **測試防護網完備**：
  - `python yscb.py dev check vscode-support --strict`：`[PASS] vscode-support (files=13, contract=ok, fails=0, warns=0)`
  - `python yscb.py dev check gdrive-workspace --strict`：`[PASS] gdrive-workspace (files=21, contract=ok, fails=0, warns=0)`
  - `python yscb.py dev test vscode-support -j 2`：**20/20 PASS**（5892.4ms，Logical + Contract，內建 `-W error::ResourceWarning`）
  - `python yscb.py dev test gdrive-workspace -j 2`：**28/28 PASS**（6347.7ms，Logical + Contract，內建 `-W error::ResourceWarning`）
  - `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm test`：**13/13 PASS**（1079.7ms，TypeScript 零錯誤，`assets/extension/dist/extension.js = 133,847 B < 200 KiB`）
- [x] **可重現效能分析與量測能力**：
  - Python 端支援 Core `--profile` / `--profile-mem` 階層剖析樹，實測可穩定輸出：`python yscb.py --profile vscode status --json`（Task 62.30ms，細分 `Vscode/{CoordsAndSettings,StubBridgeStatus,SchemasAndExtStatus}`）與 `python yscb.py --profile gdrive-workspace status --json`（Task 124.91ms，`opted_in_files=583`，細分 `Gdws/{ScanLocal,Status,GitProbe}`）。
  - 基準量測口徑：1 次暖機 + 7 次實測取中位數（P50）與 P95，同步記錄工作量（`opted_in_files`、`projected_schemas`、`synthesized_views` 或節點／事件數 `item_count`）；TS 端以 Node `performance.now()` 微基準腳本（1 warmup + 7 runs 中位數）＋ `dist/extension.js` 位元組大小量測。
- [x] **Git 隔離與乾淨工作樹**：
  - 當前基準分支：`core_v2`（HEAD `29f0c97b`）。
  - `git status --short` 僅含預存且刻意保留未暫存之 `.vscode/settings.json`（及新建計畫目錄 `plans/2026_12_27_1910_vscode_gdrive_perf_loop/`），無其他未提交變更。
  - 獲 `[授權啟動]` 後切出隔離實驗分支 `perf/vscode-gdrive-loop`（全程保留 `.vscode/settings.json` 不暫存、不提交、不還原）。

---

## 2. 優化範圍、策略選項與雙出口不變性紅線 (Scope, Strategy & Invariant Boundaries)

- **In-Scope（允許優化標的）**：
  - `yscb/source/vscode-support/`（Python 側 `vscode_support/*.py`、`module_entry.py`、`sdk.py` 及 TypeScript 側 `extension_src/src/*.ts`、`build.mjs`、編譯產物 `assets/extension/dist/extension.js` 與 `bundle_manifest.json`）
  - `yscb/source/gdrive-workspace/`（`gdrive_workspace/*.py`、`module_entry.py`、`sdk.py`，重點涵蓋新增之 `vscode_providers.py`、`vscode_dtos.py` 及核心同步／狀態熱路徑）
- **Out-of-Scope（排除區域）**：
  - `yscb/source/{core,dev,ast,knowledge-db,agents-workflow,agents-workflow-coding,gcp-support}/`（非目標模組，若發現相關缺陷或契約改善機會一律走 Exit B 寫入 `deferred_audit.md`）
  - 根目錄 `.vscode/settings.json`、`manifest.json` `version` 欄位、`yscb/.modules/` 與二層物化產物
- **探索策略**：`module-deep-audit`（聚焦 `vscode-support` 與 `gdrive-workspace` 雙模組深度審計，特別檢視 `sub_04` 新增之 Dashboard Webview、即時刷新、Git 變更監聽、Context Menu 及 GDrive VS Code Provider 路徑）
- **探路工具模式（防探索閉路）**：`no-ast-kdb`（禁用 `ast` 與 `kdb`，採目錄列舉＋原生讀檔／單檔搜尋裸讀，避免工具索引盲區並覆蓋 TypeScript 原始碼）
- **審計維度**：**效能優化（必選）＋ Profiling 埋點完善 ＋ BUG 修復 ＋ 程式碼潔淨度**
- **執行架構**：`wave-subagent`（五拍 Wave：剖析與基準 → 平行盲眼子代理分軸探路 → 獨立盲眼反方假陽性反詰 → 主代理合規落地與雙端驗證 → 波後遙測與收斂判定）
- **測試異動口徑**：`tests-strengthen-only`（允許新增防回歸／邊界測試或放嚴斷言，嚴禁放寬或刪除既有有效斷言；遵循 `standards-testing` 鐵律 1:1 歸戶，日常採預設軌道 `dev test <mod> -j 2`＋`npm test`，不無差別跑 `--all-scopes`）
- **長任務暫態目標錨定（選配）**：啟用（搭配 `/goal` 長跑，切出隔離分支 `perf/vscode-gdrive-loop` 後於 `AGENTS.md` 受託管標記 `<!-- === YSCB_AGENTS END === -->` 之後寫入 `<= 15` 行 `YSCB_TEMP_LOOP_GOAL` 區段，並於 `code.perf-review` 前強制清除）
- **三不變底線**：外部業務行為不變、Public API 簽名與契約不變、既有有效測試斷言零放寬。
- **Exit A（合規內部等價優化與零開銷埋點）**：僅調整內部實作、演算法、資料結構、快取、契約授權之 BUG／潔淨度修復，或針對實測黑盒補齊關閉態零開銷 Profiling Scope。
- **Exit B（觸及不變性立即分流）**：若熱點優化須更動底層業務邏輯、語意契約、Public API、跨模組修改或放寬既有測試，**嚴禁修改代碼**，立即登記至 `deferred_audit.md` 後切往下一個熱點。

---

## 3. 停止條件與 KEEP/REVERT 保留門檻 (Stop Conditions & Keep Thresholds)

> 請至少勾選一項停止條件（可複選組合）；達任一已勾選條件即自動進入收官宣告。

- [ ] **時間上限**：不啟用
- [x] **輪次上限**：Wave 上限 3 輪（首輪 Wave 0 剖析與埋點完善不計入，連同 Wave 0 總計上限 4 輪）
- [x] **連續收斂停機**：單一 Wave 無有效 P0 與 P1 發現（或連續 2 輪實驗 REVERT／無實質收益）即提早收斂停機
- [ ] **目標達標停機**：不啟用

- **KEEP / REVERT 保留門檻**：
  1. **回歸 100% 通過**：`dev check` 0 fail/0 warn、`dev test` 預設軌道 100% PASS（0 ResourceWarning）、TS `typecheck + build + test` 100% PASS 且 `dist/extension.js < 200 KiB`、`bundle_manifest.json` 同步。
  2. **效能實驗 KEEP 條件**：目標指標中位數加速 `>= 5%`（或消除明顯 O(N^2)／重複 I/O／高頻輪詢抖動且無體感退化），複雜度增量可控。
  3. **Profiling 埋點 KEEP 條件**：解除實測黑盒（原單一 Span 佔比 > 25% 且缺內部細分，或關鍵高頻 Provider 零埋點）且非剖析模式開銷接近零（無顯著退化）。
  4. **BUG／潔淨度 KEEP 條件**：經獨立盲眼反方複審確認非假陽性，且維持三不變底線與 Honest-but-Buggy 適度防禦準則（禁過度防禦與無意義抽象）。
- **量測建置與剖析參數（選填）**：Python 使用 Core `--profile` 與 `perf_counter`（1 warmup + 7 runs 中位數）；TS 使用 `npm run build` 正式打包產物（`dist/extension.js`）＋ Node `performance.now()` 微基準（1 warmup + 7 runs 中位數）。

---

## 4. 開發者啟動簽核 (Developer Launch Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 自檢實證與策略契約給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [x] `[授權啟動]`：確認 §1 三項前置自檢全過與 §2~§3 策略契約無誤，授權切出隔離分支啟動 `code.perf-run` 效能閉環實驗。
- [ ] `[自檢未過／中止]`：前置自檢未通過或開發者決定中止，不進入效能閉環實驗。
