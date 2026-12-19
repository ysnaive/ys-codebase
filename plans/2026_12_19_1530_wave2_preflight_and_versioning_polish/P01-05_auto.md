# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Wave 2 開工前置與零 CLI 膨脹外部版控收口  
> 建立日期：2026-12-19  
> 所屬主計畫：Core 2.0 Wave 1 -> Wave 2 銜接收口  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `AccessPolicy` `storage` 授權與核心保護 | 將 `storage` 納入 `vfs_access.extra_writable_schemes` 可授權白名單且維持一般模組可寫自身 `storage://@/`；`authorized_readonly_schemes` 排除 `storage`/`config`；非 `core` 模組即使獲授 `config` 或 `storage` 仍嚴禁寫入 `config://core/` 與 `storage://core/`。 | P0 | [P00:DR-01] |
| **FR-02** | `dev check` CWD 精準化與測試契約 | `dev/ast_rules.py` 僅於接收者屬 `os.path`/`posixpath`/`ntpath`/`from os import path`（`.abspath()`）或 `pathlib.{Path,PosixPath,WindowsPath}` 及其實例建構式（`.cwd()`）時觸發 `FORBIDDEN_IMPLICIT_CWD`；`dev.md` 明文化 `dev/testing/` 宿主橋接層；`dev/tests/test_runner.py:229` 移除靜默 `skipTest` 改顯式 `assertIsNotNone`。 | P0 | [P00:DR-02] |
| **FR-03** | 啟動器 `__version__` 方向比對 | `core_v2/yscb.py` 宣告 `__version__ = "2.0.0.0"` 與 `BOOTSTRAP_PROTOCOL_VERSION: Final[int] = 2`；`UpdateChecker` 透過靜態 AST/正則解析本地與遠端 `yscb.py` 之 `__version__`（嚴禁 `import yscb`），雙邊皆具合法版號時僅於 `remote > local` 回報 `yscb_host_drift=True`，缺版號時回退原 LF-SHA256 比對。 | P0 | [P00:DR-03] |
| **FR-04** | `UpdateChecker` DN-15 過濾與 `CRITICAL` 摘要 | `_evaluate_module_candidate` 鎖定同 Major 並以 `effective_core = max(installed_core, candidate_core)` 驗證 `dependencies["core"]` 相容性（`core@build` 免過濾）；`entrypoint.py` 一般更新維持 `[Update Available]` 格式，有 `CRITICAL` 時升格 `[CRITICAL UPDATE]` 並於次行限量列摘要（每模組至多 2 條）。 | P0 | [P00:DR-04] |
| **FR-05** | `list --remote` 預覽升級與 `releaser` 索引修補 | `dev/releaser.py` 於 `_apply_retention_window` 後再自 `index.json["versions"]` 剔除 `yanked: true` 並於 `releases[ver]` 寫入 UTC ISO-8601 `released_at`；`yscb list --remote` 過濾 `yanked`/`.build` 並降冪排序，呈現最新 5 版並直接附帶同 Major 可升候選（含 `urgency`）與跨主版提示。 | P0 | [P00:DR-04], [P00:DR-05] |
| **FR-06** | `status` 併入快照與漂移偵測、穩 `installed_at` 與 `300s` 租約 | `yscb status` 結構化回傳近期 `snapshots`（至多 3 筆）與 `module_drift`（比對 `yscb.config.json` vs `.modules/<mod>/manifest.json` 之缺目錄／多餘模組／版號不符）；`entrypoint.py`（排除 `--json`/`restore`/`init`）於偵測到漂移時於 `stderr` 輸出單行提示建議 `yscb restore`；無版號變動之 `restore` 比對 `host_cfg.installed_modules` 保留原 `installed_at`，且 `restore --force` 重物化 `core` 必標 `core_mutated=True`；Daemon `quiesce` 租約自 `150.0` 調至 `300.0`。 | P0 | [P00:DR-06] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 未獲授權模組嘗試寫入自身 `storage://@/` vs 他模組 `storage://other/` vs 獲授權模組寫 `storage://core/` 或 `config://core/` | 自身 `storage://@/` 允許；未授權寫 `storage://other/` 拋 `ACCESS_DENIED`；獲授 `storage`/`config` 寫 `storage://core/` 或 `config://core/` 一律拋 `ACCESS_DENIED`；嘗試授權 `config.local`/`storage.local`/`cache` 拋 `CONFIG_INVALID`/`ValueError`。 |
| **EC-02** | 合法領域物件呼叫 `ws.cwd()`、`uri.abspath()` vs 透過別名 `from os import path as p; p.abspath(...)`、`from pathlib import PosixPath as P; P(".").cwd()` | 領域物件零誤殺；所有 `os.path`/`posixpath`/`ntpath` 與 `pathlib` 類別／實例別名皆 100% 觸發 `FORBIDDEN_IMPLICIT_CWD`。 |
| **EC-03** | 遠端 `yscb.py` 版本較本地舊（`1.9.0.0 < 2.0.0.0`）或同版微調（`2.0.0.0 == 2.0.0.0`）vs 舊格式無 `__version__` 腳本 | 遠端 `<=` 本地回傳 `yscb_host_drift=False`（零誤報）；任一方缺合法 `__version__` 時安全回退 LF-SHA256 `!=` 比對。 |
| **EC-04** | 遠端出現跨 Major 版本（`3.0.0.0`）或需要更高版 `core` 之模組版本，或 `core` 同批可升至滿足依賴之版本、`core@build` 開發態 | 跨 Major 與不滿足 `effective_core` 之版本不進入 `UpdateChecker` 候選；`core` 同批可升時正常回報該模組候選；`core@build` 不封鎖下游模組檢查；`list --remote` 仍於 `major_available` 提示跨主版存在。 |
| **EC-05** | `dev release` / `dev index-patch` 標記 `yanked: true` 搭配 `retention` 滑動視窗 | `yanked` 版本仍參與滑動視窗淘汰（不永留孤兒 `.zip`），且最終輸出之 `index.json["versions"]` 不含任何 `yanked: true` 項目。 |
| **EC-06** | 隊友 `git pull` 後 `.modules/` 缺目錄、有多餘模組或版本落後於 `yscb.config.json`；或執行 `--json` / `restore` / `restore --force` | 探索層零 `stderr` 輸出；`--json`、`restore`、`init` 靜音漂移提示；`yscb status` 完整回傳 `module_drift` 與 `snapshots`；無版號變動之 `restore` 保留原 `installed_at`；`restore --force` 重物化 `core` 必觸發 Daemon 停機。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | CLI 與 SDK 表面零膨脹 | 新增 CLI 指令 = 0、新增群組 = 0、新增旗標 = 0；`core.surface.sdk` (53) 與 `sdk.advanced` (38) 匯出符號數零變動。 |
| **NFR-02** | 靜態門禁與相容性 | `verify_repo_meta.py`（含 Python 3.11 f-string 語法與 19 份活規格 1:1 對齊）、`dev check dev`（0 FAIL / 0 WARN）、`dev test dev --all-scopes` 與 `dev test core --all-scopes --no-check` 在 `-B` 與 `-O -B` 下 100% 全綠且 `0 ResourceWarning`。 |
| **NFR-03** | 1.x 主線零觸碰 | `ys_codebase/source/**`、`docs/**`、根 `yscb.py`、`AGENTS.md`、`.agents/**` 與 `.vscode/settings.json` 零異動。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `scoped.py` 切勿將 `storage` 放入 `_EXTRA_GRANTABLE_SCHEMES`（否則會截斷未授權模組寫自身 `storage://@/`）；`authorized_readonly_schemes` 不可盲目繼承 `storage`/`config`；`UpdateChecker` 嚴禁 `import yscb`；`releaser.py` 須於視窗裁剪後再濾 `yanked`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
M-01: config://core vfs_access -> resolve_vfs_access_policy -> AccessPolicy (storage 可授權; config.local/storage.local/cache 鎖死)
      -> ScopedVfs._check_single_uri_scheme_policy (阻非 core 寫 config://core/ & storage://core/)
M-02: dev/ast_rules.py -> 追蹤 os.path/posixpath/ntpath & pathlib 類/實例別名 -> 精準觸發 FORBIDDEN_IMPLICIT_CWD
B1/B2/B3/B4:
  yscb.py (__version__, BOOTSTRAP_PROTOCOL_VERSION) <-[AST 靜態讀取]- UpdateChecker (DN-15 同 Major + effective_core)
  dev/releaser.py -> retention 裁剪 -> versions 剔 yanked + releases 補 released_at
  system_module.py -> list --remote (降冪最新 5 + 升級/緊急度/跨主版預覽) & status (snapshots + module_drift)
  entrypoint.py -> [CRITICAL UPDATE] + 摘要 & 非 --json 漂移單行提示
  engine.py -> restore 比對 host_cfg 穩 installed_at & core_mutated 守門; quiesce 租約 300s
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/filesystem/vfs/scoped.py` | Modify | `storage` 移出 `_MODULE_ISOLATED_SCHEMES`（不進 `_EXTRA_GRANTABLE_SCHEMES`）；`storage` 寫入檢查補 `"storage" not in granted_schemes`；封鎖非 `core` 寫入 `config://core/` 與 `storage://core/`。 |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | `_GRANTABLE_VFS_SCHEMES` 新增 `"storage"`；計算 `authorized_readonly_schemes` 時排除 `"storage"` 與 `"config"`；同步錯誤修復提示。 |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 同步 `authorized_readonly_schemes` 排除 `"storage"` 與 `"config"`。 |
| `core_v2/source/core/core/surface/sdk/client.py` | Modify | 同步 `authorized_readonly_schemes` 排除 `"storage"` 與 `"config"`（確保 SDK 客戶端與執行期一致）。 |
| `core_v2/yscb.py` | Modify | 頂部宣告 `__version__ = "2.0.0.0"` 與 `BOOTSTRAP_PROTOCOL_VERSION: Final[int] = 2`。 |
| `core_v2/source/core/core/packaging/installer/update_checker.py` | Modify | 靜態解析本地／遠端 `yscb.py` 之 `__version__` 進行方向性比對（缺版號回退 LF-SHA256）；`_evaluate_module_candidate` 補回同 Major 鎖定與 `effective_core` 相容過濾。 |
| `core_v2/source/core/core/packaging/installer/engine.py` | Modify | `restore()` 比對 `host_cfg.installed_modules` 對無版號變動模組保留既有 `installed_at`。 |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | `list --remote` 過濾 `yanked`/`.build` 降冪呈現最新 5 版並附升級候選／緊急度／跨主版提示；`status` 併入 `snapshots`（至多 3 筆）與 `module_drift`；`restore --force` 重物化 `core` 必標 `core_mutated=True`；`quiesce` 租約自 `150.0` 調至 `300.0`。 |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | 更新提示對 `CRITICAL` 升格 `[CRITICAL UPDATE]` 並次行限量列摘要；非 `--json`/`restore`/`init` 時偵測 `yscb.config.json` vs `.modules/` 版號漂移輸出單行提示。 |
| `core_v2/source/dev/dev/ast_rules.py` | Modify | `FORBIDDEN_IMPLICIT_CWD` 完整追蹤 `os.path`/`posixpath`/`ntpath`/`from os import path` 與 `pathlib.{Path,PosixPath,WindowsPath}` 類與實例別名。 |
| `core_v2/source/dev/dev/releaser.py` | Modify | 於 `_apply_retention_window` 後再自 `index.json["versions"]` 剔除 `yanked: true`；於 `releases[ver]` 寫入 UTC ISO-8601 `released_at`。 |
| `core_v2/source/core/tests/test_vfs_storage_space.py` | Modify | 更新 `storage` 授權測試並補 `storage://@/`、`storage://core/`、`config://core/` 與分裂腦防護驗證。 |
| `core_v2/source/core/tests/test_metadata_packaging.py` | Modify | 對齊 DN-15 同 Major／`core` 相容、`yscb.py` `__version__` 方向比對與無變更 `restore` 保留 `installed_at` 測試。 |
| `core_v2/source/core/tests/_cli_e2e_suite.py` | Modify | 補 `CRITICAL` 摘要輸出、`list --remote` 降冪／升級預覽、`status` 快照與漂移提示驗證。 |
| `core_v2/source/core/core/metadata/config/matrix.py` | Modify | `ConfigStore.detect_installed_module_drift()` 唯讀比對 `yscb.config.json` 與 `.modules/<mod>/manifest.json` 漂移（缺目錄／多餘模組／版號不符），供 `status` 與 `entrypoint.py` 共用且零違反 `cli` DAG。 |
| `core_v2/source/dev/tests/{test_checker,test_release,test_runner}.py` | Modify | 補 CWD 別名正負測試、`releaser` 剔 `yanked`（含視窗淘汰）與 `released_at` 測試、`test_runner.py:229` 去靜默 `skipTest`。 |
| `core_v2/sub_module_design/{filesystem/vfs,metadata/config,packaging/installer,surface/composition_and_bootstrap,dev/dev}.md` | Modify | 同步 `AccessPolicy`、`ConfigStore.detect_installed_module_drift`、`UpdateChecker.evaluate_module_candidate`、`list/status` 契約、`dev/testing/` 宿主橋接層與 `released_at`/`yanked` 活規格。 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 維持零新增 CLI 指令／群組／旗標：更新預覽完全併入 `yscb list --remote`，快照清單與漂移偵測完全併入 `yscb status`，避免本已含 48 指令之內核表面膨脹。
- **[P02:DR-02]** `storage` 授權採「移除隔離限制、不進強制授權清單」設計：未授權模組維持可寫自身 `storage://@/`，獲授權模組可跨模組寫非 `core` 之 `storage://<mod>/`，同時無論授權與否一律鎖死 `config://core/` 與 `storage://core/`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core_v2/yscb.py (頂層公開常數)
__version__: Final[str] = "2.0.0.0"
BOOTSTRAP_PROTOCOL_VERSION: Final[int] = 2

# core_v2/source/core/core/packaging/installer/update_checker.py (UpdateChecker 公開靜態方法，不增 __all__)
class UpdateChecker:
    @staticmethod
    def evaluate_module_candidate(
        module_id: ModuleId,
        current_version: SemVer4,
        index: RemoteModuleIndex,
        *,
        effective_core_version: Optional[SemVer4] = None,
    ) -> Optional[UpdateCandidate]: ...

# core_v2/source/core/core/metadata/config/matrix.py (ConfigStore 公開方法，不增 __all__)
class ConfigStore:
    def detect_installed_module_drift(self) -> tuple[MutableJsonObject, ...]: ...

# core_v2/source/core/core/surface/bootstrap/system_module.py (既有 CLI 公開簽名 0 變更)
# core.list (--remote): 每筆模組項目新增可選欄位 update_candidate / update_urgency / major_available
# core.status: 回傳字典新增 snapshots (至多 3 筆) 與 module_drift (清單)
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - 非 `core` 模組寫入 `config://core/` 或 `storage://core/` 必拋 `YscbError(ErrorCode.ACCESS_DENIED)`；
  - `vfs_access.extra_writable_schemes` 嘗試授權 `config.local`/`storage.local`/`cache` 必拋 `YscbError(ErrorCode.CONFIG_INVALID)`；
  - `UpdateChecker` 靜態解析損毀腳本時不拋未捕捉例外，安全回退 LF-SHA256 比對。
- **階段決策紀錄**：`[P03:DR-01]` 維持 `core.surface.sdk` (53) / `sdk.advanced` (38) 與所有套件 `__all__` 零增減；跨套件共用能力分別掛載於既有公開類別方法 `UpdateChecker.evaluate_module_candidate` 與 `ConfigStore.detect_installed_module_drift`，並 1:1 同步更新 `installer.md` 與 `config.md` 活規格簽名區塊。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 皆已於架構與介面簽名完整對齊，並逐條對應 `[P00:DR-01]` ~ `[P00:DR-06]`。
- [x] **邊界防護**：EC-01 ~ EC-06 皆有明確防禦路徑，涵蓋兩輪盲審檢出之全部 6 組破口。
- [x] **依賴純淨**：100% 維持 6 大功能域 DAG、Python 3.11+ 純標準庫、0 `Any`、0 跨模組新增依賴與 NFR-01~03 約束。
- **靈魂拷問與防護解法**：
  1. `config://core/` 守門會否誤擋 `core` 自身或測試？→ `_check_single_uri_scheme_policy` 僅對非 `core`（`cfg.is_kernel=False`）呼叫，`core` 自身經 `KernelVfs` 完全不受阻。
  2. `UpdateChecker` 面對未寫 `__version__` 之舊版或簡化 mock 腳本？→ 靜態 AST 解析回傳 `None` 時自動回退原 LF-SHA256 比對，既有測試無痛相容。
  3. 漂移提示會否污染 `--json` 或 `yscb restore` 輸出？→ 漂移偵測純函式無副作用，僅由 `status` 結構化回傳與 `entrypoint.py` 於非 `--json`、非 `restore`/`init`/`self-update` 指令輸出至 `stderr`。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格 (Core VFS)** | `core_v2/sub_module_design/filesystem/vfs.md` | Modify | 更新 `storage` 可授權規則與 `config://core/`、`storage://core/` 保護說明 |
| **活規格 (Config)** | `core_v2/sub_module_design/metadata/config.md` | Modify | 同步 `ConfigStore.detect_installed_module_drift` 公開方法簽名 |
| **活規格 (Installer)** | `core_v2/sub_module_design/packaging/installer.md` | Modify | 同步 `UpdateChecker.evaluate_module_candidate` 公開靜態方法簽名、版本方向比對與 DN-15 過濾說明 |
| **活規格 (Bootstrap)** | `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | Modify | 更新 `list [--remote]` 升級預覽與 `status` 併入 `snapshots`/`module_drift` 說明 |
| **活規格 (Dev 2.0)** | `core_v2/sub_module_design/dev/dev.md` | Modify | 明文化 `dev/testing/` 宿主橋接層契約與 `released_at` / `yanked` 索引規則 |
| **微觀註解** | 受影響 `.py` 源碼檔 Docstrings | Modify | 依 `CodeQualityStandards.md` 同步更新不變量註解，零工單編號噪音 |
| **發布日誌** | `CHANGELOG.md`（於 Phase 7 結案時更新） | Modify | 記錄本次 Wave 2 開工前置與零膨脹版控收口摘要 |

- **決策定稿**：**[P04:DR-01]** 經兩輪獨立盲審驗證與零膨脹收斂，規格正式定稿進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `FR-01`（`scoped.py`、`services.py`、`factory.py`、`client.py`：`storage` 授權白名單、`authorized_readonly_schemes` 過濾、`config://core/` 與 `storage://core/` 守門）
- [x] **TASK-02**：實作 `FR-02` 與 `FR-05` Dev 側（`dev/ast_rules.py` CWD 別名精準追蹤、`dev/releaser.py` 視窗後濾 `yanked` 與寫入 `released_at`）
- [x] **TASK-03**：實作 `FR-03` 與 `FR-04`（`core_v2/yscb.py` 版號常數、`update_checker.py` 靜態 `__version__` 方向比對與 DN-15 過濾、`entrypoint.py` `CRITICAL` 摘要呈現）
- [x] **TASK-04**：實作 `FR-05` Core 側與 `FR-06`（`config/matrix.py` `detect_installed_module_drift`；`system_module.py` `list --remote` 降冪／升級預覽、`status` 快照與漂移、`restore --force` `core_mutated`、`quiesce 300s`；`engine.py` 穩定 `installed_at`；`entrypoint.py` 漂移提示）
- [x] **TASK-05**：同步更新 `vfs.md`、`config.md`、`installer.md`、`composition_and_bootstrap.md`、`dev.md` 活規格並補齊 Core & Dev 雙邊單元／邊界／E2E 測試，跑通 `verify_repo_meta.py`、`dev check dev`、`dev test dev --all-scopes` 與 `dev test core --all-scopes --no-check`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
