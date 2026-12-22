# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_02_kdb_embedding_sync_and_retrieval  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 驗證 `_preprocess_text()`、離線探針、壞 `.onnx` 負快取與 10 符號探針熔斷與假嵌入器可注入純淨度 | FR-01, NFR-01 | `sub_04` `test_embedding_and_retrieval.py` |
| **FT-02** | 整合測試 | 驗證 L1+L0 分塊同步、Markdown `parts["body"]`/`doc_section`、空符號檔清零、心跳 TTL 容差與 `DN-32` 降級 | FR-02, EC-03, EC-04 | `sub_04` `test_store_and_sync.py` |
| **FT-03** | 單元測試 | 驗證 Selector 防誤觸、`0.5/0.5` RRF、`>=0.70` 餘弦底噪、`max + 0.2 * sum` 與 `[GUARD]` 頂部渲染 / `--json` 純淨 | FR-03, EC-01, EC-02 | `sub_04` `test_embedding_and_retrieval.py` |
| **FT-04** | 單元測試 | 驗證三級視圖、`limit="auto"` 斷崖截斷、`3500/6000/7000/8000` 階梯衰減與雙重 `UniversalRedundancyFilter` | FR-04 | `sub_04` `test_embedding_and_retrieval.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | 已於 `sub_04` `test_embedding_and_retrieval.py` 與 Windows 原生實機驗證通過 | 2026-12-22 |
| **FT-02** | `Passed` | 已於 `sub_04` `test_store_and_sync.py` 與 Windows 原生實機驗證通過 | 2026-12-22 |
| **FT-03** | `Passed` | 已於 `sub_04` `test_embedding_and_retrieval.py` 與 Windows 原生實機驗證通過 | 2026-12-22 |
| **FT-04** | `Passed` | 已於 `sub_04` `test_embedding_and_retrieval.py` 與 Windows 原生實機驗證通過 | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 依母傘批次預授權，收斂至 `sub_04` Windows 原生統一驗收 | `[跳過/免測]` | 母傘批次預授權 |
