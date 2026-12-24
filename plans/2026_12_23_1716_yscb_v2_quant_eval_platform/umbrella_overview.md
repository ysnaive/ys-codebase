# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：yscb_v2_quant_eval_platform  
> 建立日期：2026-12-23  
> 計畫狀態：In Progress  
> Umbrella 模式：Incremental (增量演進型)  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：建立新世代 YSCB（`agents-workflow` + `knowledge-db` + `ast` 2.0）自動化聯合量化跑測與 A/B 評比基座，以「無 `AGENTS.md` 外層沙盒（`/_yscb_ABTest/v*/`）＋模擬開發者主代理與封閉式 Oracle 規格卡＋跨對話長期維護劇本＋多層級模型對照」客觀量化 YSCB 相對於公平純原生環境（`v0-fair`）的真實淨收益與退化邊界，並於驗證成熟後沉澱為 `ys-codebase` 母倉特化量化評比 Skill 與後續 2.0 精準演進依據。
- **架構邊界**：
  - **零觸碰 1.x 主線**：嚴守不修改 `ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py` / `AGENTS.md` / `.agents/**` / `CHANGELOG.md` 與 `.vscode/settings.json`。
  - **獨立沙盒隔離**：所有受測工作區與跑測產物集中於 `/workspace/_yscb_ABTest/v*/`，各版本子目錄互不越界讀寫。
  - **去偏見與客觀評比**：模擬開發者嚴格遵循封閉式 Oracle 規格卡（僅回答受測代理主動詢問之點，絕不洩題），評分採去儀式化純結果量表搭配客觀遙測（耗時／Turns／Tokens／測試實跑與缺陷數）。

---

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_joint_ab_harness_and_first_loop` | Revision *(特別授權)* | `Completed` | 建立新世代 `aw`+`kdb`+`ast` 聯合量化自動化跑測架構（`/_yscb_ABTest/v*/`、模擬開發者 SOP 與 Oracle 規格卡、遙測與雙盲評審管線），並完成第一次雙模型（`Helium Low` × `Neon Medium`）端到端閉環驗證 |
| **sub_02** | `sub_02_v2_hardening_and_perf_loop` | Revision + Perf Loop *(8h `/goal`)* | `Completed` | 單一獨立分支 `feat/v2-hardening-and-perf`：完成階段 1 確定性 Bug 修復與 `ast` CLI 擴充，以及階段 2–4 全 6 模組＋入口檔 48 輪 `code.perf-loop`（47 KEEP / 1 REVERT，`dev check` 21.5×、`kdb_docs_check_dirty1_md` 10.46×）與地毯式確定性 Bug 掃蕩，保留獨立分支待驗收合併 |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1 (`sub_01`)**：完成新世代 `aw`+`kdb`+`ast` 聯合量化跑測架構建置與第一次閉環實測（`Helium Low`: `v2 72 > v0 66 > v1 63`；`Neon Medium`: `v2 88 > v0 86 > v1 85`）
- [x] **里程碑 2 (`sub_02`)**：完成 2.0 首次確定性 Bug 大修掃蕩與全專案 `code.perf-loop` 效能閉環（48 輪：47 KEEP / 1 REVERT，全 6 模組回歸全綠），保留獨立分支 `feat/v2-hardening-and-perf` 待驗收合併
