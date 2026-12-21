---
name: roadmap
description: 管理長期路線圖技術儲備提案（workflow.roadmap://），執行成熟度比對推薦、提案入庫與 roadmap promote 物理晉升立項。觸發情境：顯式呼叫或詢問長期規劃與路線圖儲備時。
---

# 長期路線圖技術儲備管理 (Roadmap)

本技能管理位於 `@{path}("workflow.roadmap://")` 之長期技術儲備庫（`{topic}.md`，不含 `TODO.md` 與 `QUEUE.md`），提供成熟度盤點、抽象提案入庫與 `Consume-on-Promote` 物理晉升立項。

> [!NOTE]
> **邊界轉交**：近期具體待辦請用 @{skill}("todo")；排程順序請用 @{skill}("queue")；直接立項新任務請用 @{skill}("new-plan")；續作既有計畫請用 @{skill}("continue")。

## 1. 五大核心原則

1. **時序與顆粒度分流**：凡近期可執行、綁定具體檔案或短期修繕之工作歸入 @{skill}("todo")；`@{path}("workflow.roadmap://")` **專責存放中長期跨模組演進與高階架構藍圖**。
2. **高階抽象敘述、去現況耦合與反陪跑**：撰寫 `{topic}.md` 必須聚焦願景、語意目標、架構不變量與前置解鎖條件（維持討論定調層級抽象）；**嚴禁混入易腐敗之暫態實作現況（如具體行號、暫時旗標或私有實作細節）**，亦**嚴禁硬湊無意義陪跑方案**。
3. **CLI 優先掃描 (`CLI-First`)**：優先執行 `@{task}("agents-workflow.roadmap_list")` 取得全部提案之主題、狀態與日期摘要，嚴禁盲目逐檔全文翻讀。
4. **立項即物理遷入 (`Consume-on-Promote`)**：晉升立項一律透過 `@{task}("agents-workflow.roadmap_promote")` 將 `{topic}.md` **物理搬移**為目標計畫內之 `roadmap.md`，使儲備庫永遠維持 100% 純淨未立項狀態。
5. **只推薦、開發者定奪**：Agent 僅客觀篩選並呈報依據，**嚴禁未經明確授權自行執行 `roadmap promote`**。

## 2. 執行檢核表

```markdown
roadmap 執行檢核表：
- [ ] 步驟 1：執行 `@{task}("agents-workflow.roadmap_list")` 取得儲備庫清單（若為提案入庫，則依範本撰寫抽象提案檔）
- [ ] 步驟 2：執行 `@{task}("agents-workflow.plan_status")` 比對現有進度與前置解鎖條件，篩選 1~2 項最佳成熟候選
- [ ] 步驟 3：呈遞極簡路線圖推薦卡並立即 End Turn 等待開發者授權
- [ ] 步驟 4：獲授權後執行 `@{task}("agents-workflow.roadmap_promote", detail="usage")`，並於晉升後之計畫目錄原地推進後續步階
```

### 步驟 1 & 2：盤點比對或新增提案
- **掃描與成熟度比對**：執行 `@{task}("agents-workflow.roadmap_list")` 與 `@{task}("agents-workflow.plan_status")`，檢視各提案前置依賴與啟動成熟度，篩選出 1~2 項客觀契合當前時機之候選。
- **新增儲備提案**：讀取範本 `@{path}("template://roadmap.tmpl.md")`，依核心原則 2 撰寫抽象願景、前置成熟度條件與風險輪廓，落檔於 `@{path}("workflow.roadmap://")/{topic}.md`。

### 步驟 3：極簡路線圖推薦卡（強制 End Turn）

```markdown
### [ROADMAP] 長期路線圖推薦卡
- **儲備庫現況**：共掃描 `[N]` 項待啟動提案
- **推薦啟動項**：`{topic}.md`（狀態 / 成熟度依據）
- **核心價值與時機**：[1~2 行客觀效益與前置條件已成熟之依據]
- **待確認事項**：請問是否授權執行 `@{task}("agents-workflow.roadmap_promote") {topic}` 立項，或附掛至既有計畫？
```

### 步驟 4：物理晉升立項 (`Consume-on-Promote`)
- **建立全新計畫或附掛至既有計畫／子計畫**：
  `@{task}("agents-workflow.roadmap_promote", detail="usage")`
- **原地復用鐵律**：晉升為新計畫後，直接於該已建立之計畫目錄依 @{skill}("new-plan") / @{skill}("workflow-sop") 原地擴充步階，**嚴禁另建第二個重複目錄**。

## 常見踩坑指南 (Gotchas)

- **切勿在路線圖檔案內寫死當前暫態程式碼行號或局部 Bug**：路線圖是遠期藍圖，混入暫態細節會隨日常演進迅速過時；近期微觀事項請改走 @{skill}("todo")。
- **切勿立項後把 `{topic}.md` 留在儲備庫原地改標記**：必須透過 `roadmap promote` 物理搬移，結案時隨計畫歸檔，徹底杜絕殭屍提案。
- **切勿對 `TODO.md` 或 `QUEUE.md` 執行 `roadmap promote`**：兩者為保留帳本檔，需分別由 @{skill}("todo") 與 @{skill}("queue") 操作。
