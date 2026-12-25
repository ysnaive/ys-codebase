---
name: queue
description: 管理零足跡選配任務排程佇列（QUEUE.md），支援 list/add/insert/pop/remove 並於取空時自動物理刪檔。僅於顯式輸入 @{skill}("queue") 或明確要求排程佇列操作時觸發。
---

# 零足跡選配任務佇列 (Queue)

本技能管理位於 `@{path}("workflow.roadmap://")/QUEUE.md` 之輕量執行排程佇列，協助開發者按先後順序排定接下來要執行的任務或計畫。

## 1. 與 `todo` / `roadmap` 之職責分界

- **@{skill}("queue")（短期排程序列）**：純粹維護「接下來依序要做什麼」的動態優先順序清單，項目取用完畢即自動物理刪除 `QUEUE.md`，維持**零足跡**。
- **@{skill}("todo")（微觀待辦帳本）**：以單調遞增 `TODO-XX` 持久化追蹤技術債與局部待辦，支援 `todo promote` 綁定至 `plan.md` 帳本。
- **@{skill}("roadmap")（長期策略儲備）**：存放遠期跨模組抽象藍圖提案（`{topic}.md`），不存放日常執行排程。

## 2. CLI 指令速查表

| 操作目的 | 指令語法（全部採 **1-based 索引**） |
| :--- | :--- |
| 檢視目前佇列 | `@{task}("agents-workflow.queue_list")`（空佇列絕不建立 `QUEUE.md`） |
| 尾端追加項目 | `@{task}("agents-workflow.queue_add", detail="usage")` |
| 插入至指定順位 | `@{task}("agents-workflow.queue_insert", detail="usage")`（省略 `--index` 預設插至第 `1` 位） |
| 彈出隊首項目 | `@{task}("agents-workflow.queue_pop")`（回傳並移除第 `1` 位；清空時自動刪除 `QUEUE.md`） |
| 移除指定順位 | `@{task}("agents-workflow.queue_remove", detail="usage")`（移除第 `index` 位；清空時自動刪除 `QUEUE.md`） |

## 3. 操作紀律與引號防呆

- **全程 CLI 操作**：一律透過上方 `@{task}("agents-workflow.queue_list")` / `add` / `insert` / `pop` / `remove` 指令讀寫，無須手動建立、編輯或刪除 `QUEUE.md`。
- **引號與反引號防呆**：傳入雙引號包裹之項目文字時，內文**嚴禁夾帶雙引號 `"` 或反引號 `` ` ``**，一律改用單引號 `'...'` 或方括號 `[...]`，避免殼層誤解析。
- **零足跡原則**：當開發者未安排排程或所有項目已 `pop`/`remove` 清空時，磁碟不留空殼 `QUEUE.md`。

## 常見踩坑指南 (Gotchas)

- **切勿以 0-based 索引傳入 `insert --index` 或 `remove`**：佇列位置一律自 `1` 起算（第 1 位為隊首），傳入 `0` 將觸發越界錯誤。
- **切勿將需要長期追蹤編號的技術債塞入 `queue`**：凡需留存追蹤編號與驗收閉環的待辦應改用 @{skill}("todo")，免得 `pop` 後遺失追蹤憑證。
- **切勿手動建立空白 `QUEUE.md`**：直接交由 `@{task}("agents-workflow.queue_add")` / `@{task}("agents-workflow.queue_insert")` 按需生成，並由 `pop|remove` 自動清理。
