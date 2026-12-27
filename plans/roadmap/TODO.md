# 待辦與微觀技術債清單 (TODO Backlog)

> **帳本操作守則**：本帳本由 `python3 yscb.py aw todo add` / `list` / `promote` 管理（CLI 綁定傳入 `aw.todo@TODO-XX`，帳本正規化為 `aw.todo#TODO-XX`）；每筆項目採單調遞增 `TODO-XX` 編號並可附加 `[tag]` 分類（歷史 1.x 已分配至 `TODO-41`，已解決項目已於 2.0 遷移核銷）。已完成驗收之項目須勾選 `- [x]`。

- [ ] **TODO-01** `[dev]` `dev release` 支援匯出或附帶 `constraints.txt`，由 `core/packaging/env/` 安裝時帶入 `-c` 鎖定第三方間接依賴版本，防止次版本漂移
- [ ] **TODO-19** `[vscode-support]` 擴充 `vscode-support`（待 2.0 遷移）支援 `snippets`、`grammars`、`problem_matchers` 與 `configuration_defaults` 擴充點合成
- [ ] **TODO-20** `[vscode-support]` 調研跨宿主與受限容器環境（如 `virtiofs` 禁建 symlink）下 `yscb/.venv/` 提供穩定 IDE Python 剖析路徑之純目錄或 `.pth` 零連結替代方案
- [ ] **TODO-32** `[core]` Core 2.0 內建 `yscb diag perf/logs/inspect/bundle` 診斷與報表 CLI UX（跨流 `trace_id` 串查、Chrome Trace 匯出、鎖與 Worker 現場檢視、一鍵脫敏問題回報包）
- [ ] **TODO-42** `[devcontainer]` 宿主端 Dev Container 設定將 `tmpfs` mount 從 `ys_codebase/.cache` 改為 `yscb/.cache`，重建容器後刪除空目錄 `ys_codebase/` 並移除 `.gitignore` 過渡條目 `/ys_codebase/`
- [ ] **TODO-43** `[core]` SpaceClient 新增批次 resolve_uris API，消除增量同步大批量異動 (SpaceDiffBatch) 跨行程 N+1 IPC [DA-01]
- [ ] **TODO-44** `[core]` Core Public SDK 設計受控平行執行原語 (整合 CancellationToken 與執行緒池隔離) 並支援 AST Tree-sitter 2-thread 平行解析 [DA-11]
- [ ] **TODO-45** `[perf]` 擴充 [core] SpaceFilesInput 與 SpaceClient.list_files 支援選配 'include_hashes: bool = True'，使 'ast grep' 免查 SQLite 雜湊快取與重算髒檔 blake2b（每次省 5-15ms，源自 perf-loop EB-02）
- [ ] **TODO-46** `[perf]` 擴充 [dev] CheckValidatorInput 透傳預編譯 'tasks_index'（或支援批次外部驗證），消除 'dev check --all' 時 [agents-workflow] 重複呼叫 'core.compile_contracts' 與基底檢核（再省 32-60ms，源自 perf-loop EB-03）
- [ ] **TODO-47** `[ast]` 增強 [ast] Linker Pass 2 非 '__init__.py' 門面檔（如 'sdk.py'）具名再匯出鏈展開，並於 Tier 2 'self.field.method()' 沿父類繼承鏈與 'partial_peers' 查找欄位型別（源自 perf-loop EB-09）
- [ ] **TODO-48** `[agents-workflow]` 統一 aw.revision 與 code.iterate-dev 載體規格：兩者目前共用 revision_log.md 但使用不同模板 (revision_log.tmpl.md 僅含 §1 vs iterate_revision_log.tmpl.md 含 §0/§1/§2)，同計畫並用易觸發 ANTI_TAMPER 衝突，建議將 code.iterate-dev 獨立載體或整合相容模板
