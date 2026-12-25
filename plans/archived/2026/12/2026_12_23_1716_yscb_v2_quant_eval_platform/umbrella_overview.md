# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：yscb_v2_quant_eval_platform  
> 建立日期：2026-12-23  
> 計畫狀態：Completed  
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
| **sub_02** | `sub_02_v2_hardening_and_perf_loop` | Revision + Perf Loop *(8h `/goal`)* | `Completed` | 單一獨立分支 `feat/v2-hardening-and-perf`：完成階段 1 確定性 Bug 修復與 `ast` CLI 擴充，以及階段 2–4 全 6 模組＋入口檔 48 輪 `code.perf-loop`（47 KEEP / 1 REVERT，`dev check` 21.5×、`kdb_docs_check_dirty1_md` 10.46×）與地毯式確定性 Bug 掃蕩，已壓縮併回 `core_v2 @ 8a5dca4` |
| **sub_03** | `sub_03_swe_bench_pro_ab` | Revision *(特別授權)* | `Completed` | 跨 6 套 Python 與 C# (.NET 8) 業界／跨會話基準（`SWE-bench_Pro`、`pyfakefs`、`langextract`、`SWE-EVO pydantic`、Ultra-Hard `conan` 27-run、`SWE-Sharp Autofac` + `YsLib.NET` 雙階段斷電交接 15-run）完成 `v0/v1/v2` 多輪量化 A/B 評測與架構收斂（含純 stdlib `knowledge-db` + `ast grep` 瘦身，併回 `core_v2 @ 28a801f`） |
| **sub_04** | `sub_04_v2_tail_polish_and_gated_allowlist` | Revision *(特別授權)* | `Completed` | 落地 2.0 尾部細項優化：`core` Canonical CLI 正則白名單擴充點（`gated_allow_rules` / `security.gated_allow_patterns`）、`dev` 本機 `@build` 與 `release --dry-run` 預放行、`ast/kdb clean` 與 `aw plan archive` 降級 `CONDITIONAL`、`kdb means` 多詞批次與 0 命中退出碼 `0`、以及 `aw plan status` 新會話未歸檔結案指針 |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1 (`sub_01`)**：完成新世代 `aw`+`kdb`+`ast` 聯合量化跑測架構建置與第一次閉環實測（`Helium Low`: `v2 72 > v0 66 > v1 63`；`Neon Medium`: `v2 88 > v0 86 > v1 85`）
- [x] **里程碑 2 (`sub_02`)**：完成 2.0 首次確定性 Bug 大修掃蕩與全專案 `code.perf-loop` 效能閉環（48 輪：47 KEEP / 1 REVERT，全 6 模組回歸全綠），已壓縮併回 `core_v2 @ 8a5dca4`
- [x] **里程碑 3 (`sub_03`)**：完成跨 Python/C# 外部標準與雙階段跨會話基準（`v0/v1/v2`）量化 A/B 評測閉環，驗證純 stdlib `knowledge-db` + `ast grep` 架構全面超越 `v0`/`v1` 並併回 `core_v2 @ 28a801f`
- [x] **里程碑 4 (`sub_04`)**：完成 2.0 內核 `GATED` 正則白名單擴充點與尾部 DX/UX 摩擦收斂並通過全模組回歸與 `@build` 實機驗證
