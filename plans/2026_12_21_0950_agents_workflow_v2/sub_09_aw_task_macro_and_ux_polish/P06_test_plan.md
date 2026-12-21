# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：AW 2.0 編譯巨集 `@{task}`、`cli_prefix: "auto"` 入口自動推算與 Round 2 UX 微打磨  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 驗證 `@{task}` 四檔輸出（`cmd` / `usage` / `brief` / `full`、無自動反引號）、`alias=True/False`、`core.*` 無群組前綴與 `AwConfig.cli_prefix` 四種地形（平坦、巢狀 `core_v2`、父層 `../`、顯式覆寫） | FR-01, FR-02, NFR-01 | `test_foundation_and_markdown.py::TestAwFoundationPrimitives.test_macro_task_four_details_cli_prefix_and_static_guards` |
| **ET-01** | 邊界測試 | 驗證靜態防斷鏈（`sdk_only`、空 `command_path`、不存在 Task、未安裝模組、非法 `detail` 皆報 Error）、Windows 跨磁碟安全回退與 `DonorCompileOverlay.donor_tasks_index` 透傳驗證 | FR-03, EC-01, EC-02, EC-03, EC-04 | `test_foundation_and_markdown.py::TestAwFoundationPrimitives.test_macro_task_four_details_cli_prefix_and_static_guards` |
| **RT-01** | 合約與編譯守門 | 五模組 `dev check --all --strict`、`aw compile`、`aw list macros`、`aw release` 與 `verify_repo_meta.py` 全量驗證（0 Errors / 0 Warnings） | FR-04, NFR-02 | `python3 -O -B core_v2/yscb.py --cold dev check --all --strict && aw compile && aw release` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / ET-01** | `Passed` | `dev test agents-workflow --no-build --no-check -j 1 -k test_macro_task_four_details_cli_prefix_and_static_guards`：1/1 Passed（15,910ms，0 ResourceWarning） | 2026-12-21 16:27 |
| **RT-01** | `Passed` | 盲眼審計子代理全掃 68 份資產並補遷全數 48 檔殘留（0 漏網）；`dev check --all --strict` 5/5 PASS（0 fails, 0 warns）；`aw compile` PASS（69 artifacts, 21 skills, 0 warnings）；`aw list macros` 9/9 註冊；`aw release` PASS；`verify_repo_meta.py` 2/2 PASS；`Daemon: offline` | 2026-12-21 16:38 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 依開發者指示經盲眼子代理掃描確認零漏遷硬編碼 CLI 後免測結案並提交（仍保留 Windows 原生全量回歸指令供後續隨時覆核） | `[跳過/免測]` | 開發者授權掃描無漏遷後直接結案＋commit |
