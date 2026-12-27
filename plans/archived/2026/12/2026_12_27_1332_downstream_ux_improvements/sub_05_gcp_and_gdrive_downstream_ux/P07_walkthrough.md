# 結案總覽與變更交付報告 (`P07`)

> **計畫目錄**：`plans/2026_12_27_1332_downstream_ux_improvements/sub_05_gcp_and_gdrive_downstream_ux/`  
> **完成日期**：2026-12-27  

---

## 1. 變更概述 (Executive Summary)

本子計畫完成 `gcp-support` 與 `gdrive-workspace` 之下游首次設定引導、背景監視自癒與純本地 `health_checks` 探針接入，並同步全倉根目錄與模組文檔：
- **`gcp-support`**：強化 `AuthStatusOutput` 分級指引（Desktop OAuth 下載提示、`--no-browser` 建議與 `fresh=False` 自動刷新說明）；`--no-browser` 明示跳轉 `127.0.0.1:1` 連線錯誤屬預期行為；透過 `ctx.caller_env` 偵測無頭環境主動提示 `--no-browser`；新增純本地 `gcp-support.health_check` 並註冊至 `contributes/core.json`。
- **`gdrive-workspace`**：揭露 `StatusOutput` 與 `WatchOutput` 之 `watch_paused_reason`；訂閱 `CONFIG_CHANGED_EVENT` 並於輪詢低頻核驗 `gcp-support.auth.status`（宣告相依、零越權）實現重新授權後自動解除 `_watch_auth_paused`；`watch on` 前置健檢綁定、憑證與 Daemon 在線狀態；`/gdws_sync` 0 opt-in 檔提示、離線 `pending_pull` 標註與衝突 `remediation`；透過 `dev manifest set --onboarding` 補齊 `onboarding`（維持不恢復 `gdws` 別名）；新增 `gdrive-workspace.health_check` 並註冊至 `contributes/core.json`。

---

## 2. 核心變更清單

| 類別 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `gcp-support` | `yscb/source/gcp-support/{module_entry.py,gcp_support/oauth_loopback.py,contributes/core.json}` | 分級指引、無頭／`--no-browser` 提示、純本地 `gcp-support.health_check` |
| `gdrive-workspace` | `yscb/source/gdrive-workspace/{sdk.py,module_entry.py,gdrive_workspace/reconciler.py,contributes/core.json,manifest.json}` | `watch_paused_reason` 揭露與自動恢復、`watch on` 健檢、0 opt-in／離線／衝突提示、`gdrive-workspace.health_check` 與 `onboarding` |
| 測試與文檔 | 雙模組 `tests/`、根目錄 `README.md`、`docs/{gcp-support,gdrive-workspace}/spec.md`、隨包 `README.md` | 補齊單元測試並同步全倉與雙層手冊 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

- `dev check --all --strict --cold` 10/10 全過（0 fails / 0 warns）；`gcp-support` 11/11、`gdrive-workspace` 27/27 預設 scope 回歸全過。
- 雙模組 `@build` 熱部署完成，實機執行 `python yscb.py doctor --cold` 全 7 下游模組探針正常彙總。
- 根目錄 `README.md`、中觀 `docs/{gcp-support,gdrive-workspace}/spec.md` 與隨包 `README.md` 已對齊並通過 `kdb docs check --strict`。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(gcp,gdrive): add doctor health probes, tiered auth hints, and watch auto-recovery

- Add tiered AuthStatusOutput guidance, headless/--no-browser hints, and local gcp-support.health_check
- Expose watch_paused_reason, auto-resume via CONFIG_CHANGED_EVENT, add watch on prechecks and offline/conflict hints
- Register gdrive-workspace.health_check, update manifest onboarding, and sync root & module docs
```
