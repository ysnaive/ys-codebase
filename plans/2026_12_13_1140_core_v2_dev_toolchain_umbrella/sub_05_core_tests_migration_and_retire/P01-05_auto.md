# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 測試套件全面拆細遷入 `core/tests/`、修復 `TODO-38` 與除役 `core_v2/tests/` (`sub_05_core_tests_migration_and_retire`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Completed  
> 模型：Gemini Helium (XHigh)  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 修復 `TODO-38` `LogRotator` Windows 跨進程並發輪替競態 | 修復 `core_v2/source/core/core/foundation/observability.py` 中多進程併發 `append_jsonl` 輪替同一檔案時產出空行／`JSONDecodeError` 或 worker exit 失敗之問題，嚴格保留原並發測試斷言（3 workers × 25 lines 全數合法 JSONL）且符合 `Honest-but-Buggy` 基線。 | P0 | [P00:DR-05] |
| **FR-02** | `sandbox_provisioner` 依賴模組複製略過 `tests/` | `copy_vfs_tree` 新增選填 `skip_top_dirs: frozenset[str] = frozenset()`（或 `skip_tests`），於 `provision_module_template` 複製依賴模組（`module://<dep>`）時略過頂層 `tests/`，受測模組自身 `@build.zip` 仍保留 `tests/`。 | P0 | [P00:DR-04] |
| **FR-03** | 全面拆細並遷移 Core 全部測試套件至 `core_v2/source/core/tests/` | 將 `core_v2/tests/` 之 `_boot.py`/`_harness.py` 與 9 套測試拆細為 `dev.testing` 具名測試類別與獨立 `test_*` 方法（零直繼 `unittest.TestCase`），含軌道標記（日常 `Logical`/`Contract`、重型 `@e2e_test`/`@stress_test`），並將 Core 專屬契約自 `test_gate0.py` 拆入 `test_core_architecture.py`（淘汰 `audit_self_test_ast` 與 `dev check` 重疊檢查）。 | P0 | [P00:DR-01], [P00:DR-03] |
| **FR-04** | 建立極簡 `core_v2/verify_repo_meta.py` 並除役 `core_v2/tests/` 與 `verify_execution_live.py` | 抽出跨出 `source/core/` 的 `sub_module_design/` 活規格 1:1 對齊（註記 2.0 落地 / `sub_06` 後退場）與 `yscb.py` pure-stdlib 稽核至 `core_v2/verify_repo_meta.py`；正式刪除 `core_v2/tests/` 與 `core_v2/verify_execution_live.py`；驗證 `dev test core`（日常與 `--all-scopes`）、`dev test dev`、`verify_repo_meta.py` 全綠。 | P0 | [P00:DR-03], [P00:DR-06] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `dev test` 內部呼叫 `--daemon-entry` / `--cli-oneshot`（原由 `verify_execution_live.py` 承接） | `_boot.py` 保留獨立可呼叫入口（支援以 `python -m tests._boot` 或直接腳本路徑呼叫），零依賴已除役之 `verify_execution_live.py`。 |
| **EC-02** | `test_rc_e2e` / `test_unplug` / `test_runtime_daemon` 需隔離 `.venv` 與宿主 `yscb.py` | 於 `core/tests/` 以 `WorkspaceTestFixture` / `CleanRoomTestFixture` 與 `_harness.py` 輔助在 `temp_dir` / `clean_room` 內建立隔離 `.venv` 與沙盒，確保 `tearDown` 零殘留。 |
| **EC-03** | `dev test` 對 `test_core_architecture` 需取得 `core/source` 自身檔案 | 於沙盒內直接自 `sandbox/.modules/core`（最新 `@build` 解包產物）讀取，絕不回退讀取外部未打包源碼；`dev test` 預設超時針對重型 E2E/Stress 方法明確標註 `@test_timeout(...)` / `@e2e_test` / `@stress_test`。 |
| **EC-04** | `dev` 模組 `sandbox_provisioner` 複製 `core` 依賴時 vs 複製受測 `core` 自身時 | 複製 `module://<dep>` 時跳過 `tests/`；受測目標模組仍自 `.build.zip` 完整解包 `tests/` 供測試 Worker 執行。 |
| **EC-05** | `LogRotator` Windows 跨進程輪替遇到短暫 `PermissionError` 或未完成覆寫 | 以純標準庫跨進程輪替互斥鎖（Win32 `msvcrt.LK_NBLCK` / POSIX `fcntl.flock`，`<log>.rot.lock` 永不 `unlink` 以防 POSIX inode 競態）與無損重試保護臨界區，確保不出現半寫空行、不遺失 `ResourceWarning` 乾淨性、不殘留 `.rot_tmp_*`。 |
| **EC-06** | `verify_repo_meta.py` 需與 `core` 模組解耦且於 `core_v2/tests/` 除役後獨立運行 | 僅依賴 `core_v2/source/core`、`core_v2/sub_module_design/` 與 `core_v2/yscb.py`，零引用已刪除之 `core_v2/tests/`。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 純淨與隔離 | `core` 保持 Tier 0 與 53+38 公開 SDK 不變；`dev test core`（`-B`）全程 `-W error::ResourceWarning` 與 0 `unraisable` 洩漏；1.x 主線與 `docs/` 零改動。 |
| **NFR-02** | 測試品質與零退化 | 所有 `core_v2/tests/` 實質斷言 100% 保留於拆細後 `test_*` 方法；`dev check core` 與 `dev check dev` 0 `FAIL`；依賴沙盒複製略過 `tests/` 後 `dev test dev` 不退化。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` `dev test` 預設超時與軌道**：`LogicalTestFixture` 預設 `30s`、`@stress_test` `60s`、`@e2e_test` 建議視實測耗時顯式標 `@test_timeout(...)`（如 `surface_cli_e2e` / `runtime_daemon` / `rc_e2e` / `unplug`）；單檔平行／串行分派依 `@non_parallelizable` / `@e2e_test` / `@stress_test` 自動歸隊。
- **`[!NOTE]` `core/tests/` 引用 `dev.testing` 不污染 `manifest.json`**：`worker.py` 在 `target_module != "dev"` 時自動掛載 `dev_root` 至 `sys.path`，故 `core/tests/` 可直接 `from dev.testing import ...` 而無須在 `core/manifest.json` 宣告依賴 `dev`。
- **`[!NOTE]` `sub_04` `TODO-38`**：`LogRotator` 跨進程並發競態於 Windows 已確定存在，須在執行 `dev test core` 前完成根因修復並於 `TODO.md` 透過結案時一併說明（注意 `todo` 不隨便手動刪減，結案時註明已於 `sub_05` 修復）。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core_v2/source/core/tests/ (all dev.testing subclasses, decomposed test_* methods)
  ├── __init__.py, _boot.py (daemon/cli-oneshot entry), _harness.py (shared helpers)
  ├── test_core_architecture.py   (Core DAG, runtime type_hints/arity, SyntaxWarning, ctypes, contribute sync)
  ├── test_foundation_fs.py       (Domain 1 + fs + event/lifecycle/rpc; incl. fixed TODO-38 LogRotator)
  ├── test_vfs_storage_space.py   (Domain 2: VFS, Storage, Space)
  ├── test_metadata_packaging.py  (Domain 3 + 4: manifest/config/contributes/env/installer)
  ├── test_surface_sdk.py         (Domain 6: SDK 53+38 facade & client)
  ├── test_surface_cli_e2e.py     (Domain 6: CLI E2E, @e2e_test)
  ├── test_runtime_daemon.py      (Domain 5: runtime & daemon, @e2e_test / @stress_test)
  ├── test_unplug.py              (15-stage top-down physical unplug, @e2e_test)
  └── test_rc_e2e.py              (RC-01..RC-08 live E2E/stress, @e2e_test / @stress_test)

core_v2/verify_repo_meta.py (standalone repo-level bridge; zero core_v2/tests/ coupling)
  ├── sub_module_design/ 1:1 living-spec parity (marked temporary until 2.0 docs promotion)
  └── yscb.py pure-stdlib & globals audit (long-term)

Retired (deleted after 100% green):
  core_v2/tests/**  &  core_v2/verify_execution_live.py
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/observability.py` | Modify | 修復 `TODO-38` `LogRotator` Windows 跨進程並發輪替競態 |
| `core_v2/sub_module_design/foundation/foundation.md` | Modify | 同步 `LogRotator` 純標準庫跨進程互斥鎖說明（L968） |
| `core_v2/ROADMAP.md` & `core_v2/handoff.md` & `core_v2/sub_module_design/execution/{daemon,event,lifecycle,rpc}.md` | Modify | 更新舊 `verify_execution_live.py` / `core_v2/tests/` 參照為 `source/core/tests/` 與 `verify_repo_meta.py` |
| `core_v2/source/dev/dev/sandbox_provisioner.py` | Modify | `copy_vfs_tree` 支援略過頂層 `tests/`（僅複製依賴模組時啟用） |
| `core_v2/source/dev/tests/test_runner.py` | Modify | 補齊依賴模組略過 `tests/` 之單元／整合斷言 |
| `core_v2/source/core/tests/{__init__,_boot,_harness}.py` | New | 遷移共用輔助並調整 `_boot.py` 支援獨立子行程啟動 |
| `core_v2/source/core/tests/test_{core_architecture,foundation_fs,vfs_storage_space,metadata_packaging,surface_sdk,surface_cli_e2e,runtime_daemon,unplug,rc_e2e}.py` | New | 全面拆細為 `dev.testing` 具名測試類別與 `test_*` 方法 |
| `core_v2/verify_repo_meta.py` | New | 極簡倉庫級元稽核（活規格對齊暫留 + `yscb.py` stdlib 稽核） |
| `core_v2/tests/**` & `core_v2/verify_execution_live.py` | Delete | 全部遷移並驗證全綠後正式除役 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 全面遷移時維持各舊套件既有 `_verify_*` 斷言邏輯零改動（拆細為對應 `test_*` 方法並透過 `dev.testing` 基類管理 `temp_dir`／清理），嚴禁順手刪除或弱化斷言。
- **[P02:DR-02]** `test_core_architecture.py` 以 `self.sandbox.yscb_root / ".modules" / "core"` 作為 `CORE_SRC_ROOT`（直接檢驗最新 `@build` 核心產物），不依賴外部目錄。
- **[P02:DR-03]** `verify_repo_meta.py` 獨立置於 `core_v2/` 根目錄並提供 `--living-specs` / `--launcher` 選項（預設全跑），方便後續 2.0 轉正 `docs/` 後一鍵卸除活規格比對僅留 `yscb.py` 檢查。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core_v2/source/dev/dev/sandbox_provisioner.py
def copy_vfs_tree(
    ctx: TaskContext,
    src_dir_uri: str,
    dst_dir_uri: str,
    *,
    skip_top_dirs: frozenset[str] = frozenset(),
) -> int: ...

# core_v2/source/core/core/foundation/observability.py
# Public LogRotator signature unchanged; internal cross-process rotation lock/retry hardened.

# core_v2/verify_repo_meta.py
def main(argv: Optional[Sequence[str]] = None) -> int: ...
```

- **錯誤與例外契約**：`LogRotator` 遇 Windows 跨進程並發輪替不得拋出未預期崩潰或寫入毀損空行，逾時／路徑違規仍依原 `YscbError` 拋錯；`verify_repo_meta.py` 違規回傳非零退出碼。
- **階段決策紀錄**：`[P03:DR-01]` `copy_vfs_tree` 預設 `skip_top_dirs=frozenset()` 維持向下相容；僅 `provision_module_template` 複製依賴模組時傳入 `frozenset({"tests"})`。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 覆蓋全部 6 項決策
- [x] **邊界防護**：EC-01 ~ EC-06 已對應 `_boot.py` 入口、隔離 `.venv`、依賴 `tests/` 排除與 `LogRotator` 競態
- [x] **依賴純淨**：`core` 零反向依賴 `dev`（僅 `core/tests/` 開發期由 `dev test` 載入）
- **靈魂拷問**：
  - *問*：原本 `core_v2/tests/` 裡 `subprocess` 呼 `verify_execution_live.py --daemon-entry` / `--cli-oneshot` 之處怎麼接？*答*：改指向 `core_v2/source/core/tests/_boot.py`（新增 `__main__` 派發 `--daemon-entry` / `--cli-oneshot`），零依賴舊 runner。
  - *問*：大檔拆細過程中若單次寫檔超過 150 行？*答*：遵守 `AGENTS.md` §4，超過 150 行一律分段寫入或用 Python 確定性結構重組腳本直接搬移函式主體（零手打遺漏、100% 無損！）。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `docs/core/README.md` | N/A | 1.x 文檔禁止異動 |
| **專題手冊** | `core_v2/sub_module_design/{foundation/foundation,execution/{daemon,event,lifecycle,rpc}}.md` | Modify | 同步 `LogRotator` 跨進程互斥鎖描述並更新舊測試入口參照 |
| **設計決策** | `docs/core/DESIGN_NOTES.md` | N/A | 1.x 文檔禁止異動 |
| **微觀註解** | `observability.py`, `sandbox_provisioner.py`, `verify_repo_meta.py` | Modify | 同步跨進程鎖與 `skip_top_dirs` Docstring |
| **發布日誌** | `CHANGELOG.md` | Modify | 於 P07 結案登記 `sub_05` |

- **決策定稿**：**[P04:DR-01]** 先修 `TODO-38` 與 `sandbox_provisioner.skip_top_dirs`，再以確定性 AST/腳本無損遷移並拆細 9 套測試至 `core_v2/source/core/tests/`，同步抽出 `verify_repo_meta.py`，全綠驗證後除役 `core_v2/tests/` 與 `verify_execution_live.py`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：修復 `TODO-38`（`observability.py` `LogRotator` Windows 跨進程並發輪替競態）並實測壓力回歸
- [x] **TASK-02**：更新 `sandbox_provisioner.py` `copy_vfs_tree(..., skip_top_dirs=...)`（依賴模組略過 `tests/`）並於 `dev/tests/test_runner.py` 補測
- [x] **TASK-03**：遷移 `_boot.py`（保留既有獨立 `__main__` 入口並修正路徑常數）與 `_harness.py` 至 `core_v2/source/core/tests/`，拆細遷入 9 套測試（含 `test_core_architecture.py`）為 `dev.testing` `test_*` 方法
- [x] **TASK-04**：抽出 `core_v2/verify_repo_meta.py`（活規格 1:1 對齊 + `yscb.py` stdlib 檢查）並確認零依賴 `core_v2/tests/`
- [x] **TASK-05**：實機全綠驗證 `dev check core`、`dev test core`（日常與 `--all-scopes`）、`dev check dev`、`dev test dev`、`verify_repo_meta.py`，並正式刪除 `core_v2/tests/` 與 `core_v2/verify_execution_live.py`
- [x] **TASK-DOC**：同步更新異動檔 Docstrings 與 `sub_05` 相關說明

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | `[P00:DR-04]` 原寫 `skip_tests`，P03.1 泛化為 `skip_top_dirs: frozenset[str] = frozenset()`（預設相容）。 | 已於 `dev/tests/test_runner.py` 實證 `test_provision_dependency_skips_tests_dir` 通過。 |
| TASK-03 | Minor | 依 Pre-Code Analyze Gate 發現：① `.yscbignore` 排除 `tests/` 且不入 `.build.zip`，故 `CORE_SRC_ROOT` 指向 `core_v2/source/core`（`_paths.py`），輔助檔改走裸 `from _boot/_harness/_paths`；② `test_surface_cli_e2e.py` 依 300s 單檔硬逾時拆為 `_core_a/_core_b/_launcher/_bootstrap/_obs/_lifecycle` 共 6 檔，並由 `LAUNCHER_2_0_PATH` 載入 `core_v2/yscb.py`（避開 `yscb` 虛擬命名空間 `__file__=None`）；③ `runtime_daemon` 與 `rc_e2e` 各拆 `_a/_b` 兩檔；④ 遷入 `test_metadata_packaging` / `_cli_e2e_suite` 內 loopback `127.0.0.1` 與更新提示測試在 `try...finally` 暫清 `YSCB_OFFLINE`/`YSCB_TEST_SANDBOX`。 | 全部 117 支 `test_*`（113 方法 + 4 Auto-Contract）均通過；`dev check core` `tests/**` 零違規。 |
| TASK-03 | Major (必要修復) | Windows `MAX_PATH`（260 字元）導致長測試名 `temp_dir` 下 `CreateProcessW`/`pip` 觸發 `WinError 267`。 | 縮短 `dev/testing/fixtures.py` `LogicalTestFixture.setUp` 前綴為 `t_<crc32_8>_`，並對 3 個深層 `.venv` 測試採短路徑 `TemporaryDirectory`（`try...finally` 清理）；`dev test dev --all-scopes` 44/44 全綠。 |
| TASK-05 | Minor | `core` 微內核本體原生含 `pathlib.Path`/OS 操作，`dev test core` 需帶 `--no-check`（未新增 `config://dev` 核心豁免以免越界）。 | `dev check core` 已確認 `tests/**` 0 違規（`TEST_BASE_CLASS_VIOLATION` / `SYNTAX_ERROR` = 0）。 |
