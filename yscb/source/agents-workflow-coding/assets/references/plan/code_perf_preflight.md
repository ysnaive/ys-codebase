@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)
# 效能閉環前置自檢與契約 (`code.perf-preflight`)

本手冊定義 `code.perf-loop` 首步 `code.perf-preflight` 之三項專案前置自檢、雙出口不變性紅線、停止條件契約與開發者啟動簽核門禁。

```markdown
code.perf-preflight 執行檢核表：
- [ ] 1. 實機執行並查驗 §1 三項專案前置自檢（測試防護網、可重現剖析／量測能力、Git 隔離與乾淨工作樹）
- [ ] 2. 依 perf_charter.tmpl.md 建立 perf_charter.md，鎖定 §2 In-Scope/Out-of-Scope 與 Exit A/B 紅線
- [ ] 3. 與開發者對齊 §3 停止條件（至少勾選一項）及 KEEP/REVERT 保留門檻，保留 §4 未勾選 - [ ]
- [ ] 4. 執行 @{task}("agents-workflow.plan_check") 確認停駐 WAITING_APPROVAL，呈遞自檢摘要卡後立即 End Turn
```

## 1. 三項專案前置自檢硬門禁 (Pre-Flight Readiness Audit)

進入多輪自治優化前，**嚴禁憑口頭印象跳過實測**，必須透過 `@{locale}("agent_tool.run_command")` 與 @{skill}("manual-ast")@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)／@{skill}("standards-testing")@{if.end}() 逐項取證並寫入 `perf_charter.md`（範本 `@{path}("template://perf_charter.tmpl.md")`）：

1. **測試防護網完備**：確認目標模組具備可重複執行之自動化回歸測試集，實機跑通並記錄指令、案例總數與 100% 通過率；若缺乏核心行為回歸測試保護，**不得啟動閉環**。
2. **可重現效能分析與量測能力**：確認存在低雜訊、可重現之剖析器（Profiler）或基準量測流程，明確建置組態、預熱與多輪中位數統計口徑；僅憑主觀體感或單次抖動數據不得過關。
3. **Git 隔離與乾淨工作樹**：確認基準分支工作樹乾淨（`git status --short` 無未提交異動），並約定將切出之獨立實驗分支名稱，確保任意輪次皆可零污染 `REVERT`。

## 2. 雙出口不變性契約與 `gate_perf_preflight` 檢核

- **三不變底線**：`code.perf-loop` 全程維持**外部業務行為不變**、**Public API 簽名與語意契約不變**、**既有測試與 `tests/` 唯讀不變**。
  - **Exit A（合規內部優化）**：僅於目標模組內部實作等價加速、資料結構／記憶體配置精簡或零開銷剖析範圍。
  - **Exit B（觸及不變性即停轉記）**：凡需調整語意、公開介面或既有測試之優化想法，一律零改碼登記至 `deferred_audit.md`。
- **四項可組合停止條件（§3 至少勾選一項）**：時間上限、輪次上限、連續收斂停機（連續 N 輪無收益）、目標達標停機。
- **`gate_perf_preflight` 硬規則**：
  - 任一前置自檢未通過或未勾選滿 3 項時，即便勾選 `[授權啟動]` 亦必回傳 `FAIL`（禁帶病強行啟動）。
  - `§3` 未勾選任何停止條件回傳 `FAIL`。
  - `§1` 全過且 `§3` 已定、但 `§4` 均未勾選時，停駐 `IN_PROGRESS`（`WAITING_APPROVAL`）靜待開發者拍板。
  - 開發者選勾 `[自檢未過／中止]` 或同時勾選兩項時回傳 `FAIL`；僅於開發者授權勾選 `[授權啟動]` 後放行進入 `code.perf-run`。

@{slot}("CODE_PERF_LOOP_GUIDES")

## 3. 前置自檢回報卡（強制 End Turn）

```markdown
### 🚦 code.perf-preflight 自檢與契約備妥（待開發者啟動簽核）
- **產出文件**：`plans/{plan_name}/perf_charter.md`（帳本：`plan.md`；§4 待簽核）
- **前置自檢**：測試防護網 `[通過/未過]` / 可重現量測 `[通過/未過]` / Git 乾淨工作樹 `[通過/未過]`
- **契約摘要**：In-Scope `[範圍]` / 停止條件 `[已勾選條件]` / 保留門檻 `[門檻摘要]`
- **待確認事項**：請確認契約內容，是否授權勾選 `[授權啟動]` 進入 `code.perf-run` 閉環實驗，或選 `[自檢未過／中止]`？
```
@{if.end}()
