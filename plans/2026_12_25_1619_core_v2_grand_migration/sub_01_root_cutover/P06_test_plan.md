# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 根目錄自舉與狀態驗證 | 驗證根目錄 `./yscb/` 扶正、6 模組就緒與 `bootstrap_cabin.py` 冪等識別 | FR-01, FR-02, EC-01 | `python3 yscb.py status --cold && python3 -O -B _meta/bootstrap_cabin.py` |
| **FT-02** | 2.0 工作流編譯與物化驗證 | 驗證 `AGENTS.md`（含 §3 工程規範）、`devcontainer_guardrails.md`、`release-modules` 技能共 28 支技能 91 產物 0 警告編譯與物化 | FR-03, EC-02 | `python3 -O -B yscb.py aw compile --cold && python3 -O -B yscb.py aw release --force --cold` |
| **FT-03** | `.gitignore` 冪等與 `docs/` 暫缺驗證 | 驗證 `gitignore sync` 保留母倉發布排除規則且 `kdb docs check --strict` 於 1.x `docs/` 清空後 0 Error / 0 Warn | FR-04, EC-03 | `python3 -O -B yscb.py gitignore sync --cold && python3 -O -B yscb.py kdb docs check --strict --cold` |
| **FT-04** | 2.0 計畫帳本原地接軌驗證 | 驗證根目錄 2.0 `aw plan status` 與 `aw plan check` 正確識別遷移主計畫與 `sub_01_root_cutover` 前沿 | FR-05, FR-06, EC-04 | `python3 -O -B yscb.py aw plan status --cold && python3 -O -B yscb.py aw plan check 2026_12_25_1619_core_v2_grand_migration/sub_01_root_cutover --cold` |
| **ET-01** | Tree-sitter 獨立環境重建與 AST 驗證 | 驗證移除 1.x `ys_codebase/.venv/` 後，根目錄重建 `.venv` 支援 10/10 語法與跨空間切片 | FR-01, EC-01 | `python3 -O -B yscb.py install ast@build --force && python3 -O -B yscb.py ast status --cold` |
| **RT-01** | 靜態憲法與元檢核全量回歸 | 驗證 6 模組 `dev check --all --strict` 與 `_meta/verify_repo_meta.py`（launcher + Py3.11 + 18 份活規格）0 失敗 0 警告 | NFR-01 | `python3 -O -B yscb.py dev check --all --strict --cold && python3 -O -B -W error::ResourceWarning _meta/verify_repo_meta.py` |
| **RT-02** | 六大核心模組隔離沙盒全量回歸 | 驗證 `knowledge-db`、`agents-workflow-coding`、`agents-workflow`、`ast`、`dev` 全軌道及 `core` 架構/白名單測試全數通過 | NFR-02 | `python3 -O -B yscb.py dev test <mod> --all-scopes -j 2 --cold`（6 模組） |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `Host Dir: /workspace/ys-codebase`, `YSCB Root: /workspace/ys-codebase/yscb`, `Modules: 6`, `Spaces: 14`; `bootstrap_cabin.py` 回報 already seeded exit 0 | 2026-12-25 16:48 |
| **FT-02** | Passed | `aw compile`: `targets=antigravity, artifacts=91, skills=28, warnings=0`; `aw release --force`: `written=91, warnings=0`；已驗證根目錄 `AGENTS.md` 含 §3 工程規範、`manual-yscb-cli` 含 Dev Container 防呆、`.agents/skills/release-modules/SKILL.md` 生成 | 2026-12-25 16:51 |
| **FT-03** | Passed | `gitignore sync`: `modified=False, Groups: core(13), agents-workflow(28)`（保留外部 `/yscb/release/**/*.zip` 等規則）；`kdb docs check --strict`: `gen=243, 已檢核託管文檔=0, errors=0, warns=0` | 2026-12-25 16:52 |
| **FT-04** | Passed | `aw plan status` 辨識主計畫 `[ACTIVE: aw.sub-plan@root_cutover#01 \| 0/4]` 與子計畫 `[ACTIVE: code.p06 \| 5/8]`；`aw plan check` 通過 `code.p01`~`code.p05` 防篡改複驗與 `P06` 追溯核驗並停靠 `WAITING_APPROVAL`（`EXIT=0`）；`legacy/1.x`（`b9ba470`）與 `main` 零異動 | 2026-12-25 17:13 |
| **ET-01** | Passed | `ast@2.0.0.0.build` 重建乾淨 `.venv` 完成；`ast status`: `grammars available (10): c, cpp, csharp, css, html, javascript, markdown, python, spice, typescript` | 2026-12-25 16:50 |
| **RT-01** | Passed | `dev check --all --strict`: 6/6 PASS（`agents-workflow`, `agents-workflow-coding`, `ast`, `core`, `dev`, `knowledge-db` 皆 `fails=0, warns=0`）；`_meta/verify_repo_meta.py` 雙項 PASS | 2026-12-25 16:52 |
| **RT-02** | Passed | `knowledge-db` **12/12 PASS**、`agents-workflow-coding` **10/10 PASS**、`agents-workflow` **37/37 PASS**、`ast` **44/44 PASS**、`dev` **75/75 PASS**、`core` (`test_core_architecture` + `test_gated_allow_rules`) **9/9 PASS**（全數 0 failed / 0 errors / 0 skipped） | 2026-12-25 17:09 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：檢視根目錄 2.0 佈局（`./yscb/`、`yscb.py`、`AGENTS.md`、`.agents/skills/release-modules/`、`CHANGELOG.md`、`README.md` 遷移橫幅、`plans/roadmap/` 與本遷移傘計畫 2.0 `plan.md`），Dev Container `tmpfs` 掛載切換已登記至 `TODO.md` — `[測試通過]`
