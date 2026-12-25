---
name: release-modules
description: 將處於 @build 狀態之開發模組依相依 DAG 順序登記變更集、執行正式打包發布並切換本機安裝為正式版。僅於顯式輸入 /release-modules 時觸發，嚴禁主動觸發。
---

# 專案模組批次升版與發布工作流 (`release-modules`)

> [!CAUTION]
> **授權守門（B-Strict）：嚴禁 Agent 自主觸發，僅限開發者顯式輸入 `/release-modules` 時執行。日常開發一律維持 `@build` 熱部署（詳見 @{skill}("manual-yscb-dev")）。**

本技能為本倉專屬 Track B 發布工作流，掃描根目錄 `yscb.config.json` 中所有 `@build`（`.build`）開發模組，依相依 DAG 順序以 2.0 宣告式變更集折疊升版、正式打包至 `yscb/release/` 並切換本機環境為正式發布版。所有終端紀律與 `[GATED]` 授權慣例遵循 @{skill}("manual-yscb-cli")。

```markdown
/release-modules 五步執行檢核表：
- [ ] 步驟 1：掃描 yscb.config.json 篩選所有 .build / @build 模組，並以 dev change list 盤點既有待發布變更集
- [ ] 步驟 2：為尚無變更集之目標模組確認升版幅度（--revision/--patch/--minor/--major）、緊急度與一句話摘要，執行 dev change add
- [ ] 步驟 3：執行 dev release-check 與 dev release --all --dry-run 預覽折疊版號與依賴拓撲，停靠請開發者確認授權
- [ ] 步驟 4：獲授權後依 CLI 提示帶 --approve=<token> 執行 dev release --all（必要時加 --sync-launcher）與 install <mods> --force
- [ ] 步驟 5：若涉及 agents-workflow 或技能貢獻模組，補跑 aw compile && aw release --force 並呈遞發布報告卡
```

---

## 執行步驟

### 步驟 1：掃描 `@build` 模組與既有變更集

1. 讀取根目錄 `yscb.config.json` 之 `installed_modules`，篩出 `version` 含 `.build` 或 `@build` 之模組清單；若全為正式版，直接回報無須發布並結束。
2. 執行 `@{task}("dev.change.list")` 檢視各模組是否已有待折疊 `.changes/*.json` 變更集碎片。

### 步驟 2：補齊宣告式變更集 (`dev change add`)

1. 檢查開發者觸發 `/release-modules` 時是否指定模組升版等級（例：`/release-modules core:patch dev:minor`）；未指定且尚無 `.changes/` 碎片之 `@build` 模組預設採 `--revision`。
2. 對缺變更集之目標模組執行：
   ```bash
   @{task}("dev.change.add") <mod> --<revision|patch|minor|major> --urgency=<optional|recommended|critical> -m "<一句話更新摘要>"
   ```

### 步驟 3：零副作用預檢與乾跑預覽（授權前守門）

執行前置檢核與乾跑預覽（已由 `gated_allow_rules` 預放行免 `--approve`）：
```bash
@{task}("dev.release_check") && @{task}("dev.release") --all --dry-run
```
向開發者呈遞**預覽確認卡**（目標模組、折疊前／後版號、是否需 `--sync-launcher`）並 **End Turn 等待明確授權**。

### 步驟 4：執行 `[GATED]` 正式發布與本機正式版切換

取得當輪明確授權後，依 `[GATED]` 兩段式單次 `--approve=<token>` 執行：
1. 正式折疊打包與更新 `yscb/release/<mod>/index.json`：
   ```bash
   @{task}("dev.release") --all [--sync-launcher]
   ```
2. 切換本機已安裝模組為正式發布版（取代 `@build`）：
   ```bash
   @{task}("core.install") <mod1> <mod2> ... --force
   ```

### 步驟 5：工作流投影同步與成果報告

1. 若本輪發布包含 `agents-workflow`、`agents-workflow-coding`、`dev`、`ast` 或 `knowledge-db` 之技能／貢獻資產，執行 `@{task}("agents-workflow.compile_cmd") && @{task}("agents-workflow.release_cmd") --force`。
2. 呈遞精簡發布報告表（模組、舊版 `@build`、正式新版、狀態），提醒開發者僅提交更新後之 `manifest.json`、`yscb/release/<mod>/index.json` 與 `yscb.config.json`（本地 `.zip` 已由 `.gitignore` 排除）。

---

## 常見踩坑指南 (Gotchas)

- **嚴禁手改 `manifest.json` 版號**：2.0 全面採 `dev change add` + `dev release` 折疊升版，`manifest.json` 受 `readonly` 鎖保護。
- **嚴禁用 `update` 取代 `install --force` 切換 `@build`**：`update` 對本地 `@build` 開發版設有防覆蓋保護，切換正式版必用 `install <mod> --force`。
- **切勿在同輪自簽 `[GATED]` Token**：首次觸發 `[GATED]` 取得 `--approve=<token>` 時必先呈遞開發者確認，不可於未授權輪次自行續跑。
