# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Dev 2.0 守門補齊、Tier 1 測試沙盒加固與開發艙純 Day-0 瘦身 (`sub_09_dev_guardrails_and_cabin`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | `dev check --all --strict` 與 `dev build core/dev/ast` 全綠（零 `--no-check`、零 FAIL、零 WARN） | FR-01, NFR-01 | `python3 -O -B core_v2/yscb.py dev check --all --strict` & `dev build {core,dev,ast}` |
| **FT-02** | 單元測試 | `contributes/*.json` 與 `locales/*.json` 驗證、Daemon 安全 AST 規則、`SDK_PURITY_VIOLATION`、Tier 1 第三方依賴、`ast_engine` 跨模組匯入偵測、`DOCS_PATH_POLLUTION` 與 `check_validators` 擴充點 | FR-02, FR-03, FR-04, EC-01 | `test_checker.py` (10/10) & `test_sdk.py` (6/6) |
| **FT-03** | 整合測試 | `release --all` 上游失敗跳過下游、`release-check` 契約編譯、獨立 `--sync-launcher`、`index-patch --status active` 缺 zip 守門 | FR-04, EC-04 | `test_release.py` (9/9) |
| **FT-04** | 單元測試 | `TestRequirement.VENV`、`venv_group` 共享查表與多 `site_packages_dirs`、缺環境可操作錯誤、裸宿主 `host_python` 跑 `run_cli`/`run_yscb`、`_NoSymlinkEnvBuilder` 與 `configurable/*.tmpl` 沙盒部署 | FR-05, EC-02, EC-03 | `test_testing_kit.py` (10/10) & `test_runner.py` (7/7) |
| **RT-01** | 實機總驗 | `bootstrap_cabin.py` 純 Day-0 防護、`verify_repo_meta.py` 全模組 Py3.11 與活規格 1:1 校驗、`core_v2/` 實機安裝 `core@build`/`ast@build`/`dev@build` 與 `test_core_architecture` (9/9) + `ast` 實機狗食 | FR-06, NFR-02 | `verify_repo_meta.py`、`bootstrap_cabin.py`、`dev test core -k test_core_architecture`、`dev test ast` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev check --all --strict`: `ast (25 files, 0/0)`, `core (128 files, 0/0)`, `dev (27 files, 0/0)`；`dev build {core,dev,ast}` 無 `--no-check` 全綠 | 2026-12-21 |
| **FT-02** | `Passed` | `test_checker.py` 10/10 PASS、`test_sdk.py` 6/6 PASS | 2026-12-21 |
| **FT-03** | `Passed` | `test_release.py` 9/9 PASS；`dev release-check core` 通過 Gate 1 契約與靜態審計並精準抵達 Gate 2 changeset 檢查 | 2026-12-21 |
| **FT-04** | `Passed` | `test_testing_kit.py` 10/10 PASS、`test_runner.py` 7/7 PASS；`_NoSymlinkEnvBuilder` 打通 Linux virtiofs 原生建置 `ast` 影子環境 | 2026-12-21 |
| **RT-01** | `Passed` | `verify_repo_meta.py` 全綠、`bootstrap_cabin.py` 偵測已種並安全退出、`test_core_architecture` 9/9 PASS（無 `--no-check`）、`ast` L0/E2E/3-of-4 L1 直接於 `core_v2/` 通過（註：容器 `/workspace` virtiofs 掛載會於併行 SQLite WAL `-shm` mmap 偶發 `SIGBUS rc=-7`，需於 Windows 原生 NTFS 完成 UX-01 全量確認） | 2026-12-21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生 NTFS 環境執行三大模組 `dev build` → `install @build --force` → `dev check --all --strict` → `dev test core` / `dev test dev --all-scopes` / `dev test ast --all-scopes` → `verify_repo_meta.py` 皆 100% 全綠（0 ResourceWarning） | `[測試通過]` | Windows 實機 100% 全綠（`dev check --all --strict` 3/3、`core` 78/78、`dev` 64/64、`ast` 30/30、`verify_repo_meta.py` PASS，0 ResourceWarning） |
