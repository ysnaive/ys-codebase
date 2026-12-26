@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)
# 效能閉環回歸總驗收與審計處置 (`code.perf-review`)

本手冊定義 `code.perf-loop` 終步 `code.perf-review` 之暫態目標錨點強制清除、最終全量回歸守門、測試斷言不變性核查、累計量化成果彙整、Exit B 審計處置與開發者最終驗收簽核。

```markdown
code.perf-review 執行檢核表：
- [ ] 1. 若曾啟用長任務暫態錨定，完整移除宿主入口檔（如 AGENTS.md）中之 YSCB_TEMP_LOOP_GOAL 區段並核驗零殘留
- [ ] 2. 於隔離實驗分支執行最終全量回歸測試@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)（遵循 standards-testing）@{if.end}()並核查測試不變性（純效能驗證 tests/ 零異動；授權 multi-axis 驗證既有斷言零放寬）
- [ ] 3. 依 perf_summary.tmpl.md 建立 perf_summary.md，填齊 §1 回歸與清理證據、§2 累計成果與 KEEP Commit 清單、§3 Exit B 處置建議
- [ ] 4. 保留 §4 核取方框未勾選 - [ ]，執行 @{task}("agents-workflow.plan_check") 停駐 WAITING_APPROVAL，呈遞驗收回報卡後立即 End Turn
```

## 1. 暫態錨點清除、最終全量回歸與不變性核查

結案前必須透過 `@{locale}("agent_tool.run_command")` 取得以下四項硬證據並寫入 `perf_summary.md`（範本 `@{path}("aw.template://perf_summary.tmpl.md")`）：

1. **長任務暫態目標錨點歸零**：若 `code.perf-run` 曾於宿主入口檔（`AGENTS.md`/`CLAUDE.md`/`GEMINI.md`）追加 `<!-- === YSCB_TEMP_LOOP_GOAL BEGIN/END === -->`，驗收前**必須完整移除**並確認 `git diff <base>..HEAD -- AGENTS.md` 無殘留（`gate_perf_review` 會進行程式化硬檢核，殘留即 `FAIL`）。
2. **全量回歸全綠證據**：執行完整回歸測試集（涵蓋所有測試軌道而非僅跑子集），記錄精確指令與通過／失敗計數；若有任何失敗，不得放行驗收。
3. **測試不變性核查**：比對基準 Commit 與實驗分支 `HEAD`（`git diff --name-only <base>..HEAD`）：
   - **`tests-readonly` 模式（預設）**：實證 `tests/` 目錄零修改且外部 Public API 零破壞。
   - **`tests-strengthen-only` 模式（契約顯式授權擴展維度時）**：僅允許新增防回歸測試或放嚴斷言，必執行測試斷言負向差異掃描，實證**既有有效斷言放寬／刪除計數為 0** 且外部 Public API 零破壞。
4. **分支與精簡差異盤點**：記錄實驗分支名稱、`git diff --stat <base>..HEAD` 與所有保留之 KEEP Commit 清單，確認工作樹乾淨、無殘留剖析臨時檔或死代碼。

## 2. 累計量化成果與 Exit B 審計處置

- **累計量化對比（§2）**：彙整總輪次／波次、KEEP／REVERT 統計、Step 0 基線對比最終實測中位數（附 `item_count` 吞吐口徑說明）之淨增益、新增零開銷 Profiling 埋點清單（若有）及每筆 KEEP Commit 單行摘要（0 KEEP 亦須如實呈報）。
- **Exit B 處置清單（§3）**：彙整 `deferred_audit.md` 全部條目，逐項提供後續去向選項供開發者裁決（例如另立 `code.full`／`code.iterate`／`aw.revision` 計畫、轉入待辦清單或暫不處理）；若無項目則明載「無待審計項目」。
- **零擅自整併紀律**：本階段僅完成驗收簽核與交付建議，**嚴禁未獲開發者指示即擅自合併（merge/rebase）或刪除實驗分支**。

## 3. `gate_perf_review` 守門與 §4 二元簽核

- **暫態錨點殘留硬阻斷（`TEMP_GOAL_RESIDUAL`）**：若偵測到工作區根目錄宿主入口檔（`AGENTS.md`/`CLAUDE.md`/`GEMINI.md`）仍含 `YSCB_TEMP_LOOP_GOAL` 標記，直接回傳 `FAIL` 阻斷。
- `§1` 回歸證據須非空且不得存在未解決之 `Pending`/`Failed`/`Error` 狀態標記；`§2` 須具備累計量化摘要。
- `§4` 均未勾選時停駐 `IN_PROGRESS`（`WAITING_APPROVAL`）等待開發者拍板。
- 開發者確認後僅可勾選單一裁決：
  - `[驗收通過]` $\to$ `PASS`，完成 `code.perf-loop` 驗收收尾。
  - `[退回重修]` $\to$ `FAIL`，退回依開發者反饋補足證據或修正缺口。
  - 嚴禁同時勾選兩項或未獲授權代為勾選。

@{slot}("CODE_PERF_LOOP_GUIDES")

## 4. 最終驗收回報卡（強制 End Turn）

```markdown
### 🏁 code.perf-review 最終驗收備妥（待開發者簽核）
- **產出文件**：`plans/{plan_name}/perf_summary.md`（帳本：`plan.md`；§4 待簽核）
- **全量回歸與清理**：`[通過計數]`（測試不變性核查通過；暫態錨點歸零；隔離分支：`[branch]`）
- **累計成果**：共 `[N]` 輪／波（KEEP `[K]` / REVERT `[R]`），核心指標 `[Before -> After]`
- **Exit B 待審計**：`[M]` 筆（詳見 `deferred_audit.md` 與 §3 處置建議）
- **待確認事項**：請確認驗收結果為 `[驗收通過]` 或 `[退回重修]`，並指示 Exit B 項目與實驗分支之後續處置？
```
@{if.end}()
