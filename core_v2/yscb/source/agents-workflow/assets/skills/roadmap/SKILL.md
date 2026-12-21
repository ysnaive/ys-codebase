---
name: roadmap
description: 管理長期路線圖技術儲備提案（workflow.roadmap://），支援清單檢視、新提案入庫與 roadmap promote 晉升立項。觸發情境：顯式呼叫或詢問長期規劃與路線圖儲備時。
---

# 長期路線圖技術儲備管理 (Roadmap)

- **檢視儲備**：執行 `yscb aw roadmap list` 列出所有待啟動提案（不含 `TODO.md` 與 `QUEUE.md`）。
- **新增提案**：於 `workflow.roadmap://` 依範本 `@{path}("template://roadmap.tmpl.md")` 建立 `<topic>.md`。
- **晉升立項**：執行 `yscb aw roadmap promote <topic> [--slug <slug>]`，自動建立新計畫（預設起手 `aw.discuss`）並將原提案檔物理搬移為計畫內之 `roadmap.md`。
