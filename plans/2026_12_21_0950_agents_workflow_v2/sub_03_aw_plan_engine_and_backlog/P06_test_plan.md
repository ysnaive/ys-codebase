# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_03_aw_plan_engine_and_backlog  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 驗證 `workflow_dag` `Composite@{param}` 廣播鎖定、嵌套 `wires` (`after`/`before`)、`DagCycleError` 環路攔截與複合內重複 `instance_id` 阻斷 | FR-01, EC-01 | `dev test agents-workflow -k test_composite_broadcast_wiring_cycle_and_dup_guard` |
| **FT-02** | 單元測試 | 驗證 `changelog.md` 解析/無損回寫與單一前沿不變量（手改 `[x]` 退回 `[ ]` 時自動拉回前沿並保留 `[-]`） | FR-02, EC-02 | `dev test agents-workflow -k test_changelog_round_trip_and_single_frontier_normalization` |
| **FT-03** | 整合測試 | 驗證 `plan current/new/insert/check/override/resume/archive/search`、`aw.research@cache` 攤平、防偽重驗退回、`aw.handoff` 暫停與閱後即焚、CST 恢復膠囊、二元 `override`（`--skip`/`--truncate`）、2 層子計畫限制與歸檔清焦點 | FR-03, FR-04, EC-02, EC-03, EC-04, EC-05 | `dev test agents-workflow -k test_plan_lifecycle_anti_tamper_override_handoff_and_archive` |
| **FT-04** | 整合測試 | 驗證 `roadmap list/promote`、`todo add/list/promote`（`--slug` 新案與活躍案併入、`aw.todo` 門禁狀態轉換）與零足跡 `queue`（空佇列免建檔、取空即物理刪除 `QUEUE.md`） | FR-04, FR-05 | `dev test agents-workflow -k test_roadmap_todo_and_zero_footprint_queue` |
| **FT-05** | 靜態審計 | 驗證 4 模組 `dev check --all --strict` 0 fail / 0 warn 與 `verify_repo_meta.py` 全綠 | NFR-01 | `dev check --all --strict` & `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `agents-workflow`: passed=18, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:18 |
| **FT-02** | `Passed` | `agents-workflow`: passed=18, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:18 |
| **FT-03** | `Passed` | `agents-workflow`: passed=18, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:18 |
| **FT-04** | `Passed` | `agents-workflow`: passed=18, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:18 |
| **FT-05** | `Passed` | `dev check --all --strict` 4/4 PASS + `verify_repo_meta.py` PASS | 2026-12-21 11:18 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Plan DAG 狀態機、防偽重驗、`handoff`、`override` 與 `roadmap`/`todo`/`queue` 自動化測試全綠，歸入 `sub_05` Windows 原生統一總驗收 | `[跳過/免測]` | 依母傘 `agents_workflow_v2` 批次預授權，中間子計畫自動化全綠即免單步人工驗收直通 |
