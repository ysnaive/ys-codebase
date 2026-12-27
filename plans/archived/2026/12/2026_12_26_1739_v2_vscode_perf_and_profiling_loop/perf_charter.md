# 不變性效能優化閉環契約書 (Performance Loop Charter)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：`python yscb.py aw plan check` 將嚴格核驗 ① §1 三項專案前置自檢項目全部實機確認勾選 `- [x]` ② §3 至少勾選一項停止條件 `- [x]` ③ §4 獲開發者確認後勾選單一二元裁決（`[授權啟動]` 或 `[自檢未過／中止]`）。

---

## 1. 專案前置自檢 (Pre-Flight Readiness Audit)

- [x] **測試防護網完備**：實機驗證全數綠燈——TS 端 `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm test`（`9/9 PASS`, `578.5ms`）；靜態合規 `python yscb.py dev check --all --strict`（`8/8 PASS`, 0 fails / 0 warns）；Python 沙盒 `python yscb.py dev test vscode-support --all-scopes --no-check -j 2`（`17/17 PASS`, `13.1s`）、`agents-workflow` 全量（`50/50 PASS`）；知識庫 `python yscb.py kdb docs check --strict --cold`（44 篇託管文檔 0 errors / 0 warns）；另支援 `dev test <mod> --all-scopes -j 2` 對 `core`/`ast`/`dev`/`knowledge-db`/`agents-workflow-coding` 進行跨波回歸（註：`virtiofs` 容器內 `core/tests/test_metadata_packaging.py` 3 支 symlink/chmod 測試為已知宿主環境限制）。
- [x] **可重現效能分析與量測能力**：實機驗證 `python yscb.py --profile vscode status`（Daemon 側 `53.60ms`，含 `40.18ms` 未分段 Self ms 與 `10x core.uri.resolve`）與 `python yscb.py --profile vscode sync --dry-run`（Daemon 側 `96.75ms`，含 `66.57ms` 黑盒 Self ms 與 `26x core.uri.resolve`，`sdks=6, schemas=14, views=1`）；全倉所有 CLI 任務均內建 `--profile` / `--profile-mem` 階層耗時樹與 `cache://logs/perf/*.jsonl` 落盤；量測採「1 次暖身 + 5 輪中位數（P50）」並同步記錄 `item_count`（檔案／模組／符號／URI 數）。
- [x] **Git 隔離與乾淨工作樹**：基準分支 `core_v2`（HEAD `2ee89b1b`，已併入前序計畫 `handoff.md` 凍結點）於立項前 `git status --short` 100% 乾淨；獲授權啟動後將於 `core_v2` 切出獨立實驗分支 `perf/v2-vscode-profiling-loop`（開跑前先提交本計畫 `plan.md`/`perf_charter.md` 基線點以確保每輪可零污染 `REVERT`）。

---

## 2. 優化範圍、策略選項與雙出口不變性紅線 (Scope, Strategy & Invariant Boundaries)

- **In-Scope（允許優化標的）**：
  - **Wave 1（錨定深審，重複直到無 P0）**：`yscb/source/vscode-support/`（Python 靜態投影器、JSONC、Stub Bridge、Schema 投影、擴充合成器、TS 本地擴充 `extension_src/src/*.ts`）與 `yscb/source/agents-workflow/agents_workflow/vscode_*.py` 整合邊界。
  - **Wave 2（禁 `ast`/`kdb` 裸讀補齊 Profiling 埋點）**：涵蓋 `yscb/source/{core,vscode-support,ast,knowledge-db,dev,agents-workflow,agents-workflow-coding}/` 高耗時黑盒路徑補齊關閉態零開銷之細粒度 Profiling Span。
  - **Wave 3+（熱點追蹤與次級 BUG 排查）**：依 Wave 2 補齊埋點後之真實 `--profile` 剖析結果追蹤跨模組效能熱點，次級排查隱蔽 BUG 與潔淨度缺陷。
- **Out-of-Scope（排除區域）**：`yscb/.modules/`、`yscb/storage.local/`、`yscb/config.local/`、`yscb/.venv/`、第三方依賴、`AGENTS.md` 受託管區塊（`YSCB_AGENTS BEGIN..END` 內部）、未授權之 Public API／CLI 契約破壞與既有有效測試斷言放寬。
- **探索策略**：分階段組合——Wave 1 採 **`module-deep-audit`**（錨定 `vscode-support` 深審並循環至 0 P0）→ Wave 2 補齊 Profiling 埋點後切 **`profiling-hotspot`** 追蹤熱點 → Wave 3+ 依實測遙測動態於 **`profiling-hotspot`** / **`module-deep-audit`** / **`repo-wave-audit`** 間自主調度。
- **探路工具模式（防探索閉路）**：Wave 1 可採 `hybrid-cross-check`／`ast-kdb-fast`；**Wave 2 強制採 `no-ast-kdb`**（探路子代理明確禁用 `ast` 與 `kdb` CLI，純以目錄列舉＋原生讀檔／單檔搜尋裸讀排查 Profiling 埋點盲區）；Wave 3+ 視審計標的（若觸及 `ast`/`kdb`/索引核心必用 `no-ast-kdb` 或 `hybrid-cross-check`）動態選用。
- **審計維度**：**① 效能優化**（主軸）＋ **② Profiling 埋點完善**（Wave 2 主軸）＋ **③ BUG 修復**（次級優先）＋ **④ 程式碼潔淨度**（順手檢出並反詰過濾）。
- **執行架構**：**`wave-subagent`**（五拍 Wave：實機剖析 → 1～3 路平行盲眼子代理探路 → 獨立盲眼反方假陽性反詰 → 主代理審慎落地 → 波後遙測與回歸驗收）。
- **測試異動口徑**：**`tests-strengthen-only`**（因涵蓋 Profiling 埋點與 BUG 修復，允許新增防回歸／邊界測試或放嚴斷言，**嚴禁放寬或刪除任何既有有效測試斷言**）。
- **長任務暫態目標錨定（選配）**：**啟用**——切出實驗分支 `perf/v2-vscode-profiling-loop` 後，於 `AGENTS.md` 受託管標記 `<!-- === YSCB_AGENTS END === -->` **之後**寫入 $\le 15$ 行 `<!-- === YSCB_TEMP_LOOP_GOAL BEGIN/END === -->` 暫態目標錨點（含階段順序、時間上限與硬紅線），並於 `code.perf-review` 強制清除。
- **三不變底線**：外部業務行為不變、Public API 簽名與契約不變、既有有效測試斷言零放寬。
- **Exit A（合規內部等價優化與零開銷埋點）**：僅調整內部實作、演算法、資料結構、快取、不變性相容 BUG／潔淨度修復，或針對實測高耗時黑盒補齊關閉態零開銷 Profiling Scope。
- **Exit B（觸及不變性立即分流）**：若熱點優化或缺陷修復須更動底層業務邏輯、語意契約、Public API 或放寬既有測試，**嚴禁修改代碼**，立即登記至 `deferred_audit.md` 後切往下一個目標。

---

## 3. 停止條件與 KEEP/REVERT 保留門檻 (Stop Conditions & Keep Thresholds)

> 請至少勾選一項停止條件（可複選組合）；達任一已勾選條件即自動進入收官宣告。

- [x] **時間上限**：總執行時間上限 **6.5 小時**（預留最後 **0.5 小時**進行全量回歸、`code.perf-review` 總驗收與清除 `YSCB_TEMP_LOOP_GOAL`；亦即於啟動滿 **6.0 小時**後停止展開新 Wave 立即進入收官）
- [ ] **輪次上限**：不啟用（由時間上限與連續收斂停機共同約束）
- [x] **連續收斂停機**：連續 **2** 輪／波次無有效 `KEEP`（全數 `REVERT` 或反詰後 0 有效發現）即自動停機進入 `code.perf-review`
- [ ] **目標達標停機**：不啟用（屬多波次深審與熱點挖掘）

- **KEEP / REVERT 保留門檻**：
  1. **效能優化**：多輪中位數（P50）具可重現淨加速（或明確消除冗餘 RPC/I/O/掃描次數）且受影響子系統全量回歸 100% 通過；不接受以脆弱黑魔法換取雜訊級微利。
  2. **Profiling 埋點**：須確實拆開實測高耗時黑盒（非熱迴圈盲插樁），關閉態零開銷（非 `--profile` 路徑無可觀測退化），且 `dev check --all --strict` 與對應回歸 100% 通過。
  3. **BUG／潔淨度修復**：須通過獨立反方假陽性反詰、嚴守外部語意不變，BUG 必附防回歸測試斷言；任一驗證失敗或退化立即 `REVERT`。
- **量測建置與剖析參數（選填）**：TS 端 `npm run typecheck && npm run build && npm test`（驗證 `dist/extension.js < 200 KiB` 與 `bundle_manifest.json` 同步）；Python 端 `dev check --all --strict`、`dev test <mod> --all-scopes -j 2`（受 `virtiofs` 並發上限控制），效能基準統一 `1 次暖身 + 5 輪中位數` 並記錄 `item_count`。

---

## 4. 開發者啟動簽核 (Developer Launch Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 自檢實證與策略契約給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [x] `[授權啟動]`：確認 §1 三項前置自檢全過與 §2~§3 策略契約無誤，授權切出隔離分支啟動 `code.perf-run` 效能閉環實驗。
- [ ] `[自檢未過／中止]`：前置自檢未通過或開發者決定中止，不進入效能閉環實驗。
