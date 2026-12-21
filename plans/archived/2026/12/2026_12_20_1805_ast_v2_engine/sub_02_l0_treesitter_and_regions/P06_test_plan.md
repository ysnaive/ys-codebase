# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：L0 通用雙層 Tree-sitter 驅動、語法區段引擎與 7 內建語言自我注入 (`sub_02_l0_treesitter_and_regions`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 查詢編譯 | 15 份 `.scm` / `.regions.scm` 對 `tree-sitter 0.26` 全部 7 語言（含 `tsx` 與 `markdown` 行內層）零錯編譯 | FR-04, NFR-01 | 實機 `ts.Query` 驗證與 `ast status` 探測 7 grammars |
| **FT-02** | 整合測試 | Python 接收者預扣、可見度規則、`parts` 座標與三顆正交雜湊恆等性 | FR-01, FR-03, FR-05 | `test_l0_treesitter_and_regions.py::test_python_receiver_deduction_visibility_and_three_hashes` |
| **FT-03** | 整合測試 | C# `file_scoped_namespace`/`partial`/多載 ID、C++ `access_specifier`/類別外 `::`、TSX `grammar_by_extension` | FR-01, EC-03 | `test_l0_treesitter_and_regions.py::test_csharp_eof_namespace_overloads_and_cpp_out_of_line_visibility` |
| **FT-04** | 整合測試 | Markdown 雙層 `.regions.scm`（`S03`）、`parent_index`、圍欄切片免落檔重解析與批次上限／未知語言防禦 | FR-02, EC-01, EC-02, EC-04 | `test_l0_treesitter_and_regions.py::test_markdown_dual_layer_regions_and_fence_inline_reparse` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | 15/15 `.scm` 零錯編譯；`dev check ast` (13 files, 0 fail/0 warn)；`ast status` 回報 7 grammars available | 2026-12-20 |
| **FT-02** | `Passed` | `dev test ast -k test_l0_treesitter_and_regions` 3/3 PASSED (含全數 15/15 案例，0 ResourceWarning) | 2026-12-20 |
| **FT-03** | `Passed` | C# / C++ / TSX 深水區案例全綠 | 2026-12-20 |
| **FT-04** | `Passed` | Markdown 雙層 `parent_index`、圍欄內聯重解析與 `CODEC_VALIDATION_FAILED` 攔截全綠 | 2026-12-20 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生環境實機驗收 L0 7 語言與 Markdown 區段 | `[跳過/免測]` | 依長任務授權統一收口至 `sub_06 P06` 實機驗收 |
