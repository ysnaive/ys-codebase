---
name: code-audit
description: 針對存量業務源碼執行純唯讀多面向五維度審計（D1~D5）與 S1~S6 處方盤點，落檔 R{NN}_code-audit.md。僅於顯式輸入 @{skill}("code-audit") 時觸發，嚴禁主動觸發。
---

# 存量代碼多面向審計預設 (`code-audit`)

本技能為建立於 @{skill}("workflow-research")（`aw.research`）之上的**純唯讀多面向代碼審計預設**，聚焦「前置定錨 → 廣域熱點盤點、深度 `D1~D5` 診斷與假陽性反詰 → 處方與後續拓撲建議」。**本技能只負責唯讀審計與處方落檔，絕不修改生產代碼**；結論獲開發者確認後，由開發者自由串接 `aw.revision` / `code.full` / `aw.batch` 或 `aw.close` 實施。

## 1. 觸發邊界與四大紅線

- **純顯式觸發（B-Strict）**：僅於開發者顯式呼叫 @{skill}("code-audit") 時啟動，嚴禁於一般開發中途自動攔截。
- **正交邊界**：@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)存量測試審計用 @{skill}("test-audit")；@{if.end}()技能審計用 @{skill}("skill-audit")；日常功能開發走 @{skill}("plan")。
- **防過度設計四大紅線**（詳見 `@{path}("aw.standard://CodeQualityStandards.md")`）：① 處方須保證 100% 行為與錯誤語意等價；② 禁教條設計模式；③ 禁碎紙機奈米函式與湊數拆檔（`P0=0, P1=0` 應誠實建議免改結案）；④ 實施期禁在生產碼留存 `D1~D5`、`S1~S6` 或工單編號。

## 2. 對應 `aw.research` 三步純唯讀審計流程

```markdown
code-audit 三步純唯讀審計檢核表：
- [ ] frame（§1）：鎖定範圍（File/Module/Project）、Mode A/B、分片清單與執行軌道，啟動 aw.research@code-audit 寫妥 §1
- [ ] analyze（§2）：廣域掃描模組／檔案與 AST 熱點 → 讀 diagnostic-matrix.md 與 exploration-and-delegation.md 分片執行 D1~D5 診斷與 S1~S6 處方 → 對每筆 D2 死碼／高風險拆檔做 ast.refs + grep 雙重查證與反過度設計反詰
- [ ] conclude（§3）：彙整 P0/P1/P2 處方與建議落地軌道（aw.revision / code.full / aw.batch / aw.todo / aw.close，或轉記 @{skill}("todo")、@{skill}("roadmap")）至 §3，停靠 WAITING_APPROVAL 呈遞結論卡
```

1. **前置定錨（`aw.research-frame`）**：未獲開發者明確指定 **① 包含式範圍（`全專案 ⊃ 單一模組 ⊃ 單一檔案`）** 與 **② 生命週期模式（`Mode A` 允許破壞性清理 vs. `Mode B` 維護期門面相容）**@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false) 及 **③ 執行軌道（內聯 vs. 分批盲眼子代理）**@{if.end}() 前，嚴禁猜測或派發子代理；確認後以 `@{task}("agents-workflow.plan_new") <slug> -s aw.research@code-audit --model "<Model>"`（或既有計畫 `plan add aw.research@code-audit`）立項並填寫 `§1` 分片清單。
2. **盤點、診斷與反詰（`aw.research-analyze`）**：強制先讀 [diagnostic-matrix.md](./references/diagnostic-matrix.md) 與 [exploration-and-delegation.md](./references/exploration-and-delegation.md)；搭配 @{skill}("manual-ast")（`@{task}("ast.outline")` / `@{task}("ast.query_nodes")`）與分片盲審（大範圍每波 3~4 路）將 `D1~D5` 病灶與 `S1~S6` 處方自由排版落入 `R{NN}_code-audit.md` `§2`；任何疑似 `D2` 死碼或高風險 `S3`/`S6` 處方必須通過 **`@{task}("ast.refs")` + `@{locale}("agent_tool.grep_search")` 跨生產與測試雙重查證**（攔截 POCO、泛型、多型、`[InternalsVisibleTo]`、反射／組態引用）。
3. **結論收斂與下游實施索引（`aw.research-conclude`）**：於 `§3` 彙整 `P0/P1/P2` 摘要與建議後續串接方式，停靠 `[WAITING_APPROVAL]` 後 End Turn。拍板後若串接 `aw.revision` / `code.full` / `aw.batch` 執行重構，下游計畫直接引用 [refactoring-playbook.md](./references/refactoring-playbook.md)@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) 與 @{skill}("standards-testing")@{if.end}() 實施並附 Before/After 量化對照，**無須重跑本審計技能**。

@{slot}("CODE_AUDIT_STANDARDS")

## 常見踩坑指南 (Gotchas)

- **切勿在未鎖定範圍與 `Mode A/B` 前開跑掃描或假設相容性策略**：`Mode B` 門面保護僅限公開契約，0 外部引用之純內部工具仍建議直接收斂。
- **切勿以行數多寡強拆高內聚狀態機或為不交白卷湊處方**：`P0=0, P1=0` 應誠實建議維持現狀結案。
- **切勿在 `code-audit` 期間直接修改任何生產或測試代碼**：本技能 100% 唯讀，改碼一律於結論拍板後交由下游交付工作流承接。
