# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 驗證 `dev bump --all` 僅依硬依賴 `dependencies` 建 DAG，允許 Contributes 2.0 雙向 `optional` 軟貢獻不誤報循環 | REV-02 | `yscb/source/dev/tests/test_release.py::TestDevRelease::test_bump_all_allows_mutual_optional_dependencies` |
| **FT-02** | 單元測試（修改） | 驗證 Python 3.11 語法失敗回退掃描器 `_scan_py311_fstring_backslashes_text` 於 3.11 與 3.12+ 統一命中 `PY311_FSTRING_BACKSLASH` | REV-05 | `yscb/source/dev/tests/test_checker.py::TestDevChecker::{test_py311_fstring_backslash_rule,test_workspace_static_launcher_guard}` |
| **FT-03** | E2E 測試（修改） | 驗證 `agents-workflow` 與 `agents-workflow-coding` 中文範本沙盒於宿主 `YSCB_LOCALE=""` 下鎖定 `zh-TW` 並通過 `prepare_iterate_dev` 骨架雙斷言 | REV-05 / REV-07 | `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`；`yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` |
| **ET-01** | 整合／邊界測試 | 驗證 `scripts/ci_release_pipeline.py` Day-0 空雲端、部分失敗＋依賴拓撲阻斷（Cascade Hold）、版本最新 Skipped、`index-only patch`、歷史不可變 `sha256` 竄改攔截，及 `prepare-deps` 冷啟動重置與 `dev_validator` 同儕裝載 | REV-01 / REV-04 / REV-06 | `scripts/ci_release_pipeline.py` 合成矩陣 + `/tmp` 新 clone `bootstrap_cabin.py --force-reseed` + `detect --remote-url https://dl.ysnaive.com/yscb` |
| **RT-01** | 全模組 CI 矩陣回歸 | 驗證全部 9 大模組 + `yscb.py` 於全新 GitHub Actions `ubuntu-latest`（Python 3.11.18）通過 `dev check --strict`、`dev build --release` 確定性 SHA-256 核對及 `dev test --all-scopes -j 2` | REV-01 / REV-02 / REV-03 / REV-04 / REV-05 / REV-06 / REV-07 | `.github/workflows/release-pipeline.yml`（`core_v2 @ 3640e6ac` 乾跑與 `main @ 3ea3530b` 正式發布） |
| **RT-02** | 靜態／文檔與實機上架驗收 | 驗證 `reports/` 新增與 `CHANGELOG.md` 定稿不影響靜態檢查與託管文檔 `D1`–`D4`；驗證 `https://dl.ysnaive.com/yscb` 20/20 物件 SHA-256、CI 冪等性與 `/tmp/yscb-e2e-live` Clean-Room 下游 `init`/`install`/`ast`/`aw`/`kdb`/`self-update` 全流程 | REV-03 / REV-08 / REV-09 | `python yscb.py dev check --all --strict`；`python yscb.py kdb docs check --strict`；線上 20 物件 SHA-256 校驗與 `/tmp/yscb-e2e-live` Clean-Room 實測 |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `python yscb.py dev test dev -j 2`：`[PASS] dev (passed=81, failed=0, errors=0, skipped=0)`（含 `test_bump_all_allows_mutual_optional_dependencies`） | 2026-12-28 15:30 |
| **FT-02** | Passed | `python yscb.py dev test dev -j 2`：`[PASS] dev (passed=81, failed=0, errors=0, skipped=0)`；且 GitHub Actions Python 3.11.18 `dev --all-scopes` 全綠（解決 Run `52329610265` `test_checker.py` 2 項失敗） | 2026-12-28 16:08 |
| **FT-03** | Passed | `python yscb.py dev test agents-workflow --all-scopes -j 2`：`69/69 PASS`；`python yscb.py dev test agents-workflow-coding --all-scopes -j 2`：`15/15 PASS`（解決 Run `52329610265` 與 `52334783713` 沙盒語系與骨架斷言失敗） | 2026-12-28 16:25 |
| **ET-01** | Passed | `scripts/ci_release_pipeline.py` 6 項合成場景全數通過；`/tmp` 全新 clone `bootstrap_cabin.py --force-reseed` 通過且 `core@2.0.0.0` SHA-256 (`2b5071f0910f...`) 吻合；Run `52329610265`/`52333341865` 實戰驗證 Cascade Hold 與同儕依賴預建 | 2026-12-28 16:15 |
| **RT-01** | Passed | GitHub Actions `core_v2 @ 3640e6ac`：`10/10 Verified (Ready)`（`core`/`ast`/`agents-workflow`/`knowledge-db`/`agents-workflow-coding`/`dev`/`vscode-support`/`yscb.py` `2.0.0.0`、`gcp-support`/`gdrive-workspace` `1.0.0.0`）；`main @ 3ea3530b` 正式 Release Pipeline 全綠並透過 OIDC/WIF 完成 GCS 上架 | 2026-12-28 17:32 |
| **RT-02** | Passed | `dev check --all --strict` `10/10 PASS (fails=0, warns=0)`；`kdb docs check --strict` `48/48 PASS (0E/0W)`；`https://dl.ysnaive.com/yscb` 20/20 物件 HTTP `200` 且 SHA-256 100% 吻合、`detect` 回報 `has_work: false`；`/tmp/yscb-e2e-live` `curl` → `init` → `install`（連帶 Tier 1 `ast` `.venv`）→ `ast outline` → `aw release`（91 產物 0W）→ `kdb docs list` → `self-update` 全過 | 2026-12-28 17:35 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：開發者審閱 `reports/README.md`、`reports/2026-12-28_v2.0.0.0_launch.md`（含 `conan_2015` 重測零稅數據）、確認 GitHub Actions `main` 正式發布至 `gs://dl.ysnaive.com/yscb/` 與線上 Clean-Room 端到端驗收結果，明確拍板核准 `[測試通過]` 並授權最終歸檔結案與標準版號打標。
