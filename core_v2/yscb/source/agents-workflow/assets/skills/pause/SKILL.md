---
name: pause
description: 凍結當前計畫進度並建立閱後即焚之 handoff.md 交接快照。僅於顯式要求暫停並交接進度時觸發，嚴禁主動觸發。
---

# 凍結進度與交接快照 (Pause)

1. 透過 `yscb aw plan current` 確認當前活躍計畫。
2. 執行 `yscb aw plan insert aw.handoff` 於前沿前插隊並建立 `handoff.md`。
3. 依 [handoff.md](@{path}("skill://workflow-sop/references/handoff.md")) 寫入當前進度、未完細項與明確下一步指令。
4. 執行 `yscb aw plan check` 確認交接檔完整並停駐於 `Paused` 狀態，向開發者回報已可安全結束對話。
