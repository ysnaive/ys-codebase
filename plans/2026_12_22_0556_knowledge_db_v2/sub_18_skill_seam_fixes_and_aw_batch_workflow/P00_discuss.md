# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_18_skill_seam_fixes_and_aw_batch_workflow  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：針對 `sub_06` Layer B Round 1 / Round 2 與 16 組歸檔長案雙版乾跑模擬驗證，收斂 v2 提示詞與 Skill 之純結構接縫修補、新增純領域無關長任務批處理工作流 `aw.batch`、補齊 `dev` 模組開發手冊 `manual-yscb-dev`、於 `AGENTS.md §2` 加回 `/manual-yscb-cli` 路由，並將 `test-optimizer` / `code-optimizer` 出口對接 `aw.batch`。
- **核心目標**：
  1. **Part 1 — 3 處純結構接縫修補**：修補 v2 模組化拆分後的 3 處結構斷裂（檢索入口拆縫、`auto` 底座至領域手冊拆縫、`P07_walkthrough.tmpl.md` 與 v2 `IDLE` / `kdb.sync-docs` 機制對齊）。
  2. **Part 2 — 新增 `aw.batch` 長任務批次自治工作流**：於 `agents-workflow` 底座落地純領域無關之雙錨點骨架（`aw.batch-plan` → 動態插隊 `aw.sub-plan@...` → `aw.batch-review`）、阻斷／非阻斷雙軌熔斷協議與 `workflow-batch` 薄卡。
  3. **Part 3 — 16 組乾跑實證收斂（`DR-05`～`DR-07`）**：於 `source/dev` 貢獻 `manual-yscb-dev` 模組開發手冊；於 `AGENTS.md §2` 加回 `/manual-yscb-cli`（第 4 條路由，不動 `§1`）；將 `test-optimizer` / `code-optimizer` 出口 ① 對齊 `aw.batch` 並加註防子計畫重複嵌套 `code.research` 邊界。
- **既有組件復用與查重 (Reuse Discovery)**：完全復用既有一等公民 `aw.sub-plan@<slug>#<NN>`（含 JIT 腳手架與雙層防三層嵌套守門）、`aw plan insert`、`WAITING_APPROVAL` 二元簽核機制與 `workflow-research` 之薄卡模式；不重造平行子計畫引擎，亦不重複建置 `code.batch`。
- **邊界排除 (Explicitly Excluded)**：
  - 嚴禁為取悅單次 Benchmark 樣本而向 `standards-testing/SKILL.md`、`PXX-YY_auto.tmpl.md` 或 `P06_test_plan.tmpl.md` 塞入 `--filter`、`CS0649`、`git diff` 死碼盤點等微觀耦合補丁。
  - 不新增 `code.batch`，不在主計畫層重複織入 `kdb.sync-docs`（由各子計畫自身所選工作流自治）。
  - 嚴禁觸碰 1.x 主線與 `.vscode/settings.json`。
- **架構影響範圍**：`core_v2/yscb/source/{agents-workflow,agents-workflow-coding,knowledge-db,ast,dev}/`（資產、門禁、貢獻宣告與自動化測試）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 拒絕 Benchmark 過擬合，僅修補 3 處純結構接縫**：
  1. **檢索入口拆縫**：`AGENTS.md §2` 給 `/manual-kdb` 補回對等原生探索攔截句（未知文檔／概念探索或跨目錄 `find`/`grep` 前強制 `kdb search --ftype=md`）、`/manual-ast` 攔截括號明列終端 `find`/`grep` 並於漏斗頂部顯式接回 `kdb search`、`workflow-research` 與 `code_research_guides.md` 補回 `kdb search` 具體起手（維持強化引導提示詞，不改剛性報告模板）。
  2. **`auto` 底座 → 領域手冊拆縫**：`auto/SKILL.md` §3 明確要求「若 §4 註冊有當前工作流所屬之領域手冊（如 `code_auto_fastpath.md`），啟動巡航前必先讀取」，確保既有領域品質／測試／Pre-UX 規範進入上下文，底座維持 100% 領域無關。
  3. **`P07_walkthrough.tmpl.md` 與 v2 機制對齊**：移除 v1 殘留「結案報告／準備歸檔結案」措辭以對齊 `code.p07` 過關入 `IDLE`、`aw.close` 始正式封口 `CLOSED` 之語意；並於 §3 頂部以 1 句話界定「填『免更』前必實讀前一步 `kdb.sync-docs` `Note:` 列出之受波及候選 `docs/` 正文（`kdb docs check` 僅驗結構死鏈，絕不代表正文免更）」。
- **[P00:DR-02] 新增 `aw.batch` 單一底座長任務工作流（不另開 `code.batch`）**：
  - 歸屬 `agents-workflow` 底座，純領域無關；各子計畫依各自需求自治選用 `code.full` / `code.research` / `code.perf-loop` / `aw.revision` 等工作流，主計畫不干涉子計畫內部實作，尾部亦不重複織入 `kdb.sync-docs`。
- **[P00:DR-03] `aw.batch` 雙錨點＋動態插隊骨架**：
  - `chain: ["aw.batch-plan", "aw.batch-review"]`（對應薄卡 `workflow-batch`，`kind="workflow"`, `trigger="hybrid"`）。
  - `aw.batch-plan`（產出 `batch_blueprint.md`，`gate_batch_plan`）：盤點總目標、3~10+ 個子計畫拆解與依賴拓撲、批次免逐站人工停靠授權與非阻斷緩決紅線，停靠 `[WAITING_APPROVAL]` 待開發者簽核。
  - 簽核後透過既有 `aw plan insert aw.sub-plan@<s1> ... aw.sub-plan@<sN>` 插隊至 `aw.batch-review` 之前，以 `/auto` 連續自治巡航各子計畫。
  - `aw.batch-review`（產出 `batch_summary.md`，並承接選配 `deferred_issues.md`，`gate_batch_review`）：核驗計畫帳本至少含 1 個 `aw.sub-plan`、彙整全體子計畫交付與逐條呈遞緩決清單，作為唯一最終 `[WAITING_APPROVAL]` 總驗收與裁決關卡。
- **[P00:DR-04] 中繼子計畫停靠與阻斷／非阻斷雙軌熔斷協議**：
  - 獲 `aw.batch-plan` 批次授權後，中繼子計畫每站仍強制跑通自身需求與驗證，但免逐站停靠人工 UX 簽核（同步更新 `auto/SKILL.md` §2 規則 4 例外條款）。
  - 推進中若觸發熔斷或異常，強制先做「阻斷評估」：
    - **阻斷性（Blocking）**：會影響後續子計畫契約、依賴、編譯或全局正確性 → **立即停手請示裁決**（`/discuss`）。
    - **非阻斷性（Non-Blocking）**：不影響後續子計畫推進 → **記錄進母計畫 `deferred_issues.md` 留待 `aw.batch-review` 統一裁決**，跳過該問題繼續推進後續子計畫（類比 `code.perf-loop` Exit B `deferred_audit.md` 模式）。
- **[P00:DR-05] 補齊 `dev` 模組開發手冊 `manual-yscb-dev`（16 組乾跑 P1 缺口）**：
  - 由 `core_v2/yscb/source/dev/` 透過 `contributes/agents-workflow.json` 貢獻被動技能 `manual-yscb-dev`（`kind="manual"`, `trigger="passive"`，對齊 v1 `yscb-module-dev` 核心不變量並純化為 Core 2.0 語意）。
  - 涵蓋：2.0 模組骨架建立（`dev create` 與標準目錄/契約檔 `manifest.json`/`tasks.index.json`/`config.schema.json`/`contributes/_schema.json`）、雙軌道開發閉環（Track A：`dev check --strict` → `dev test <mod> [-k|--all-scopes]` → `dev build <mod>` → `install <mod>@build --force`，明訂 `dev test` 內建同步免先手動 `dev build`、安裝 `@build` 後免重複跑 `dev test`、修改 `agents-workflow` 資產須先裝 `@build` 再 `aw compile`/`aw release`；Track B：`[GATED]` `dev release` / 版本晉升禁止主動執行）、以及模組文檔視角隔離。
- **[P00:DR-06] `AGENTS.md §2` 加回 `/manual-yscb-cli`（選項 A，不動 `§1`）**：
  - 於 `agents-workflow` 底座 `AGENTS_SKILL_ROUTING` 預設路由表加回第 4 條「透過終端工具執行任何 `yscb` CLI 指令前 → `/manual-yscb-cli`」，補強弱模型對 CLI 語法自省（`-h`）、單行引號防呆與 `[GATED]` 權限分級的入口引導；不動 `AGENTS.md §1` 核心原則，保留實測後 16 組複測驗證效果。
- **[P00:DR-07] `test-optimizer` 與 `code-optimizer` 對接 `aw.batch` 與防重複嵌套（選項 A，僅動下游 `agents-workflow-coding`）**：
  - 維持兩者「單次前置審計 → 核定清單 → 分流實施」正軌，將出口 ① 統一升級為三級規模分流：`aw.revision`（`<= 100 LOC`）／`code.full`（單模組深度純化）／`aw.batch`（跨多模組或大量清單按數量級與類型拆分子計畫批次巡航）。
  - 於兩份 `SKILL.md` §1 補註：若上游審計報告或 `aw.batch` 藍圖已核定修復／歸戶清單，子計畫執行時僅引用規則表（`test-smells-rubric.md` / `diagnostic-matrix.md` 與 `standards-testing`），嚴禁在每個子計畫重複嵌套 `code.research@test-opt` / `code-opt`；零異動 `agents-workflow` 基座。

---

## 3. 開放議題與確認紀錄

- 全部 7 項決議（`[P00:DR-01]`～`[P00:DR-07]`）均已由開發者拍板確認並授權 `/auto` 推進；`sub_18` 完成後將執行 16 組乾跑複測以驗證修復成效。
