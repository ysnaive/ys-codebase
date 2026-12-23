---
name: code-optimizer
description: 針對存量業務源碼執行五維度診斷（D1~D5）、業務階段邏輯聚合與行為無損重構（S1~S6）。僅於顯式觸發時執行，嚴禁主動觸發。
---

# 存量代碼五維度診斷與無損重構器 (`code-optimizer`)

本技能基於純 2.0 `Plan × Step × Workflow` 骨架，針對**既有業務生產源碼**執行「前置三維度定錨 → `code.research@code-opt` 五維度診斷落檔 → 三出口裁決 → 按規模分流 `aw.revision` / `code.full` / `aw.batch` 執行外科手術式無損重構 → `aw.close` 結案」。所有帳本（`plan.md`）與過站門禁遵循 @{skill}("plan") 與 `@{path}("standard://CodeQualityStandards.md")`。

## 1. 觸發邊界與四大紅線

- **純手動觸發（B-Strict）**：僅於開發者顯式呼叫 @{skill}("code-optimizer") 時啟動，**嚴禁於一般功能開發中途自動攔截**。
- **正交邊界**：自動化測試集純化改用 @{skill}("test-optimizer") / @{skill}("standards-testing")；Agent 技能重構改用 @{skill}("skill-optimizer")；含新功能或改變外部行為之需求改走 @{skill}("plan")。
- **禁於子計畫重複嵌套前置診斷**：若上游審計報告（如 `R01_code-opt.md`）或 `aw.batch` 批次藍圖已核定修復清單，各子計畫執行重構時直接引用 [diagnostic-matrix.md](./references/diagnostic-matrix.md)、[refactoring-playbook.md](./references/refactoring-playbook.md) 與 @{skill}("standards-testing") 實施，**嚴禁**在每個子計畫重複嵌套 `code.research@code-opt`。
- **防過度設計四大紅線**（詳見 `@{path}("standard://CodeQualityStandards.md")`）：
  1. **100% 行為與錯誤語意等價**：嚴禁偷渡功能變更，不得把顯式異常改為靜默空值。
  2. **禁教條設計模式**：百行內直觀邏輯禁堆抽象工廠或空代理層，優先純函式、衛語句與分派表。
  3. **禁碎紙機奈米函式與湊數拆檔**：以業務階段（SLAP）與正交變更軸線（CCP/SRP）為準，成熟模組 `P0=0`、`S6=0` 屬正常結果。
  4. **自我解釋優先且禁留工單註解**：以階段函式名取代段落註解；**嚴禁在生產碼或 Docstring 留存 `D1~D5`、`S1~S6`、`FR-XX`、`DR-XX`、`EC-XX` 等審計或工單編號**。

## 2. 四步診斷與無損重構流程

```markdown
code-optimizer 四步檢核表：
- [ ] 步驟 1：前置定錨（確認包含式範圍、Mode A/B 生命週期與執行軌道，嚴禁臆測）並啟動 code.research@code-opt
- [ ] 步驟 2：先讀 exploration-and-delegation.md 與 diagnostic-matrix.md，執行 D1~D5 診斷與 manual-ast refs + grep 死代碼雙重查證，落檔 R01_code-opt.md 並跑 @{task}("agents-workflow.plan_check")
- [ ] 步驟 3：於 aw.research-conclude 呈遞診斷與三出口裁決卡，立即 End Turn 等待拍板
- [ ] 步驟 4：(出口 ①) 按規模三級分流（<= 100 LOC 走 aw.revision／單模組深度重構走 code.full／跨多模組或大量清單走 aw.batch 拆分子計畫），讀 refactoring-playbook.md 執行 S1~S6 無損重構、回歸測試與量化對照，最終 aw.close 結案（出口 ②/③ 則依決議落帳並 aw.close）
```

### 步驟 1：前置三維度定錨與立項 (`Scope, Lifecycle & Track Gate`)

若開發者未同時明確指定以下參數，**嚴禁自行猜測或擅自派發子代理**，必須先詢問鎖定：
1. **包含式檢視範圍（`全專案 ⊃ 單一模組 ⊃ 單一檔案`）**：大範圍完整包含小範圍之 `S1~S6` 微觀診斷，再逐層向上涵蓋跨檔耦合與跨模組邊界。
2. **生命週期模式（100% 由開發者指定）**：
   - **`Mode A`（收斂期／允許破壞性清理）**：強制單一正統入口，物理刪除相容別名與薄轉發層，同步更新所有調用點與測試。
   - **`Mode B`（維護期／嚴守向下相容）**：對外公開契約維持門面重匯出；經嚴格查證確認 **0 外部跨模組引用之純內部工具函式**仍直接破壞性收斂，嚴禁在內部保留轉發殼。
@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)
3. **代理執行軌道**：單檔固定 `[軌道 1 主代理內聯]`；單模組於 `[軌道 2A 內聯]` / `[軌道 2B 盲眼子代理]`（依 @{skill}("blind-subagent")）二選一；全專案於 `[軌道 3A 序列滾動]` / `[軌道 3B N 路平行盲審]` 二選一。
@{if.end}()

鎖定後執行 `@{task}("agents-workflow.plan_new") <slug> -s code.research@code-opt` 建立計畫與 `plan.md` 帳本。

### 步驟 2：探索、雙重查證與五維度診斷落檔

**強制前置閱讀**：[references/exploration-and-delegation.md](./references/exploration-and-delegation.md) 與 [references/diagnostic-matrix.md](./references/diagnostic-matrix.md)。
1. 依選定範圍與 `Mode A/B` 盤點契約邊界（遵循 @{skill}("manual-ast") 以 `@{task}("ast.outline")` / `@{task}("ast.query_nodes")` 定位巨型函式與候選孤兒）；任何疑似 `D2` 死代碼在列入刪除清單前，必須通過 **`@{task}("ast.refs")`（@{skill}("manual-ast")）+ `@{locale}("agent_tool.grep_search")` 跨生產與測試雙重查證**（攔截 POCO 欄位、泛型 `<T>`、多型虛擬分派、`[InternalsVisibleTo]` 與反射/Source Generator）。
2. 依 `D1~D5` 診斷並對照 `S1~S6` 開立處方，嚴格按照 `diagnostic-matrix.md` §3 之五節 H2/H3 結構落檔 `R01_code-opt.md`（確保 `§2` 含 `API` 契約查驗節、`§4` 含 `衝擊` 預檢節），再執行 `@{task}("agents-workflow.plan_check")`。

### 步驟 3：呈遞診斷與三出口裁決卡（強制 End Turn）

對話嚴禁傾倒長文或源碼，僅呈遞極簡卡片並**立即 End Turn**（若 `P0 = 0` 且 `P1 = 0`，直接主動推薦 **出口 ③ 零處方榮譽結案**）：

```markdown
### 🔍 R{NN} 存量代碼五維度診斷已落檔
- **產出文件**：`plans/{plan_name}/R{NN}_code-opt.md`（帳本：`plan.md`）
- **定錨基準**：範圍 `[全專案/模組/檔案]` ｜ 模式 `[Mode A/Mode B]`
- **診斷摘要**：P0 `[X]` 項、P1 `[Y]` 項、P2 `[Z]` 項（核心瓶頸與 S1~S6 處方；若 P0=0 且 P1=0 註明已達最佳內聚度）
- **流轉出口**：① 立即實施（`aw.revision` / `code.full` / `aw.batch`）｜② 轉入 @{skill}("roadmap") 或 @{skill}("todo")｜③ 維持現狀結案（`plan add aw.close`）
- **待確認事項**：請確認診斷結論並裁決流轉出口（① / ② / ③）？
```

### 步驟 4：原地升級、S1~S6 無損手術與量化驗收

獲開發者拍板 **出口 ①** 並勾選 `§5` 確認項後：
1. **按影響尺度三級分流**：單步 `<= 100 LOC`、0 公開 API 變更且 0 跨模組新依賴原地執行 `@{task}("agents-workflow.plan_add") aw.revision`；單模組深度重構、涉及 `S6` 拆檔或 `> 100 LOC` 原地執行 `@{task}("agents-workflow.plan_add") code.full`；跨多模組或大量診斷清單改走 **`aw.batch`**（`@{task}("agents-workflow.plan_new") <batch_slug> -s aw.batch` 或原地追加 `aw.batch`），按數量級與類型拆分子計畫批次巡航。
2. **讀取 [references/refactoring-playbook.md](./references/refactoring-playbook.md)**，以 `@{locale}("agent_tool.file_edit")` 執行 `S1~S6` 無損重構，同步更新測試替身（`Dummy*`/`Mock*`）與調用端。
3. **防截斷驗收、全量回歸與 `aw.close` 結案**：以 `git status --short` 與 `git diff --stat` 取代未分頁巨型 diff；遵循 @{skill}("standards-testing") 透過 `@{locale}("agent_tool.run_command")` 跑通全量回歸（100% Passed），於結案報告附上 **Before / After 結構量化對照表**，確認無後續修訂後追加並過站 `aw.close` 完成結案。

@{slot}("CODE_OPTIMIZER_STANDARDS")

## 常見踩坑指南 (Gotchas)

- **切勿自行猜測 `Mode A/B` 或範圍**：未獲開發者明確指定前，嚴禁動手立項或假設相容性策略。
- **切勿在 `Mode B` 下為純內部工具函式或 `S2` 抽離方法留 1 行轉發殼**：門面保護僅限對外公開契約；0 外部引用之內部輔助必須直接收斂並同步更新調用點與測試。
- **切勿以行數多寡強拆高內聚狀態機或為不交白卷湊處方**：行數僅作探索線索；`P0=0, P1=0` 應誠實推薦出口 ③ 零處方榮譽結案。
- **切勿於出口拍板前偷改生產代碼**：步驟 3 強制 End Turn，未獲出口 ① 授權前嚴禁修改業務源碼。
