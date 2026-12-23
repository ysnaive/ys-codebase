# 批次總驗收與延後項裁決報告 (Batch Summary)

> **建立日期**：[YYYY-MM-DD]  
> **狀態帳本**：[plan.md](./plan.md)  

> **門禁說明**：`@{task}("agents-workflow.plan_check")` 將核驗 ① `plan.md` 至少包含 1 個已完成之 `aw.sub-plan` 步階 ② 若母計畫目錄存在非空 `deferred_issues.md`，§2 須完整彙整對應 `DI-XX` 裁決建議 ③ §4 須獲開發者確認後勾選 `- [x]`。

---

## 1. 子計畫交付總覽 (Sub-Plan Deliverables Summary)

| 子計畫 | 採用工作流 | 最終狀態 | 交付摘要與驗證證據 |
| :--- | :--- | :---: | :--- |
| [待填寫：sub_01_slug] | [待填寫：工作流 ID] | [待填寫：CLOSED / SKIPPED（僅限授權 override）] | [待填寫：核心交付產物與通過之驗證摘要] |

---

## 2. 延後議題裁決清單 (Deferred Issues Disposition)

- **非阻斷延後項處置摘要**：[待填寫：逐筆彙整 `deferred_issues.md` 之 `DI-XX` 編號、影響評估與建議處置（追加修復／記入 TODO／轉入路線圖／維持現狀）；若全程無延後項請明載「無延後議題」]

---

## 3. 整體總結與後續建議 (Overall Summary & Follow-Up)

- **全局達成狀況與跨子計畫驗證**：[待填寫：對照 `batch_blueprint.md` 總目標之達成度、跨子計畫整合驗證結果與後續建議]

---

## 4. 批次總驗收簽核 (Batch Acceptance Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 交付成果與延後議題處置清單給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [ ] 確認全體子計畫交付成果與延後議題處置建議，准予完成批次總驗收
