# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 驗證合法單／雙引號內含 `: ` 之 YAML 純量可正常解析，且 Stage 2 完整通過含引號 `description` 編譯與 DMI 投影 | FR-01, EC-01, EC-03 | `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py::TestFrontmatter::test_quoted_colon_space_scalar_passes`、`test_compiler_and_releaser.py::TestCompilerStrictFrontmatter::test_stage2_quoted_description_and_if_guard_pass` |
| **ET-01** | 邊界／異常測試（新增） | 驗證未引號純量含 `: ` 或尾端 `:` 於 `parse_frontmatter` 拋出 `ValueError` 並由編譯器轉為 `fm:<sid>` 阻斷診斷 | FR-01, EC-01 | `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py::TestFrontmatter::test_unquoted_colon_space_and_trailing_colon_rejected`、`test_compiler_and_releaser.py::TestCompilerStrictFrontmatter::test_unquoted_colon_in_description_fails_compile` |
| **ET-02** | 邊界／異常測試（新增） | 驗證 `description` 含 `<`／`>` 或字元數 `> 1,024` 遭 Stage 2 編譯閘門決定性攔截 | FR-01, EC-02 | `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py::TestCompilerStrictFrontmatter::test_description_angle_brackets_and_length_cap_rejected` |
| **RT-01** | 子系統回歸 | `agents-workflow` 與 `agents-workflow-coding` 全量單元／整合測試（含無 `kdb` 降級與條件巨集覆蓋） | FR-01, EC-03, EC-04, NFR-02 | `python yscb.py dev test agents-workflow -j 2 && python yscb.py dev test agents-workflow-coding -j 2` |
| **RT-02** | 全倉靜態與發行回歸 | 全模組嚴格靜態稽核、`@build` 熱部署後 `aw compile && aw release`（0 warnings）與 `kdb docs check --strict` | FR-02, FR-03, FR-04, FR-05, EC-04, NFR-02 | `python yscb.py dev check --all --strict && python yscb.py aw compile && python yscb.py aw release && python yscb.py kdb docs check --strict` |
| **RT-03** | 全倉 30 技能量化與嚴格 Schema 復測 | 實測 `.agents/skills/` 精確 30 目錄（0 舊 `dev-mod-*` 殘留）、30/30 通過嚴格 YAML 1.2 解析、0 `<`/`>`、100% 符合 `passive≤300`/`hybrid≤180`/`explicit≤100`、全部 `SKILL.md ≤ 120L`、0 `>100L` 參考缺 TOC、0 H3 劫持、常駐載荷淨降 `≥ 2,500 B` | FR-02, FR-03, FR-04, FR-05, NFR-01 | 全倉只讀 Python 嚴格 YAML／分級預算／常駐載荷復測腳本 |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :--- |
| **FT-01** | **PASS** | `TestFrontmatter.test_quoted_colon_space_scalar_passes` (`14.1ms`) ＋ `TestCompilerStrictFrontmatter.test_stage2_quoted_description_and_if_guard_pass` (`2036.4ms`)，2/2 通過 | 2026-12-28 10:19 |
| **ET-01** | **PASS** | `TestFrontmatter.test_unquoted_colon_space_and_trailing_colon_rejected` (`11.7ms`) ＋ `TestCompilerStrictFrontmatter.test_unquoted_colon_in_description_fails_compile` (`1903.9ms`)，2/2 通過 | 2026-12-28 10:19 |
| **ET-02** | **PASS** | `TestCompilerStrictFrontmatter.test_description_angle_brackets_and_length_cap_rejected` (`2934.8ms`)，1/1 通過 | 2026-12-28 10:19 |
| **RT-01** | **PASS** | `dev test agents-workflow -j 2` **57/57 PASS** (`0F/0E/0S`, `41.6s`)；`dev test agents-workflow-coding -j 2` **9/9 PASS** (`0F/0E/0S`, `1.9s`) | 2026-12-28 10:19 |
| **RT-02** | **PASS** | `dev check --all --strict` **10/10 PASS** (`0F/0W`)；7/7 模組 `@build` 熱部署＋還原 `yscb.config.json` 潔淨；`aw compile`（106 artifacts, 30 skills, 0 warns）＋ `aw release --force`（106 written, 0 warns）；`kdb docs check --strict`（48 managed, 0E/0W） | 2026-12-28 10:19 |
| **RT-03** | **PASS** | 30/30 技能（0 舊 `dev-mod-*` 殘留）；30/30 嚴格 YAML 1.2 通過（0 未引號 `: `/尾端 `:`、0 `<`/`>`、0 `>1024c`）；30/30 方案 A 預算合規（`passive` max 265c、`hybrid` max 177c、`explicit` max 91c）；30/30 DMI 投影精準；30/30 `SKILL.md ≤ 120L`（max 76L，`how-to-yscb` 61L、`how-to-config-yscb` 64L）；46 參考檔 0 缺 TOC / 0 H3 劫持 / 0 槽位外洩 / 0 宿主參數外洩；總常駐 `15,418 B → 11,840 B`（淨降 **`3,578 B` / `-23.2%`**；排除 5 DMI 為 `11,435 B`，`-25.8%`） | 2026-12-28 10:20 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：檢視 30 技能常駐載荷前後對照（`15,418 B` → 精修後 `11,840 B`，`-23.2%`）、`dev-mod-guardrails` 樞紐結構與 `AGENTS.md` 單列路由，確認符合 2.0 發版與後續 `sub_06` A/B 測試基準 `[測試通過]`
