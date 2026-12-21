# 需求釐清與決策討論契約 (`aw.discuss`)

- **載體**：`discuss_{param}.md`（預設 `discuss_init.md`，範本位於 `@{path}("template://discuss.tmpl.md")`）。
- **核心原則**：先釐清背景、痛點、成功判準與明確排除邊界，嚴禁未確認細節即臆測開工。
- **過站條件**：將經開發者確認之決策編號為 `DR-01..NN`，清零所有佔位符並勾選確認項後執行 `yscb aw plan check`。

@{slot}("WORKFLOW_DISCUSS_GUIDES")
