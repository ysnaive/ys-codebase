# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_03_kdb_governance_entry_and_aw_assets  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元/整合測試 | 驗證 BOM/CRLF 雙表分流、`SKILL.md` 歸未託管、GFM Slug、`D1`~`D4`（含 `file:///`、`AST_TRAVERSE_EDGES_REF` 繼承鏈與零誤報） | FR-01, EC-01, EC-02 | `sub_04` `test_governance_and_e2e.py` |
| **FT-02** | 端到端測試 | 驗證 13 CLI `@task`、`@{kdb.spaces_table}()`、`kdb.sync_docs` 停駐提醒＋簽章＋防偽重驗零死鎖與無 `aw` 孤立載入 | FR-02, FR-03, EC-03, EC-04 | `sub_04` `test_governance_and_e2e.py` |
| **RT-01** | 靜態合規檢核 | 驗證 `core_v2/yscb.py dev check knowledge-db --strict` 0 fails / 0 warns | NFR-01 | `sub_04` `dev check --strict` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | 已歸戶至 `sub_04` `test_governance_and_e2e.py` 並於 Windows 原生實機驗證通過 | 2026-12-22 |
| **FT-02** | `Passed` | 已歸戶至 `sub_04` `test_governance_and_e2e.py` 並於 Windows 原生實機驗證通過（含 Python 3.11 `default_factory` 修復重驗） | 2026-12-22 |
| **RT-01** | `Passed` | 已於 `sub_04` `dev check --all --strict` 6/6 PASS（0 fails / 0 warns）驗證通過 | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 依母傘批次預授權，收斂至 `sub_04` Windows 原生統一驗收 | `[跳過/免測]` | 母傘批次預授權 |
