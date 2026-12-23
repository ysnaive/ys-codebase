# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：AW 2.0 編譯巨集 `@{task}`、`cli_prefix: "auto"` 入口自動推算與 Round 2 UX 微打磨  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：結合旁支討論構想與 Round 2 實戰 A/B 調研（`sub_08`）發現的微觀體驗摩擦，於 `agents-workflow` 2.0 新增編譯期 `@{task}` 巨集與 `cli_prefix: "auto"` 自動入口推算，並遷移核心技能與模板指令消除硬編碼漂移與 `--model` 漏帶。
- **核心目標**：
  1. **新內建編譯巨集 `@{task}("<module.task_id>", detail="cmd|usage|brief|full")`**（Stage 2 巨集，預設 `detail="cmd"`，模組前綴優先取 `module_aliases[0]` 如 `aw`）：
     - 直接讀取並單次編譯快取各已安裝模組的 `module://<mod>/tasks.index.json`（schema v2），**不直接匯入 `core` 內部 `HelpRenderer`**，維持零新依賴。
     - **編譯期靜態防斷鏈**：引用不存在、已改名、`sdk_only` 或未安裝模組（且未包於 `@{if.begin}(module=...)`）之 Task 時，`aw compile` 直接報 Error。
     - **四檔細粒度**：
       - `cmd`：精簡指令（如 `python yscb.py aw plan check`）
       - `usage`：含位置參數與核心選項摘要（如 `python yscb.py aw plan check [plan] [-p <STR>] [--model <STR>]`）
       - `brief`：`usage` + `[SAFE]/[CONDITIONAL]/[GATED]` + 一行 `summary`
       - `full`：完整參數／選項 Markdown 區塊（主要供 `references/*.md` 使用，`SKILL.md` 主檔克制使用 `cmd`/`usage`/`brief` 嚴控 Token 密度）
  2. **入口前綴自動解算 (`cli_prefix: "auto"`)**：
     - 於 `AwConfig` 新增 `cli_prefix: str = "auto"`（支援顯式覆寫如 `"yscb"`、`"python3 yscb.py"`）。
     - 當為 `"auto"` 時，依 `yscb.host://` 相對於 `project://` 之 POSIX `relpath` 自動推算 `python <rel>/yscb.py`（一般專案解為 `python yscb.py`，巢狀艙如 `core_v2` 解為 `python core_v2/yscb.py`，父層外置解為 `python ../yscb.py`）。
     - **安全邊界**：避開 `core/filesystem/vfs/scoped.py` 對 `yscb.host://yscb.py` 的控制面保護，推算 `host_dir` 一律經由 `yscb.host://` 根目錄或 `core.status` 取得；執行器維持可移植邏輯名 `python`（不綁本機 `sys.executable` 絕對路徑）。
  3. **核心技能與模板遷移 + Round 2 UX 微打磨**：
     - 將 `agents-workflow` 與 `agents-workflow-coding` 核心技能（`yscb-cli-guide`、`context-init`、`workflow-sop`、`new-plan`、`auto`、`discuss`、`research`、`pause`、`continue`、`roadmap`、`todo`、`queue` 等）與模板內之關鍵 CLI 指令遷移至 `@{task}`（自動帶出正確入口與 `--model` 參數，並更新 `YscbSkillDesignToolStandards.md` 巨集清單由 8 顆升級為 9 顆）。
     - 針對 `code.full` 非 `/auto` 建檔場景，於 `workflow-sop` / `code_p01..05` 指引補充清晰之 `plan check` 漸進腳手架提示，減少無謂 `ls published/templates/`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用既有 Stage 2 巨集管線（`builtins_macros.py`、`compiler.py`、`contributes/agents-workflow.json`、`dev_validator.py`）與 `AwConfig`（`sdk.py`）。
  - 復用既有 `module://<mod>/tasks.index.json`（schema v2，已含 `module_aliases`、`command_path`、`aliases`、`args`、`options`、`security_tier`、`summary`、`exposure`）。
  - 復用 `compiler.py` 現有編譯期快取（如 `region_cache`）設計模式，加入單次編譯 `tasks_index_cache`。
- **邊界排除 (Explicitly Excluded)**：
  - **零觸碰 1.x 主線**（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py` / `AGENTS.md` / `.agents/**`）。
  - 不修改 `core` 模組之 `tasks.index.json` schema 或 `HelpRenderer` 實作，不新增跨模組私有匯入。
  - 不將 `@{task}` 擴張為執行期動態求助替代品（非常規指令仍由 `yscb-cli-guide` 軌跡 B 跑 `-h`）。
- **架構影響範圍**：
  - `core_v2/yscb/source/agents-workflow/`（`sdk.py`、`builtins_macros.py`、`compiler.py`、`dev_validator.py`、`contributes/agents-workflow.json`、`assets/skills/**`、`assets/standards/YscbSkillDesignToolStandards.md`、`assets/templates/**`、`tests/**`）
  - `core_v2/yscb/source/agents-workflow-coding/`（`assets/skills/**`、`assets/references/**`、`assets/templates/**`、`tests/**`）

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `@{task}` 簽名與預設呈現**：採 `@{task}("<module.task_id>", detail="cmd|usage|brief|full")`（預設 `detail="cmd"`；可選 `alias=True` 預設優先 `module_aliases[0]`，若無別名則退回 `module_id`；核心 `core.*` 頂級指令無群組前綴直接渲染 `<cli_prefix> <command_path>`）。
- **[P00:DR-02] `cli_prefix: "auto"` 解算與可移植性**：`AwConfig.cli_prefix` 預設 `"auto"`，透過 `ctx.vfs` / `core.status` 解析 `yscb.host://` 與 `project://` 相對路徑，產出 `python yscb.py` / `python core_v2/yscb.py` / `python ../yscb.py`，絕不洩漏本機絕對路徑（兼顧 `PORTABILITY` 零警告）。
- **[P00:DR-03] 靜態防斷鏈與條件剪枝相容**：`@{task}` 位於 Stage 2，故被 Stage 1 `@{if.begin}(module="...")` 剪枝掉的選配模組引用不會誤報 Error；其餘指向未安裝模組、不存在 `task_id` 或 `exposure == "sdk_only"` 之引用一律於 `aw compile` 與 `dev check` 報 Error。
- **[P00:DR-04] 技能遷移克制原則（防 Token 膨脹）**：`SKILL.md` 主檔僅對關鍵寫入/過站指令使用 `detail="usage"`（確保自動帶出 `[plan]` 與 `[--model <STR>]`），其餘常規引用採 `detail="cmd"`；`detail="full"` 僅限按需讀取的 `references/*.md`。

---

## 3. 開放議題與確認紀錄

- [x] **確認 ①**：確認 `@{task}` 的 `cmd / usage / brief / full` 四檔輸出格式（採純文字不自動包反引號，由作者依語境決定行內或區塊包裹）。
- [x] **確認 ②**：確認 `sub_09` 採用標準 `Full Track` 並授權 `/auto` 推進至 `P06`（含 `core_v2` 艙內實機驗證與 Windows 原生 `dev test` 驗收）。
