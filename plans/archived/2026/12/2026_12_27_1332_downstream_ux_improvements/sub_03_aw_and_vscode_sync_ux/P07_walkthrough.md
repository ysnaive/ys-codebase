# 結案總覽與變更交付報告 (`P07`)

> **計畫目錄**：`plans/2026_12_27_1332_downstream_ux_improvements/sub_03_aw_and_vscode_sync_ux/`  
> **完成日期**：2026-12-27  

---

## 1. 變更概述 (Executive Summary)

本子計畫完成 `agents-workflow`、`agents-workflow-coding` 與 `vscode-support` 三大模組之下游同步與開發體驗（DX）強化：
- **`agents-workflow`**：新增 `AwConfig.auto_sync: bool = True`、事件自動重釋出失敗持久化（`cache://agents-workflow/last_release_status.json`）與顯式拋錯、抽離純唯讀 `check_release_freshness(ctx)` 並補齊 `locales/{lang}.json` 來源追蹤與 `_inject_managed_block` 孤立標記防護；註冊 `agents-workflow.health_check` 並更新 `context-init` 對接 `core.doctor`；強化唯一開放計畫自動解析、`ANTI_TAMPER` 前沿指引、`plan resume` 結構化定位與修復提示、Orphan Target 修復提示及共享目標 `@{if}(target=...)` 分歧警告。
- **`agents-workflow-coding`**：`gates.py` 5 處 `aw.template://` Fix Hint 改以 `ctx.vfs` 轉為專案相對實體路徑。
- **`vscode-support`**：`VscodeProjectionReport` 增 `status_mode` 與 `notes`，`vscode status` 改印 `[STATUS]` 並比對設定託管鍵、擴充目錄與模組 `dist/extension.js` SHA-256 漂移；首同步印出 `Install Workspace Extension` 一次性引導；事件失敗顯式拋錯並註冊 `vscode-support.health_check`。

---

## 2. 核心變更清單

| 類別 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `agents-workflow` | `yscb/source/agents-workflow/{sdk,module_entry,contributes/core.json,agents_workflow/{releaser,compiler,plan_ledger,plan_engine,builtins_plan_hooks}.py,assets/skills/context-init/SKILL.md}` | `auto_sync`、唯讀新鮮度探針、事件錯誤持久化、計畫引擎與多宿主 DX、`health_check` |
| `agents-workflow-coding` | `yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | `_format_template_ref` 專案相對路徑修復提示 |
| `vscode-support` | `yscb/source/vscode-support/{sdk,module_entry,contributes/core.json,vscode_support/workspace_sync.py}` | `[STATUS]` 模式與模組 bundle 漂移比對、首同步引導、事件報錯、`health_check` |
| 測試與雙層文檔 | 三模組 `tests/`、`README.md` 與 `docs/{agents-workflow,vscode-support}/reference.md` | 新增正負向單元與整合測試；同步中觀與隨包手冊 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

- `dev check --strict` 三模組皆 0 fails / 0 warns；`agents-workflow` 54/54、`agents-workflow-coding` 13/13、`vscode-support` 19/19 全過。
- 三模組 `@build` 本機熱部署、`aw compile` + `aw release`（0 warnings）、`kdb docs check --strict`（48/48 通過）與 `python yscb.py doctor --cold`（全探針 `[OK]`）皆通過。
- 雙層文檔已同步對齊 `docs/{agents-workflow,vscode-support}/reference.md` 與隨包 `README.md`，無殘留工單編號或未同步契約。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(aw,vscode-support): add auto_sync diagnostics, health_checks probes, and sync UX polish

- Add AwConfig.auto_sync=True, read-only check_release_freshness, and event failure persistence
- Register agents-workflow.health_check & vscode-support.health_check for core doctor
- Fix vscode status [STATUS] mode, module bundle drift detection, and first-sync extension hint
- Resolve aw.template:// fix hints to project-relative paths in agents-workflow-coding
```
