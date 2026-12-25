---
name: how-to-config-yscb
description: 盤點與診斷專案內 YSCB 2.0 各模組組態、語意空間映射、多宿主目標與專案角色邊界，並於確認後代寫修復與編譯發布。僅於顯式輸入 @{skill}("how-to-config-yscb") 或明確要求檢查與設定工具包組態時觸發。
---

# YSCB 2.0 組態盤點、自適應配置與跨模組健檢 (How To Config YSCB)

本技能提供一站式「唯讀探勘診斷 → 提案卡確認 → 代寫與編譯發布守門 → 新視窗交接」閉環，協助專案快速對齊 YSCB 2.0 設定與第一方開發邊界。

---

## 五大核心原則

1. **唯讀探勘先行，確認後寫入 (Audit First)**：Step 1–2 僅限唯讀檢視與 `[SAFE]` CLI；未獲開發者確認診斷與草案卡前，**嚴禁修改任何設定檔**。
2. **全綠免改短路 (All-Green Short-Circuit)**：若所有基礎檢查、宿主目標、專案角色邊界與模組體檢皆為 `🟢 [OK]`，直接輸出精簡全綠報告卡並詢問是否微調，立即 End Turn。
3. **本體空間一次對齊 (First-Party Trinity Alignment)**：單次掃描專案根目錄即同步對齊「專案角色邊界 (`project_role.md`) + 領域規範片段 + 語意檢索空間（若已安裝檢索模組）」，杜絕重複掃描或邊界脫節。
4. **雙層組態分流與 Git 防護 (Config Tier Guardrail)**：團隊共享規範、路徑映射（`paths.*`）與 `contribute.json` 寫入專案層（`config://<mod>/config.project.json` 與 `config://agents-workflow/contribute.json`）；個人宿主偏好（`release_targets`）與本機覆寫一律經 `@{task}("agents-workflow.target_set")` / `@{task}("core.config.set") ... --local` 寫入本機層（`config.local/`），並核查 `.gitignore` 已涵蓋 `config.local/`、`storage.local/` 與 `*.local.json`。
5. **零啟動污染 (Zero Startup Pollution)**：完整跨模組健檢矩陣僅於呼叫本技能時載入，絕不塞入日常 @{skill}("context-init")。

---

## 執行步驟（四步互動閉環）

```markdown
how-to-config-yscb 四步配置與健檢閉環：
- [ ] Step 1：執行基礎 [SAFE] CLI 探勘、根目錄拓撲與 .gitignore 檢查及模組健檢
- [ ] Step 2：依結果分流（全綠短路 vs. 診斷與代寫提案卡）並強制 End Turn 等待確認
- [ ] Step 3：獲確認後代寫組態與第一層片段，執行 @{task}("agents-workflow.compile_cmd") -> @{task}("agents-workflow.release_cmd") 守門
- [ ] Step 4：輸出完成卡並提醒開啟全新實戰 Session
```

### Step 1：全專案設定與空間拓撲自動探勘

1. **執行基礎 `[SAFE]` 探勘指令**（透過 `@{locale}("agent_tool.run_command")`）：
   - `@{task}("core.status")`（確認工作區與已安裝模組）
   - `@{task}("core.config.list")`（檢視生效組態與來源層級）
   - `@{task}("core.uri.check")`（確認語意 URI 綁定路徑有效性）
   - `@{task}("agents-workflow.target_list")`（檢視已註冊與活躍之多宿主投影目標及其二層物化路徑）
   - `@{task}("agents-workflow.list_cmd") slots` 與 `@{task}("agents-workflow.list_cmd") skills`（確認可用插槽與存活技能）
2. **探勘專案根目錄與 `.gitignore`**：辨識第一方工作空間（核心業務、驗證與文檔目錄）以及外部運行黑盒目錄；檢查 `.gitignore` 是否涵蓋 `config.local/`、`storage.local/` 與 `*.local.json`。
3. **檢查第一方畫像與 `agents-workflow` 組態**：確認 `paths.{plans,archived,roadmap,docs}`、`skill_prefix` / `skill_postfix` 與 `release_targets`；僅於 `config://agents-workflow/contribute.json` 真實存在時才透過 `@{locale}("agent_tool.view_file")` 讀取檢查 `PROJECT_ROLE_AND_BOUNDARIES` 注入狀態（檔案尚未建立屬正常 `🟡 [未配置]`，切勿盲讀報錯）。
4. **執行已安裝模組組態健檢**：

@{slot}("HOW_TO_CONFIG_MODULES")

### Step 2：呈遞診斷報告與代寫提案卡（強制 End Turn）

- **情境 A（全綠短路）**：全部為 `🟢 [OK]` 時，輸出精簡全綠報告卡並詢問是否有特定參數欲微調，立即 End Turn。
- **情境 B（存在 `🟡 [未配置]` / `🔴 [異常]`）**：按需讀取 [config-draft-templates.md](./references/config-draft-templates.md) 套用標準範本，輸出「設定健康度診斷表（標註層級：`config://<mod>/config.project.json` / `contribute.json` / 本機 CLI 設定）+ 本體空間對齊草案」，向開發者請示確認後**立即 End Turn**。

### Step 3：確認後代寫修復與二步編譯發布守門

獲開發者明確同意後，透過 `@{locale}("agent_tool.file_edit")` 寫入專案層組態與第一層片段（本機層改以 `@{task}("agents-workflow.target_set")` / `@{task}("core.config.set") ... --local` 寫入，不手改 `config.local/` 黑盒），隨後依序執行：
1. **靜態編譯守門**：`@{task}("agents-workflow.compile_cmd")` — 嚴格確認 **9 大靜態門禁 0 Error / 0 Warning**（若報錯立即修正，嚴禁跳過直接發布）。
2. **正式物化發布**：`@{task}("agents-workflow.release_cmd")` — 將第一層片段與設定同步投射至活躍 `release_targets`（必要時先以 `@{task}("agents-workflow.target_set")` / `@{task}("agents-workflow.target_add")` 調整目標）。

### Step 4：新開實戰 Session 隔離提醒 (Clean-Session Handoff)

```markdown
### 專案組態對齊與發布已完成
- **已更新檔案**：[實際寫入之組態與片段路徑]
- **守門驗證**：`@{task}("agents-workflow.compile_cmd")` [PASS] / `@{task}("agents-workflow.release_cmd")` [PASS]
- **下一步建議**：本次對話已載入跨模組體檢上下文，建議**開啟全新對話視窗**，輸入 @{skill}("context-init") 載入最新專案角色邊界，或直接透過 @{skill}("plan") 開始實戰。
```

---

## 常見踩坑指南 (Gotchas)

- **嚴禁在 `project_role.md` 中硬編碼 `.agents/` 或 `.claude/`**：必須依據 `@{task}("agents-workflow.target_list")` 動態解析實際活躍宿主之入口檔與二層技能目錄。
- **修改 `contribute.json` 或片段後切勿遺漏編譯發布，也無須人工重讀物化全目錄**：依序通過 `@{task}("agents-workflow.compile_cmd")` 與 `@{task}("agents-workflow.release_cmd")` 即完成驗證與生效，無須再逐檔翻讀二層物化輸出。
