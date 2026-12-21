---
name: queue
description: 管理零足跡選配任務排程佇列（QUEUE.md），支援 list/add/insert/pop/remove 並於取空時自動物理刪檔。僅於顯式要求排程佇列操作時觸發。
---

# 零足跡選配任務佇列 (Queue)

- `yscb aw queue list`：檢視待辦序列（空佇列絕不建立 `QUEUE.md`）。
- `yscb aw queue add "<項目>"`：尾端加入項目。
- `yscb aw queue insert "<項目>" [--index N]`：插入至指定順位（預設第 1 位）。
- `yscb aw queue pop` / `yscb aw queue remove <index>`：彈出或移除項目；當佇列清空時自動刪除 `QUEUE.md` 維持零足跡。
