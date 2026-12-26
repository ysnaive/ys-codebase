# 待辦與微觀技術債清單 (TODO Backlog)

> **帳本操作守則**：本帳本由 `python3 yscb.py aw todo add` / `list` / `promote` 管理（CLI 綁定傳入 `aw.todo@TODO-XX`，帳本正規化為 `aw.todo#TODO-XX`）；每筆項目採單調遞增 `TODO-XX` 編號並可附加 `[tag]` 分類（歷史 1.x 已分配至 `TODO-41`，已解決項目已於 2.0 遷移核銷）。已完成驗收之項目須勾選 `- [x]`。

- [ ] **TODO-01** `[dev]` `dev release` 支援匯出或附帶 `constraints.txt`，由 `core/packaging/env/` 安裝時帶入 `-c` 鎖定第三方間接依賴版本，防止次版本漂移
- [ ] **TODO-19** `[vscode-support]` 擴充 `vscode-support`（待 2.0 遷移）支援 `snippets`、`grammars`、`problem_matchers` 與 `configuration_defaults` 擴充點合成
- [ ] **TODO-20** `[vscode-support]` 調研跨宿主與受限容器環境（如 `virtiofs` 禁建 symlink）下 `yscb/.venv/` 提供穩定 IDE Python 剖析路徑之純目錄或 `.pth` 零連結替代方案
- [ ] **TODO-32** `[core]` Core 2.0 內建 `yscb diag perf/logs/inspect/bundle` 診斷與報表 CLI UX（跨流 `trace_id` 串查、Chrome Trace 匯出、鎖與 Worker 現場檢視、一鍵脫敏問題回報包）
- [ ] **TODO-42** `[devcontainer]` 宿主端 Dev Container 設定將 `tmpfs` mount 從 `ys_codebase/.cache` 改為 `yscb/.cache`，重建容器後刪除空目錄 `ys_codebase/` 並移除 `.gitignore` 過渡條目 `/ys_codebase/`
- [ ] **TODO-43** `[core]` SpaceClient 新增批次 resolve_uris API，消除增量同步大批量異動 (SpaceDiffBatch) 跨行程 N+1 IPC [DA-01]
- [ ] **TODO-44** `[core]` Core Public SDK 設計受控平行執行原語 (整合 CancellationToken 與執行緒池隔離) 並支援 AST Tree-sitter 2-thread 平行解析 [DA-11]
