---
name: todo
description: 管理輕量待辦與微觀技術債帳本（TODO.md），執行免讀盲寫追加（add）、清單檢索（list）與晉升立項（promote）。觸發情境：顯式呼叫、順手記錄技術債或提取待辦納入計畫時。
---

# 輕量待辦與技術債帳本 (TODO)

本技能管理位於 `@{path}("workflow.roadmap://")/TODO.md` 之戰術級輕量待辦與微觀技術債帳本（全由 CLI 維護，免手讀範本），提供零上下文污染之單行追加、過濾檢索與計畫綁定立項。

> [!NOTE]
> **邊界轉交**：跨模組長期架構藍圖請用 @{skill}("roadmap")；短期執行先後排程請用 @{skill}("queue")；直接開立或編排計畫請用 @{skill}("plan")。

## 1. 三大核心原則

1. **免讀盲寫追加 (`Zero-Read Blind Append`)**：登記待辦一律直接執行 `@{task}("agents-workflow.todo_add")`，由系統自動配發單調遞增 `TODO-XX` 編號，**嚴禁為了新增一條待辦而先讀取或手改 `TODO.md`**，完整保護當前任務注意力。
2. **範疇保護與防敷衍逃逸守門**：推進主任務途中若遭遇非當前範疇之次要衍生問題，必須先向開發者請示或走 @{skill}("discuss") 裁定；**獲開發者明確同意轉入待辦後方可呼叫 `todo add`**，嚴禁未經授權私自把問題塞入 `TODO.md` 逃避修復。
3. **晉升綁定與勾選結案閉環**：透過 `@{task}("agents-workflow.todo_promote")`（或手動 `plan add aw.todo@TODO-XX`）將開放中之 `TODO-XX` 轉化為 `plan.md` 帳本步階 `aw.todo#TODO-XX`（新建計畫自動起手 `aw.discuss`，或直接追加至活躍計畫隊尾）；處理完成後須於 `TODO.md` 勾選 `- [x] **TODO-XX**` 並通過 `@{task}("agents-workflow.plan_check")` 驗收過站。

## 2. 執行檢核表與 CLI 速查

```markdown
todo 執行檢核表：
- [ ] 步驟 1（新增）：以 `@{task}("agents-workflow.todo_add") "<描述>" [--tag <類別>]` 免讀追加（嚴禁巢狀雙引號與反引號）
- [ ] 步驟 2（盤點）：以 `@{task}("agents-workflow.todo_list") [-a] [--tag <類別>]` 檢索清單；若擬推薦晉升立項，須先呈遞候選並 End Turn 等待授權
- [ ] 步驟 3（晉升）：獲明確授權後執行 `@{task}("agents-workflow.todo_promote")`，新建計畫時原地復用該目錄推進後續步階
```

- **免讀追加**：`@{task}("agents-workflow.todo_add", detail="usage")`
- **檢視與過濾**：`@{task}("agents-workflow.todo_list", detail="usage")`
- **晉升立項／併入既有計畫**：`@{task}("agents-workflow.todo_promote", detail="usage")`（帶 `--slug` 新建計畫自動掛 `aw.discuss` + `aw.todo@TODO-XX`，帳本記為 `aw.todo#TODO-XX`；帶 `--plan` 追加至既有計畫隊尾）

## 3. 引號防呆、立項前 End Turn 與原地復用

- **殼層引號防呆**：雙引號包裹之待辦文字內**嚴禁夾帶雙引號 `"` 或反引號 `` ` ``**，一律改用單引號 `'...'` 或方括號 `[...]`。
- **立項前確認守門**：盤點 `todo list` 後若建議打包立項，必須先呈報候選條目、建議計畫名稱與工作流並 **End Turn 等待授權**，嚴禁自行執行 `todo promote`。
- **原地復用鐵律**：執行 `@{task}("agents-workflow.todo_promote") <todo_id...> --slug <slug>` 建立新計畫後，直接於該目錄依 @{skill}("plan") 原地補齊步階，嚴禁另建第二個目錄。

## 常見踩坑指南 (Gotchas)

- **切勿未經開發者核准將當前任務範圍內的缺陷丟進 `todo add`**：凡屬本輪職責內之缺陷應直接修復或發起 @{skill}("discuss")，絕不可把待辦帳本當成逃避修復的垃圾桶。
- **切勿重複晉升已勾選 `[x]` 之待辦或手動重設編號**：CLI 會拒絕已結案項目並依最大編號單調遞增，請勿手改既有 `TODO-XX` 序號避免歷史追溯碰撞。
- **切勿忘記於完成後勾選 `TODO.md`**：`aw.todo#TODO-XX` 步階門禁會檢查 `TODO.md` 中對應列是否標為 `- [x] **TODO-XX**`，漏勾將導致 `@{task}("agents-workflow.plan_check")` 停駐於 `IN_PROGRESS`。
