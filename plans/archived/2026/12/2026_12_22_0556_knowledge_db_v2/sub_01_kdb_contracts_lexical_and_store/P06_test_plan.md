# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_01_kdb_contracts_lexical_and_store  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 驗證 `MultilingualTokenizer` 中英混切、停用詞與四欄獨立 `avgdl` BM25 / `last_segment` Exact Match / `has_exact` 覆蓋豁免 | FR-03 | `sub_04` `test_lexical_and_lexicon.py` |
| **FT-02** | 單元測試 | 驗證雙源詞典疊加、雙向 `synonyms` 反向展開、單向 `aliases`、Max-Weight Retention 與 `DN/DR-XX` 攔截、基底不可刪 | FR-04, EC-01, EC-02 | `sub_04` `test_lexical_and_lexicon.py` |
| **FT-03** | 整合測試 | 驗證 SQLite WAL 六表讀寫、`file_spaces` 多空間引用計數防誤刪與 `(file_path, fqn, kind, text_hash, model_name)` 向量零碰撞繼承 | FR-05, EC-03, EC-04 | `sub_04` `test_store_and_sync.py` |
| **ET-01** | 契約靜態檢核 | 驗證 `sdk.py`、`config.py` 與 `manifest.json` 通過靜態純淨度與合規檢核（全模組驗收於 `sub_04`） | FR-01, FR-02, NFR-01 | `py_compile` + `sub_04` `dev check --strict` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | 已於 `sub_04` `test_lexical_and_lexicon.py` 與 Windows 原生 `dev test knowledge-db --all-scopes` 驗證通過 | 2026-12-22 |
| **FT-02** | `Passed` | 已於 `sub_04` `test_lexical_and_lexicon.py` 與 Windows 原生 `dev test knowledge-db --all-scopes` 驗證通過 | 2026-12-22 |
| **FT-03** | `Passed` | 已於 `sub_04` `test_store_and_sync.py` 與 Windows 原生 `dev test knowledge-db --all-scopes` 驗證通過 | 2026-12-22 |
| **ET-01** | `Passed` | 已於 `sub_04` `dev check --all --strict` 6/6 PASS（0 fails / 0 warns）驗證通過 | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 依母傘授權 `sub_01`～`sub_04` 批次連續推進，統一於 `sub_04` 執行 Windows 原生總驗收 | `[跳過/免測]` | 母傘批次預授權，收斂至 `sub_04` 統一驗收 |
