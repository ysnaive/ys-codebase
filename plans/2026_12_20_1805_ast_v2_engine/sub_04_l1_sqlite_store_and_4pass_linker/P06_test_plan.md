# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：L1 SQLite WAL 五表持久化、4-Pass 確定性連結與兩段式增量重連 (`sub_04_l1_sqlite_store_and_4pass_linker`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 驗證 4-Pass Linker 循環繼承安全收斂、Barrel 匯出追蹤、`partial` 折疊與 `.hpp`/`.cpp` `DECLARES` 綁定 | FR-02, EC-03 | `test_l1_store_and_linker.py::TestLinker4PassLogical::test_cyclic_inheritance_barrel_and_partial_folding` |
| **FT-02** | 整合測試 | 驗證 S06 `rebuild` -> `noop` -> `body_only` -> 刪檔後 `contract_relink` 斷鏈癒合 -> `--rebuild` 全量 SQLite 數學等價與同名檔隔離 | FR-01, FR-03, EC-01, EC-02, EC-04 | `test_l1_store_and_linker.py::TestL1SyncAndS06Healing::test_s06_body_only_contract_relink_healing_and_rebuild_parity` |
| **RT-01** | 跨界回歸 | 驗證 Core 2.0 `system_module.py:2889` 修正 `SpacePath.rel_path` 後刪檔 `scan`/`diff` 不拋 `AttributeError` 與 Gate 0 全綠 | NFR-01 | `core/tests/test_surface_sdk.py::TestSurfaceSdk::test_space_scan_and_diff_deleted_space_path` + `test_core_architecture.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `/tmp` 艙內 `dev test ast`（含 `dev check ast` 0 fail / 0 warn）19 passed, 0 failed, `0 ResourceWarning` | 2026-12-21 |
| **FT-02** | `Passed` | 同上，`T0`/`noop`/`T1 body_only`/`T2 contract_relink 癒合`/`T3 rebuild 等價` 全數通過 | 2026-12-21 |
| **RT-01** | `Passed` | `dev test core --no-check -k test_core_architecture` (8/8) 與 `test_space_scan_and_diff_deleted_space_path` 全綠 | 2026-12-21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows NTFS 實機 `ast sync` 與 `ast status` 體驗 | `[跳過/免測]` | 依長任務授權延後至 `sub_06 P06` 統一驗收 |
