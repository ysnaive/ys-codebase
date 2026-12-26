# Phase 07：完工總結與雙層文檔結案契約 (`code.p07`)

本手冊定義 `code.p07` 三步結案管線、雙層文檔對齊（`docs/` + Docstrings）、`DESIGN_NOTES.md` 防膨脹公理、`IDLE` 待結算狀態提醒與發布／歸檔權限邊界。

```markdown
code.p07 三步結案檢核表：
- [ ] 步驟 1（雙層文檔對齊）：觸發 standards-docs 技能，依 P04 盤點同步中觀 docs/ 與微觀 Public API Docstrings
- [ ] 步驟 2（撰寫結案報告）：落檔 P07_walkthrough.md，檢核 P05 偏差全數閉環、勾選全部檢核項 [x] 並提供推薦 Commit
- [ ] 步驟 3（最終合規守門與收口分流）：確認零死代碼／零工單註解殘留並執行 @{task}("agents-workflow.plan_check") 過站；若開發者已於 P06 或當輪明示「最終結案／封口」，直接單行串接 `@{task}("agents-workflow.plan_check") && @{task}("agents-workflow.plan_add") aw.close && @{task}("agents-workflow.plan_check")` 封口至 CLOSED 後回報結案卡；否則停駐 IDLE 呈遞完工卡並 End Turn
```

## 1. 雙層文檔對齊規範 (Two-Tier Doc Alignment)

執行文檔更新前必須觸發 @{skill}("standards-docs")（並參照其掛載之 `coding-docs.md`），按「中觀 `docs/` + 微觀 Docstrings」兩層載體精確對齊：
1. **中觀知識庫 (`docs/`) — 優先更新載體、實讀核對鐵律與 `DESIGN_NOTES.md` 防膨脹公理**：
   - 優先更新模組手冊（`docs/<Category>/README.md`）或專題架構手冊（`docs/<Category>/<topic>.md`），嚴禁在 `docs/` 複製貼上大段實作碼。
   - **實讀核對鐵律（填 `[免更]` 前強制必查）**：於 `P07_walkthrough.md` 的 `docs/` 列填寫「免更」前，**必須實際讀取並檢核**所有涵蓋本次異動源碼模組之既有 `docs/` 檔案正文，凡文字敘述、表格欄位、預設行為或介面契約與最新實作不符者一律同步修訂。
   - **`DESIGN_NOTES.md` 防膨脹公理 (Anti-Bloat Axiom)**：`DESIGN_NOTES.md` 僅限收錄「高度特例、反直覺工程妥協或架構手冊無法直觀看出的防坑取捨」，嚴禁淪為一般功能介紹或流水帳傾倒區。
2. **微觀源碼註解 (Docstrings & Why-Driven Comments)**：
   - 確認所有新增／變更 Public API 皆具完整 Docstring（職責、參數、回傳、顯式例外），複雜邏輯具 Why-Driven 動機註解，且零殘留 `FR-XX`/`DR-XX`/`EC-XX`/`REV-XX` 工單標籤或除錯輸出。
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")

## 2. 條件式支柱三二度冷眼盲審

- **情況 A（常規結案，免派子代理）**：若 `code.p06` 人工／UX 驗收期間**未改動源碼與測試**（或僅局部單軸微調），無需派發子代理，直接由主代理完成雙層文檔對齊與結案自檢。
- **情況 B（UX 期間發生跨模組／跨類別正交改動）**：強制依 `@{path}("aw.standard://BlindSubagentStandards.md")` 與 @{skill}("blind-subagent") 派發唯讀盲審子代理二度靜態複審，確認即時修正未引入敷衍修補或破壞架構契約後再落檔結案。
@{if.end}()

## 3. 結案報告、`IDLE` 狀態與 `aw.close` / 發布邊界

- **產物與守門 (`gate_p07`)**：依範本 `@{path}("aw.template://P07_walkthrough.tmpl.md")` 產出 `P07_walkthrough.md`，確認 `P05` 偏差表全數閉環、**變更檔案清單逐檔完整列舉（嚴禁折疊省略為 `...(N 檔)`）**、**驗證摘要據實標註最終實測範圍（改動生產碼後僅跑局部復驗者，嚴禁將其洗白為前次全量「100% 通過」）**、雙層文檔與代碼清理檢核方框皆勾選 `- [x]`（未勾選停駐 `IN_PROGRESS`）、附上 Conventional Commits 格式推薦訊息，並實機執行 `@{task}("agents-workflow.plan_check")` 過站。
- **`IDLE` 態與顯式 `aw.close` 結案分流**：`code.p07` 通過後，若計畫序列尚未包含 `aw.close`，計畫將處於 **`IDLE` 狀態（尚未正式封口）**。
  - **開發者已明示最終結案／封口**：無須停在 `IDLE`，於本輪直接執行 `@{task}("agents-workflow.plan_add") aw.close` 並過站 `@{task}("agents-workflow.plan_check")` 正式封口至 `CLOSED` 後，再呈遞完工結案卡並 End Turn。
  - **開發者未指示最終封口（僅完成 P07）**：停駐 `IDLE` 呈遞下方完工卡詢問後續動作（仍可依需求原地 `@{task}("agents-workflow.plan_add") aw.revision` 追加表層微調，或擇時補跑 `aw.close`）。
- **嚴禁越權動作**：
  - **嚴禁自主升版或對外發布**：未獲開發者明確指令，絕不擅自變更版本號或執行正式打包發布。
  - **嚴禁擅自歸檔計畫**：計畫目錄預設留存原位，未獲指示絕不執行 `@{task}("agents-workflow.plan_archive")`。
- **存量技術債自然銜接**：若發現存量結構累積跨檔耦合，可於完工卡建議開發者擇期顯式呼叫 @{skill}("code-audit") 或以 @{skill}("todo") 記帳。

@{slot}("CODE_P07_GUIDES")

## 4. Phase 07 結束 Checkpoint

```markdown
### 🎉 code.p07 開發成果已完工
- **產出文件**：`plans/{plan_name}/P07_walkthrough.md`、`plan.md`
- **完工摘要**：核心交付摘要 / 雙層文檔對齊與 `@{task}("agents-workflow.plan_check")` 通過
- **推薦 Commit**：`[type(scope): concise summary]`
- **後續動作**：計畫現處 `IDLE` 態（若尚未跑 `aw.close`），可依指示追加 `aw.revision` 微調，或執行 `aw.close` 正式結案／commit／歸檔。
```
