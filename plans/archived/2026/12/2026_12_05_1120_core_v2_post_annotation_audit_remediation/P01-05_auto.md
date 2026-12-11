# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 標註後盲審核心邊界修復、單調權限閘門與假綠測試純化  
> 建立日期：2026-12-05  
> 所屬主計畫：無（獨立標準軌計畫）  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | **遠端 `file://` 阻斷與詞法 UNC 邊界守門 (`S1`/`A2`)** | `ins_resolve_file_uri_to_host_path` 跨平台拒絕所有非迴路主機與 `file:////` UNC URI（拋 `CONFIG_INVALID`）；`ins_assert_lexical_unc_same_share` 於 `provider.py` 與 `update_checker.py` 執行任何系統呼叫前攔截非同源 `\\\\server\\share`（拋 `SECURITY_GATED`） | P0 | [P00:DR-01] |
| **FR-02** | **`config.local://` 私有權限、外部匯入配額與 `move` 正規化 (`S1`)** | `vfs/provider.py` 與 `vfs/scoped.py` 對 `config.local://` 寫入、建目與跨 Scheme 搬移強制 `0o700`/`0o600` 與 Win32 DACL；`import_tree_dereferencing_symlinks` 實作深度 `32`/項目 `4096`/單檔 `64 MiB`/總量 `256 MiB` 配額與零全樹 RAM 緩衝；`move` 支援同 Scheme `EXDEV` 回退與跨平台 `EISDIR`/`ENOTDIR`/`ENOTEMPTY`/空目錄覆蓋對齊 | P1 | [P00:DR-04] |
| **FR-03** | **跨行程鎖、監看器、唯讀策略、剖析器與啟動器並發加固 (`S2`)** | `FileLock` 正向 `acquire` 核對 `_fd_matches_lock_inode` 並支援 `downgrade_to_shared`；`PollingDirectoryWatcher` 改用 `RLock` 支援回呼內重入 `stop()`+`resync_paths()`；`ReadonlyPolicy` 於鎖外計算 `is_protected`；`MemoryTrackingGuard` 實作跨執行緒引用計數；`yscb.py` 對齊 `.xchg` 閘、POSIX inode 核對、`self-update` 四鎖、`0o600` 本地組態、`"logs"` 保留字與備份 `finally` 清理 | P1 | [P00:DR-04] |
| **FR-04** | **POSIX 非 UTF-8 隔離、`BrokenPipeError` 與訊號取消閉環 (`S3`)** | `walk_nonsymlink_dir_tree` 與 `is_contained_nonsymlink_path` 安全隔離孤立代理碼位；`surface_helpers` 採用 `surrogateescape` 雜湊；`profiler.redact_cli_args`、`parser`、`entrypoint` 與 `yscb.py` 確保孤立代理參數於 `--json` 穩定回傳退出碼 `2` 結構化錯誤；攔截完成後 `BrokenPipeError` 免污染飛航日誌；`SignalWakeupGuard` 涵蓋 `(SIGINT, SIGTERM)` 且 `factory.py` 阻斷已取消請求冷回退重跑 | P1 | [P00:DR-04] |
| **FR-05** | **`CallerMode` 防降級、`contribute.json` 門禁與假綠測試純化 (`A1`/`A3`/`S6`)** | `caller_mode.py`、`yscb.py`、`worker_pool.py` 與 `cli.md` 禁止 `is_agent_env` 切入 `CI_PIPELINE`；`approval.py` 強制 TTY 實體驗證與 POSIX `tcflush`；`aggregator.py` 與 `surface_helpers.py` 放行非 `readonly` 專案空間 `module.source://` 並由 `test_gate0.py` 實機驗證真實母倉 `contribute.json`；修復 `test_gate0.py` 獨立執行盲區與 `test_metadata_packaging.py` 15 組假綠測試（補齊正控制組） | P0 | [P00:DR-02], [P00:DR-03], [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 容器同時存在 `CI=true` 與活躍 Agent 標記（如 `ANTIGRAVITY_AGENT=1` 或 `CLAUDECODE=1`），且傳入 `YSCB_CALLER_MODE=ci` | 嚴守單調收緊原則維持 `CallerMode.AGENT` 與對應 AI 方言，絕不降級為 `CI_PIPELINE` |
| **EC-02** | POSIX 檔案系統目錄內存在非 UTF-8 檔名（孤立代理 `\udcff`）或命令列傳入孤立代理搭配 `--json` | 目錄掃描靜默隔離非 UTF-8 鄰居項不崩潰；CLI 與 `yscb.py` 攔截並輸出合法 UTF-8 JSON `codec_validation_failed`（退出碼 `2`） |
| **EC-03** | 下游管線（如 `head -n 1`）於任務成功完成後提早關閉 `stdout` 觸發 `BrokenPipeError` | 安全吞除輸出階段 `BrokenPipeError`，保留 `exit_code = 0` 與飛航日誌 `ok = True` 真實紀錄 |
| **EC-04** | 專案 `contribute.json` 嘗試在 `readonly` 空間掛載 `module.source://` 或於 `uri_schemes` 重綁定 `module.source` | `aggregator.py`、`surface_helpers.py` 與 `space/rules.py` 三層一致攔截並報錯，僅允許非 `readonly` 專案空間引用 `module.source://` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 純標準庫與架構邊界 | 100% Python 3.11+ 標準庫、零 `Any`、零 `# type: ignore`、零工單註解噪音，18 份 Active Living Specs 與公開門面 1:1 對齊 |
| **NFR-02** | 雙模零洩漏驗證 | 全 9 大測試套件於 `-B` 與 `-O -B` 雙模（共 `18/18` 輪）及獨立 `test_gate0.py` 100% 通過，且 `0 ResourceWarning` |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **[!NOTE]** `primitives.require_typed_tuple(..., str, ...)` 內部會對元素執行 `.encode("utf-8")` 並拋出原生 `UnicodeEncodeError`；因此 `parser.py` 與 `profiler.redact_cli_args` 必須在呼叫 `require_typed_tuple` 前先完成純 `str` 型別檢查與 UTF-8 驗證／洗滌，確保轉譯為 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

維持 Core 2.0 六域單向 DAG 不變：Domain 1 (`foundation`) 提供執行緒安全 `MemoryTrackingGuard` 與孤立代理洗滌；Domain 2 (`filesystem/{fs,vfs}`) 收斂無連結路徑隔離、`FileLock` inode 核對、`PollingDirectoryWatcher` 可重入鎖、`config.local://` 私有權限與外部匯入配額；Domain 3 (`metadata/contributes`) 對齊非 `readonly` 專案空間 `module.source://` 規則；Domain 4 (`packaging/installer`) 落實零系統呼叫詞法 UNC 與本機迴路 `file://` 邊界；Domain 5/6 (`execution/runtime`、`surface/{cli,bootstrap}` 與 `yscb.py`) 貫通 `CallerMode` 防降級、TTY 實體驗證、訊號取消與輸出流韌性。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/profiler.py` | Modify | `_TracemallocGuardState` 執行緒安全引用計數；`redact_cli_args` 與 `_scrub_inline_secrets` 前置洗滌孤立代理碼位 |
| `core_v2/source/core/core/filesystem/fs/atomic.py` | Modify | `_walk_nonsymlink_path`、`is_contained_nonsymlink_path` 與 `walk_nonsymlink_dir_tree` 隔離孤立代理碼位，內部清理保留完整刪除能力 |
| `core_v2/source/core/core/filesystem/fs/lock.py` | Modify | 正向 `acquire` 補齊 `_fd_matches_lock_inode` 重開孤立鎖檔、無空窗輪詢升級與 `downgrade_to_shared` |
| `core_v2/source/core/core/filesystem/fs/watcher.py` | Modify | `_callback_lock` 升級為 `RLock` 並補強停機世代防護 |
| `core_v2/source/core/core/filesystem/vfs/provider.py` | Modify | `config.local://` 強制 `0o700`/`0o600` 與 Win32 DACL；新增 `vfs_prepare_move_collision` 對齊跨平台搬移碰撞 |
| `core_v2/source/core/core/filesystem/vfs/readonly.py` | Modify | `authorized_write_tunnel` 將 `is_protected` 移出互斥鎖外並移除死分支 |
| `core_v2/source/core/core/filesystem/vfs/scoped.py` | Modify | 同 Scheme `move` 捕獲 `EXDEV` 回退、跨 Scheme 搬入 `config.local://` 保密權限、`import_tree_dereferencing_symlinks` 四維配額與雙階段指紋驗證 |
| `core_v2/source/core/core/metadata/contributes/aggregator.py` | Modify | 放行非 `readonly` 專案空間引用 `module.source://`，維持攔截 `readonly` 空間鎖定 |
| `core_v2/source/core/core/metadata/contributes/surface_helpers.py` | Modify | 同步放行非 `readonly` 專案空間 `module.source://`；目錄樹 JSON 雜湊採用 `surrogateescape` |
| `core_v2/source/core/core/packaging/installer/provider.py` | Modify | 新增 `ins_assert_lexical_unc_same_share`；`ins_resolve_file_uri_to_host_path` 跨平台拒絕遠端主機與四斜線 UNC URI |
| `core_v2/source/core/core/packaging/installer/update_checker.py` | Modify | 本地來源檢查前置呼叫 `ins_assert_lexical_unc_same_share` 並校準標註 |
| `core_v2/source/core/core/execution/runtime/worker_pool.py` | Modify | 對齊 `_WORKER_SUPPRESS_DIALECT_MODES`，防止 `YSCB_CALLER_MODE=ci` 壓制活躍 Agent 方言 |
| `core_v2/source/core/core/surface/cli/caller_mode.py` | Modify | 強制 `explicit_raw in ("ci", "ci_pipeline") and not is_agent_env` 單調收緊 |
| `core_v2/source/core/core/surface/cli/approval.py` | Modify | 新增 `_read_verified_tty_line` 驗證真實 TTY 與 POSIX `tcflush` 防預灌 |
| `core_v2/source/core/core/surface/cli/parser.py` | Modify | 新增 `_coerce_cli_argv_tokens` 將孤立代理轉譯為 `CODEC_VALIDATION_FAILED` |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | 攔截輸出流 `BrokenPipeError`、擴充 `(SIGINT, SIGTERM)` 取消守衛與前置／尾端 `KeyboardInterrupt` 保護 |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | `_LazyCliDispatcherProxy.invoke` 與 `try_fast_hot_invoke` 攔截已取消權杖直接回傳 `TASK_CANCELLED` |
| `core_v2/yscb.py` | Modify | 對齊 `A1`、`"logs"` 保留字、`0o600` 本地組態、`.xchg`+inode 四鎖、`self-update` 鎖、`backup_dir` `finally` 清理、孤立代理、`BrokenPipeError` 與 `KeyboardInterrupt` |
| `core_v2/sub_module_design/surface/cli.md` | Modify | 同步更新 §3.1 優先序 1 之 `not is_agent_env` 單調守門契約 |
| `core_v2/tests/test_{gate0,foundation_fs,vfs_storage_space,metadata_packaging,surface_cli_e2e}.py` | Modify | 修復獨立 `test_gate0.py` 盲區與真實 `contribute.json` 守門、修復 15 組假綠 Schema 測試並補齊全套回歸測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `test_gate0.py` 改以頂層靜態匯入全數測試模組並將 `verify_execution_live` 置於 `verify_gate0_ast_architecture` 定義之後匯入，同時消除獨立執行漏檢與主跑測器循環匯入。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core.packaging.installer.provider (內部輔助，公開 ins_resolve_file_uri_to_host_path 簽名維持不變)
def ins_assert_lexical_unc_same_share(raw_path: str, allowed_roots: Sequence[HostPath]) -> None: ...
def ins_resolve_file_uri_to_host_path(raw_uri: str) -> HostPath: ...

# core.filesystem.fs.lock (FileLock 內部狀態轉換擴充，公開 __all__ 不變)
class FileLock:
    def downgrade_to_shared(self) -> None: ...

# core.filesystem.vfs.provider (內部跨平台搬移碰撞對齊輔助)
def vfs_prepare_move_collision(raw_src: str, raw_dst: str, *, err_dst: str) -> None: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - 非迴路 `file://` authority 或 `file:////` UNC URI 拋出 `YscbError(ErrorCode.CONFIG_INVALID)`；跨共享裸 UNC 路徑與外部匯入超配額拋出 `YscbError(ErrorCode.SECURITY_GATED)`。
  - CLI 孤立代理碼位拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)`（CLI 映射退出碼 `2`）；非 TTY 呼叫 `evaluate_security_gate(caller_mode=HUMAN_TTY)` 拋出 `YscbError(ErrorCode.SECURITY_GATED)`（退出碼 `4`）。
- **階段決策紀錄**：[P03:DR-01] 全數公開門面簽名與 `sub_module_design/` 保持 100% 向下相容，零破壞性 API 變更。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 皆已於介面簽名與實作中完整對齊
- [x] **邊界防護**：EC-01 ~ EC-04 皆有具體錯誤攔截與降級策略
- [x] **依賴純淨**：100% 符合 NFR 指標約束
- **靈魂拷問與防護解法**：針對測試套件曾因 `_schema.json` 外層誤寫 `points` 而意外通過之陷阱，強制為 ReDoS、`propertyNames` 與 `prefixItems+uniqueItems` 每一類補上正向對照組（Positive Control `all(r.ok)`）並斷言具體錯誤訊息不含頂層鍵錯誤，根除假綠可能。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `docs/<Category>/README.md` | N/A | 嚴守 `./core_v2/` 潔淨室隔離，1.x `docs/` 維持零異動 |
| **專題手冊** | `core_v2/sub_module_design/surface/cli.md` | Modify | 同步更新 `CallerMode` 優先序 1 禁止 `is_agent_env` 切入 `CI_PIPELINE` |
| **設計決策** | `docs/<Category>/DESIGN_NOTES.md` | N/A | 反直覺邊界已透過 Why-Driven 註解與活規格同步固化 |
| **微觀註解** | 源碼檔案 Docstrings | Modify | 校準新增輔助函式四層契約與既有漂移 Docstrings，100% 通過 `Gate 0` |
| **發布日誌** | `CHANGELOG.md` | Modify | 於頂部記錄本計畫核心邊界修復與雙模 `18/18` 驗證摘要 |

- **決策定稿**：**[P04:DR-01]** 確認無遺漏跨層副作用，進入實作與全量雙模驗證。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：完成 `S1`/`A2`（`provider.py`、`update_checker.py`、`vfs/provider.py`、`vfs/scoped.py`）遠端 `file://`、詞法 UNC、`config.local://` 私有權限與外部匯入配額實作
- [x] **TASK-02**：完成 `S2`（`lock.py`、`watcher.py`、`readonly.py`、`profiler.py`、`yscb.py`）鎖 inode 核對、監看器 `RLock`、鎖外匹配與啟動器四鎖加固
- [x] **TASK-03**：完成 `S3` + `A1` + `A3`（`atomic.py`、`aggregator.py`、`surface_helpers.py`、`worker_pool.py`、`caller_mode.py`、`approval.py`、`parser.py`、`entrypoint.py`、`factory.py`、`cli.md`）非 UTF-8 隔離、防降級與專案空間對齊
- [x] **TASK-04**：完成 `S6` 假綠測試修復、真實 `contribute.json` 門禁與五大測試套件回歸測試建置，通過 `-B` 與 `-O -B` 雙模 `18/18` 驗證及冷眼盲審
- [x] **TASK-DOC**：同步更新 `core_v2/sub_module_design/surface/cli.md`、微觀 Docstrings、`CHANGELOG.md` 與 `P07_walkthrough.md`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| **TASK-03** | Minor | 全倉盤點 `YSCB_CALLER_MODE` 時發現 `execution/runtime/worker_pool.py` 亦會於 `"ci"` 壓制 Agent 方言，一併收斂為僅 `"non_tty"`/`"noninteractive"` 壓制以確保 Tier 1 冷 Worker 與 CLI 100% 一致 | 已納入修改並通過 `surface_cli_e2e` 雙模驗證 |
