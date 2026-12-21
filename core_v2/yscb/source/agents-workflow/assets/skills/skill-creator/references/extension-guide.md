# YSCB 2.0 技能與工作流擴充契約 (Extension Guide)

## 1. 專案層客製化 (`config://agents-workflow/contribute.json`)

- `skills`：宣告自有 `SKILL.md` 目錄或向既有技能掛載額外 `references`、`scripts`、`assets`。
- `inserts`：向任一公開插槽（如 `PROJECT_ROLE_AND_BOUNDARIES`、`AGENTS_SKILL_ROUTING`）以 `below`、`above` 或 `replace` 注入片段（`yscb aw list slots` 可查全量清單）。
- 撰寫教學巨集範例時，務必使用 `@{literal.begin}()@{literal.begin}() ... @{literal.end}()@{literal.end}()` 保護原文避免編譯期誤展開。

## 2. 模組層工作流擴充 (`contributes/agents-workflow.json`)

- `actions`：宣告 `title`、`refs`、`outputs`、`prepare`、`gates`、`on_resume` 六欄位（鍵名不可含 `@`）。
- `composites`：以 `chain` 與 `wires`（`after`/`before`）串接既有節點，並支援 `@{literal.begin}()Composite@{param}@{literal.end}()` 向下廣播。
