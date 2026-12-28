# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合與編譯回歸 | 驗證 `agents-workflow` 47 份冷眼精修資產（17 Skills + 13 refs + 6 standards + 10 `templates/en/` + contributes）、單焦點逐項討論規則強化與 `@{lang}`/`@{num}()` 編譯投影全數通過 | FR-01 | `python yscb.py dev test agents-workflow -j 2`（51 cases）＋ `aw compile && aw release` |
| **FT-02** | 整合與雙開關矩陣回歸 | 驗證 `agents-workflow-coding` 40 份冷眼精修資產、`code_perf_run.md` 去重、`code-audit/SKILL.md` `subagents="off"` 零滲漏修復與雙語門禁標記契約全數通過 | FR-02 | `python yscb.py dev test agents-workflow-coding -j 2`（9 cases）＋ 6 組 `(subagents × testing)` 矩陣檢核 |
| **FT-03** | 生態模組與指引回歸 | 驗證 `dev`（`manual-yscb-dev` 1 Hub + 4 refs）、`knowledge-db`（`standards-docs` 純度）、`gdrive-workspace`、`ast`、`vscode-support`、`gcp-support` 共 25 份英文精修資產與 `docs/dev/README.md` 同步無誤 | FR-03 | `python yscb.py dev test dev -j 2`（77 cases）＋ `python yscb.py dev test knowledge-db -j 2`（17 cases）＋ `dev check --all --strict` |
| **FT-04** | 母倉常駐資產與投影驗證 | 驗證母倉 `yscb/config/agents-workflow/` 8 Skills + 5 snippets（含每輪常駐 `dev_mod_routing.md` / `project_role.md` / `engineering_standards.md` 與 36 支 Skill `description`）編譯發布零告警與實測減重 | FR-04 | `python yscb.py aw compile && python yscb.py aw release`（`targets=antigravity, artifacts=103, skills=36, warnings=0`）＋ 編譯產物減重統計 |
| **ET-01** | 巨集、插槽與雙語模板邊界 | 驗證全部 `@{num}()`、`@{literal}`、`@{if}` 巨集平衡展開、`AGENTS_SKILL_ROUTING` 嚴格單行兩欄 GFM 列零空行、23 份 `zh-TW` 發布模板與 23 份 `en` 保底模板無損 | EC-01 | `aw compile && aw release`（0 warnings, 0 unexpanded `@{num}()`）＋ `dev test agents-workflow{,-coding} -j 2` |
| **ET-02** | 選配隔離與零孤兒守門 | 驗證 `agents-workflow` 零 `knowledge-db` 硬依賴、`manual-yscb-dev` 保留 `has_skill="standards-docs"` 守門且零 `'yscb dev '`、編譯零孤兒參考檔 | EC-02 | `dev check --all --strict`＋ `aw compile`（0 orphan refs, `warnings=0`）＋ `dev test dev -j 2` |
| **RT-01** | 全倉合規、測試與熱部署回歸 | 驗證 10/10 模組 `dev check --all --strict` 前後皆 0 fails/0 warns、154/154 預設軌道測試全綠、8 模組 `@build` 熱部署與 `yscb.config.json` 還原潔淨、零工單編號與零殘留 CJK | NFR-01 | `python yscb.py dev check --all --strict`＋4 模組 `dev test -j 2`＋8 模組 `dev build` / `install @build --force`＋`git checkout -- yscb.config.json` |
| **RT-02** | 系統知識庫全量合規回歸 | 驗證 `docs/dev/README.md` 同步與全部託管文檔 `D1`–`D4` 零錯誤零告警 | NFR-01 | `python yscb.py kdb docs check --strict` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `dev test agents-workflow -j 2`: `passed=51, failed=0, errors=0, skipped=0` (27.0s)；`polish-aw` 47 檔減重 `205,119B -> 161,368B (-43,751B, -21.3%)`, `2,581L -> 2,452L (-129L)`；`AGENTS.md` 明確強制 `Ask ONLY ONE topic/question per turn` 與 `Traditional Chinese (繁體中文; do not mix Simplified Chinese)` (`zh-TW`) | 2026-12-28 08:41 |
| **FT-02** | Passed | `dev test agents-workflow-coding -j 2`: `passed=9, failed=0, errors=0, skipped=0` (2.0s)；`polish-coding` 40 檔減重 `197,615B -> 149,835B (-47,780B, -24.2%)`, `2,012L -> 1,884L (-128L)`；6 組 `(subagents × testing)` 矩陣驗證 `subagents="off"` 零滲漏 | 2026-12-28 08:41 |
| **FT-03** | Passed | `dev test dev -j 2`: `passed=77, failed=0, errors=0, skipped=0` (47.9s)；`dev test knowledge-db -j 2`: `passed=17, failed=0, errors=0, skipped=0` (3.2s)；`polish-eco` 25 份 EN 資產減重 `80,189B -> 66,672B (-13,517B, -16.9%)`, `931L -> 899L (-32L)` 並同步 `docs/dev/README.md` | 2026-12-28 08:41 |
| **FT-04** | Passed | `polish-config` 13 份 MD 資產減重 `71,178B -> 59,846B (-11,332B, -15.9%)`；`aw compile && aw release` 通過（`targets=antigravity, artifacts=103, skills=36, warnings=0`）；編譯產物 `.agents/skills/**/*.md`（73 檔）`391,697B -> 304,921B (-86,776B, -22.2%)`、36 支 frontmatter `description` `11,585B -> 7,817B (-32.5%)`、`AGENTS.md` `10,211B -> 7,667B (-24.9%)`、常駐總負載 `21,796B -> 15,484B (-6,312B, -29.0%)` | 2026-12-28 08:42 |
| **ET-01** | Passed | `aw compile && aw release` 0 warnings、0 未展開 `@{num}()` 標題、23 份 `zh-TW` 發布模板完整物化；所有 `@{literal}`/`@{if}` 配對與 `AGENTS_SKILL_ROUTING` 單行兩欄 GFM 列檢核無誤 | 2026-12-28 08:42 |
| **ET-02** | Passed | `aw compile` 0 orphan references、`warnings=0`；`manual-yscb-dev` 零 `'yscb dev '` 違規、`standards-docs` 領域純度與選配 `knowledge-db` 守門全綠 | 2026-12-28 08:42 |
| **RT-01** | Passed | `dev check --all --strict`（安裝前後均驗）：10/10 模組 PASS（`fails=0, warns=0`）；4 模組預設軌道共 `154/154 passed, 0 failed, 0 errors, 0 skipped`；8 模組 `dev build` + `install @build --force` 完成（`agents-workflow` 105f、`agents-workflow-coding` 65f、`dev` 45f、`knowledge-db` 38f、`gdrive-workspace` 34f、`ast` 56f、`vscode-support` 32f、`gcp-support` 21f；snapshot `snap_20261228T084145018312Z_0077`），`yscb.config.json` 已還原潔淨；4 切片 125 份 EN 原始檔總減重 `554,101B -> 437,721B (-116,380B, -21.0%)` | 2026-12-28 08:42 |
| **RT-02** | Passed | `kdb docs check --strict`: `gen=1121, managed=48, unmanaged=165, errors=0, warns=0` | 2026-12-28 08:42 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依母計畫 [../batch_blueprint.md](../batch_blueprint.md) §3 批次中繼停靠豁免授權條款，本中繼子計畫已通過 4 切片全量 diff 審計、10/10 `dev check --all --strict`、154/154 預設軌道測試、8 模組 `@build` 熱部署、`aw compile && aw release`（0 warnings；常駐 prompt 減重 -29.0%）與 `kdb docs check --strict` 驗收，豁免中繼人工 UX 停靠並收斂至母計畫 `aw.batch-review` 統一終驗收 `[跳過/免測]`
