---
name: todo
description: 管理輕量待辦與微觀技術債帳本（TODO.md），執行免讀盲寫追加（add）、清單檢索（list）與晉升立項（promote）。觸發情境：顯式呼叫、順手記錄技術債或提取待辦納入計畫時。
---

# 輕量待辦與技術債帳本 (TODO)

- **免讀追加**：執行 `yscb aw todo add "<描述>" [--tag <類別>]`，自動配發單調遞增 `TODO-XX` 編號（範本位於 `@{path}("template://todo.tmpl.md")`）。
- **檢視清單**：執行 `yscb aw todo list`（加 `-a` 顯示已完成項）。
- **晉升納入計畫**：
  - 獨立開立新計畫：`yscb aw todo promote TODO-01 --slug <slug>`（自動起手 `aw.discuss` + `aw.todo@TODO-01`）。
  - 併入當前活躍計畫：`yscb aw todo promote TODO-01`（追加 `aw.todo@TODO-01` 至隊尾）。
- 完成後於 `TODO.md` 勾選 `- [x] **TODO-XX**` 並執行 `yscb aw plan check` 過關。
