---
name: context-init
description: 載入專案核心規範、CLI 權限守門與進行中計畫大綱以完成對話熱啟動。僅於顯式輸入 @{skill}("context-init") 或明確要求初始化專案上下文時觸發。
---

# 專案上下文熱啟動流程 (Context Init)

以最小 Token 開銷秒級載入專案核心紀律、角色空間邊界、CLI 守門與活躍計畫大綱（原生唯讀優先、零臆測，**嚴禁深讀計畫細節**）。

## 執行步驟（四步熱啟動檢核表）

```markdown
context-init 四步熱啟動檢核表：
- [ ] 步驟 1：讀取專案行為準則，提取角色邊界、三大核心原則與技能分流規則
- [ ] 步驟 2：掌握 CLI 四級權限守門並快速掃描選配之專案總覽
- [ ] 步驟 3：透過 `@{task}("core.doctor")` 與 `@{task}("agents-workflow.plan_status")` 取得工作區健康診斷與計畫大綱（需要版本清單時選配 `@{task}("core.list")`）
- [ ] 步驟 4：輸出極簡熱啟動狀態卡並立即 End Turn
```

### 步驟 1：加載專案行為準則與防呆紀律

- 透過 `@{locale}("agent_tool.view_file")` 讀取宿主入口規範檔（如 `AGENTS.md` / `CLAUDE.md`）或 `@{path}("aw.standard://AgentsStandards.md")`，提取**專案角色與主客體空間邊界**、**三大核心原則**與**條件技能分流矩陣**。

### 步驟 2：加載 CLI 執行指南與選配專案總覽

- 掌握 @{skill}("manual-yscb-cli") 之單行防呆、常駐 Daemon 與 `[SAFE]` / `[CONDITIONAL]` / `[GATED]` / `[CRITICAL]` 四級權限守門。@{if.begin}(module="knowledge-db")
- 若 `@{path}("kdb.docs://")/_project/` 存在專案總覽文檔（如 `OVERVIEW.md`、`STANDARDS.md` 或 `ARCHITECTURE.md`），僅快速掃描頂部定位摘要（不存在即略過）。@{if.end}()

### 步驟 3：檢視已安裝模組與進行中計畫大綱（僅看大綱）

- **預設方式（CLI）**：透過 `@{locale}("agent_tool.run_command")` 執行（僅有 `python3` 時替換開頭 `python`）：
  - `@{task}("core.doctor")`（單指令彙整核心靜態體檢與全部已安裝模組之健康探針與修復建議）
  - `@{task}("agents-workflow.plan_status")`（取得活躍計畫清單與前沿狀態大綱）
  - *（選配）* `@{task}("core.list")`（需查已安裝模組精確版號時執行）
- **無 Daemon 按需就緒提醒**：若 `@{task}("core.doctor")` 或 `@{task}("core.status")` 顯示 Daemon 離線（on-demand CLI ready），代表無需啟動背景常駐進程，**所有已安裝模組之 CLI 指令皆可直接按需執行**。
- **唯讀降級備援**：僅當工作區不存在啟動檔或無終端執行權限時，改以宿主唯讀檢視工具列出 `@{path}("aw.plans://")` 子目錄名掌握大綱；嚴禁因裸指令 `yscb` 不在 PATH 未試上述入口即宣告 CLI 未就緒。
- **[!] 防膨脹紅線**：本階段**嚴禁讀取任何 `plan.md` 全文、階段規格檔或 `handoff.md`**；待開發者指定接續時再由 @{skill}("continue") 精準載入。

@{slot}("WORKFLOW_CONTEXTINIT")

### 步驟 4：輸出極簡熱啟動狀態卡並立即 End Turn

嚴禁傾倒規範全文，僅輸出以下極簡狀態卡並立即結束當輪對話：

```markdown
### 專案上下文已熱啟動 (Context Initialized)
- **核心紀律**：零臆測 / SSOT 節流 / 條件技能分流 / CLI 四級守門已載入
- **工作區健康態**：[由 `@{task}("core.doctor")` 彙整之健康狀態與待修復項]
- **進行中計畫大綱**：[活躍計畫名稱與前沿狀態 / 目前無進行中計畫]
- **待命就緒**：請問今天準備進行什麼任務？（接續計畫用 @{skill}("continue")、規劃／立項用 @{skill}("plan")、工具教學用 @{skill}("how-to-yscb")、組態健檢用 @{skill}("how-to-config-yscb")）
```

## 常見踩坑指南 (Gotchas)

- **切勿在熱啟動階段深讀計畫內檔或預載各技能之 `references/` 子檔**：熱啟動僅取大綱以防汙染全新視窗，深度接手走 @{skill}("continue")，參考手冊一律按需載入。
- **切勿因找不到選配檔案而報錯中斷**：`_project/` 總覽檔或空的 `@{path}("aw.plans://")` 屬正常現象，略過並如實標註於狀態卡即可。
