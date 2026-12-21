---
name: continue
description: 消費既有計畫之 handoff.md 交接快照或萃取帳本恢復膠囊以無縫恢復進度。僅於顯式要求接續開發進度時觸發。
---

# 接續開發計畫與恢復現場 (Continue)

1. 執行 `yscb aw plan status` 確認活躍計畫；若尚未鎖定焦點，請先向開發者確認後執行 `yscb aw plan set-active <plan>`。
2. 執行 `yscb aw plan resume`：
   - 若當前前沿為暫停中之 `aw.handoff`，該指令將回傳交接全文、自動刪除 `handoff.md` 並將 `aw.handoff` 標記為 `[x]`。
   - 若無交接檔，該指令將回傳基於 `changelog.md` 與最近審計列萃取之確定性恢復膠囊。
3. 依據回傳之當前前沿步階與指引檔案，接續執行 @{skill}("workflow-sop")。
