# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 驗證 `PY311_FSTRING_BACKSLASH`、`MODULE_README_MISSING`、`DOCS_INTERNAL_TAG_POLLUTION`、擴充版 `DOCS_PATH_POLLUTION` 與純 `ScopedVfs` 工作區啟動器靜態守門（46 條規則）正負向斷言 | REV-01 | `yscb/source/dev/tests/test_checker.py` (`test_py311_fstring_backslash_rule`, `test_readme_missing_internal_tags_and_expanded_docs_pollution`, `test_workspace_static_launcher_guard`) |
| **FT-02** | 單元／架構測試（新增） | 驗證自 `_meta/verify_repo_meta.py --launcher` 完整遷移之 6 項啟動器純標準庫、全域狀態、私有符號、執行期型別與 Py3.11 f-string 審計測試，以及 `core` 架構邊界回歸 | REV-02 | `yscb/source/core/tests/test_launcher_audit.py` (`TestLauncherAudit` 6 支) + `python3 -O -B yscb.py dev test core --no-check -k "test_launcher_audit or test_core_architecture" -j 2 --cold` |
| **ET-01** | 靜態守門與同步邊界驗證 | 驗證熱部署 46 條規則後 `dev check --all --strict --cold` 涵蓋 6 模組 + `workspace-launcher`（0 fail / 0 warn）、`_meta/` 徹底移除、`scripts/bootstrap_cabin.py` 退出碼 0、`aw compile` 0 warnings、`manual-yscb-cli/SKILL.md` §5 同步為 `[CONDITIONAL]`，且 `kdb docs check --strict --cold` 全倉零錯誤 | REV-01, REV-03, REV-04 | `test ! -d _meta && python3 -O -B yscb.py dev check --all --strict --cold && python3 -O -B yscb.py kdb docs check --strict --cold && python3 -O -B yscb.py aw compile --cold && python3 -O -B scripts/bootstrap_cabin.py` |
| **RT-01** | `dev` 子系統回歸與靶向復驗 | 驗證 `dev` 模組新增規則、腳手架、打包、測試沙盒與發布契約全量回歸及超時項目靶向復驗全綠 | REV-01, REV-03 | `python3 -O -B yscb.py dev test dev --all-scopes -j 2 --cold` + 靶向復驗 `python3 -O -B yscb.py dev test dev --no-check -k "test_check_validators_contributes_extension_point" --cold` |
| **RT-02** | `knowledge-db` 全量隔離回歸 | 驗證 `knowledge-db` 下游 `README.md` 與 `contributes/agents-workflow.json` 修正熱部署後全量沙盒回歸全綠 | REV-03, REV-04 | `python3 -O -B yscb.py dev test knowledge-db --all-scopes -j 2 --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | 隨 `dev` 回歸執行 3 支新增測試全過；熱部署後 46 條規則全倉執行 `[PASS] dev (files=29, contract=ok, fails=0, warns=0)`、`[PASS] workspace-launcher (files=2, contract=skipped, fails=0, warns=0)` | 2026-12-25 18:06 |
| **FT-02** | Passed | `[PASS] core (passed=15, failed=0, errors=0, skipped=0, 23501.4ms)`（`test_launcher_audit.py` 6 支 + `test_core_architecture.py` 9 支全綠，0 skipped） | 2026-12-25 18:06 |
| **ET-01** | Passed | `META_REMOVED_OK`；`dev check --all --strict --cold` 7/7 PASS（`agents-workflow` 26f、`agents-workflow-coding` 5f、`ast` 27f、`core` 132f、`dev` 29f、`knowledge-db` 22f、`workspace-launcher` 2f，皆 `fails=0, warns=0`）；`[knowledge-db] 文檔一致性檢核 (gen=292, 已檢核託管文檔=25, 未託管略過=122, errors=0, warns=0)`；`[PASS] Compile dry-run OK (targets=antigravity, artifacts=91, skills=28, warnings=0)`；`scripts/bootstrap_cabin.py` 退出碼 0（`already seeded`）；`.agents/skills/manual-yscb-cli/SKILL.md` §5 確認 `ast clean` / `kdb clean` 皆為 `[CONDITIONAL]` | 2026-12-25 18:06 |
| **RT-01** | Passed | 初跑 `dev test dev --all-scopes -j 2 --cold` 輸出 `passed=77, failed=1`（僅 `test_check_validators_contributes_extension_point` 因容器 `virtiofs` 並發 I/O 偶發超時 `30955.3ms > 30000ms`，無邏輯斷言失敗）；依開發者指示改跑靶向復驗 `dev test dev --no-check -k "test_check_validators_contributes_extension_point" --cold` 輸出 `[PASS] dev (passed=1, failed=0, errors=0, skipped=0, 40494.8ms)`（復驗範圍：單點超時案例，餘 77 支已於同碼基初跑全過且 Wave 1 全量亦為 `passed=78, failed=0`） | 2026-12-25 18:14 |
| **RT-02** | Passed | `[PASS] knowledge-db (passed=12, failed=0, errors=0, skipped=0, 67716.0ms)` | 2026-12-25 18:07 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

> **強制二元標定**：嚴禁未獲開發者確認即代為勾選！獲開發者明確拍板後，始可勾選 `- [x]` 並於同行明確標註 `[測試通過]`（實機驗收無誤）或 `[跳過/免測]`（開發者明示免測，或引用母計畫預先批次授權條款）。

- [x] **UX-01**：檢視 2.0 正式根目錄 `README.md`、6 大模組下游 `README.md`、46 條 `dev check --all`（含 `workspace-launcher`）與 `core/tests/test_launcher_audit.py` 內化守門、`_meta/` 徹底刪除與 `.agents/skills/manual-yscb-cli/SKILL.md` §5 `[CONDITIONAL]` 同步結果，確認符合預期 — [跳過/免測]
