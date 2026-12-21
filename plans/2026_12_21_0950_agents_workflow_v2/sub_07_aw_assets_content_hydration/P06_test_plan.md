# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_07_aw_assets_content_hydration  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態與契約檢核 | 驗證 6 規範、16 模板、21 技能與 25 參考檔通過 5 模組 `dev check --all --strict`（0 fails, 0 warns，零孤兒參考檔、零未註冊 locale 鍵、零無效 `skill://` 子路徑） | FR-01, FR-02, FR-03, FR-04, FR-05, EC-01, NFR-01 | `dev check --all --strict` & `aw compile` |
| **FT-02** | 多宿主 E2E 測試 | 驗證 `agents-workflow` 18 通用技能 + 4 宿主（`antigravity`/`claude`/`opencode`/`codex`）0 警告編譯與編譯後模板門禁 E2E | FR-01, FR-02, FR-03, FR-04, EC-01 | `dev test agents-workflow -k test_base_assets_e2e --all-scopes` |
| **FT-03** | 多宿主與條件裁枝 E2E | 驗證 `agents-workflow-coding` 4 宿主 21 技能 0 警告編譯、`subagents="off"` 自動裁枝且保留 `blind-subagent` 與全量 `S01..S08` 門禁通過 | FR-01, FR-02, FR-05, EC-02, NFR-01 | `dev test agents-workflow-coding --all-scopes` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev check --all --strict` 5/5 PASS (0 fails, 0 warns); `aw compile` PASS (`artifacts=69, skills=21, warnings=0`) | 2026-12-21 13:48 |
| **FT-02** | `Passed` | `agents-workflow` 26/26 PASS on Windows native NTFS (`230,454ms`, `0 ResourceWarning`) after adding per-compile content-keyed `region_cache` in `compiler.py` and `@e2e_test`/`@test_timeout(90000)` on 4 multi-call E2E tests | 2026-12-21 14:37 |
| **FT-03** | `Passed` | `agents-workflow-coding` 6/6 PASS on Windows native NTFS (`242,188ms`, `0 ResourceWarning`) | 2026-12-21 14:26 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者於 Windows 原生 NTFS 環境執行 `sub_06` + `sub_07` 統一總驗收（`dev check --all --strict`、`dev test agents-workflow --all-scopes`、`dev test agents-workflow-coding --all-scopes`、`aw compile` 與物化內容抽檢） | `[測試通過]` | 開發者於 Windows 原生實機全綠驗收通過：`dev check --all --strict` 5/5 PASS、`agents-workflow` 26/26 PASS (`230.5s`)、`agents-workflow-coding` 6/6 PASS (`242.2s`)、`aw compile` PASS (69 artifacts / 21 skills / 0 warnings)、`aw workflow list` 正常 |
