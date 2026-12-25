# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 文檔靜態治理與詞典檢核 | 驗證全倉 25 篇託管知識庫文檔通過 `D1`–`D4` 嚴格檢核（`errors=0, warns=0`）與詞典 20 筆無 `DN-XX`/`DR-XX` 違規 | REV-01 | `python3 -O -B yscb.py kdb docs check --strict --cold && python3 -O -B yscb.py kdb lexicon list --cold` |
| **FT-02** | 零邏輯變更機械 AST 審計與全模組靜態守門 | 驗證全倉 28 支異動 `.py` 檔（含 `scripts/bootstrap_cabin.py` 對比 `HEAD:_meta/bootstrap_cabin.py`）剝除 Docstring 後 AST 零差異，且 6 大模組全過 `dev check --all --strict` 與啟動器純標準庫元稽核 | REV-02, REV-03 | `ast.dump` 機械零差異腳本 + `python3 -O -B yscb.py dev check --all --strict --cold` + `python3 -O -B -W error::ResourceWarning _meta/verify_repo_meta.py --launcher` |
| **ET-01** | 自舉腳本與工作流編譯發布邊界驗證 | 驗證移置後之 `scripts/bootstrap_cabin.py` 維持已自舉防護（退出碼 0）、`_meta/` 僅保留 `verify_repo_meta.py`，以及更新 `project_role.md` 後 `aw compile` / `aw release --force` 零警告同步 `AGENTS.md` | REV-03 | `python3 -O -B scripts/bootstrap_cabin.py && python3 -O -B yscb.py aw compile --cold && python3 -O -B yscb.py aw release --force --cold` |
| **RT-01** | `knowledge-db` 全量隔離回歸 | 驗證託管文檔分類、`D1`–`D4` 檢核、同步與雙向詞典在純標準庫沙盒全量回歸全綠 | REV-01, REV-02 | `python3 -O -B yscb.py dev test knowledge-db --all-scopes -j 2 --cold` |
| **RT-02** | `core` 架構邊界回歸 | 驗證內核六域單向依賴、SDK 匯出邊界與模組契約回歸全綠 | REV-02 | `python3 -O -B yscb.py dev test core --no-check -k "test_core_architecture" -j 2 --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `[knowledge-db] 文檔一致性檢核 (gen=266, 已檢核託管文檔=25, 未託管略過=115, errors=0, warns=0)`；詞典清冊 `20 筆`（9 `[project]` + 11 `[contributes]`，0 `DN-XX`/`DR-XX`） | 2026-12-25 17:41 |
| **FT-02** | Passed | `AST_CHECK_RESULT: checked=28 diffs=0`；`[PASS] agents-workflow (files=26, contract=ok, fails=0, warns=0)`、`[PASS] agents-workflow-coding (files=5, contract=ok, fails=0, warns=0)`、`[PASS] ast (files=27, contract=ok, fails=0, warns=0)`、`[PASS] core (files=131, contract=ok, fails=0, warns=0)`、`[PASS] dev (files=29, contract=ok, fails=0, warns=0)`、`[PASS] knowledge-db (files=22, contract=ok, fails=0, warns=0)`；`[PASS] launcher pure-stdlib, globals & Python 3.11 f-string compatibility audit` | 2026-12-25 17:41 |
| **ET-01** | Passed | `YS-Codebase 2.0 workspace is already seeded (core + dev exist under yscb/.modules/).`（exit 0）；`[PASS] Compile dry-run OK (targets=antigravity, artifacts=91, skills=28, warnings=0)`；`Release completed (targets=antigravity): written=91, unchanged=0, removed=0, unmerged=0, warnings=0` | 2026-12-25 17:40 |
| **RT-01** | Passed | `[PASS] knowledge-db (passed=12, failed=0, errors=0, skipped=0, 47719.1ms)` | 2026-12-25 17:41 |
| **RT-02** | Passed | `[PASS] core (passed=9, failed=0, errors=0, skipped=0, 22114.5ms)` | 2026-12-25 17:41 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

> **強制二元標定**：嚴禁未獲開發者確認即代為勾選！獲開發者明確拍板後，始可勾選 `- [x]` 並於同行明確標註 `[測試通過]`（實機驗收無誤）或 `[跳過/免測]`（開發者明示免測，或引用母計畫預先批次授權條款）。

- [x] **UX-01**：檢視轉正後之 25 篇 `docs/` 系統知識庫（含 `docs/README.md`、`docs/_project/{OVERVIEW,ARCHITECTURE}.md` 與五大領域手冊）、20 筆 `kdb lexicon` 詞典、`scripts/bootstrap_cabin.py` 歸位、`_meta/` 退休（僅餘 `verify_repo_meta.py`）與 `AGENTS.md` 同步結果，確認符合預期 — [跳過/免測]
