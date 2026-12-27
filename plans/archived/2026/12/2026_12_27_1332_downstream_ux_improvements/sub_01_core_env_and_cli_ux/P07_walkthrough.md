# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：完成 YSCB 2.0 `core` 與 `yscb.py` 下游體驗基座升級——① 內建 `core.restore_default` 白名單放行常規 `restore` / `restore --offline`（保留高危旗標與 Fail-Closed 為 `GATED`）；② 於 `yscb.py` 建立 3-stat 印記快路徑與 6 小時週期懶驗證自動還原閘門（`--json` `stdout` 純淨隔離）；③ 未知指令統一拋 `TASK_NOT_FOUND`（退出碼 `3`）並於早退補檢 `installed_modules` 缺模組修復提示；④ 人類模式輸出真實事件／清理診斷至 `stderr`（濾除冷派發良性 `background_only` 略過通知）、`status`/`daemon status` 揭露壞 `.venv`、`spawn_probe` 熔斷與 `degraded_modules`，並補齊 `.venv` 建置進度與控制面 `remediation`；⑤ Daemon 啟動透過 `.cache/daemon/offline_sync_fp.json` 執行零領域偏見之離線漂移開機補追。
- **關鍵設計取捨**：採 `DaemonWatcherConfig.enable_offline_boot_catchup` 顯式開關（`build_daemon_impl` 啟用 `True`）確保實機全工作區開機自動補追，同時不干擾無配置檔的合成守護單元測試；`engine.py` 以 `contextvars.ContextVar` 傳遞 Tier 1 建置進度避免反射違反靜態紅線。
- **驗證成果摘要**：`dev check core --strict` 0 fails / 0 warns；`dev test core --all-scopes -j 2 --cold` **171/171 通過**（0 `ResourceWarning`）；`kdb docs check docs/core --strict` **11/11 通過**；依母計畫已簽核藍圖豁免中繼人工 UX 停靠並完成 `core@build` 本地熱部署。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/contributes/core.json` | New | 宣告內建 `gated_allow_rules.core.restore_default`（`^restore(?: --offline)?$`）。 |
| `yscb/source/core/configurable/config.project.json.tmpl` | Modify | 補齊預設 `env_verify_interval_sec: 21600`、`auto_restore_on_drift: true`。 |
| `yscb.py` | Modify | 新增雙觸發懶驗證印記快路徑與受控自動還原、`core` 自癒進度輸出與 `init` 缺模組提示。 |
| `yscb/source/core/core/surface/cli/parser.py` | Modify | `_raise_unknown_command_error` 改拋 `ErrorCode.TASK_NOT_FOUND`（退出碼 `3`）。 |
| `yscb/source/core/core/surface/cli/entrypoint.py` | Modify | 未知頂層指令早退補檢 `installed_modules` 漂移寫入 `remediation`；人類模式輸出真實事件／清理診斷至 `stderr`。 |
| `yscb/source/core/core/surface/cli/fast_session.py` | Modify | `TRANSPORT_LOST` 補齊 `remediation`。 |
| `yscb/source/core/core/execution/daemon/spawn_probe.py` | Modify | 新增純唯讀 `inspect_spawn_probe(cache_dir)` 並自 `daemon/__init__.py` 匯出。 |
| `yscb/source/core/core/execution/daemon/service.py` | Modify | 新增 `offline_sync_fp.json` 開機離線漂移補追與 `enable_offline_boot_catchup` 旗標。 |
| `yscb/source/core/core/surface/bootstrap/space_sync.py` | Modify | 於 `build_daemon_impl` 啟用 `enable_offline_boot_catchup=True`。 |
| `yscb/source/core/core/packaging/installer/engine.py` | Modify | 新增 `env_progress_scope`（`ContextVar`）於 `_ensure_tier1_envs` 匯報 Tier 1 建置進度。 |
| `yscb/source/core/core/surface/bootstrap/system_pkg_ops.py` | Modify | `workspace_status`/`daemon_status` 補齊壞 `.venv`、`spawn_probe`、`degraded_modules`；交易後失效印記；控制面逾時補 `remediation` 與進度接線。 |
| `yscb/source/core/core/surface/bootstrap/system_groups.py` | Modify | `env repair` 完成後同步失效 `env_verify_stamp.json`。 |
| `yscb/source/core/core/surface/bootstrap/system_render.py` | Modify | 渲染壞 `.venv`、`spawn_probe` 熔斷、`degraded_modules` 與修正離線 `daemon status` 分派。 |
| `yscb/source/core/tests/{_cli_e2e_suite,test_surface_cli_e2e_core_b,test_surface_cli_e2e_launcher,test_runtime_daemon_a}.py` | Modify | 補齊 3 支新測試並更新既有未知指令退出碼 `3` 斷言。 |
| `docs/core/{spec,reference,guide}.md`、`yscb/source/core/README.md` | Modify | 同步雙層契約與操作指南。 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/core/spec.md`, `docs/core/reference.md`, `docs/core/guide.md` | 已更新 | 懶驗證參數、`core.restore_default`、退出碼 `3` 與 Daemon 離線補追均已對齊並過 `kdb docs check --strict`。 |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/core/DESIGN_NOTES.md` | 免更 | 無新增反直覺架構妥協，維持既定 `DN-01`~`DN-11` 不變量。 |
| **隨包 (`README.md`)** | `yscb/source/core/README.md` | 已更新 | 已同步下游 `restore` 預設放行、懶驗證與 `status` 摘要說明。 |
| **微觀 (Docstrings)** | 上述異動源碼檔 | 已更新 | 均具單行精簡 Docstring，零工單編號殘留。 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試 171/171 通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core): add lazy env verify gate, restore_default allowlist, offline daemon catchup, and CLI visibility
```
