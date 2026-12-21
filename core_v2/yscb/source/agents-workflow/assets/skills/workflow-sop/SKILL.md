---
name: workflow-sop
description: 管理第零公理計畫生命週期、帳本推進與標準交付流程。觸發情境：推進計畫步階、編輯計畫目錄產物、執行 yscb aw plan 指令或查閱階段工程契約前。
---

# 通用工作流與計畫執行準則 (Workflow SOP)

本技能為跨領域通用的唯一被動工作流 SOP，負責驅動 `changelog.md` 單一前沿狀態機、雙層母傘架構、模板真理與極簡對話交付規範。

## 1. 第零公理、空間協議與狀態機操作

- **工作目錄空間**：進行中計畫位於 `@{path}("workflow.plans://")`；歷史封存位於 `@{path}("workflow.archived://")`（結案後唯讀）；路線圖與待辦位於 `@{path}("workflow.roadmap://")`。
- **唯一真理帳本 (`changelog.md`)**：步階以 `[ ]` 待執行、`[/]` 當前前沿、`[x]` 驗過、`[-]` 授權跳過標記，並維護倒序審計紀錄表（`> 模型：` 僅填當輪平台明確宣告之名稱，無宣告填 `Unknown`）。
- **核心 CLI 閉環**（已依專案結構自動展開啟動入口，Linux/macOS 可將開頭 `python` 替換為 `python3`；涉及寫入或過站之指令一律帶入 `--model "<當輪宣告模型>"`）：
  - 查狀態與鎖定焦點：`@{task}("agents-workflow.plan_status")`、`@{task}("agents-workflow.plan_current")`、`@{task}("agents-workflow.plan_set_active", detail="usage")`
  - 立項與動態調度：`@{task}("agents-workflow.plan_new", detail="usage")`、`@{task}("agents-workflow.plan_add", detail="usage")`、`@{task}("agents-workflow.plan_insert", detail="usage")`、`@{task}("agents-workflow.workflow_list")`、`@{task}("agents-workflow.workflow_show", detail="usage")`
  - 過站守門與檢索：`@{task}("agents-workflow.plan_check", detail="usage")`（重驗已過步階防篡改、貪婪推進並**自動腳手架下一前沿模板**，無須手動 `ls` 模板目錄）、`@{task}("agents-workflow.plan_resume", detail="usage")`、`@{task}("agents-workflow.plan_search", detail="usage")`
  - 授權覆寫與歸檔（`[GATED]`）：`@{task}("agents-workflow.plan_override", detail="usage")`、`@{task}("agents-workflow.plan_archive", detail="usage")`
- **母傘主從計畫（最多兩層約束）**：大型多子任務主計畫於頂層建立 `umbrella_overview.md`（範本 `@{path}("template://umbrella_overview.tmpl.md")`），透過 `@{task}("agents-workflow.plan_new") <sub_slug> --parent <plan>` 建立 `sub_XX` 子計畫；支援預先規劃型與增量演進型，子計畫啟用/結案須同步回填主計畫矩陣與里程碑。**絕對禁止三層以上嵌套**。

## 2. 極精簡 Session 回覆節流與 End Turn 鐵律

1. **實體檔案為唯一真理 (SSOT)**：所有規格、決策、分析與驗證細節一律落檔，對話區嚴禁全文重複、大段內容傾倒或冗長轉述。
2. **強制極簡卡片與 End Turn**：完成節點產物並執行 `@{task}("agents-workflow.plan_check")` 後，對話僅呈遞 5~10 行極簡狀態卡（產出路徑、核心摘要、關鍵決策/待確認項、下一步詢問），並**立即 End Turn 等待確認**（僅經顯式授權之 @{skill}("auto") 連續區間例外）。

## 3. 生命週期工作流中樞分流 (Lifecycle Hub Routing)

- 開立新計畫與分流：@{skill}("new-plan")｜自動連續推進：@{skill}("auto")
- 凍結現場交接：@{skill}("pause")｜恢復斷點進度：@{skill}("continue")
- 異常歸因與決策討論：@{skill}("discuss")｜五步深度調研：@{skill}("research")
- 長期路線圖儲備：@{skill}("roadmap")｜輕量待辦帳本：@{skill}("todo")｜排程佇列：@{skill}("queue")
- 盲眼獨立審查：@{skill}("blind-subagent")｜知識庫文檔治理：@{skill}("documentation")｜CLI 守門：@{skill}("yscb-cli-guide")

## 4. 前置手冊強制閱讀與通用節點契約

> [!IMPORTANT]
> 推進任何前沿步階前，**強制先精讀** `@{task}("agents-workflow.plan_check")` / `@{task}("agents-workflow.plan_resume")` 回報之 `Guide:` 對應參考手冊或下方契約，嚴禁憑記憶盲目推進。

- 需求釐清與決策對齊 (`aw.discuss`)：[discuss.md](./references/discuss.md)
- 單步快速迭代修訂 (`aw.revision`)：[revision.md](./references/revision.md)
- 中斷現場凍結與交接 (`aw.handoff`)：[handoff.md](./references/handoff.md)

## 5. 工作流選型與領域擴充導航

| 工作流節點 | 適用情境 |
| :--- | :--- |
| `aw.discuss` | 需求對齊、異常歸因或設計決策討論（[discuss.md](./references/discuss.md)） |
| `aw.revision` | 邊界明確之單步快速迭代修訂（[revision.md](./references/revision.md)） |
| `aw.research` | 跨領域五步深度調研（由 @{skill}("research") 二級調度） |
@{slot}("WORKFLOW_PLAN_TYPES")

## 6. 模板調取三大鐵律 (Template Axiom)

1. **唯一模板來源**：建檔一律依 `template://` 範本（如 `@{path}("template://changelog.tmpl.md")`、`@{path}("template://umbrella_overview.tmpl.md")`）或 `plan new/add/insert` 自動腳手架初始化，嚴禁自造格式。
2. **嚴禁歷史考古**：禁止翻讀 `@{path}("workflow.archived://")` 歷史封存檔案充當格式範例。
3. **清零與標頭誠實**：落檔必清零所有 `[待填寫]` 佔位符與模板說明用 HTML 註解；`> 模型：` 嚴禁從舊檔或歷史回覆反推抄錄。

## 常見踩坑指南 (Gotchas)

- **切勿手動竄改 `changelog.md` 勾選狀態繞過門禁**：`@{task}("agents-workflow.plan_check")` 具備前置步階防篡改重驗（`ANTI_TAMPER`），擅自改寫 `[x]` 或事後刪改已過站產物將觸發前沿自動退回。
- **切勿未經授權自行跳過或截斷步階**：`@{task}("agents-workflow.plan_override")` 與 `@{task}("agents-workflow.plan_archive")` 皆屬 `[GATED]` 守門操作，必先呈報開發者獲明確許可並附具真實理由 `-m`。
- **切勿對 `sub_XX` 子計畫開啟第三層嵌套**：若任務粒度過大，應拆分為同一主計畫下之平行 `sub_XX` 子計畫而非深層嵌套。
