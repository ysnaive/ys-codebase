# Phase 03：介面與例外契約規格 (`code.p03`)

本手冊定義 `code.p03` 階段之公開介面型別契約、顯式例外規範、Signature-Only 鐵律與 Bottom-Up 實作拓撲順序。

```markdown
code.p03 執行檢核表：
- [ ] 1. 對照 P01 (FR/EC) 與 P02 組件邊界，定義所有新增／異動公開與跨模組介面簽名
- [ ] 2. 寫明每個介面之前置條件 (Pre-conditions)、後置保證 (Post-conditions) 與顯式例外契約
- [ ] 3. 排定 Bottom-Up 無環依賴實作順序 (DAG)，作為 P04/P05 任務拆解骨幹
- [ ] 4. 寫入產物並執行 @{task}("agents-workflow.plan_check") 過站，呈遞極簡狀態卡後立即 End Turn
```

## 1. 產物載體與核心紅線

- **載體**：逐項分檔寫 `P03_api_spec.md`（範本 `@{path}("template://P03_api_spec.tmpl.md")`）；連續推進寫 `P{XX}-{YY}_auto.md` `§3`。
- **Signature-Only 鐵律**：`P03` 僅允許定義類別、DTO、函式簽名（完整 Type Hints）、前置／後置不變量與例外契約，**嚴禁在規格檔預先貼入函式內部實作程式碼本體**，防止浪費 Token 與規格和實作脫節。
- **顯式例外契約**：必須明確宣告錯誤碼或自定義例外型別與觸發條件，嚴禁使用模糊泛型例外或設計靜默吞錯（Silent Catch）之契約。

## 2. 三大章節撰寫規範

1. **§1 介面契約清單 (Interface Inventory)**：列出所有新增／異動之類別、函式、DTO 或 CLI 介面、所屬檔案路徑、存取層級與單一職責摘要。
2. **§2 核心 API 簽名與詳細規格 (Method Signatures & Contracts)**：
   - 完整型別簽名（含唯讀集合保級，如 `Sequence[T]` / `tuple[T, ...]` / `IReadOnlyList<T>`）。
   - 參數前置條件、回傳值與狀態變更後置條件、顯式錯誤與例外契約。
   - 階段決策（`[P03:DR-XX]`）：記錄介面命名、相容性或序列化格式決策。
3. **§3 依賴拓撲與實作順序 (Implementation Topology)**：依「基礎資料結構與常數 → 底層純運算與核心組件 → 門面 SDK／CLI 整合」排出嚴格 Bottom-Up 無環順序，確保實作期可按步就班驗證。

@{slot}("CODE_P03_GUIDES")

## 3. Phase 03 結束 Checkpoint

實機跑過 `@{task}("agents-workflow.plan_check")` 後，對話僅呈遞極簡狀態卡並**立即 End Turn**：

```markdown
### 🔌 code.p03 介面與例外契約已落檔
- **產出文件**：`plans/{plan_name}/P03_api_spec.md`（帳本：`plan.md`）
- **契約摘要**：新增／異動介面 `[N]` 組 / 關鍵例外契約與決策 `[P03:DR-XX]` / Bottom-Up 順序摘要
- **待確認事項**：請確認 API 簽名與例外契約，是否推進至 `code.p04`（實作計畫與文檔衝擊定稿）？
```
