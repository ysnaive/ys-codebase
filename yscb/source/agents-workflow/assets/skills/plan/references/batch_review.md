# 批次總驗收與延後項裁決手冊 (`aw.batch-review`)

本手冊定義 `aw.batch` 終點錨點 `aw.batch-review` 之全體子計畫彙整、非阻斷延後項裁決與最終開發者簽核閉環；計畫帳本操作一律遵循 @{skill}("plan")。

## 1. 載體、前置條件與執行檢核表

- **載體**：母計畫目錄下之 `batch_summary.md`（範本 `@{path}("aw.template://batch_summary.tmpl.md")`），並承接選配之 `deferred_issues.md`。
- **門禁前置條件**：`plan.md` 於 `aw.batch-review` 之前必須包含**至少 1 個已完成之 `aw.sub-plan` 實例**；若 `deferred_issues.md` 存在且含非空 `DI-XX` 條目，`batch_summary.md` §2 必須逐一涵蓋處置建議，否則門禁直接退件。

```markdown
aw.batch-review 執行檢核表：
- [ ] 1. 確認所有排入之 `aw.sub-plan` 均已完結（`CLOSED` 或經授權 `SKIPPED`），並執行必要的跨子計畫全局驗證
- [ ] 2. 依 `@{path}("aw.template://batch_summary.tmpl.md")` 產出 `batch_summary.md`，完整填寫 §1 子計畫交付總覽與 §3 整體總結
- [ ] 3. 檢查母計畫是否存在 `deferred_issues.md`；若有條目，於 §2 逐筆列出所有 `DI-XX` 並給出具體處置建議（追加修復／記 TODO／轉路線圖／忽略）；若無則明載「無延後議題」
- [ ] 4. 保留 §4 簽核方塊為 `- [ ]`，執行 `@{task}("agents-workflow.plan_check")` 確認停靠 `[WAITING_APPROVAL]`，呈遞總驗收卡並 End Turn
```

## 2. 延後議題裁決與後續流轉

- **逐筆清晰呈現**：每筆 `DI-XX` 須附來源子計畫、實證事實、影響評估與明確可選處置方案，禁止籠統帶過或私自消化。
- **開發者拍板後**：
  - 若開發者裁定某延後項須立即補修：可於同計畫透過 `@{task}("agents-workflow.plan_add")` 追加後續修訂或子計畫處理，或轉入 @{skill}("todo") / @{skill}("roadmap") 追蹤。
  - 確認總驗收通過後，勾選 `batch_summary.md` §4 `- [x]` 並執行 `@{task}("agents-workflow.plan_check")` 過站進入 `IDLE`；再依開發者指示掛入 `aw.close` 結案。

## 3. 極簡批次總驗收卡（強制 End Turn）

```markdown
### [BATCH-REVIEW] aw.batch-review 批次總驗收待簽核
- **產出文件**：`batch_summary.md`、`plan.md`（及選配 `deferred_issues.md`）
- **子計畫完成統計**：[已完成 X / 共 N 個子計畫，附跨子計畫全局驗證結果]
- **非阻斷延後議題**：[無延後議題，或列出 DI-01..NN 精簡清單與建議處置]
- **待確認事項**：請審閱批次交付成果並裁決延後議題處置方向；確認後將勾選驗收並準備結案
```
