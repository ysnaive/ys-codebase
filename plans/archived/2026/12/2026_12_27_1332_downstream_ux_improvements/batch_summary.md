# 批次總驗收與延後項裁決報告 (Batch Summary)

> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

> **門禁說明**：`python yscb.py aw plan check` 將核驗 ① `plan.md` 至少包含 1 個已完成之 `aw.sub-plan` 步階 ② 若母計畫目錄存在非空 `deferred_issues.md`，§2 須完整彙整對應 `DI-XX` 裁決建議 ③ §4 須獲開發者確認後勾選 `- [x]`。

---

## 1. 子計畫交付總覽 (Sub-Plan Deliverables Summary)

| 子計畫 | 採用工作流 | 最終狀態 | 交付摘要與驗證證據 |
| :--- | :--- | :---: | :--- |
| [sub_01_core_env_and_cli_ux](./sub_01_core_env_and_cli_ux/plan.md) | `code.full` | **CLOSED** | 落地 `core` 內建 `core.restore_default` 規則、`yscb.py` 雙觸發懶核驗與 Fail-Closed 自動還原（`stdout -> stderr` 保純 `--json`）、`TASK_NOT_FOUND` exit `3` 與漂移修復提示、Daemon 離線指紋補發 `CONFIG_CHANGED_EVENT`、`init`/`restore`/前景事件診斷與 `.venv` 進度串流；`core` 171/171 全過並熱部署 `@build`。 |
| [sub_02_core_health_checks_and_doctor](./sub_02_core_health_checks_and_doctor/plan.md) | `code.full` | **CLOSED** | 新增 Domain 1 `HealthCheck*` 純值物件、`core` 第 5 內建擴充點 `health_checks` 與兩階段 `python yscb.py doctor`（`--json`/`--remote`/`--strict`）；`dev` 新增 `INVALID_ONBOARDING_COMMAND` 靜態規則、`dev manifest set --onboarding` 與 `dev.health_check`，修正 `gcp-support/manifest.json:onboarding`；`core` 172/172、`dev` 82/82 全過並熱部署 `@build`。 |
| [sub_03_aw_and_vscode_sync_ux](./sub_03_aw_and_vscode_sync_ux/plan.md) | `code.full` | **CLOSED** | `agents-workflow` 新增 `AwConfig.auto_sync=True`、事件失敗持久化（`last_release_status.json`）與顯式拋錯、純唯讀 `check_release_freshness`、`locales/{lang}.json` 來源追蹤、孤立標記防護、唯一開放計畫自動解析、`ANTI_TAMPER` 指引、`plan resume` 結構化提示與 `agents-workflow.health_check`（`context-init` 切換 `core.doctor`）；`agents-workflow-coding` 5 處 `aw.template://` 轉專案相對路徑；`vscode-support` 修 `vscode status` `[STATUS]` 與模組 bundle 雜湊漂移比對、首同步引導、事件報錯與 `vscode-support.health_check`。三模組測試 54/54、13/13、19/19 全過並熱部署＋`aw release` 0 警告。 |
| [sub_04_ast_and_kdb_downstream_ux](./sub_04_ast_and_kdb_downstream_ux/plan.md) | `code.full` | **CLOSED** | `ast` 維持 `auto_sync_max_dirty_files=5` 與零空間不建庫契約，區分冷空庫 `[INDEX NOT BUILT]` 橫幅、補齊 `StatusOutput` 與 `STORAGE_CORRUPT` 修復提示並以零空間侵入之 `contributes/core.json` 註冊純唯讀 `ast.health_check`；`knowledge-db` 顯式呈現 `AST_CATCH_UP_SYNC_REF` 失敗告警、`KdbStatusOutput` 未監看空間與過期提示並註冊純唯讀 `knowledge-db.health_check`。雙模組預設 scope 58/58、17/17 全過並熱部署 `@build`。 |
| [sub_05_gcp_and_gdrive_downstream_ux](./sub_05_gcp_and_gdrive_downstream_ux/plan.md) | `code.full` | **CLOSED** | `gcp-support` 強化 `AuthStatusOutput` 分級指引、無頭／`--no-browser` 說明並註冊純本地 `gcp-support.health_check`；`gdrive-workspace` 揭露 `watch_paused_reason` 並透過 `CONFIG_CHANGED_EVENT`＋輪詢自動解除認證暫停、補齊 `watch on` 前置健檢、0 opt-in／離線／衝突提示、`manifest.json:onboarding` 與 `gdrive-workspace.health_check`；同步全倉根目錄與模組文檔。雙模組預設 scope 11/11、27/27 全過並熱部署 `@build`。 |

---

## 2. 延後議題裁決清單 (Deferred Issues Disposition)

- **非阻斷延後項處置摘要**：無延後議題（全 5 項子計畫皆依 [downstream_ux_spec.md](./downstream_ux_spec.md) 與 `DR-01`–`DR-08` 一次完整交付，無新增 `deferred_issues.md` 條目；嚴格遵守排除邊界，未擴張 VS Code 跨模組視覺整合、`pre_cli_dispatch`、`yscb.lock` 或 `gdws` 別名）。

---

## 3. 整體總結與後續建議 (Overall Summary & Follow-Up)

- **全局達成狀況與跨子計畫驗證**：
  - **全倉合規**：`python yscb.py dev check --all --strict --cold` 10/10 模組 0 fails / 0 warns（含 `health_checks`、`onboarding` 與純標準庫／零領域偏見靜態守門）。
  - **全倉健康總診斷**：實機執行 `python yscb.py doctor --cold` 回傳 `[OK]`，Core 靜態檢查與全部 7 支下游模組探針（`agents-workflow`、`ast`、`dev`、`gcp-support`、`gdrive-workspace`、`knowledge-db`、`vscode-support`）皆在純本地零網路下全綠通過。
  - **知識庫文檔一致性**：`python yscb.py kdb docs check --strict --cold` 48/48 託管文檔 0 errors / 0 warns（`gen=888`）；`python yscb.py aw compile --cold` 與 `aw release --force --cold` 99 產物 0 warnings。
  - **工作區潔淨度**：`yscb.config.json` 維持未更動（已還原乾淨），`.vscode/settings.json` 既有未暫存編輯保持原樣未動。
- **後續建議**：請開發者實機試跑 `python yscb.py doctor`、`python yscb.py vscode status`、`python yscb.py gcp auth status`、`python yscb.py gdrive-workspace status` 與 `python yscb.py aw plan status` 驗收體感；確認通過後即可勾選 §4 簽核、結案歸檔並決定是否提交 Commit 或進入 `/release-modules` 正式發布。

---

## 4. 批次總驗收簽核 (Batch Acceptance Sign-Off)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 交付成果與延後議題處置清單給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [x] 確認全體子計畫交付成果與延後議題處置建議，准予完成批次總驗收（已獲開發者顯式授權，並同步完成 `--all-scopes` 測試手冊與反思改善收尾）
