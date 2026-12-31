# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元與整合測試（更新／新增） | `agents-workflow` Tier-0 有界快取並發、`_vfs_cache` 依賴記錄、`_merge_donor_overlay` 舊資產剝離、`_validation_cache` 寫入時間 racy-clean、`releaser` `readonly` 復原、`frontmatter` 單次跳脫、Windows 盤符路徑、`splitlines(keepends=True)`、`archive` 保 `handoff.md`、`plan_override`/`queue` 負向 | FR-01, FR-02, FR-04 | `yscb/source/agents-workflow/tests/{test_foundation_and_markdown,test_compiler_and_releaser,test_plan_engine_and_backlog,test_base_assets_e2e,test_sdk_and_hooks}.py` |
| **FT-02** | 門禁負向測試（新增／淨化） | `agents-workflow-coding` 圍欄程式碼塊內 `- [x]` 不繞過 `P06 §3`/`iterate §2` 簽核、繁中失敗詞與 `P06 §2` 全列通過、`INVALID_CARRIER`、split `P04` 追溯、`perf_review` 殘留掃描，零 `sys.modules` 注入 | FR-03, FR-04 | `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` |
| **RT-01** | 全量回歸與工作流編譯 | `dev check --all --strict`、`dev test` 雙模組、`aw compile && aw release --dry-run`、`kdb docs check --strict`、`doctor` | NFR-01 | `python yscb.py dev check --all --strict`、`python yscb.py dev test agents-workflow -j 2`、`python yscb.py dev test agents-workflow-coding -j 2`、`python yscb.py aw compile && python yscb.py aw release --dry-run`、`python yscb.py kdb docs check --strict`、`python yscb.py doctor` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `python yscb.py dev test agents-workflow -j 2` -> `63/63 [PASS]`（42644.1ms） | 2026-12-30 20:54 |
| **FT-02** | Passed | `python yscb.py dev test agents-workflow-coding -j 2` -> `12/12 [PASS]`（2097.9ms）；零 `is_sub_plan`/`_awc_gate_unit_pkg` | 2026-12-30 20:54 |
| **RT-01** | Passed | `dev check --all --strict` 10/10 `[PASS]`；`aw compile && aw release --dry-run` 109 artifacts / 31 skills / 0 warnings；`kdb docs check --strict` 48 份 0 errors/0 warns；`doctor` `[OK]` | 2026-12-30 20:54 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依據已簽核之母計畫 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼停靠豁免授權，本中繼子計畫標記 `[跳過/免測]`，統一留待母計畫 `aw.batch-review` 總驗收。
