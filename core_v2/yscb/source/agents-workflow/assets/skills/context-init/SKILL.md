---
name: context-init
description: 載入專案核心規範、CLI 權限守門與進行中計畫大綱以完成對話熱啟動。僅於顯式輸入 @{skill}("context-init") 或明確要求初始化專案上下文時觸發。
---

# 專案上下文熱啟動流程 (Context Init)

本技能用於全新對話開始或上下文重置後，以最小 Token 開銷秒級載入專案核心紀律、角色空間邊界、CLI 守門與活躍計畫大綱。

---

## 核心原則

1. **原生唯讀優先 (Sandbox Native Read)**：優先透過 `@{locale}("agent_tool.view_file")` 讀取核心規範，並提供純唯讀降級備援，確保沙盒與一般模式皆可秒級完成。
2. **零臆測脈絡 (Zero Speculation)**：所有專案定位與活躍狀態均取自真實規範檔與即時 CLI 輸出，絕不自行猜測結構。
3. **極簡熱啟動，嚴禁深度翻讀計畫細節**：本階段**嚴禁深讀任何計畫目錄內之 `plan.md`、規格檔或 `handoff.md`**；僅取狀態大綱，深度接手歸屬 @{skill}("continue")。

---

## 執行步驟（四步熱啟動檢核表）

```markdown
context-init 四步熱啟動檢核表：
- [ ] 步驟 1：讀取專案行為準則，提取角色邊界、三大核心原則與技能分流規則
- [ ] 步驟 2：讀取 CLI 權限守門指南與選配之專案工程規範
- [ ] 步驟 3：透過 `@{task}("core.status")` 與 `@{task}("agents-workflow.plan_status")` 取得模組與計畫大綱（禁止深讀計畫內檔）
- [ ] 步驟 4：輸出極簡熱啟動狀態卡並立即 End Turn
```

### 步驟 1：加載專案行為準則與防呆紀律 (Mandatory Standards Read)

- 透過 `@{locale}("agent_tool.view_file")` 讀取宿主入口規範檔（如 `AGENTS.md` / `CLAUDE.md`）或 `@{path}("standard://AgentsStandards.md")`。
- 提取核心要點：**專案角色與主客體空間邊界**（第一方工作空間 vs. 運行黑盒 vs. 二層物化唯讀空間）、**三大核心原則**（零臆測、SSOT 節流、嚴禁敷衍）與**條件技能分流矩陣**。

### 步驟 2：加載 CLI 執行指南與選配專案總覽

- 掌握 @{skill}("manual-yscb-cli") 之單行防呆、常駐 Daemon 與 `[SAFE]` / `[CONDITIONAL]` / `[GATED]` 三級權限守門。
- 若專案於 `@{path}("workflow.docs://")` 下存在 `_project/` 專案總覽文檔（如 `OVERVIEW.md`、`STANDARDS.md` 或 `ARCHITECTURE.md`），僅快速掃描頂部定位摘要（檔案不存在時直接略過，不中斷初始化）。

### 步驟 3：檢視已安裝模組與進行中計畫大綱（僅看大綱）

- **預設方式（CLI）**：透過 `@{locale}("agent_tool.run_command")` 執行（Linux/macOS 若環境僅有 `python3` 可替換開頭 `python`）：
  - `@{task}("core.status")`（確認已安裝模組與工作區狀態）
  - `@{task}("agents-workflow.plan_status")`（取得活躍計畫清單與前沿狀態大綱）
- **無 Daemon 按需就緒提醒**：若 `@{task}("core.status")` 顯示 `Daemon: offline (on-demand CLI ready)`（或 `cold CLI only`），代表無需啟動背景常駐進程，**所有 `ast` / `kdb` / `aw` CLI 指令皆可直接按需執行**。
- **唯讀降級備援 (Read-Only Fallback)**：僅當專案工作區不存在 `yscb.py` 或環境無終端執行權限時，才改以宿主唯讀檢視工具列出 `@{path}("workflow.plans://")` 下之子目錄名稱掌握大綱。**嚴禁因裸指令 `yscb` 不在 PATH 而未試上方啟動指令即宣告 CLI 未就緒。**
- **[!] 防膨脹紅線**：**嚴禁於本步驟讀取 `plan.md` 全文、各步階規格檔或 `handoff.md`**；待開發者後續明確指定接續計畫時，交由 @{skill}("continue") 精準載入。

@{slot}("WORKFLOW_CONTEXTINIT")

### 步驟 4：輸出極簡熱啟動狀態卡並立即 End Turn

嚴禁傾倒規範全文，僅輸出以下極簡狀態卡並立即結束當輪對話：

```markdown
### 專案上下文已熱啟動 (Context Initialized)
- **核心紀律**：零臆測 / SSOT 節流 / 條件技能分流 / CLI 三級守門已載入
- **已啟用模組**：[由 `@{task}("core.status")` 彙整之模組清單]
- **進行中計畫大綱**：[活躍計畫名稱與前沿狀態 / 目前無進行中計畫]
- **待命就緒**：請問今天準備進行什麼任務？（接續計畫用 @{skill}("continue")、規劃／立項用 @{skill}("plan")、工具教學用 @{skill}("how-to-yscb")、組態健檢用 @{skill}("how-to-config-yscb")）
```

---

## 常見踩坑指南 (Gotchas)

- **切勿在熱啟動階段深讀 `plan.md` 或計畫內規格檔**：這會嚴重污染全新視窗的上下文；熱啟動只看 `@{task}("agents-workflow.plan_status")` 大綱，深度恢復統一走 @{skill}("continue")。
- **切勿因找不到選配檔案而報錯中斷**：`_project/` 總覽檔或空的 `@{path}("workflow.plans://")` 屬正常現象，略過並如實標註於狀態卡即可。
- **切勿預載各技能之 `references/` 子檔**：所有參考手冊皆採按需載入，僅於進入對應技能步驟時再讀取。
