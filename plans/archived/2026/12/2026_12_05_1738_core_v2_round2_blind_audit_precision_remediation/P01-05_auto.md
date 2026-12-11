# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 第二輪盲審實證缺陷精準修復、契約對齊與假綠測試純化  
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
| **FR-01** | **單層區段萬用字元線性化與未錨定 `re.search` 靜態攔截** | `compile_posix_glob_matcher` 單段匹配最壞時間收斂為 $O(\|P\| \cdot \|S\|)$（`*a*a*a*a*a*a*a*a*b` 對 60 字元字串 `< 5 ms`），保留 `[z-a]` 拋 `ValueError`；`has_regex_redos_risk(pat, unanchored_search=True)` 於 `matrix.py` 與 `validator.py` 靜態攔截未以非多行 `^`/`\A` 錨定之無界量詞正則，同時放行錨定正則與無量詞字面正則 | P0 | [P00:DR-03] |
| **FR-02** | **JSON `HostPath` 詞法 UNC 守門、SQLite UNC 唯讀 URI 與檔案監看／快照一致性** | `ConfigStore` 與 `ContributesAggregator`/`validator.py` 在建構 `HostPath` 前攔截本機跳轉外部 UNC 與跨 Share UNC（零 `realpath` 外連）；`ModuleDatabase` 唯讀 URI 將雙斜線 `file://<server>/...` 正規化為四斜線 `file:////<server>/...?mode=ro`；`PollingDirectoryWatcher` 檢出 Windows 純大小寫更名且 `SpaceScanner._patch_paths_locked` 寫入正名 `actual_abs`；`SnapshotVault.restore_snapshot` 移除舊 `yscb.config.json` 失敗時拋錯並完整回滾 `config/` 與 `storage/` | P1 | [P00:DR-04] |
| **FR-03** | **單模組 `venv_group=None -> mod_<id>` 對齊與 `remove()` 共置環境物化** | `env.md`、`packaging/env/spec.py` 與 `surface/sdk/client.py` 對 `venv_group is None` 無條件生成 `group = f"mod_{manifest.id.value}"` 消除與顯式共享群組混併；`OfflinePackageEngine.remove` 交易內對存活 Tier 1 模組呼叫 `_ensure_tier1_envs(offline=True)` 確保縮減後共置 `.venv` 就緒 | P1 | [P00:DR-02] |
| **FR-04** | **Tier 0 脫鉤閘門／TLS 保護與內核 `_reload_lock` 鎖外載入** | `StepHostRunner._run_tier0_bounded` 綁定 `Tier0HostExitCoordinator`、冷會話 `retain=True`（脫鉤推入 `scoped_stack` 等待）與三層呼叫上下文 TLS；`WorkspaceKernel._resolve_tier0_disk_output_type` 釋放 `_reload_lock` 後再執行外部 Tier 0 模組載入與任務提取 | P1 | [P00:DR-04] |
| **FR-05** | **真實子行程管道關閉緩衝排空、母倉 `.gitignore` 方案 `1A`、`init` 鎖內閘門與假綠測試純化** | CLI 與 `yscb.py` 攔截 `BrokenPipeError` 與 `OSError(EPIPE / Windows EINVAL)` 並以 `os.dup2(devnull, fd)` 排空標準流緩衝，確保真實子行程退出碼為 `0` 且 `stderr` 無雜訊；`gitignore.py` 允許 `"project"` 宿主對 `yscb_root/release/**` 發出正向忽略規則且 `test_gate0.py` 實證物化結果；`yscb.py:_handle_init` 於排他鎖內重驗審批閘門與雙根加鎖；補齊 `_stat_disk_schema_sig` `st_ino` 與 `test_runtime_daemon.py`、`test_metadata_packaging.py` 真實斷言 | P1 | [P00:DR-01], [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 外部 `contribute.json` 傳入 `*a*a*a*a*a*a*a*a*b` 匹配 80 字元檔名，或傳入 `[z-a]` 反向區間／未閉合 `[` | 多星號單段以線性狀態推進於毫秒內回傳 `False`；`[z-a]` 拋出 `ValueError`；未閉合 `[` 視為字面 `'['` 字元匹配 |
| **EC-02** | Schema `pattern` 傳入 `"(?m)^[a-z]+@"` 或 `"^a\|b+c"`（部分分支未在字串起點錨定） | `_RxAnalyzer` 於 `unanchored_search=True` 識別 `(?m)^` 非字串起點錨點及第二分支未錨定，靜態判定 `True` 並拒絕載入 |
| **EC-03** | 企業 NAS 工作區（`yscb_root = \\nas01\team\repo\.yscb`）組態含同 Share 路徑 vs. 指向 `\\198.51.100.99\evil\p` | 同 Share `\\nas01\team\...` 合法放行且 `ModuleDatabase` 唯讀快照以 `file:////nas01/team/...?mode=ro` 正常開啟；跨 Share 或本機工作區傳入外部 UNC 於零系統呼叫階段即攔截報錯 |
| **EC-04** | 模組 `id="mod_ast", venv_group=None`、`id="ast", venv_group=None` 與 `id="bar", venv_group="ast"` 三者並存 | 分別映射為 `"mod_mod_ast"`、`"mod_ast"` 與 `"ast"` 三個完全隔離之環境群組，零依賴污染、零執行期連坐錯亂 |
| **EC-05** | 真實子行程輸出 `< 8 KiB` 時下游提早關閉讀取端管道（POSIX `EPIPE` 或 Windows `EINVAL`） | 導向 `os.devnull` 並清空 `BufferedWriter` 緩衝，`Py_FinalizeEx` 不再二次拋錯，子行程穩定回傳 `returncode == 0` 且 `stderr == b""` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 潔淨室與門面契約 | 100% Python 標準庫零第三方依賴；`core.surface.sdk` 與 `core.surface.sdk.advanced` 公開門面簽名零破壞；18 份活規格與實作 AST 100% 同步通過 `test_gate0.py` |
| **NFR-02** | 雙模資源衛生與防過度設計 | 全套 9 大測試套件於 `-B` 與 `-O -B` 雙模式共 18 趟執行 `100% Pass` 且 `0 ResourceWarning`；嚴禁引入工單代號註解或 `OR-01~03` 過度細化變更 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **[!NOTE]**：
  1. `test_gate0.py` 強制跨套件僅能經由公開門面 `__init__.py` 匯入符號且會核對 `sub_module_design` 活規格簽名；新增 `has_regex_redos_risk` 選配參數 `unanchored_search: bool = False` 必須同步更新 `sub_module_design/metadata/config.md`，而詞法 UNC 輔助函式若跨層共用須對齊公開門面與活規格或置於各套件內部純詞法輔助。
  2. 真實標準串流 `os.dup2(devnull_fd, fileno)` 僅可對具備合法整數 `fileno()` 且指向真實系統管道之串流執行，對測試注入之純記憶體 `StringIO` / 替身串流須優雅捕獲 `(AttributeError, io.UnsupportedOperation, OSError)` 保持相容。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

1. **L0 `foundation` 單段萬用字元線性機與同源 UNC 詞法原語**：將 `_compile_single_glob_segment_regex` 替換為單段權杖編譯器 `_compile_single_glob_segment_matcher(seg_pat: str) -> Callable[[str], bool]`，以單趟權杖序列與線性回退指標取代回溯正則；並集中單一零 I/O 同源 UNC 檢查邏輯供組態與擴充點驗證器調用。
2. **L1 `filesystem` 跨平台儲存／監看／Gitignore 邊界收斂**：`database.py` 正規化四斜線 UNC SQLite URI；`watcher.py` 與 `scanner.py` 補齊 Windows 大小寫感知；`gitignore.py` 區分 `"project"` 正向 `release` 忽略與第三方模組控制面封鎖。
3. **L2 `metadata` 靜態未錨定正則守門、快照嚴格回滾與 Schema `st_ino` 快取指紋**：`_RxAnalyzer` 追蹤分支起點錨定性（排除 `(?m)^`）；`matrix.py`、`validator.py` 與 `aggregator.py` 攔截越界 UNC `HostPath` 並補齊 `_stat_disk_schema_sig` 三元組 `(mtime_ns, size, ino)`；`snapshot.py` 嚴格刪檔觸發回滾。
4. **L3 `packaging`、L4 `execution`、L5 `surface` 與啟動器 `yscb.py` 閉環**：統一 `mod_<id>` 預設環境群組與 `remove()` 環境物化；補齊 `_run_tier0_bounded` 退出協調與 `_resolve_tier0_disk_output_type` 鎖外載入；統一管道關閉 `os.dup2(devnull)` 與 `_handle_init` 鎖內雙重驗證。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | 將單段 Glob 改為線性權杖匹配器根除多星號 ReDoS（`P0-01`） |
| `core_v2/source/core/core/filesystem/fs/watcher.py` | Modify | 偵測 Windows 純大小寫更名並同步更新 `resync_paths` 鍵名（`P1-03`） |
| `core_v2/source/core/core/filesystem/space/scanner.py` | Modify | `_patch_paths_locked` 寫入正名 `actual_abs` 防止覆寫污染（`P2-05`） |
| `core_v2/source/core/core/filesystem/space/gitignore.py` | Modify | 依方案 `1A` 允許 `"project"` 宿主正向忽略 `yscb_root/release/**`（`P1-10`） |
| `core_v2/source/core/core/filesystem/storage/database.py` | Modify | Windows UNC 唯讀 SQLite URI 轉為四斜線空 Authority 格式（`P1-05`） |
| `core_v2/source/core/core/metadata/config/matrix.py` | Modify | `has_regex_redos_risk` 支援 `unanchored_search: bool = False`（`P1-02`）與 `HostPath` 詞法 UNC 同源檢查（`P1-01`） |
| `core_v2/source/core/core/metadata/config/snapshot.py` | Modify | `restore_snapshot` 對舊宿主組態執行嚴格無連結刪檔，失敗觸發完整回滾（`P1-04`） |
| `core_v2/source/core/core/metadata/contributes/validator.py` | Modify | 啟用 `unanchored_search=True`（`P1-02`）並支援 `HostPath` 詞法 UNC 同源校驗（`P1-01`） |
| `core_v2/source/core/core/metadata/contributes/provenance.py` | Modify | 正規化捐贈來源路徑比較以維持跨平台 `ProvenanceGraph` 一致性 |
| `core_v2/source/core/core/metadata/contributes/aggregator.py` | Modify | 傳遞工作區根執行 `HostPath` 詞法 UNC 檢查（`P1-01`），並以 `(-1,-1,-1)` 缺檔哨兵與 `st_ino` 三元組加固 `_stat_disk_schema_sig`（`P2-02`） |
| `core_v2/source/core/core/packaging/env/spec.py` | Modify | `venv_group is None` 無條件映射為 `f"mod_{manifest.id.value}"`（`P1-07` / `A2`） |
| `core_v2/source/core/core/packaging/installer/engine.py` | Modify | `remove()` 提交前物化存活 Tier 1 模組之縮減版共置環境（`P1-06`） |
| `core_v2/source/core/core/execution/runtime/step_host.py` | Modify | `_run_tier0_bounded` 整合 `Tier0HostExitCoordinator`、冷會話 `retain` 與呼叫 TLS（`P1-08`） |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | `_resolve_tier0_disk_output_type` 改於 `_reload_lock` 鎖外載入外部模組（`P1-12`） |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | 攔截 `BrokenPipeError`/`EPIPE`/Windows `EINVAL` 並以 `os.dup2(devnull)` 排空緩衝（`P1-09`） |
| `core_v2/source/core/core/surface/sdk/client.py` | Modify | 對齊 `venv_group is None -> f"mod_{mf.id.value}"` 預期環境解析（`P1-07` / `A2`） |
| `core_v2/yscb.py` | Modify | 補齊管道關閉 `os.dup2(devnull)`（`P1-09`）與 `_handle_init` 鎖內覆寫審批複驗及雙根加鎖（`P1-11`） |
| `core_v2/sub_module_design/metadata/config.md` | Modify | 同步 `has_regex_redos_risk` 新增選配 `unanchored_search: bool = False` 簽名 |
| `core_v2/sub_module_design/packaging/env.md` | Modify | 同步修訂 §1 與 §2.1 預設單模組 `group` 為 `mod_<id>` 規格說明 |
| `core_v2/tests/test_gate0.py` | Modify | 實機驗證母倉 `contribute.json` 經 `GitignoreMaterializer` 渲染出 3 條 `ys_codebase/release/*` 規則 |
| `core_v2/tests/test_foundation_fs.py` | Modify | 新增單段多星號 Glob 線性時間與 Windows `PollingDirectoryWatcher` 純大小寫更名回歸測試 |
| `core_v2/tests/test_vfs_storage_space.py` | Modify | 新增 Windows UNC SQLite 唯讀 URI、`SpaceScanner` 修補路徑正名與方案 `1A` `project/gitignore` 測試 |
| `core_v2/tests/test_metadata_packaging.py` | Modify | 新增未錨定 `re.search` 攔截、JSON `HostPath` 詞法 UNC 攔截、`SnapshotVault` 刪檔失敗回滾、`mod_<id>` 隔離、`remove()` 共置環境物化與 `_schema.json` 同 tick `st_ino` 斷言 |
| `core_v2/tests/test_surface_sdk.py` | Modify | 同步對齊預設單模組 `mod_<id>` 環境群組期望斷言 |
| `core_v2/tests/test_runtime_daemon.py` | Modify | 修正 `.cache/daemon/core_sig_cache.json` 假綠測試路徑並新增 `_run_tier0_bounded` 脫鉤閘門／TLS 測試 |
| `core_v2/tests/test_surface_cli_e2e.py` | Modify | 更新 `mod_defgrp` 夾具，新增真實跨行程關閉管道 `rc == 0`、`_handle_init` 鎖內審批競態與 `_resolve_tier0_disk_output_type` 無死鎖測試 |
| `CHANGELOG.md` | Modify | 登記本輪精準修復與契約收斂摘要 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] 單段萬用字元線性匹配不經 `re` 回溯引擎**：單段權杖分派為字面文字、`?`、預編譯單字元類別與 `*`，以經典雙指標單次回退星號錨點（`star_idx` / `match_idx`）執行，時間複雜度嚴格上限為 $O(|P| \cdot |S|)$ 且空間 $O(1)$。
- **[P02:DR-02] `_RxAnalyzer` 起點錨定傳播代數**：於 `_RxNode` 增加內部布林屬性 `anchored_start: bool = False`（僅非 `multiline` 之 `^` 與任意旗標下之 `\A` 為 `True`，序列以前導純零寬項串聯首個錨點傳播，分支聯集取 `all(...)`），僅在 `unanchored_search=True` 之頂層非錨定分支注入初始 `active_tail_var = _RX_ALL_SYMS`（針對無界量詞）。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core.metadata.config (同步更新 sub_module_design/metadata/config.md)
def has_regex_redos_risk(pattern: str, *, unanchored_search: bool = False) -> bool: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - `compile_posix_glob_matcher(pattern)`：反向字元範圍（如 `[z-a]`）或空字串仍拋 `ValueError`；合法多星號單段永不超時。
  - `ConfigStore` / `ContributesAggregator`：不可信 JSON 含外部／跨 Share UNC `HostPath` 或未錨定無界量詞 `pattern` 時，分別拋出 `YscbError(ErrorCode.CONFIG_INVALID)` 或記入嚴格驗證失敗 `ValidationIssue`。
  - `SnapshotVault.restore_snapshot`：移除當前宿主 `yscb.config.json` 遭遇 `PermissionError` 時，逆序還原 `config/` 與 `storage/` 後拋出 `YscbError(ErrorCode.CONFIG_INVALID)`。
- **階段決策紀錄**：[P03:DR-01] 僅於 `has_regex_redos_risk` 新增預設 `False` 之關鍵字選配參數 `unanchored_search`，其餘所有公開類別與函式簽名維持 100% 不變。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- **需求對齊**：FR-01 ~ FR-05 與 [P00:DR-01] ~ [P00:DR-04] 100% 一一映射，且明確排除 `OR-01~03` 與 `S4/S5`。
- **邊界防護**：EC-01 ~ EC-05 涵蓋 `(?m)^` 多行陷阱、企業合法同源 NAS 工作區、`id="mod_*"` 單射性與真實 OS 管道終止沖刷。
- **依賴純淨**：100% 標準庫實現，零外部套件、零局部函式內匯入違規。
- **靈魂拷問與防護解法**：
  - *問：在 `_safe_write_cli_stream` 執行 `os.dup2(devnull_fd, stream.fileno())` 若遇測試傳入 `io.StringIO` 或自訂無 `fileno()` 替身會不會拋錯？*
    答：先透過 `fileno_fn = getattr(stream, "fileno", None)` 並在 `try ... except (OSError, io.UnsupportedOperation, AttributeError, ValueError):` 保護下僅對真實檔案描述子執行 `dup2` 與安全關閉 `devnull_fd`，記憶體替身與真實子行程雙向無損。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/sub_module_design/packaging/env.md` | Modify | 更新 §1 與 §2.1 預設 `venv_group=None` 映射為 `mod_<id>` 規範 |
| **專題手冊** | `core_v2/sub_module_design/metadata/config.md` | Modify | 同步 `has_regex_redos_risk` 新增 `unanchored_search: bool = False` 簽名 |
| **設計決策** | `docs/_project/STANDARDS.md` | N/A | 既有規範無變更 |
| **微觀註解** | 16 個受影響 `.py` 源碼檔案 Docstrings 與 `# Why:` | Modify | 維持 100% 符號覆蓋率、繁中無歧義四層契約且零工單代號 |
| **發布日誌** | `CHANGELOG.md` | Modify | 記錄 Core 2.0 第二輪盲審精準邊界修復與契約對齊摘要 |

- **決策定稿**：**[P04:DR-01]** 通過動刀前 `Pre-Code Analyze Gate`，進入 Phase 05 分批實作與雙模驗證。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 L0 `foundation/primitives.py` 單段萬用字元線性匹配器與 L1 `filesystem/{watcher,scanner,gitignore,database}.py` 跨平台與方案 `1A` 邊界修復
- [x] **TASK-02**：實作 L2 `metadata/{matrix,snapshot,validator,aggregator}.py`（及 `config.md`）之方案 `3A` 未錨定正則靜態攔截、`HostPath` 詞法 UNC 守門、嚴格刪檔回滾與 `_schema.json` `st_ino` 快取指紋
- [x] **TASK-03**：實作 L3 `packaging/{spec,engine}.py`（及 `env.md`）、L4 `execution/runtime/step_host.py`、L5 `surface/{factory,entrypoint,client}.py` 與 `yscb.py` 之 `mod_<id>` 對齊、`remove()` 物化、脫鉤閘門、鎖外載入、管道 `dup2(devnull)` 與 `_handle_init` 鎖內複驗
- [x] **TASK-04**：更新與擴充 6 支自動化測試套件（消除 2 項假綠測試並補齊全部新邊界回歸測試），通過雙模 18 趟全量驗證與冷眼盲審
- [x] **TASK-DOC**：同步更新 `CHANGELOG.md`、微觀四層繁中註解並產出 `P07_walkthrough.md` 通過 `PlanVerifier`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :---: | :---: | :--- | :--- |
| - | - | 無偏差 | - |
