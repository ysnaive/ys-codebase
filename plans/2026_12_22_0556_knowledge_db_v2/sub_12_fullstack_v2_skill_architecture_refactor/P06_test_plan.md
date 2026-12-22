# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_12_fullstack_v2_skill_architecture_refactor  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合/編譯 | 全倉 21 顆 Skill 五大系列命名（`plan` 合一、退役 `research`、`standards-docs`/`standards-testing`、`manual-yscb-cli`/`manual-kdb`/`manual-ast`、`how-to-*`、專項/元技能）、`kind`/`trigger` 完整對齊、`aw compile` 0 warnings | FR-01, FR-02, EC-01 | `aw compile` & `aw list skills` & `dev test agents-workflow --all-scopes` |
| **FT-02** | 整合/E2E | `AGENTS.md` 極簡 3 條取代原生工具路由（僅含 `plan`、`manual-ast`、`manual-kdb`，不含 `standards-testing`/`standards-docs`/`manual-yscb-cli`/`discuss`） | FR-03, EC-02 | `dev test agents-workflow --all-scopes` & `dev test agents-workflow-coding --all-scopes` |
| **FT-03** | 整合/E2E | `agents-workflow` 底座去軟體滲漏（`standards-docs` 通用化 + `coding-docs.md` 掛載、`discuss.tmpl.md` 無「計畫類型」、`auto` 底座領域無關）與 `code_iterate_dev.md` 掛載 | FR-04, FR-05 | `dev test agents-workflow --all-scopes` & `dev test agents-workflow-coding --all-scopes` |
| **FT-04** | 整合/E2E | `manual-kdb` 更名、`MANUAL_AST_TOOLS`/`STANDARDS_DOCS_DOMAIN_GUIDES`/`PLAN_PREFLIGHT_CHECKS`/`CODE_ITERATE_GUIDES` 插槽與母倉 `config/agents-workflow/contribute.json` 對齊 | FR-01, EC-03 | `dev test knowledge-db --all-scopes` & `dev check --all --strict` |
| **RT-01** | 全棧回歸/盲審 | 6 模組 `dev check --all --strict`、`verify_repo_meta.py` 2/2 PASS、3 模組 61/61 ext4 全綠（0 ResourceWarning）與 Pre-UX 唯讀盲審 | NFR-01, NFR-02 | 本地 ext4 全棧測試 + Pre-UX Blind Reviewer + Windows 原生實測 |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `aw compile` PASS（`targets=antigravity, artifacts=73, skills=21, warnings=0`）；`aw list skills` 精準 21 顆含 `kind`/`trigger` | 2026-12-22 15:54 |
| **FT-02** | `Passed` | `test_base_assets_e2e.py` 與 `test_aw_coding_gates_and_e2e.py` 驗證 `AGENTS.md` 僅列 `plan`/`manual-ast`/`manual-kdb`、4 宿主 0 warnings、`subagents=off` 剪枝通過 | 2026-12-22 15:54 |
| **FT-03** | `Passed` | `agents-workflow` 33/33 PASS（`75.8s`）；`agents-workflow-coding` 7/7 PASS（`62.1s`），驗證 `coding-docs.md` 與 `code_iterate_dev.md` 物化與全量門禁 | 2026-12-22 15:54 |
| **FT-04** | `Passed` | `knowledge-db` 21/21 PASS（`59.5s`）；`dev check --all --strict` 6/6 PASS（0 fails / 0 warns） | 2026-12-22 15:54 |
| **RT-01** | `Passed` | `verify_repo_meta.py` 2/2 PASS；跨 3 模組 61/61 ext4 全綠（0 ResourceWarning）；Pre-UX 盲審回報 3 項微瑕（`test_plan_engine_and_backlog.py` 舊大寫 `code.P05/P06` 與 2 份 `manifest.json` 說明文字）已原地全數修補並復測通過 | 2026-12-22 16:00 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 於 Windows 原生 NTFS 執行 3 模組 `dev build` + `install @build --force`，並驗證 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile`、`aw workflow list`、`aw list skills` 與 3 模組全量 `dev test` | `[測試通過]` | Windows 原生實測全綠：`aw compile` 73 artifacts / 21 skills / 0w、`agents-workflow` 33/33、`agents-workflow-coding` 7/7、`knowledge-db` (`test_governance_and_e2e`) 4/4 PASS |
