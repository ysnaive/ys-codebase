# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 驗證 `AwConfig.language` 預設 `"auto"`、BCP-47 拆解與父鏈展開恆以 `"en"` 結尾、互動語言指令格式化、多語系模板候選 URI 探測序、`eval_macro_lang`（`tag`/`directive`/`chain`）與 `compute_validation_env_fp` 語系失效 | FR-01, FR-02, FR-03, EC-01 | `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py::TestAwFoundationPrimitives.test_i18n_bcp47_fallback_directives_template_candidates_and_lang_macro` |
| **FT-02** | 單元測試（新增） | 驗證 `@{num}()` 8 種樣式格式化（含 `alpha`/`greek` 進位與 `circled` 邊界）、非 fenced code block 標題階層遞進／歸零、具名 `group` 隔離與未知樣式錯誤診斷 | FR-04, EC-02 | `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py::TestAwFoundationPrimitives.test_autonum_styles_heading_hierarchy_groups_and_invalid_style` |
| **FT-03** | 整合測試（新增） | 驗證 `verify_markdown_document` 對英文模板與 `[PASSED]`/`[SKIPPED/WAIVED]` 標籤通過、攔截英文佔位符，以及 `prepare_revision`/`check_revision` 依英文 `revision_log.tmpl.md` 生成與通關 | FR-02 | `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py::TestAwVerifyMarkdownService.test_english_template_markdown_verifier_and_revision_prepare` |
| **FT-04** | 契約測試（新增） | 驗證沙盒內 `language="auto"` 繼承 `core.locale`、`AGENTS.md` 自動注入繁中／英文互動語言、`templates/{lang}` + `en` 回退 + 平鋪相容，以及 `core.locale` 變更／顯式覆寫／新增高優先級語系模板即時使短迴路失效 | FR-01, FR-02, FR-03, EC-01 | `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py::TestCompilerReleaserAndValidator.test_auto_locale_templates_fallback_agents_lang_and_cache_invalidation` |
| **ET-01** | 契約與負向測試（新增） | 驗證 `@{num}()` 於 `@{if}` 剪枝後執行（零斷號）、`antigravity`/`claude` 雙目標獨立計數、`@{literal}` 與 HTML 註解完整防護、未知 `style` 觸發編譯 `ERROR` 診斷 | FR-04, EC-02 | `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py::TestCompilerReleaserAndValidator.test_autonum_post_if_pruning_per_target_literal_and_invalid_style` |
| **RT-01** | 子系統回歸 | 執行 `agents-workflow` 全量預設軌道測試（含 `<auto-contract>`、foundation、compiler/releaser、plan engine/backlog）與知識庫文檔靜態檢核 | NFR-01 | `python yscb.py dev test agents-workflow --no-check -j 2`；`python yscb.py kdb docs check docs/agents-workflow --strict` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `test_i18n_bcp47_fallback_directives_template_candidates_and_lang_macro` 通過（驗證 BCP-47、模板探測、`@{lang}` 與 `_validation_cache` 指紋變動） | 2026-12-28 08:04 |
| **FT-02** | Passed | `test_autonum_styles_heading_hierarchy_groups_and_invalid_style` 通過（8 樣式、多層標題、fenced block 隔離、群組與非法樣式診斷） | 2026-12-28 08:04 |
| **FT-03** | Passed | `test_english_template_markdown_verifier_and_revision_prepare` 通過（英文 P06 模板、英文佔位符攔截與英文 `revision_log.md` 準備／驗證） | 2026-12-28 08:04 |
| **FT-04** | Passed | `test_auto_locale_templates_fallback_agents_lang_and_cache_invalidation` 通過（驗證 `core.locale` 切換與新語系模板建立觸發短迴路失效） | 2026-12-28 08:04 |
| **ET-01** | Passed | `test_autonum_post_if_pruning_per_target_literal_and_invalid_style` 通過（雙目標零斷號、`@{literal}` 與註解保留、非法 `style` 報錯） | 2026-12-28 08:04 |
| **RT-01** | Passed | `python yscb.py dev test agents-workflow --no-check -j 2` 全綠（`passed=51, failed=0, errors=0, skipped=0`, 26.8s）；`kdb docs check docs/agents-workflow --strict` 通過（8 篇託管文檔 `errors=0, warns=0`）；靜態檢查除舊安裝包尚未註冊 `agents-workflow.macro_lang` 導致之部署前雞生蛋訊息外，其餘 32 檔契約與隔離檢核全綠（待 `@gatekeeper` 打包熱部署 `@build` 後重跑 `dev check --all --strict` 終驗） | 2026-12-28 08:04 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依母計畫批次藍圖 [../batch_blueprint.md](../batch_blueprint.md) §3 預先批次授權條款豁免中繼子計畫人工停靠，待 `@gatekeeper` 完成 `@build` 熱部署與全倉 `aw compile && aw release` 驗證，最終統一收斂至母計畫 `aw.batch-review` 總驗收 `[跳過/免測]`
