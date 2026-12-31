# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元與併發測試（新增／拆分） | `ast` `(ts_language, value)` 防 ABA、`_region_cache` 併發淘汰、`is_pure_non_code_delta >= 500`、跨空間同名 `grep`、非 LF 偏移、`STORAGE_CORRUPT`、`max_batch_size`、外部 donor 實跑 `L0Service` | FR-01, FR-02 | `yscb/source/ast/tests/{test_l0_treesitter_and_regions,test_l0_custom_outline_slicer,test_l1_linker,test_l1_store_and_sync,test_l1_queries_and_cli,test_e2e_scenarios_and_extensions,test_sdk_and_registry}.py` |
| **FT-02** | 單元與整合測試（新增／拆分） | `knowledge-db` `list_files`/`read_bytes` 失敗阻擋清庫與 watermark、`ast_sync_ok=False` 守門、聯集 `/docs` 簽章、D4 同名型別 FP 與重複目錄 FN 雙修、顯示文字 `file:///` 與 UNC、Rust `::`、`_ProbeMod.on_close()`、5 支降級 DTO 對齊 | FR-03, FR-04 | `yscb/source/knowledge-db/tests/{test_store_and_sync,test_lexicon,test_governance_unit,test_kdb_e2e}.py` |
| **RT-01** | 全量回歸與文檔守門 | `ast` / `knowledge-db` 預設軌與 E2E 測試、全倉 `dev check --all --strict`、`kdb docs check --strict`、`doctor` | NFR-01 | `python yscb.py dev check --all --strict`、`python yscb.py dev test ast -j 2`、`python yscb.py dev test knowledge-db -j 2`、`python yscb.py kdb docs check --strict`、`python yscb.py doctor` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `python yscb.py dev test ast -j 2` -> `61/61 [PASS]`；E2E `TestCli13SubcommandsAndBodyOnlyE2E` -> `2/2 [PASS]` | 2026-12-30 20:30 |
| **FT-02** | Passed | `python yscb.py dev test knowledge-db -j 2` -> `25/25 [PASS]`；`--e2e` -> `1/1 [PASS]` | 2026-12-30 20:30 |
| **RT-01** | Passed | `dev check --all --strict` 10/10 `[PASS]`；`kdb docs check --strict` 48 份 `errors=0, warns=0`；`doctor` `[OK]` | 2026-12-30 20:30 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依據已簽核之母計畫 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼停靠豁免授權，本中繼子計畫標記 `[跳過/免測]`，統一留待母計畫 `aw.batch-review` 總驗收。
