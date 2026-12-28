# 不變性效能優化閉環契約書 (Performance Loop Charter)

> **建立日期**：[YYYY-MM-DD]  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：`@{task}("agents-workflow.plan_check")` 將嚴格核驗 ① §1 三項專案前置自檢項目全部實機確認勾選 `- [x]` ② §3 至少勾選一項停止條件 `- [x]` ③ §4 獲開發者確認後勾選單一二元裁決（`[授權啟動]` 或 `[自檢未過／中止]`）。

---

## 1. 專案前置自檢 (Pre-Flight Readiness Audit)

- [ ] **測試防護網完備**：[待填寫：實際回歸測試指令、測試總數／通過率與核心行為覆蓋證據]
- [ ] **可重現效能分析與量測能力**：[待填寫：實際剖析／基準量測指令、建置組態、多輪中位數／統計口徑與工作量 `item_count` 記錄方式]
- [ ] **Git 隔離與乾淨工作樹**：[待填寫：當前基準分支、`git status --short` 乾淨確認與預計切出之隔離實驗分支名稱]

---

## 2. 優化範圍、策略選項與雙出口不變性紅線 (Scope, Strategy & Invariant Boundaries)

- **In-Scope（允許優化標的）**：[待填寫：目標模組、檔案路徑、核心符號與目標效能指標]
- **Out-of-Scope（排除區域）**：[待填寫：明確禁止觸碰之模組、外部依賴與不變邊界]
- **探索策略**：[待填寫：`profiling-hotspot`（既有 Profiling 熱點） / `module-deep-audit`（錨定特定模組深審） / `repo-wave-audit`（全倉分 Wave 審計）]
- **探路工具模式（防探索閉路）**：[待填寫：`ast-kdb-fast`（預設快搜） / `no-ast-kdb`（禁用 `ast`/`kdb` 裸讀防自指閉路） / `hybrid-cross-check`（快搜＋裸讀抽檢）]
- **審計維度**：[待填寫：必選「效能優化」；選配勾稽「Profiling 埋點完善 / BUG 修復 / 程式碼潔淨度」]
- **執行架構**：[待填寫：@{if.begin}(config="agents-workflow-coding:subagents", value="auto")`wave-subagent`（五拍 Wave：剖析 → 1～3 路平行盲眼子代理探路 → 獨立盲眼反方假陽性複審 → 落地 → 波後遙測） / `single-loop`（輕量單代理單熱點）@{if.elif}(config="agents-workflow-coding:subagents", value="manual")`wave-inline`（預設主代理分軸內聯探路與反詰） / 按需 `wave-subagent`（顯式指定或呼叫 `blind-subagent` 時委派盲眼子代理） / `single-loop`（輕量單點熱點）@{if.else}()`wave-inline`（純主視窗五拍 Wave：剖析 → 分軸循序探路 → 內聯反詰自檢濾除假陽性 → 落地 → 波後遙測） / `single-loop`（輕量單點熱點）@{if.end}()]
- **測試異動口徑**：[待填寫：`tests-readonly`（純效能預設，禁止修改 `tests/`） / `tests-strengthen-only`（擴展維度授權：僅允許新增測試或放嚴斷言，嚴禁放寬或刪除既有有效斷言）]
- **長任務暫態目標錨定（選配）**：[待填寫：啟用（切出隔離分支後於宿主入口檔 `YSCB_AGENTS END` 之後寫入 `YSCB_TEMP_LOOP_GOAL`，`code.perf-review` 強制清除） / 不啟用]
- **三不變底線**：外部業務行為不變、Public API 簽名與契約不變、既有有效測試斷言零放寬。
- **Exit A（合規內部等價優化與零開銷埋點）**：僅調整內部實作、演算法、資料結構、快取、契約授權之 BUG／潔淨度修復，或針對實測黑盒補齊關閉態零開銷 Profiling Scope。
- **Exit B（觸及不變性立即分流）**：若熱點優化須更動底層業務邏輯、語意契約、Public API 或放寬既有測試，**嚴禁修改代碼**，立即登記至 `deferred_audit.md` 後切往下一個熱點。

---

## 3. 停止條件與 KEEP/REVERT 保留門檻 (Stop Conditions & Keep Thresholds)

> 請至少勾選一項停止條件（可複選組合）；達任一已勾選條件即自動進入收官宣告。

- [ ] **時間上限**：[待填寫：最長執行時間，例如 60 分鐘；不啟用則寫「不啟用」]
- [ ] **輪次上限**：[待填寫：最大實驗輪數／Wave 數，例如 10 輪；不啟用則寫「不啟用」]
- [ ] **連續收斂停機**：[待填寫：連續 N 輪／波 REVERT 或無有效發現即停機（單軸連 2 波收斂可先縮編停派）；不啟用則寫「不啟用」]
- [ ] **目標達標停機**：[待填寫：核心指標達成之量化目標，例如 P50 <= 12ms；不啟用則寫「不啟用」]

- **KEEP / REVERT 保留門檻**：[待填寫：效能加速幅度門檻、Profiling 埋點「解除黑盒＋非剖析無退化」門檻、回歸 100% 通過要求與複雜度交換界線]
- **量測建置與剖析參數（選填）**：[待填寫：Release 建置旗標、Profiler 參數、預熱輪數與取樣次數；無則填「無」]

---

## 4. 開發者啟動簽核 (Developer Launch Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 自檢實證與策略契約給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [ ] `[授權啟動]`：確認 §1 三項前置自檢全過與 §2~§3 策略契約無誤，授權切出隔離分支啟動 `code.perf-run` 效能閉環實驗。
- [ ] `[自檢未過／中止]`：前置自檢未通過或開發者決定中止，不進入效能閉環實驗。
