# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. 以 `/swarm` 4 分區並行 + 1 獨立 `doc-verifier` 完成 2.0 發版前全倉文檔最終健檢與事實漂移修繕（共更新 29 篇根層、`docs/` 託管文檔與套件 `README.md` / `assets/usage_guide.md`），對齊全部 9 個一級模組、`https://dl.ysnaive.com/yscb` 預設網址、`dev build --release` / `dev bump`、47 條 `dev check` 規則、63 項 `core` SDK 符號與近期各模組功能。
  2. 完成全倉 3,446 個已版控檔與 10 個未追蹤非忽略檔之機密／個資掃描：確認 0 真實私鑰／Token／敏感檔名，並清空 `yscb/config/gdrive-workspace/config.project.json` 私人測試 `root_folder_id`、脫敏 `discuss_release_infra.md` 兩組信箱。
  3. 順帶實機覆核 `sub_01` 交付成果並對 4 個改動套件文檔模組完成 `@build` 熱部署與 `aw compile` / `aw release`。
- **關鍵設計取捨**：`CHANGELOG.md` 結構與網址已確認無誤，依開發者拍板留待 `sub_03` 正式切 2.0.0.0 發版時一次定稿。
- **驗證成果摘要**：`dev check --all --strict` 10/10 PASS (0F/0W)；`kdb docs check --strict` 48 篇託管文檔 0E/0W；`aw compile`（31 skills, 0W）& `aw release --force`（written=109, 0W）；全倉機密／個資／舊 URL／舊 `dev release`／`docs/` 簡體字皆 0 違規。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `README.md` | Modify | 擴充至 9 個一級模組、修正 `init` 預設 `.yscb` 與 `dl.ysnaive.com` 網址、同步 `doctor`/`dev build --release`/`dev bump` |
| `docs/README.md` | Modify | 修正模組數摘要為九大第一方模組並更新 `last_updated` |
| `docs/_project/ARCHITECTURE.md` | Modify | 修正 `idle_timeout_sec`（`600.0`）、補 `gcp-support`/`gdrive-workspace`、`health_checks` 與 `core.restore_default` |
| `docs/_project/CLI_SPECIFICATION.md` | Modify | 補啟動器 `init`/`self-update`、`doctor` 與 `vscode-support`/`gcp-support`/`gdrive-workspace` 指令表 |
| `docs/_project/GUIDE.md` | Modify | 補 `doctor`、`dl.ysnaive.com` 預設網址、Track B `dev bump`/`dev build --release` 與 `eval-ab-benchmark` |
| `docs/_project/OVERVIEW.md` | Modify | 擴充至 9 模組 DAG／清單與下游 `init` 預設值說明 |
| `docs/core/reference.md` | Modify | 補 `dl.ysnaive.com` 預設 URL、修正 `contributes`/`fs`/`env repair` 旗標、`health_checks`（5 擴充點）與 `sdk.__all__`（63 符號） |
| `docs/core/surface.md` | Modify | 修正 SDK 符號數（63）並補 `init`/`self-update` 預設網址與完整旗標 |
| `docs/dev/README.md` | Modify | 修正規則數（47 條）並補記 `dev.health_check` 探針 |
| `docs/dev/reference.md` | Modify | 修正規則數（47 條，補 `INVALID_ONBOARDING_COMMAND`）、補 `dev manifest set --onboarding` 與 `--release` 零清空說明 |
| `docs/dev/spec.md` | Modify | 補充 `dev build --release` 零清空契約與 `YSCB_LOCALE=""` 測試沙盒語系隔離 |
| `docs/dev/toolchain.md` | Modify | 修正規則數（47 條）與錨點、補充 `YSCB_LOCALE=""` 與 `health_checks.source_hygiene` |
| `docs/agents-workflow/README.md` | Modify | 修正巨集數（12 個）並補選配 `vscode-support` 依賴 |
| `docs/agents-workflow/spec.md` | Modify | 補 YAML 1.2 嚴格編譯閘門、平行焦點規則、UTC 歸檔回退與 `plan search` 旗標 |
| `docs/agents-workflow/plan_engine.md` | Modify | 補充 `_resolve_archive_ym` UTC 年月回退說明 |
| `docs/agents-workflow/reference.md` | Modify | 補 `plan search` 旗標與 UTC 回退，對齊 `gates.py` 實際錯誤碼 |
| `docs/agents-workflow/DESIGN_NOTES.md` | Modify | 補充 `DN-07` YAML 1.2 與共享目錄 `disable-model-invocation` 守衛不變量 |
| `docs/knowledge-db/spec.md` | Modify | 補充 `DocsCheckOutput.warnings` 與 `KdbStatusOutput.unwatched_spaces` 規格 |
| `docs/knowledge-db/reference.md` | Modify | 補充 `DocsCheckOutput.warnings` 與 `KdbStatusOutput.unwatched_spaces` 欄位查表 |
| `docs/ast/spec.md` | Modify | 補充 `[INDEX NOT BUILT]` 橫幅與 `ast.health_check` 探針 |
| `docs/gdrive-workspace/spec.md` | Modify | 補充 403 監控暫停防迴圈、目錄前綴衝突清除與結構化 logger |
| `docs/vscode-support/spec.md` | Modify | 補紅膠囊錯誤卡、逐 `boot_id` 受理、傘計畫焦點卡與 `n / m` 排版優先級並修正簡體字 |
| `docs/vscode-support/design.md` | Modify | 同步 `viewCoordinator.ts`、`dashboardWebview.ts`、`extension.ts` 與 `tasks_index` 透傳設計 |
| `docs/vscode-support/reference.md` | Modify | 補齊 `ViewHeaderCard` DTO 完整欄位查表 |
| `docs/vscode-support/DESIGN_NOTES.md` | Modify | 修正殘留簡體字（`宿主机 → 宿主機`） |
| `yscb/source/dev/README.md` | Modify | 補 `dev manifest set --onboarding` 與 `--release` 零清空說明 |
| `yscb/source/agents-workflow-coding/README.md` | Modify | 修正 `workflow-code-full` 與 `workflow-code-perf-loop` 觸發型態（`hybrid → passive`） |
| `yscb/source/vscode-support/README.md` | Modify | 同步紅膠囊錯誤受理與 `dashboard` 視圖說明 |
| `yscb/source/gdrive-workspace/assets/usage_guide.md` | Modify | 修正 `gdrive-workspace.watch` 語法為 `[on|off|toggle]` |
| `yscb/config/gdrive-workspace/config.project.json` | Modify | 清空私人測試 `root_folder_id` 為 `""`（發版前隱私清查） |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | 25 篇 `docs/` + 根 `README.md` | 已更新 | 4 分區實讀對照真實源碼修繕，`kdb docs check --strict` 48/48 0E/0W，0 簡體字 |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/agents-workflow/DESIGN_NOTES.md`、`docs/vscode-support/DESIGN_NOTES.md` | 已更新 | 同步編譯閘門不變量並修正簡體字 |
| **微觀 (套件文檔與組態)** | 4 篇 `yscb/source/*/README.md` / `assets/usage_guide.md` + `gdrive-workspace/config.project.json` | 已更新 | `dev check --all --strict` 10/10 PASS（0 視角汙染），熱部署與 `aw release` 0W，機密／PII 掃描 0 洩漏 |

- [x] **代碼清理與品質守門**：本子計畫未改動功能程式碼，全倉機密／個資／舊 URL／舊指令掃描 0 違規。
- [x] **驗證與雙層文檔對齊**：所有靜態、編譯與 `D1`–`D4` 文檔門禁 100% 通過。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
docs(repo,config): align all pre-2.0 docs with codebase truth and sanitize gdrive root_folder_id
```
