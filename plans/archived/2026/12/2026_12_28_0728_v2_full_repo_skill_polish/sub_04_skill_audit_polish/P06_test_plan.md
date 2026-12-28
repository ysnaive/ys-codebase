# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（修改擴充） | 驗證 `upsert_frontmatter_bool` 正向插入 `disable-model-invocation: true`、CRLF 換行保留、既有鍵冪等不覆寫與無 frontmatter 拋 `ValueError` | FR-01 | `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py::TestAwFoundationPrimitives::test_frontmatter_parse_duplicate_reject_and_rewrite` |
| **FT-02** | 整合沙盒測試（新增） | 驗證 `claude`（支援）vs `codex`（不支援）獨立目錄差異投影、`antigravity` 單目標對 `B-Strict` (`auto`/`skill-audit`) 自動注入硬鎖且不誤加於 `B-Assist` (`pause`) | FR-01, FR-02 | `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py::TestAwCompilerAndReleaser::test_disable_model_invocation_projection_and_shared_dir_guard` |
| **ET-01** | 邊界沙盒測試（新增） | 驗證 `antigravity + codex` 共享 `.agents/skills` 時採保守交集省略 `disable-model-invocation`，並驗證目標切換觸發指紋重釋出 | EC-01 | `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py::TestAwCompilerAndReleaser::test_disable_model_invocation_projection_and_shared_dir_guard` |
| **RT-01** | 全倉靜態與契約檢查 | 全倉 10/10 模組嚴格合規檢查（含自舉後新版 `_schema.json` 驗證 `supports_disable_model_invocation` 欄位） | FR-03, FR-04, NFR-01 | `python yscb.py dev check --all --strict` |
| **RT-02** | 子系統預設軌道回歸 | `agents-workflow` 完整 `Logical + Contract` 自動化回歸（含零 `ResourceWarning` 守門） | FR-01, FR-02, EC-01, NFR-01 | `python yscb.py dev test agents-workflow -j 2` |
| **RT-03** | 全倉編譯發布與文檔門禁 | 實機 `@build` 熱部署、`aw compile && aw release` 0 warnings、frontmatter 硬鎖實測驗證與託管文檔一致性檢查 | FR-02, FR-03, FR-04, NFR-01 | `python yscb.py aw compile && python yscb.py aw release && python yscb.py kdb docs check --strict` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :--- |
| **FT-01** | Passed | `test_foundation_and_markdown.py` 21/21 PASS（含 `upsert_frontmatter_bool` 正向/CRLF/冪等/異常斷言） | 2026-12-28 09:40 |
| **FT-02** | Passed | `test_compiler_and_releaser.py` 全綠（驗證 `claude` vs `codex` 差異投影與 `antigravity` 精準對 `B-Strict` 注入、`pause` 不注入） | 2026-12-28 09:40 |
| **ET-01** | Passed | 同上測試案例驗證 `antigravity + codex` 共享 `.agents/skills` 保守省略 `disable-model-invocation` 且切回單目標時指紋觸發重建 | 2026-12-28 09:40 |
| **RT-01** | Passed | `dev check --all --strict` 10/10 模組 PASS（`fails=0, warns=0`；`agents-workflow` 32 files, `contract=ok`） | 2026-12-28 09:41 |
| **RT-02** | Passed | `dev test agents-workflow -j 2` PASS（`passed=52, failed=0, errors=0, skipped=0`, 31.8s） | 2026-12-28 09:40 |
| **RT-03** | Passed | `agents-workflow@2.0.0.0.build`（105 files）熱部署完成並還原 `yscb.config.json`；`aw compile && aw release` 103 artifacts / 36 skills / 0 warnings；實測 frontmatter 硬鎖精準命中 5 支 `B-Strict`（`auto`, `code-audit`, `release-modules`, `skill-audit`, `test-audit`）；`kdb docs check --strict` 48 managed / 0 errors / 0 warns（gen=1145） | 2026-12-28 09:41 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：`[跳過/免測]`（開發者明示免測結案；自動化測試 52/52、`dev check` 10/10、`aw compile && aw release` 0 warnings 與 frontmatter 5 支 `B-Strict` 精準硬鎖均已實測驗證通過）
