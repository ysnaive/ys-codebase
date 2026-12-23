# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_03_aw_plan_engine_and_backlog  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：執行 `agents_workflow_v2` 傘計畫子計畫 `sub_03`，實作 Axiom-0 Plan DAG 狀態機、`changelog.md` CST 引擎、本機焦點快取、內建雙鉤子與 9 顆 `aw.*` 通用節點、`plan` 全指令（`override --skip|--truncate`、`archive` 頂層子字串匹配）以及 `roadmap`/`todo`/`queue` 與 3 支單向事件。
- **核心目標**：交付零硬編碼領域偏見的通用 Plan 與 Backlog 執行期引擎，通過 `dev check --all --strict` 與全流程沙盒測試。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `core.surface.sdk.compile_dag` / `DagNodeSpec` / `DagCycleError`、`sub_01` 之 `AW_VERIFY_MARKDOWN_REF` / `_byte_patch` / `ast_adapter`，以及 `sub_02` 之 `Contributes` 聚合與 `workflow.*://` URI。
- **邊界排除 (Explicitly Excluded)**：不含 18 技能/5 規範/7 模板正式資產撰寫（`sub_04`）、不含 `agents-workflow-coding`（`sub_05`）。
- **架構影響範圍**：`core_v2/yscb/source/agents-workflow/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 第零公理 `Plan ⟺ 目錄 + changelog.md`；動態子計畫僅由 `sub_*/changelog.md` 識別（深度 `<= 2` 層），無帳本之附件子目錄（如 `bench_raw/`）自然共存。
- **[P00:DR-02]** 複合節點攤平器採 `compile_dag`，支援 `Composite@{param}` 向下廣播至未綁定參數之葉節點；當外層已廣播非空 `@param` 時，葉節點 `prepare` 禁止靜默改寫該 `param`；`plan add` / `plan insert` 嚴拒與帳本既有 `instance_id` 撞名。
- **[P00:DR-03]** `changelog.md §1` 透過 AST `list_item` 解析 `[ ]` / `[/]` / `[x]` / `[-]` 四態；單一前沿不變量自動正規化手改退回；`plan check` 前置防偽重驗所有 `[x]`（跳過 `[-]`），前沿貪婪推進增量落盤；`plan override` 二元收斂為 `--skip`（`[-]`）與 `--truncate`（移除 `--pass`）。
- **[P00:DR-04]** 本機焦點快取存於 `cache://agents-workflow/active_plan.json`；`plan current` 無鎖定時輸出 `none`（`EXIT 0`）；`-p` 覆寫單次呼叫不改寫焦點；`plan archive {plan}` 採頂層唯一子字串匹配（拒歧義與 `sub_XX`、不檢根目錄 `CHANGELOG.md`），歸檔後自動清空對應焦點。
- **[P00:DR-05]** `roadmap promote` 預設起手 `aw.discuss`；`todo promote TODO-XX --slug` 開新案預設起手 `aw.discuss` + `aw.todo@TODO-XX`（不帶 `--slug` 則併入當前活躍計畫隊尾）；`queue` 空佇列零檔案、取空自刪。

---

## 3. 開放議題與確認紀錄

- 全數決策已於傘計畫開立前逐項確認定案。
