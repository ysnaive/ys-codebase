# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_04_kdb_tests_and_scenarios_e2e  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 雙語分詞、四欄獨立 `avgdl` BM25、`last_segment` 2.0x、`has_exact` 豁免、雙向同義詞 `0ms` 展開與 `DN/DR` 攔截 | FR-01 | `core_v2/yscb.py dev test knowledge-db --all-scopes -k test_lexical_and_lexicon` |
| **FT-02** | 整合測試 | SQLite 六表、`file_spaces` 多空間引用計數清理、`fqn` 向量繼承、空符號檔清零、零號公理重建與心跳 TTL 容差 | FR-02 | `core_v2/yscb.py dev test knowledge-db --all-scopes -k test_store_and_sync` |
| **FT-03** | 單元/整合測試 | `_preprocess_text()`、壞 `.onnx` 負快取、10 符號探針熔斷、Selector 防誤觸、0.5/0.5 RRF、`[GUARD]`、`DN-32` 降級與雙重去重／階梯衰減 | FR-03 | `core_v2/yscb.py dev test knowledge-db --all-scopes -k test_embedding_and_retrieval` |
| **FT-04** | E2E 測試 | `S01`~`S06` 全場景、BOM/CRLF 雙表、`D1`~`D4`（含 `file:///` 與 `AST_TRAVERSE_EDGES_REF` 繼承鏈）、`@{kdb.spaces_table}()`、`kdb.sync_docs` 停駐／簽章／防偽重驗與無 `aw` 孤立載入 | FR-04 | `core_v2/yscb.py dev test knowledge-db --all-scopes -k test_governance_and_e2e` |
| **RT-01** | 合規與全量回歸 | `dev check --all --strict` 6/6 全綠（含首次打包安裝後重檢）、`verify_repo_meta.py` 2/2 全綠與全量 `dev test knowledge-db --all-scopes` | NFR-01, EC-01 | `core_v2/yscb.py dev check --all --strict` & `dev test knowledge-db --all-scopes` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `test_lexical_and_lexicon.py` 3/3 PASS（含中英混切、四欄 BM25、`last_segment` 2.0x、docstring 非 exact、ASCII 詞典詞界、雙向 `synonyms`、`DN/DR` 拒絕） | 2026-12-22 |
| **FT-02** | `Passed` | `test_store_and_sync.py` 1/1 PASS（`fqn` 零碰撞向量繼承、多空間引用計數 `clean_space`、心跳 TTL 0ms 降級、冷啟動 10 符號探針熔斷 `10/15` 與 `DN-32` 降級） | 2026-12-22 |
| **FT-03** | `Passed` | `test_embedding_and_retrieval.py` 5/5 PASS（前處理、壞 `.onnx` 負快取、Selector 防 NL 誤觸、0.5/0.5 RRF、`>=0.70` 底噪、`[GUARD]`、雙重去重與斷崖／階梯衰減） | 2026-12-22 |
| **FT-04** | `Passed` | Windows 原生 NTFS + Python 3.11 實機驗證 `15/16 PASS` + 補齊 `entry_dtos.py` Python 3.11 `default_factory` 修復後重驗 `test_optional_agents_workflow_fallback_loadable` `1/1 PASS`（總計 `16/16 PASS`，`0 ResourceWarning`） | 2026-12-22 |
| **RT-01** | `Passed` | `dev check --all --strict` 6/6 PASS（0 fails, 0 warns）、`aw compile` PASS（72 artifacts, 23 skills, 0 warnings）、`verify_repo_meta.py` 2/2 PASS、Pre-UX 盲眼審查 Round 2 (`3c19f7b8`) `REVIEW_STATUS: PASSED`（10/10 Must-Fix 清零） | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者於 Windows 原生環境執行 `python -O -B -W error::ResourceWarning core_v2/yscb.py dev test knowledge-db --all-scopes --no-build --no-check` 與 `dev check --all --strict` 全數通過 | `[測試通過]` | 2026-12-22 Windows 原生 `dev check --all --strict` 6/6 PASS、`dev test knowledge-db` 16/16 PASS、`install knowledge-db@build --force` 完成，開發者確認通過結案 |
