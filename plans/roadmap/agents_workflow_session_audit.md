# 長期路線圖技術儲備提案 (Roadmap Proposal)

> **提案主題**：`agents-workflow-session-audit` 獨立會話診斷與摩擦審計模組  
> **建立日期**：2026-12-25  
> **儲備狀態**：Proposed  
> **目標範疇**：`agents-workflow-session-audit`（獨立選配模組，相依 `agents-workflow`，零侵入核心工作流骨架）  
> **前置解鎖條件**：YS-Codebase 2.0 根目錄遷移、`vscode-support` 遷移、`gdrive-support` 重構與 2.0 CI 併入 `main` 後即可獨立立項  

> **路線圖流轉提示**：本檔存放於 `plans/roadmap/agents_workflow_session_audit.md`；待前置條件成熟時，執行 `python3 yscb.py aw roadmap promote agents_workflow_session_audit` 將提案晉升為正式開發計畫。

---

## 1. 願景與解決痛點 (Vision & Motivation)

- **核心痛點與動機**：AI Agent 在長任務與多輪協作中常產生隱形摩擦（重複試錯、工具誤觸、無效讀檔、指令參數幻覺與流程繞道），但在 2.0 模組拆解設計中（原 `_meta/sub_module_design/agents-workflow/aw_module_partition.md`），會話診斷與軌跡剖析不應膨脹 `agents-workflow` 核心套件。
- **長期願景與目標定位**：以獨立選配模組 `agents-workflow-session-audit` 提供標準化對話軌跡提取（`session-trace`）、決策瑕疵解剖、四象限根因分類與技能／工具優化回饋閉環。
- **範疇與邊界約束**：涵蓋各宿主對話日誌解析、隱形摩擦指標統計與 `/session-audit` 顯式診斷技能；不涉入日常開發計畫流轉狀態機（由 `agents-workflow` 與 `agents-workflow-coding` 負責）。

---

## 2. 前置依賴與啟動成熟度條件 (Prerequisites & Readiness)

- **前置解鎖條件與觸發時機**：YS-Codebase 2.0 正式併入 `main` 並穩定運行，完成核心 6 模組與 `vscode-support`/`gdrive-support` 發布後啟動。
- **成熟度就緒判準**：① 明確支援至少 1～2 種主流宿主對話紀錄格式（如 Antigravity `transcript.jsonl` / Claude Code）；② 透過 `contributes/agents-workflow.json` 以純擴充點方式掛載 `/session-audit` 技能與診斷 CLI，零反改 `agents-workflow`。

---

## 3. 初步方案輪廓與風險備忘 (Initial Sketch & Risks)

- **核心設計不變量 (Core Invariants)**：純唯讀分析對話日誌，嚴禁修改宿主私有日誌檔；遵循 `Honest-but-Buggy` 基準與 2.0 模組 SDK 單向依賴邊界。
- **概念機制與階段演進構想**：Phase A 先實作通用 JSONL 軌跡摘要與摩擦事件偵測器（tool error loops、redundant reads、turn/token 熱點）；Phase B 補齊四象限根因報告與對接 `skill-audit` / `dev` 優化建議。
