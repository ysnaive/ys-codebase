# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 標註後盲審核心邊界修復、單調權限閘門與假綠測試純化  
> 建立日期：2026-12-05  
> 所屬主計畫：無（獨立標準軌計畫，承接 `2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella` 完工後之 9 路冷眼盲審收斂）  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Bug Fix  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：「請針對這次標註後盲審抓出的 P0-01、P1 核心邊界缺陷與假綠測試（S1、S2、S3 與 contribute.json 門禁），規劃並執行修復與雙模測試驗證。」並拍板確認 `A1`（禁止 `is_agent_env` 切入 `CI_PIPELINE`）、`A2`（保持 `ins_resolve_file_uri_to_host_path` 公開簽名不變並全面攔截非迴路 `file://` 與非同源裸 UNC）與 `A3`（保留 `ys_codebase/config/core/contribute.json` 之 `module.source://` 並放行非 `readonly` 專案空間引用）。
- **核心目標**：
  1. **遠端 `file://` 與 Windows 詞法 UNC 邊界防護（`S1` / `A2`）**：消除 `provider.py` 與 `update_checker.py` 在 Windows 下接受遠端 `file://host/share`、四斜線 `file:////server/share` 或在 `os.lstat` 前未做零系統呼叫詞法 UNC 同源檢查而導致的外發 SMB/NTLMv2 洩漏風險；補齊 `config.local://` 掛載寫入與搬移之 `0o700`/`0o600`（及 Win32 擁有者專屬 DACL），並為 `ScopedVfs.import_tree_dereferencing_symlinks` 加入深度、檔案數與位元組配額及無全樹記憶體緩衝之雙階段指紋校驗，統一 `ScopedVfs.move` 跨平台空目錄覆寫與同 Scheme `EXDEV` 回退。
  2. **跨行程鎖、目錄監看、唯讀鎖外匹配與剖析器並發安全（`S2`）**：於 `FileLock.acquire()` 補齊 POSIX `_fd_matches_lock_inode` 防止鎖定遭 `unlink` 之孤立舊 inode，新增無空窗升級與 `downgrade_to_shared()`；將 `PollingDirectoryWatcher._callback_lock` 升級為 `RLock` 消除 `on_changed` 內重入 `stop()` + `resync_paths()` 自死結；將 `ReadonlyPolicy.authorized_write_tunnel` 之 `is_protected` 移至鎖外；為 `MemoryTrackingGuard` 導入跨執行緒引用計數；對齊 `yscb.py` `.xchg` 轉換閘、POSIX inode 重開、`self-update` 工作區鎖、`0o600` 本地組態權限、保留字 `"logs"` 與 `.backup_core_*` `finally` 清理。
  3. **POSIX 孤立代理碼位、`BrokenPipeError` 與訊號取消韌性（`S3`）**：於 `atomic.py`、`surface_helpers.py`、`profiler.py`、`parser.py`、`entrypoint.py`、`factory.py` 與 `yscb.py` 全面隔離或安全攔截 POSIX `surrogateescape` 孤立代理碼位（`--json` 穩定回傳 `codec_validation_failed` 與退出碼 `2`），攔截完成後輸出流 `BrokenPipeError` 免污染 `ExecutionTraceRecord`，擴充 `SignalWakeupGuard` 涵蓋 `(SIGINT, SIGTERM)` 並攔截預取消熱回退重跑。
  4. **`CallerMode` 單調嚴格度格與真實 `contribute.json` 門禁對齊（`A1` + `A3` + `S6`）**：禁止任何活躍 `is_agent_env` 透過 `YSCB_CALLER_MODE=ci` 降級至 `CI_PIPELINE`（同步對齊 `caller_mode.py`、`yscb.py`、`worker_pool.py` 與 `cli.md`），強化 `evaluate_security_gate` TTY 實體驗證與 `tcflush` 防預灌；對齊 `aggregator.py` 與 `surface_helpers.py` 允許非 `readonly` 專案空間引用 `module.source://` 並納入 `test_gate0.py` 實機門禁；修復 `test_gate0.py` 獨立執行盲區與 `test_metadata_packaging.py` 15 組 `_schema.json` 頂層鍵錯誤導致之假綠測試。
- **既有組件復用與查重 (Reuse Discovery)**：直接復用 `core.filesystem.fs.ensure_private_dir`、`atomic_write_bytes(file_mode=0o600)`、`core.foundation.sanitize_utf8_text`、`SignalWakeupGuard` 與 `core.filesystem.space.spc_check_space_uri_owner_boundary`，零重複造輪子。
- **邊界排除 (Explicitly Excluded)**：嚴守 `./core_v2/` 潔淨室邊界，零修改 1.x `ys_codebase/source/*` 生產代碼，不變更 `ys_codebase/config/core/contribute.json` 現有宣告，亦不變動 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）公開門面簽名。
- **架構影響範圍**：`core_v2/source/core/core/` 下 `foundation`、`filesystem/{fs,vfs}`、`metadata/contributes`、`packaging/installer`、`execution/runtime`、`surface/{cli,bootstrap}`、`core_v2/yscb.py`、`core_v2/sub_module_design/surface/cli.md` 及 5 支測試套件。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `A2` 遠端 `file://` 與裸 UNC 零系統呼叫詞法守門**：保持 `ins_resolve_file_uri_to_host_path(raw_uri: str) -> HostPath` 公開簽名不變，跨平台全面拒絕所有非本機迴路（`localhost` / `127.0.0.1` / `::1`）之 `file://` authority 與四斜線 `file:////` UNC URI（拋 `CONFIG_INVALID`）；針對本地裸路徑新增零系統呼叫 `ins_assert_lexical_unc_same_share(raw_path, allowed_roots)`，於任何 `os.lstat` / `Path.exists` 前攔截非同源 `\\\\server\\share`（拋 `SECURITY_GATED`）。
- **[P00:DR-02] `A3` 專案層級非 `readonly` 空間引用 `module.source://` 對齊**：保留母倉 `ys_codebase/config/core/contribute.json` 之 `spaces.source.entries = ["module.source://"]` 不變；將 `aggregator.py` 與 `surface_helpers.py` 對齊 `filesystem/space/rules.py`，放行專案層級非 `readonly` 空間引用 `module.source://`（維持禁止覆寫或鎖定 `readonly` 空間及禁止 `uri_schemes` 重綁定 `module.source`），並於 `test_gate0.py` 直接以 `ContributesAggregator(..., strict=True)` 驗證真實母倉 `contribute.json`。
- **[P00:DR-03] `A1` `CallerMode` 單調嚴格度格與 TTY 確認強化**：於 `caller_mode.py`、`yscb.py`、`worker_pool.py` 與 `sub_module_design/surface/cli.md` 強制 `explicit_raw in ("ci", "ci_pipeline") and not is_agent_env`，徹底禁止活躍 AI Agent（即使容器同時帶有 `CI=true`）切入 `CI_PIPELINE` 繞過兩段式 `--approve=<token>`；`approval.py` 強制驗證 `stdin_stream.isatty()` 並於 POSIX `sys.stdin` 提示前執行 `termios.tcflush(..., TCIFLUSH)` 清空預灌佇列，同時不影響 GUI IDE 整合終端機人類開發者互動。
- **[P00:DR-04] `S1`/`S2`/`S3`/`S6` 儲存權限、並發鎖、非 UTF-8 隔離與測試純化**：`config.local://` 全路徑強制 `0o700`/`0o600` 與 Win32 DACL；`ScopedVfs.import_tree_dereferencing_symlinks` 限制深度 `32`、項目 `4096`、單檔 `64 MiB`、總量 `256 MiB` 並改採元資料暫存加 `(st_dev, st_ino, st_size, st_mtime_ns)` 二次核驗；修復 `FileLock` 孤立 inode、`PollingDirectoryWatcher` 回呼 `RLock`、`ReadonlyPolicy` 鎖外匹配、`MemoryTrackingGuard` 全域計數、POSIX 孤立代理與 `BrokenPipeError`，並徹底根除 `test_gate0.py` 與 `test_metadata_packaging.py` 假綠測試。

---

## 3. 開放議題與確認紀錄

- 全部架構邊界議題（`A1`、`A2`、`A3`）均已與開發者討論確認完畢，零未決開放議題。
