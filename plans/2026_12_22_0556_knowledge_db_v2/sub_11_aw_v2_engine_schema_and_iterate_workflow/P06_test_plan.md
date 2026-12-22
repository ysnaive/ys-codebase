# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_11_aw_v2_engine_schema_and_iterate_workflow  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元/整合 | `steps`/`workflows`/`wires` Schema、全小寫 `kebab-case` 校驗、`SkillSpec(kind,trigger)` 與 `@{aw.workflows_catalog}()` 編譯渲染 | FR-01, FR-07, EC-06 | `dev test agents-workflow --all-scopes` |
| **FT-02** | 整合/E2E | `<step-id>[@<param>][#<key>]`（`aw.revision@poc-lru#01`+`#02`、`aw.todo#TODO-01`、`aw.handoff#01/#02`、`code.full`/`code.iterate` 拒重複） | FR-02, EC-01 | `dev test agents-workflow --all-scopes` & `dev test agents-workflow-coding --all-scopes` |
| **FT-03** | 整合/E2E | `plan.md` 雙區正交（`## 1. Timeline` 相對連結零敘述 + `## 2. Changelog`）、`aw.sub-plan@<slug>#<NN>` JIT + `--parent` 雙向聯動、兩層上限、`aw.close` 三態（`ACTIVE`/`IDLE`/`CLOSED`）與重開 `aw.close#02` | FR-03, FR-04, FR-05, EC-02, EC-03, EC-04 | `dev test agents-workflow --all-scopes` |
| **FT-04** | E2E | `code.iterate`（`code.iterate-dev` 多輪 `[REV-XX]` 停靠 `WAITING_APPROVAL` → `code.p06` `REV-XX` 追溯 → `code.p07`）與 `kdb.sync-docs` 雙範圍 Wire（`code.full` + `code.iterate`） | FR-06, EC-05 | `dev test agents-workflow-coding --all-scopes` & `dev test knowledge-db --all-scopes` |
| **RT-01** | 全棧靜態/回歸 | 6 模組 `dev check --all --strict`、`aw compile` 0 warnings、`verify_repo_meta.py` 2/2 PASS、全量 `-W error::ResourceWarning` 無退化 | NFR-01, NFR-02 | 隔離本地 ext4 沙盒全棧驗證 + Windows 原生實測 |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `agents-workflow` 33/33 PASS（`82.7s`）；`aw compile` 73 artifacts / 0 warnings；`aw workflow list` 4 workflows / 22 steps / 3 wires | 2026-12-22 15:40 |
| **FT-02** | `Passed` | `test_plan_engine_and_backlog.py` & `test_aw_coding_gates_and_e2e.py` 全綠，重複 `code.iterate` 與缺參 `code.research` 正確拋 `BUSINESS_FAILURE` | 2026-12-22 15:40 |
| **FT-03** | `Passed` | `test_sub_plan_jit_scaffolding_parent_link_and_close_lifecycle` 通過（含 JIT、雙向綁定、三層拒阻、IDLE 拒歸檔、重開 `aw.close#02` 與殘留 `handoff.md` 阻斷） | 2026-12-22 15:40 |
| **FT-04** | `Passed` | `agents-workflow-coding` 7/7 PASS（`60.3s`）；`knowledge-db` 21/21 PASS（`53.2s`），含無 `agents-workflow` 孤立載入與 `kdb.sync-docs` 雙範圍 Wire | 2026-12-22 15:40 |
| **RT-01** | `Passed` | `verify_repo_meta.py` 2/2 PASS；`dev check --all --strict` 6/6 PASS（0 fails / 0 warns）；61/61 跨 3 模組 ext4 全綠（0 ResourceWarning） | 2026-12-22 15:40 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 於 Windows 原生 NTFS 連同 `sub_12` 一併建置安裝 `@build` 並執行 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile` 與受影響模組全量 `dev test` | `[測試通過]` | Windows 原生實測全綠：`install @build` (`snap_0056`)、`dev check` 6/6、`verify_repo_meta` 2/2、`aw compile` 0w、`agents-workflow` 33/33、`agents-workflow-coding` 7/7、`knowledge-db` (`test_governance_and_e2e`) 4/4 PASS |
