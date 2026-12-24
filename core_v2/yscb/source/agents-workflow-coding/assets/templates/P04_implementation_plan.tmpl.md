# 實作步驟與文檔衝擊規劃 (Implementation Plan)

> **建立日期**：[YYYY-MM-DD]  
> **計畫帳本**：[plan.md](./plan.md)  

@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)> **左移追溯守門**：於獨立拆分模式執行 `code.p04` 時，`@{task}("agents-workflow.plan_check")` 將強制核驗 `P01_requirements_spec.md` 之活躍 `FR/EC/NFR` 皆已映射至 `P06_test_plan.md`；請於動刀前完成測試追溯左移與雙層文檔衝擊盤點。
@{if.else}()> **動刀前規劃守門**：於獨立拆分模式執行 `code.p04` 時，請於動刀前完成實作拓撲步驟、建置／手測驗證規劃與雙層文檔衝擊盤點。
@{if.end}()

---

## 1. 實作依賴拓撲與分步規劃 (Implementation Steps)

- **TASK-01**：[待填寫：依 Bottom-Up 拓撲順序之首個實作步階與驗收檢查點]
- **TASK-02**：[待填寫：後續整合、邊界防護與自動化測試步階]
- **架構靈魂拷問 — 尖銳問題**：[待填寫：最易引發回歸、競態、狀態撕裂或相容性破壞之風險假設]
- **架構靈魂拷問 — 防護解法**：[待填寫：對應之防禦設計、不變量約束或測試鎖定方案]

---

## 2. 雙層文檔衝擊與交付規劃 (Documentation Impact Plan)

> **雙層對齊範圍**：涵蓋中觀知識庫（`docs/` 模組手冊、專題手冊與 `DESIGN_NOTES.md`）與微觀源碼公開介面 Docstrings；無反直覺妥協時 `DESIGN_NOTES.md` 填「免更」。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | [文檔路徑或免更] | New / Modify / 免更 | [待填寫：架構圖、契約流程或使用說明] |
| **中觀 (`DESIGN_NOTES.md`)** | [文檔路徑或免更] | Modify / 免更 | [待填寫：反直覺設計妥協與防坑邊界，無則填免更] |
| **微觀 (Docstrings)** | [源碼檔案] | Modify | [待填寫：公開 API Docstring 與 Why-Driven 不變量註解] |

---

## 3. 動刀前合規檢核 (Pre-Code Analyze Gate)

- [ ] 需求對齊與排除邊界 100% 鎖定（`FR-XX`/`EC-XX`/`NFR-XX` 皆有對應契約@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)與 `P06` 測試追溯@{if.else}()與 `P06` 驗證項目@{if.end}()）
- [ ] 已查重既有組件不重造輪子，且設計符合 `CodeQualityStandards.md`（無過度設計、無循環依賴、零工單編號註解）
- [ ] 雙層文檔衝擊清單與實作拓撲步驟已盤點完成
