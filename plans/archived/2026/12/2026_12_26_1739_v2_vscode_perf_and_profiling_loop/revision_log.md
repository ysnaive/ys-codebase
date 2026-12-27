# 快速迭代紀錄書 (Revision Log)

> 建立日期：2026-12-27 03:20
> 狀態帳本：[plan.md](./plan.md)

## 1. 迭代紀錄清單

### [REV-01] eb01_eb07a
- **異動檔案**：`yscb/config/core/contribute.json`、`yscb/source/agents-workflow/agents_workflow/plan_engine.py`、`yscb/source/agents-workflow/agents_workflow/compiler.py`、`yscb/source/agents-workflow/agents_workflow/releaser.py`、`yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`、`yscb/source/ast/ast_engine/parsers/treesitter_driver.py`、`yscb/source/ast/tests/test_l0_treesitter_and_regions.py`
- **變更摘要**：① `EB-01`：於 `spaces.module_source.exclude` 補入 `"node_modules"` 防止前端套件目錄污染 AST 索引；② `EB-07A`：於 `_run_plan_archive_scoped` 新增 `_restore_missing_from_archive`，確保歸檔複製完成後若原目錄刪除中途因 Windows 檔鎖失敗，先自歸檔副本補回已刪缺檔再清除歸檔目錄，若補回亦失敗則保留歸檔副本零資料遺失；③ 獲授權一併修正 Windows 原生驗收揭露之兩項內部缺陷：`treesitter_driver.py:223`（`R19` 多行前導註解 `make_span_from_points` 首參數 `source_bytes` 順序錯置導致 `ast.bg_sync` `TypeError`）與 `compiler.py`/`releaser.py` 文字產物 LF 正規化對齊（消除 Windows CRLF 自訂技能短迴路 `disk_sha256` 永久失配）；總生產碼異動 41 行、0 Public API 異動。
- **驗證結果**：`python yscb.py dev check --all --strict` `8/8 PASS`（0 fails / 0 warns）；`python yscb.py dev test agents-workflow --all-scopes -j 2` `52/52 PASS`；`python yscb.py dev test ast --all-scopes` `60/60 PASS`（`-j 2` `59/60` + 單例冷子進程壓力項 `-j 1` `1/1`）；完成 `ast@build` 與 `agents-workflow@build` 熱部署、`python yscb.py ast sync --rebuild`（`gen=5`、464 檔、`15,829` 符號、`stale=False`、0 錯誤）與 `aw compile` / `aw release`（98 項產物、0 warnings）。
- [x] 完成變更與回歸驗證

### [REV-02] win_worker_pid
- **異動檔案**：`yscb/source/core/core/execution/rpc/channel.py`、`yscb/source/core/core/execution/runtime/worker_pool.py`、`yscb/source/core/core/foundation/proc.py`
- **變更摘要**：修復原生 Windows NTFS 全量測試揭露之兩筆 Tier 1 Worker 缺陷：① 於 RPC v2 `HELLO` 握手透傳選配 `peer_pid`（向下相容不變動 `HELLO_ACK`），`_ActiveWorkerHandle.effective_pid` 優先回傳真實 Python Worker `os.getpid()` 而非 `.venv\Scripts\python.exe`（`venvlauncher.exe`）轉發殼 PID，徹底修復 Windows `WorkerProcessSnapshot.pid` 失配與 RSS 監控卡死於 `3.5 MB` 盲區（熱部署後本機 `ast` Worker 實測恢復真實 `rss_mb: 78.2`）；② 於 `proc.py` `_kill_residual_group` 新增 `_snapshot_win32_job_pids`（`JobObjectBasicProcessIdList = 3`）與 `_terminate_and_drain_win32_job`，先擷取 Job 內所有子進程 `SYNCHRONIZE` 句柄再 `TerminateJobObject` 並呼叫 `WaitForSingleObject` 確定性等待核心回收，對齊 POSIX `_await_posix_descendants_dead`（`0 ms` 零殘留）；0 Public API 異動、0 新跨模組依賴。
- **驗證結果**：`python yscb.py dev check --all --strict` `8/8 PASS`（0 fails / 0 warns）；`python yscb.py dev test core --all-scopes -j 2` **`166/166 PASS`**（`612.3s`，0 failed / 0 errors / 0 skipped / 0 `ResourceWarning`）；完成 `core@build` 熱部署與本機 Daemon 實測（`active_tier1_workers[ast].rss_mb=78.2`，`background_error_count=0`，`ast status` `stale=False`）。
- [x] 完成變更與回歸驗證
