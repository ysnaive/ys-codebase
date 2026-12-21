# 中斷現場凍結交接契約 (`aw.handoff`)

- **載體**：`handoff.md`（範本位於 `@{path}("template://handoff.tmpl.md")`）。
- **運作機制**：透過 `yscb aw plan insert aw.handoff` 於當前前沿前插隊，填妥已達成進度、未完事項與接手指令後執行 `yscb aw plan check` 停駐於 `Paused` 狀態。
- **閱後即焚**：新對話呼叫 `yscb aw plan resume` 後自動回傳交接內容、物理刪除 `handoff.md` 並將 `aw.handoff` 標記為 `[x]`。
