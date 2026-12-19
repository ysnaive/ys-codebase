# 計畫變更紀錄 (Changelog)

> 功能名稱：Core 2.0 測試套件全面拆細遷入 `core/tests/`、修復 `TODO-38` 與除役 `core_v2/tests/` (`sub_05_core_tests_migration_and_retire`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Completed  
> 模型：Gemini Helium (XHigh)  

> 模板版本：v1.1  

---

> 按時間倒序排列。每條記錄包含日期時間、類型標籤、模型、摘要；「模型」欄記錄該事件當輪平台宣告之模型（原樣照抄，無法確認填 `Unknown`）。

## 變更紀錄

| 日期時間 | 類型 | 模型 | 摘要 |
| :--- | :---: | :--- | :--- |
| 2026-12-19 12:56 | `PHASE` | Unknown | 完成 Phase 07 結案：UX-01 標記免測、建立 P07_walkthrough.md (Completed)、同步 CHANGELOG.md 與 umbrella_overview.md (里程碑 4 完成) |
| 2026-12-19 12:54 | `PHASE` | Unknown | 完成 UX 前三項強化：將 test_metadata_packaging 7 支重型 HTTP/子進程/venv/boundary 測試改標 @e2e_test（日常回歸 62/62 實測 54.02s、0 E2E）、上提並核銷 TODO-38、清除 _harness 3 個既有未用符號與 4 個未用匯入並更新 ROADMAP/handoff/execution 舊參照（靜態掃描 0 問題、verify_repo_meta PASS、metadata_packaging 全量 16/16 通過） |
| 2026-12-19 12:51 | `PHASE` | Unknown | 自 TODO.md 原子拔除立項 (TODO-38) 遷入為 todo.md |
| 2026-12-19 12:31 | `PHASE` | Unknown | 完成第五輪盲審修復：移除 _rc_e2e_suite.py 4 個舊單體入口死碼與 4 個遺留未用匯入；24 檔靜態掃描 0 問題且 test_rc_e2e_a(3/3) 與 test_rc_e2e_b(4/4) 全綠 |
| 2026-12-19 12:24 | `PHASE` | Unknown | 完成第四輪盲審修復：補齊 test_foundation_fs.py POSIX 分支 CORE_SRC_ROOT 匯入、清除 5 檔舊單體入口死碼與 10 個未用匯入、移除 verify_repo_meta.py 重複 sys.path.insert (1,411 行)、同步 P01-05 與 P06；24 檔靜態掃描 0 問題且 6 支受影響測試檔 (83/83) 與 verify_repo_meta.py 全綠 |
| 2026-12-19 12:16 | `PHASE` | Unknown | 完成第三輪盲審清理：移除 test_core_architecture.py 7 個未使用匯入與 2 個死碼類別並更新 docstring、複跑 core_architecture(8/8)/foundation_fs(11/11)/cli_e2e_core_a(2/2) 全綠；勘誤前一筆紀錄 116 支實為 117 支 (113 test_* + 4 Auto-Contract) |
| 2026-12-19 12:02 | `PHASE` | Gemini Helium (XHigh) | 透過 /auto 完成 sub_05 P01-05_auto.md 與 P06 規格、TODO-38 修復、116 支測試拆細遷移與除役驗證 |
| 2026-12-19 11:13 | `PHASE` | Gemini Helium (XHigh) | 開立 `sub_05_core_tests_migration_and_retire` 計畫目錄，建立 `P00_discuss.md` (`Confirmed`)、`P01-05_auto.md` (`In Progress`) 與本變更日誌 |
