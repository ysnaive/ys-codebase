# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_21_skills_manuals_contradiction_and_hygiene_sweep  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態編譯與跨宿主門禁 | 6 模組 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile`（91 artifacts / 27 skills / 0 warnings）及 4 宿主 `testing="off"` / `subagents="off"` 零警告裁剪 | FR-01, FR-02, FR-03, FR-04, EC-01 | `dev check --all --strict`、`verify_repo_meta.py`、`aw compile` |
| **FT-02** | 二度盲審覆驗 | 針對乾淨重新物化之 91 份編譯版技能／手冊／標準／模板執行 4 路零錨定 `/blind-subagent` 覆審，並就地收口殘餘細節後重驗全綠 | EC-02 | 4 路原型 ④ 分區盲審（`compiled_v2_audit_r2/`） |
| **RT-01** | 全量模組回歸 | `agents-workflow`、`agents-workflow-coding`、`knowledge-db` 全量 `--all-scopes` 回歸（強制 `-W error::ResourceWarning`） | NFR-01 | `dev test {agents-workflow,agents-workflow-coding,knowledge-db} --all-scopes --no-build --no-check` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `dev check --all --strict` **6/6 PASS**（0 fails / 0 warns）、`verify_repo_meta.py` **2/2 PASS**、`aw compile` **91 artifacts / 27 skills / 0 warnings** | 2026-12-23 |
| **FT-02** | Passed | 二度 4 路盲審檢出 `AGENTS.md` / `AgentsStandards.md` / `SubagentStandards.md` / `CodeQualityStandards.md` 等 25+ 檔零缺失、0 失效連結、0 循環跳轉；並就地修補檢出之 `skill-creator` §3、`audit-rubric` TOC 與 20 處細部對齊 | 2026-12-23 |
| **RT-01** | Passed | `agents-workflow` **35/35 PASS**、`agents-workflow-coding` **9/9 PASS**、`knowledge-db` **28/28 PASS**（全數 0 fail / 0 ResourceWarning） | 2026-12-23 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `sub_21` 全倉技能／手冊純化與二度盲審收口成果，裁定免測結案、Windows 實測或進入 `sub_06` 收尾／複測 | `[跳過/免測]` | 開發者裁定免測結案並 commit，直接準備 Layer B Round 6 |
