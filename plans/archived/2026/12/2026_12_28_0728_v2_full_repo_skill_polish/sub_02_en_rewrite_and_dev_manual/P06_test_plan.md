# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合與編譯回歸 | 驗證 `agents-workflow` 36 份英文資產、10 對雙語模板（`en`/`zh-TW`）與 `@{num}()` 編譯、發布與引擎契約全數通過 | FR-01 | `python yscb.py dev test agents-workflow -j 2`（51 cases）＋ `aw compile && aw release` |
| **FT-02** | 單元與門禁測試（修改／新增） | 驗證 `agents-workflow-coding` 26 份英文資產、13 對雙語模板（`en`/`zh-TW`）與雙語門禁核對標籤（`[PASSED]`/`[SKIPPED/WAIVED]`、`Synced`/`Back-propagated` 等）及 `subagents`/`testing` 條件編譯 | FR-02 | `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py`（`python yscb.py dev test agents-workflow-coding -j 2`） |
| **FT-03** | 模組回歸與產物物化 | 驗證 `dev` 模組 `manual-yscb-dev`（1 Hub + 4 `references/`）與 guides 通過無污染守門並完整物化至 `.agents/skills/manual-yscb-dev/` | FR-03 | `python yscb.py dev test dev -j 2`（77 cases）＋ `aw release` 產物檢核 |
| **FT-04** | 模組回歸與靜態稽核 | 驗證 `knowledge-db`、`gdrive-workspace`、`ast`、`vscode-support`、`gcp-support` 資產英文重構、`standards-docs` 領域純度與憲法守門通過 | FR-04 | `python yscb.py dev test knowledge-db -j 2`（17 cases）＋ `python yscb.py dev check --all --strict` |
| **FT-05** | 端到端編譯投影驗證 | 驗證母倉 `yscb/config/agents-workflow/` 8 Skills + 5 snippets 與宿主 `AGENTS.md`（H2 `0..3`＋`zh-TW` 互動語言約束）、`standards-testing`（H2 `1..4`）編譯發布零告警 | FR-05 | `python yscb.py aw compile && python yscb.py aw release`（`targets=antigravity, artifacts=103, skills=36, warnings=0`） |
| **ET-01** | 雙語模板回退與插槽邊界 | 驗證全部 23 份已發布模板正確物化為 `zh-TW`、全部 23 份已安裝 `en` 保底模板 1:1 H2 對齊且零 CJK、`AGENTS_SKILL_ROUTING` 嚴格單行兩欄 GFM 列與巨集轉義無錯 | EC-01 | `aw compile && aw release`＋雙語模板 `en`/`zh-TW` H2 對齊查核＋`test_aw_coding_gates_and_e2e.py` |
| **ET-02** | 條件裁剪與零孤兒守門 | 驗證選配 `knowledge-db`／`standards-docs` `@{if}` 守門、零孤兒參考檔與 `subagents="off"` 乾淨裁剪 | EC-02 | `dev test agents-workflow -j 2`＋`dev test agents-workflow-coding -j 2`＋`aw compile`（`warnings=0`） |
| **RT-01** | 全倉合規與批次熱部署回歸 | 驗證 10/10 模組 `dev check --all --strict` 零失敗零告警、154/154 自動化測試全綠、8 模組 `@build` 熱部署與 `yscb.config.json` 還原零殘留 | NFR-01 | `python yscb.py dev check --all --strict`＋4 模組 `dev test -j 2`＋8 模組 `dev build` / `install @build --force`＋`git checkout -- yscb.config.json` |
| **RT-02** | 系統知識庫連結與錨點回歸 | 驗證排除邊界 `docs/` 未受破壞且全部託管文檔 `D1`–`D4` 零錯誤零告警 | NFR-01 | `python yscb.py kdb docs check --strict` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `dev test agents-workflow -j 2`: `passed=51, failed=0, errors=0, skipped=0` (26.1s)；`dev build` 105f 熱部署完成 | 2026-12-28 08:27 |
| **FT-02** | Passed | `dev test agents-workflow-coding -j 2`: `passed=9, failed=0, errors=0, skipped=0` (1.8s)；雙語門禁與條件編譯全綠；`dev build` 65f 熱部署完成 | 2026-12-28 08:27 |
| **FT-03** | Passed | `dev test dev -j 2`: `passed=77, failed=0, errors=0, skipped=0` (46.5s)；`.agents/skills/manual-yscb-dev/` 已物化 Hub + 全部 4 份 `references/`；`dev build` 45f 熱部署完成 | 2026-12-28 08:27 |
| **FT-04** | Passed | `dev test knowledge-db -j 2`: `passed=17, failed=0, errors=0, skipped=0` (4.1s)；`knowledge-db`(38f)/`gdrive-workspace`(34f)/`ast`(56f)/`vscode-support`(32f)/`gcp-support`(21f) `@build` 熱部署全綠 | 2026-12-28 08:27 |
| **FT-05** | Passed | `aw compile && aw release`: `targets=antigravity, artifacts=103, skills=36, warnings=0`；`AGENTS.md` 英文正文＋`zh-TW` 語言指令且 H2 自動編號 `0..3`；`standards-testing` H2 自動編號 `1..4` | 2026-12-28 08:27 |
| **ET-01** | Passed | 23 份發布模板全數物化為 `zh-TW`；23 份已安裝 `en` 保底模板 1:1 H2 對齊且 0 CJK；`AGENTS_SKILL_ROUTING` 與所有 `@{literal}` 轉義零告警 | 2026-12-28 08:27 |
| **ET-02** | Passed | `aw compile` `warnings=0`（0 orphan references）；選配 `knowledge-db`／`standards-docs` 與 `subagents`/`testing` 條件裁剪測試全綠 | 2026-12-28 08:27 |
| **RT-01** | Passed | `dev check --all --strict`: 10/10 模組通過（`fails=0, warns=0`：`agents-workflow` 32f、`agents-workflow-coding` 7f、`ast` 29f、`core` 141f、`dev` 30f、`gcp-support` 10f、`gdrive-workspace` 21f、`knowledge-db` 23f、`vscode-support` 13f、`workspace-launcher` 2f）；總計 154/154 通過（0 failed, 0 errors, 0 skipped）；snapshot `snap_20261228T082712798840Z_0076`，`yscb.config.json` 已還原 | 2026-12-28 08:27 |
| **RT-02** | Passed | `kdb docs check --strict`: `gen=1105, managed=48, unmanaged=161, errors=0, warns=0` | 2026-12-28 08:28 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依母計畫 [../batch_blueprint.md](../batch_blueprint.md) §3 批次中繼停靠豁免授權條款，本中繼子計畫已通過全套靜態合規、154/154 自動化測試、8 模組 `@build` 熱部署、`aw compile && aw release`（0 warnings）與 `kdb docs check --strict` 驗收，豁免中繼人工 UX 停靠並收斂至母計畫 `aw.batch-review` 統一終驗收 `[跳過/免測]`
