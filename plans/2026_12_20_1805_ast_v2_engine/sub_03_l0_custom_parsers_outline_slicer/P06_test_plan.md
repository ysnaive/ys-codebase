# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：L0 自注入非 Tree-sitter 解析器、後處理管線、大綱與無損切片 (`sub_03_l0_custom_parsers_outline_slicer`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | `html`/`css`/`spice`（`+` 續行、`.subckt`/`.ends`、`.include`、`X` 呼叫）自注入 `parser_task` 與 `ast status` 10 語言就緒 | FR-01, EC-01, NFR-01 | `test_l0_custom_outline_slicer.py::test_html_css_spice_and_markdown_refiner` |
| **FT-02** | 整合測試 | `post_parse_tasks` 批次精煉（`ast.refine_markdown` `REFERENCES` 邊、略過圍欄）與 `query_regions` 零觸發護欄 | FR-02, EC-03 | `test_l0_custom_outline_slicer.py::test_html_css_spice_and_markdown_refiner` + `test_l0_treesitter_and_regions.py` |
| **FT-03** | 整合測試 | `ast.outline`（`-v non-private`、`--no-doc`）與 `ast.slice_parts`（`S01` `SKELETON` 真實 `1-based` 行號跳接、`BODY` 與缺失符號 `exit_code=1`） | FR-03, FR-04, EC-02 | `test_l0_custom_outline_slicer.py::test_outline_filters_and_s01_skeleton_true_line_numbers` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev check ast` (16 files, 0 fail/0 warn)、`ast status` 10 grammars available | 2026-12-20 |
| **FT-02** | `Passed` | `test_l0_custom_outline_slicer` 2/2 PASSED (10.4s, 0 ResourceWarning) | 2026-12-20 |
| **FT-03** | `Passed` | `S01` `outline` 與 `slice -p skeleton` 行號標尺精準吻合，缺符號回傳 `exit_code=1` | 2026-12-20 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生環境實機驗收 `ast outline` 與 `ast slice -p skeleton` | `[跳過/免測]` | 依長任務授權統一收口至 `sub_06 P06` 實機驗收 |
