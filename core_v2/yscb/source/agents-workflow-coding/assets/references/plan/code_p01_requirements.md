# Phase 01：需求規格轉譯契約 (`code.p01`)

本手冊定義 `code.p01` 階段之需求分類、剛性軟體追溯起點、防範疇蔓延紀律與過站守門規範。

```markdown
code.p01 執行檢核表：
- [ ] 1. 讀取已定案之 discuss_*.md 與範本 P01_requirements_spec.tmpl.md
- [ ] 2. 1:1 轉譯已確認之 DR-XX 決策，編列具客觀驗收條件之 FR-XX / EC-XX / NFR-XX
- [ ] 3. 核對有無未定義邊界或歧義（若有立即停手提問，嚴禁臆測或私自夾帶功能）
- [ ] 4. 寫入產物並執行 @{task}("agents-workflow.plan_check") 過站，呈遞極簡狀態卡後立即 End Turn
```

## 1. 產物載體與守門契約

- **載體**：逐項推進寫 `P01_requirements_spec.md`（範本 `@{path}("template://P01_requirements_spec.tmpl.md")`）；經 @{skill}("auto") 連續推進寫 `P{XX}-{YY}_auto.md` `§1`（同一階段嚴禁並存分檔與合併檔，否則觸發 `[CONFLICT]`）。
- **守門硬條件 (`gate_p01`)**：`P01` 必須包含至少一項有效 `FR-XX`、`EC-XX` 或 `NFR-XX` 需求 ID（否則觸發 `ID_MATRIX` 退件），且清零所有 `[待填寫]` 佔位符與非法絕對路徑。

## 2. 三大需求分類與完整軟體追溯鏈起點

- **1:1 剛性轉譯與零超載 (No Scope Creep)**：僅轉譯前置討論已拍板之需求與決策，嚴禁夾帶未授權擴充或違反排除邊界（Explicitly Excluded）之條目。

| 分類類別 | 標籤格式 | 核心要求與客觀驗收規範 |
| :--- | :--- | :--- |
| **功能需求 (FR)** | `FR-{XX}` | 每項必須寫明客觀可驗證之驗收條件（Acceptance Criteria），禁止模糊主觀形容詞。 |
| **邊界條件 (EC)** | `EC-{XX}` | 覆蓋空值、極值、不存在路徑、逾時、非法格式、例外輸入與並發衝突防禦。 |
| **非功能需求 (NFR)** | `NFR-{XX}` | 具體量化指標（延遲上限、記憶體上限、跨平台相容性或安全隔離約束）。 |

- **完整軟體追溯鏈鎖定 (`DR-XX -> FR/EC/NFR -> ADR -> T-XX -> FT/ET/RT`)**：`P01` 承接前置決策 `DR-XX` 並編列全部活躍 `FR/EC/NFR` ID，依序下傳至 `code.p02`（`ADR`）、`code.p04`/`code.p05`（`T-XX` / `TASK-XX`）與 `code.p06`（`FT/ET/RT`）；任何活躍 ID 遭遺漏均將被下游守門阻斷過站。
- **階段決策 (`[P01:DR-XX]`)**：規格轉譯過程中敲定的細部邊界取捨，同步標註於對應條目或 `plan.md`。

@{slot}("CODE_P01_GUIDES")

## 3. Phase 01 結束 Checkpoint

實機跑過 `@{task}("agents-workflow.plan_check")` 後，對話嚴禁全文轉述，僅呈遞極簡狀態卡並**立即 End Turn**：

```markdown
### 📋 code.p01 需求規格已落檔
- **產出文件**：`plans/{plan_name}/P01_requirements_spec.md`（帳本：`plan.md`）
- **規格摘要**：FR 計 `[N]` 項、EC 計 `[N]` 項、NFR 計 `[N]` 項（關鍵決策 `[P01:DR-XX]`）
- **待確認事項**：請確認規格定義與邊界無誤，是否推進至 `code.p02`（架構設計）？
```
