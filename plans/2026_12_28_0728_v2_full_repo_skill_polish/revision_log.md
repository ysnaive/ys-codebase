# 快速迭代紀錄書 (Revision Log)

> **建立日期**：2026-12-28 08:47  
> **狀態帳本**：[plan.md](./plan.md)  

> **快速迭代守門**：每次 `aw.revision` 對應一筆遞增 `### [REV-XX]` 區段；所有欄位皆須填寫具體事實不得留空，完成變更、相關 `docs/` 同步與回歸驗證後勾選 `- [x]`，並執行 `python yscb.py aw plan check` 通關。若修改超出單步可控範圍或涉及公開契約變更，請改以 `python yscb.py aw plan add` 升級標準流程。

---

## 1. 迭代紀錄清單 (Revision Entries)

### [REV-01] en_workflows_catalog
- **異動檔案**：`yscb/source/agents-workflow/agents_workflow/builtins_macros.py`、`yscb/source/agents-workflow/tests/test_foundation_and_markdown.py`、`.agents/skills/plan/references/workflow-catalog.md`（物化產物）
- **變更摘要**：回應 `DI-01`，將 `eval_macro_workflows_catalog()` 與 `_format_catalog_param()` 輸出之 Markdown 標題、表頭與參數狀態詞統一改為英文（`Standard Workflows` / `Standalone Steps` / `Param` / `When to Use` / `Description` / `required` / `optional` / `none`），同步更新 `test_foundation_and_markdown.py` 對應斷言並強制重釋出。
- **驗證結果**：`python yscb.py dev check agents-workflow --strict` PASS（32 files, 0 fails, 0 warns）；`python yscb.py dev test agents-workflow -j 2` PASS（51/51, 28.0s）；`dev build` + `install agents-workflow@build --force` + `git checkout -- yscb.config.json` + `aw compile && aw release --force`（103 artifacts / 36 skills / 0 warnings）；全倉 73/73 物化 Skill 確認零中文翻譯殘留（僅剩 9 檔刻意保留雙語門禁字面值）。
- [x] 完成變更與回歸驗證

### [REV-02] opt_in_parallel_plan_focus
- **異動檔案**：`yscb/source/agents-workflow/assets/skills/{plan,auto,continue}/SKILL.md`、`yscb/source/agents-workflow/assets/skills/how-to-yscb/references/workflow-recipes.md`
- **變更摘要**：修正多計畫焦點規則為 Opt-In 制：日常預設假設單一主 Session，可自由以 `plan set-active` 切換 `active_plan`（含切進／切出 `sub_XX` 子計畫，不受 `PAUSED`/`IDLE` 擱置計畫阻擋）；僅於開發者顯式告知並行多 Session 或開支線不動焦點時，才使用 `--no-active` + `-p <plan_rel>` 且不動 `active_plan`；同步於 `how-to-yscb/references/workflow-recipes.md` §3 補記使用者指引。
- **驗證結果**：`python yscb.py dev check agents-workflow --strict` PASS（32 files, 0 fails, 0 warns）；`dev build` + `install agents-workflow@build --force` + `git checkout -- yscb.config.json` + `aw compile && aw release --force`（103 artifacts / 36 skills / 0 warnings）；驗證 `.agents/skills/plan/SKILL.md` 與 `how-to-yscb/references/workflow-recipes.md` 已正確物化新條文。
- [x] 完成變更與回歸驗證

### [REV-03] vscode_umbrella_focus_swap
- **異動檔案**：`yscb/source/agents-workflow/agents_workflow/vscode_providers.py`、`yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`、`yscb/source/vscode-support/extension_src/src/dashboardWebview.ts`、`yscb/source/vscode-support/extension_src/test/extension.test.mjs`、`yscb/source/vscode-support/assets/extension/{dist/extension.js,bundle_manifest.json}`
- **變更摘要**：① 於 `vscode_providers.py::build_plans_view_response` 實作傘計畫 Focus-Swap：當 `active_plan` 位於子計畫 `sub_XX` 時，頂部卡片與攤平檔案維持當前子計畫，下方直接列出母計畫 foldout（固定置首、`arrow-up` 圖示）＋其餘兄弟子計畫（不重複列出當前子計畫、不再塞進 `Other Open Plans`）；② 於 `dashboardWebview.ts` 新增 `.prog-lbl`（`flex: 1 1 auto; min-width: 0`）與 `.prog-cnt`（`flex: 0 0 auto; overflow: visible; text-overflow: clip`），確保 `n / m` 步階計數高優先顯示不被長 step 名稱壓制；③ 補齊 Python 與 Node 單元回歸測試。
- **驗證結果**：TS `npm run typecheck && npm run build && npm test` PASS（16/16, `dist/extension.js=135,372B`）；`dev check --all --strict` 10/10 PASS；`dev test agents-workflow -j 2` 51/51 PASS、`dev test vscode-support -j 2` 21/21 PASS；雙模組 `dev build` + `install @build --force` + `git checkout -- yscb.config.json` + `vscode sync`（`extension_synced=True`）全綠。
- [x] 完成變更與回歸驗證
