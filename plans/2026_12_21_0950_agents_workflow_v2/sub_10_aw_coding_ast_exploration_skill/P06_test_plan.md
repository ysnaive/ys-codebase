# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：AW-Coding `code-exploration` 程式碼結構探索技能、研發節點織入與 `ast` 使用指引 `@{task}` 遷移  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | E2E 物化測試 | 驗證 `code-exploration/SKILL.md` 跨 4 宿主物化且於 `subagents="off"` 維持常駐；驗證 `@{task}("ast.*")` 全數展開無殘留、`AGENTS.md` 含 `code-exploration` 路由、`how-to-yscb/SKILL.md` 內 `ast` 指引已無硬編碼 `yscb ast` | FR-01, FR-02, FR-03, FR-05, EC-02, EC-03, NFR-02 | `test_aw_coding_gates_and_e2e.py::TestAwCodingPackagingAndGatesE2E.test_p03_subagents_off_prunes_delegation_keeps_blind_subagent_and_4_hosts_zero_warnings` |
| **FT-02** | E2E 計畫推進 | 驗證 `code.full` 完成 `code.P01` 後推進至 `code.P02`，`plan check` 回傳 `frontier_skills` 包含 `"code-exploration"`，且 `code.research` 7 步織入與全部 9 門禁正常運作 | FR-04 | `test_aw_coding_gates_and_e2e.py::TestAwCodingPackagingAndGatesE2E.test_s01_to_s08_code_full_merged_split_conflict_backprop_p06_and_code_research` |
| **ET-01** | 靜態契約與隔離 | 驗證 `dev check --all --strict` 五模組 0 fails / 0 warns；確認 `ast/contributes/agents-workflow.json` 不含 `AGENTS_SKILL_ROUTING`、`agents-workflow-coding` 維持 0 `yscb.ast.sdk` 匯入與 0 新依賴 | EC-01, NFR-01 | `python3 -O -B core_v2/yscb.py --cold dev check --all --strict` + Pre-UX 盲眼靜態審查 |
| **RT-01** | 全量回歸與艙內實機 | 驗證 `agents-workflow-coding` 全套件 6/6 通過（含 `-W error::ResourceWarning`）、`core_v2` 艙內 `aw compile` / `aw release --force`（70 artifacts, 22 skills, 0 warnings）與 `verify_repo_meta.py` 2/2 通過 | FR-01 ~ FR-05, EC-01 ~ EC-03, NFR-01 ~ NFR-02 | `python3 -O -B -W error::ResourceWarning core_v2/yscb.py --cold dev test agents-workflow-coding --all-scopes --no-build --no-check -j 1` + `aw compile` / `aw release` / `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | 4 宿主物化 + `subagents="off"` 保留 `code-exploration/SKILL.md`、`AGENTS.md` 路由與 `how-to-yscb` `ast` `@{task}` 展開全部通過（0 warnings） | 2026-12-21 16:56 |
| **FT-02** | `Passed` | `code.P01 -> code.P02` `frontier_skills` 命中 `code-exploration`，`code.research` 7 步與 `S01..S08` 門禁 100% 通過 | 2026-12-21 16:56 |
| **ET-01** | `Passed` | `dev check --all --strict` 5/5 PASS（`agents-workflow`, `agents-workflow-coding`, `ast`, `core`, `dev` 均 `fails=0, warns=0`）；支柱三 Pre-UX 盲眼審查回傳 `REVIEW_STATUS: PASSED` | 2026-12-21 16:56 |
| **RT-01** | `Passed` | `dev test agents-workflow-coding --all-scopes --no-build --no-check -j 1`: `passed=6, failed=0, errors=0, skipped=0 (210544.2ms)`；`aw compile`/`release` `artifacts=70, skills=22, warnings=0`；`verify_repo_meta.py` 2/2 PASS；`Daemon: offline` | 2026-12-21 16:56 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 檢視 `core_v2/AGENTS.md` 路由表、`core_v2/.agents/skills/code-exploration/SKILL.md` 及 `core_v2/.agents/skills/how-to-yscb/SKILL.md` 物化結果（或於 Windows 原生環境可選執行 `python -O -B -W error::ResourceWarning core_v2/yscb.py dev test agents-workflow-coding --all-scopes --no-build --no-check`），確認符合 Round 3 A/B 實測需求 | `[跳過/免測]` | 開發者指示免測結案，留待 Round 3 A/B 實測統一驗證 |
