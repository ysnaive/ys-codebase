# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 模組公開 SDK 單向純淨拓樸引用、啟動器鎖檔原地回退與 @periodic 持久化收尾補強  
> 建立日期：2026-12-11  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Passed  
> 模型：Gemini 4 Neon (High)  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態架構與活規格守門 | 驗證 6 域單向 DAG、Living-Spec 1:1 簽名對齊（含 `runtime.md`/`daemon.md`）、零 `Any`/`print`/`getattr`/`# type: ignore`、53+38 SDK 鎖定與測試檔 AST 自審 | NFR-01, NFR-02 | `python3 -B/-O -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite gate0` |
| **FT-02** | 單元與跨進程整合測試 | 驗證 `yscb.<mod>.sdk` 虛擬命名空間（單檔 `sdk.py` 與 `sdk/` 子套件、`dep-alpha` 連字號正規化）、直接依賴白名單（含 `optional` 與自身）、PEP 563 DTO `DataclassCodec`、宿主 `sys.modules["yscb"]` 零污染、純契約守門（含 `bad-priv`/`bad-rel`/`bad-thirdparty`/`bad-bootstrap`/`bad-fnd`/`bad-gcd`/循環攔截）、前綴隔離（`dep` 不誤殺 `dep-alpha`）、`evict_module_prefix` 清理、Tier 0/1 與反向依賴 DAG 重載連動、多工作區隔離 | FR-01, FR-02, EC-01, EC-02, EC-03 | `core_v2/tests/test_runtime_daemon.py` (`_verify_module_public_sdk_dag_and_reload`) 經 `--suite runtime_daemon` |
| **FT-03** | E2E 冷探測與啟動器測試 | 驗證 `ensure_installed_tasks_indices`（Tier 0 與 Tier 1 `_TIER1_COMPILE_INDEX_SNIPPET`）跨模組 `yscb.<dep>.sdk` 編譯；驗證 `yscb.py` 鎖檔原地原子覆寫、唯讀覆蓋、中途失敗回滾與 Symlink 拒絕；驗證 `core.daemon.status` 輸出 `recent_background_errors` 及非 core／跨倉調用遮蔽 | FR-01, FR-03, FR-04, EC-04 | `core_v2/tests/test_surface_cli_e2e.py`（3 項新 E2E 函式）經 `--suite surface_cli_e2e` |
| **FT-04** | 單元與 Daemon 行為測試 | 驗證 `ModuleDescriptor.venv_group` 大小寫不敏感檢查（`MOD_*`/`mod_*`）；驗證 `PeriodicTriggerLoop` UTC 持久化至 `periodic_state.json`（續等剩餘秒數、逾期補跑、時鐘回撥、損毀/Symlink fail-open）、長週期 Idle TTL 豁免與停用解除恢復、20 次真實背景失敗脫敏 16 筆環形緩衝且不破壞 `drain_background_errors()` | FR-03, FR-04, EC-05 | `core_v2/tests/test_runtime_daemon.py` (`_verify_venv_group_case_insensitive_contract`, `_verify_periodic_persistence_long_ttl_and_bg_errors`) 經 `--suite runtime_daemon` |
| **FT-05** | 全量雙模回歸與物理拔除 | 驗證全 9 大驗證套件（含 15 階段 Top-Down 物理拔除與 RC-01~RC-08 全量 E2E）於 Linux `-B` 與 `-O -B` 雙模 100% 通過且零 `ResourceWarning` / `SyntaxWarning` | NFR-01, NFR-02 | `python3 -B` 與 `python3 -O -B` 搭配 `-W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite all` |
| **FT-06** | Pre-UX 盲眼靜態審查 | 獨立盲眼審查代理檢視本計畫全量 diff、活規格 1:1 對齊、紅線與鎖競態（Round 1 攔截 3 項 BLOCKER 與 1 項 ADVISORY 並全部修復，Round 2 確認通過） | FR-01~04, NFR-01~02 | Blind Static Reviewer (`41cfcf8e`) Round 2：`REVIEW_STATUS: PASSED` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | Linux `-B` Gate 0 通過（`35.60s`）；`-O -B` Gate 0 通過（`35.06s`），1:1 Living-Spec 與 `SELF_TEST_AST_OK` 全綠 | 2026-12-11 |
| **FT-02** | `Passed` | `runtime_daemon` C-1 模組公開 SDK DAG、Tier 0/1 隔離、負向純契約（含 `bad-fnd`/`bad-gcd`）與反向 DAG 重載全數通過 | 2026-12-11 |
| **FT-03** | `Passed` | `surface_cli_e2e` 通過（`-B`: `323.48s`；`-O -B`: `325.43s`），Tier 0/1 SDK 索引編譯、鎖檔原地同步回滾與 `recent_background_errors` 遮蔽全綠 | 2026-12-11 |
| **FT-04** | `Passed` | `runtime_daemon` 通過（`-B`: `35.01s`；`-O -B`: `41.54s`），`venv_group` 大小寫、`periodic_state.json` 持久化、長週期 TTL 豁免與 20 筆背景失敗脫敏環形驗證全綠 | 2026-12-11 |
| **FT-05** | `Passed` | Linux `-B` 全 9 套件全綠（`512.82s, 0 ResourceWarning, 0 SyntaxWarning`）；Linux `-O -B` 全 9 套件全綠（`544.97s, 0 ResourceWarning, 0 SyntaxWarning`），含 15 階段 `unplug` 與 `RC-01~RC-08` | 2026-12-11 |
| **FT-06** | `Passed` | Pre-UX Blind Static Reviewer Round 2 回報 `REVIEW_STATUS: PASSED`（3 BLOCKER + 1 ADVISORY 均已修復並附回歸測試） | 2026-12-11 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 於 Windows 11 實機（先執行 `gdrive pull` 同步）執行 `python -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all`，確認 C-1/C-2/C-3 與全 9 套件跨平台全綠且 `0 ResourceWarning` | `[跳過/免測]` | 開發者指示免測結案後 commit |
| **UX-02** | 授權執行 `[GATED]` `python3 yscb.py core file-lock unlock plans/roadmap/TODO.md` 以於 P07 結案 `TODO-36` 與 `TODO-37`（隨後 `core file-lock sync` 恢復唯讀保護） | `[測試通過]` | 開發者授權執行；已解鎖結案 `TODO-36`/`TODO-37` 並經 `core file-lock sync` 恢復唯讀保護 |
