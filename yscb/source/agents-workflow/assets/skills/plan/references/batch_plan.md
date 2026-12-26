# 批次子計畫藍圖與授權契約手冊 (`aw.batch-plan`)

本手冊定義 `aw.batch` 起始錨點 `aw.batch-plan` 之拆解規格、動態插隊流程與阻斷／非阻斷雙軌熔斷協議；計畫帳本操作一律遵循 @{skill}("plan")。

## 1. 載體與執行檢核表

- **載體**：計畫目錄下之 `batch_blueprint.md`（由 `aw.batch-plan` 依範本 `@{path}("aw.template://batch_blueprint.tmpl.md")` 自動初始化）。

```markdown
aw.batch-plan 執行檢核表：
- [ ] 1. 對齊批次總目標、既有資產復用與明確排除邊界，寫入 §1
- [ ] 2. 將任務拆解為 3~10+ 個顆粒度均衡、依賴清晰之子計畫表（§2），為每個子計畫指定預計選用之工作流
- [ ] 3. 於 §3 明訂批次中繼停靠豁免範圍與阻斷／非阻斷雙軌熔斷紅線
- [ ] 4. 保留 §4 核取方塊為 `- [ ]`，執行 `@{task}("agents-workflow.plan_check")` 停靠 `[WAITING_APPROVAL]`，輸出藍圖確認卡並 End Turn
```

## 2. 簽核後動態插隊與 @{skill}("auto") 巡航閉環

開發者確認藍圖並授權勾選 `batch_blueprint.md` §4 `- [x]` 後：

1. 執行 `@{task}("agents-workflow.plan_check")` 使 `aw.batch-plan` 過站，前沿推進至 `aw.batch-review`。
2. 立即依藍圖 §2 順序執行動態插隊，將子計畫排入 `aw.batch-review` 之前：
   `@{task}("agents-workflow.plan_insert") aw.sub-plan@<s1> aw.sub-plan@<s2> ... --model "<Model>"`
3. 啟動 @{skill}("auto") 依序巡航各子計畫：
   - **子計畫切入序**：前沿到達 `aw.sub-plan` 時引擎會自動 JIT 建立空 `IDLE` 子帳本 `sub_<NN>_<slug>/plan.md`（**勿重跑 `plan new --parent`**），但**不自動切換 `active_plan`**；必先以 `@{task}("agents-workflow.plan_set_active") <parent>/sub_<NN>_<slug>`（或指令附 `-p`）切入，再執行 `@{task}("agents-workflow.plan_add") <workflow> --auto` 依任務性質自治推進至驗證與 `aw.close`，子計畫 `CLOSED` 後再切回父計畫執行 `@{task}("agents-workflow.plan_check")` 過站。
   - 嚴守**最多兩層不變量**：子計畫內嚴禁再新增 `aw.sub-plan`。
   - 獲 `aw.batch-plan` 簽核授權後，中繼子計畫免逐站人工簽核停靠，但**所有內部交付、靜態檢核與實機驗證不得省略或放水**。

## 3. 阻斷／非阻斷雙軌熔斷協議 (Dual-Track Circuit Breaker)

批次巡航期間若觸發異常、雙擊失敗（Two-Strike）或範疇衝突，**強制先做阻斷評估**：

- **軌道 A — 阻斷性異常（Blocking）**：會破壞或影響後續子計畫之契約介面、依賴順序、建置基線或全局正確性 → **立即停手**，轉入 @{skill}("discuss") 執行根因分析並請示開發者裁決。
- **軌道 B — 非阻斷性異常（Non-Blocking）**：已實證不影響後續子計畫推進之局部缺陷、邊界異動或獨立遺留項 → 依範本 `@{path}("aw.template://deferred_issues.tmpl.md")` 於**母計畫目錄**維護 `deferred_issues.md`，逐筆編號 `DI-01`、`DI-02`... 記載來源子計畫、異常事實、非阻斷依據與建議處置，跳過該項並繼續巡航剩餘子計畫，統一留待 `aw.batch-review` 裁決。

## 4. 極簡藍圖簽核卡（強制 End Turn）

```markdown
### [BATCH-PLAN] aw.batch-plan 批次藍圖待簽核
- **產出文件**：`batch_blueprint.md`、`plan.md`
- **子計畫拆解**：[共 N 個子計畫：s1 → s2 → ...，簡述關鍵依賴]
- **雙軌熔斷策略**：阻斷性異常即停轉 discuss；非阻斷異常記 `deferred_issues.md` 留待總驗收
- **待確認事項**：請審閱藍圖與中繼豁免授權；確認後將簽核並插隊啟動批次巡航
```
