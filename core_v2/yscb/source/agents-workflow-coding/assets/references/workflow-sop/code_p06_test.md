# Phase 06：自動化測試與實機驗收守門契約 (`code.P06`)

- **載體**：`P06_test_plan.md`（範本 `@{path}("template://P06_test_plan.tmpl.md")`）。
- **測試與品質收斂**：依 @{skill}("testing-sop") 跑通全量回歸、檢視增量 `git diff` 清除新增 `S2/S3/S4` 瑕疵與工單編號註解；同一錯誤連續 2 次修復失敗強制停手觸發 @{skill}("discuss")。
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **Pre-UX 盲審**：呈交開發者前派發唯讀盲審子代理核查敷衍修補、需求契約遺漏與 Docstring 缺口。
@{if.end}()
- **§3 二元驗收簽核**：單案預設留 `- [ ] Pending` 停駐 `IN_PROGRESS` 等待開發者實機驗收；獲確認或母傘批次預授權後勾選 `- [x]` 並標註 `[測試通過]` 或 `[跳過/免測]`。

@{slot}("CODE_P06_GUIDES")
