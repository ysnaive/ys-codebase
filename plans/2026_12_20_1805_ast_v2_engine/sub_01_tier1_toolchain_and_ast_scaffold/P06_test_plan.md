# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Tier 1 測試沙盒基建與 ast 2.0 骨架契約 (`sub_01_tier1_toolchain_and_ast_scaffold`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | Tier 1 環境雜湊正規化與群組切分（`TestTier1VenvIdentity`） | FR-01 | `dev test dev -k test_runner` (`/tmp`) |
| **FT-02** | 靜態 / 契約 | `dev check dev`、`dev check ast`（0 FAIL / 0 WARN）與 `dev build ast` 三契約編譯 | FR-02, NFR-01 | `yscb.py --cold dev check dev/ast && dev build ast` |
| **FT-03** | 單元測試 | `import ast` 防遮蔽、`yscb.ast.sdk` 型別同一、`Span` 換行收斂、`SymbolDetail` 鑑別與 `parse_selector` 矩陣 | FR-03, EC-02, EC-03, NFR-02 | `dev test ast` (`TestSdkIdentityAndSpan`, `TestParseSelector`) |
| **FT-04** | 整合 / 沙盒 | `GrammarRegistry` `lang_id`/副檔名雙索引、`aw-markdown` `extensions=()`、`tree-sitter 0.26` `QueryCursor` 與 Tier 1 影子 `.venv` `ast.status` 實機調用 | FR-01, FR-04, EC-01, EC-04 | `dev test ast` (`TestGrammarRegistry`, `TestAstStatusWorkspace`, `<auto-contract>`) |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev test dev -k test_runner` 5/5 PASSED (28.3s, 0 ResourceWarning) | 2026-12-20 |
| **FT-02** | `Passed` | `dev check dev` (27 files, 0 fail/0 warn)、`dev check ast` (6 files, 0 fail/0 warn)、`dev build ast` Tier 1 12 files 三契約通過 | 2026-12-20 |
| **FT-03** | `Passed` | `TestSdkIdentityAndSpan` + `TestParseSelector` 全綠 | 2026-12-20 |
| **FT-04** | `Passed` | `dev test ast` 12/12 PASSED (6.1s, 含 Tier 1 影子 `.venv` `ast.status` 與 `QueryCursor`, 0 ResourceWarning) | 2026-12-20 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生 NTFS 執行 `dev test ast` 與 `ast status` | `[跳過/免測]` | 依 2026-12-20 長任務授權，中間人工 UX 統一收口至 `sub_06 P06` 實機驗收 |
