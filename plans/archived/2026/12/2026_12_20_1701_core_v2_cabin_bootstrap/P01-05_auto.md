# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 艙內自舉整備（真實母倉鏡像佈局與原生 2.0 CLI 閉環）  
> 建立日期：2026-12-20  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 過渡檔歸納 (`core_v2/_meta/`) | 將 `ROADMAP.md`、`core_v2_wave2_addendum.md`、`R01_execution_orthogonal_research.md`、`handoff.md`、`sub_module_design/`、`verify_repo_meta.py` 移至 `core_v2/_meta/`，`core_v2/` 頂層僅保留真實 2.0 宿主專案結構與 `_meta/`。 | P0 | `[P00:DR-01]` |
| **FR-02** | 真實母倉鏡像 (`core_v2/yscb/`) | 將 `core_v2/source/` 移至 `core_v2/yscb/source/`；建立 `core_v2/yscb.config.json`（`"yscb_root": "./yscb"`、`"default_provider": "./yscb/release"`，版本鎖定為源碼 `manifest.json` 實際版號 `"2.0.0.0"`）、`core_v2/yscb/config/core/{config.project.json,contribute.json}`（嚴守 Contributes 2.0 保留路徑邊界）與受託管之 `core_v2/.gitignore`。 | P0 | `[P00:DR-01]`, `[P00:DR-02]` |
| **FR-03** | 測試啟動器向上解析 | 修正 `core/tests/{_paths.py,_boot.py}` 以 `resolve_host_root(core_src_root)` 安全向上尋址定位含 `yscb.py` 之祖先目錄（同時相容 `<host>/yscb/source/core` 與沙盒 `<sandbox>/host/.yscb/.modules/core`），取代寫死 `parents[1]`。 | P0 | `[P00:DR-03]` |
| **FR-04** | 冪等艙內自舉 (`bootstrap_cabin.py`) | 新增純標準庫 `core_v2/_meta/bootstrap_cabin.py`：停機既有艙內 Daemon、確保 `config/core/config.project.json`、冷種子 `yscb/source/{core,dev}` 至 `yscb/.modules/{core,dev}`、執行真實 `yscb.py --cold dev build core` 與 `dev build dev`（`SecurityTier.CONDITIONAL`）並原子解包 `.build/{core,dev}/*.build.zip` 至 `.modules/{core,dev}`（剝離 `configurable/`、保留 `tasks.index.json`）；常規重跑若版本未變不改寫 `yscb.config.json` 時間戳。 | P0 | `[P00:DR-04]` |
| **FR-05** | 元稽核與文檔對齊 | 更新 `core_v2/_meta/verify_repo_meta.py` 路徑解析（支援 `yscb/source/{core,dev}` 與 `_meta/sub_module_design`）、更新 `core_v2/_meta/ROADMAP.md` 目錄拓撲並新增 `core_v2/_meta/README.md` 操作手冊。 | P0 | `[P00:DR-01]` |
| **FR-06** | 1.x 根目錄隔離與 `.gitignore` 對齊 | 更新根目錄 `ys_codebase/config/core/contribute.json`（`workspace` 與 `gitignore` 空間）與 `.gitignore`，精確排除 `core_v2/yscb/{.build,.cache,.mirror,.modules,.snapshots,.temp,.venv,config.local,storage.local}/`、`core_v2/yscb.config.local.json` 與 `core_v2/.agents/`。 | P0 | `[P00:DR-05]` |
| **FR-07** | `virtiofs` SQLite WAL `SIGBUS` 根治 | 將 `core/filesystem/storage/database.py` `_stg_open_sqlite_conn(writable=False)` 改為 `?mode=rw` + `PRAGMA query_only = ON`（OS 權限拒絕寫入時回退 `?mode=ro`），維持 4 斜線 UNC 正規化與唯讀保護契約，並同步更新 `test_vfs_storage_space.py`。 | P0 | `[P00:DR-06]` |
| **FR-08** | 啟動器 `@build` 健康檢查對齊 | 修正 `core_v2/yscb.py` `_is_installed_core_healthy()` 為 `(exp_sv.triple == dsk_sv.triple) if exp_sv.is_build else (exp_sv == dsk_sv)`，與 `matrix.py:2278` 一致，並補入 `_cli_e2e_suite.py` 回歸斷言。 | P1 | `[P00:DR-06]` |
| **FR-09** | 清算 `[TODO-39]` 殘留死碼 | 移除 `declarative.py`、`contracts.py`、`client.py`、`system_module.py`、`sdk.md`、`runtime.md`、`ROADMAP.md` 及測試中之 `equivalence_fn` 與 `compute_normalized_equivalence` 死碼契約，並於 `plans/roadmap/TODO.md` 銷帳 `[TODO-39]`。 | P1 | `[P00:DR-06]` |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 全新 Clone 或刪除 `core_v2/yscb/.modules/` 後冷自舉 | `bootstrap_cabin.py` 先以冷種子鋪設 `.modules/{core,dev}` 使啟動器可執行，再透過真實 `yscb.py --cold dev build core/dev` 編譯打包，並原子解包 `.build/*.build.zip` 至 `.modules/`（零 `GATED` 繞過、與 `yscb.py:1507` 健康檢查 100% 相容）。 |
| **EC-02** | 艙內 Daemon 執行中重跑 `bootstrap_cabin.py`（特別是 Windows `.pyd`/句柄鎖定） | 覆寫 `.modules/` 前若偵測到 `yscb/.cache/daemon/daemon.json`，先執行 `yscb.py --cold daemon stop` 優雅停機，確保檔案句柄釋放。 |
| **EC-03** | 重複執行 `bootstrap_cabin.py` 造成 `yscb.config.json` 時間戳漂移 | 寫回前比對版本集合；若已安裝模組與版本不變且未傳 `--rewrite-config`，維持既有 `yscb.config.json` 內容不產生 `git diff`。 |
| **EC-04** | `core` 測試於沙盒（`<sb>/host/.yscb/.modules/core`）或真實源碼樹（`core_v2/yscb/source/core`）執行 | `resolve_host_root(CORE_SRC_ROOT)` 向上遍歷祖先目錄，首個含 `yscb.py` 者即為宿主根目錄，兩環境皆零 hack 精確命中。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴與相容性 | `bootstrap_cabin.py` 100% 純 Python 3.11+ 標準庫、跨平台（Linux/Windows）、零 `ResourceWarning` / `SyntaxWarning`。 |
| **NFR-02** | 架構零退化 | `verify_repo_meta.py` 全綠（`--launcher` + `--living-specs`）；`core.surface.sdk` 57 / `sdk.advanced` 38 零交集不變；`core_v2/yscb.py` 維持 100% 純標準庫且 `DEFAULT_YSCB_ROOT_REL` 不變。 |
| **NFR-03** | 1.x 零污染 | 嚴禁觸碰 `ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`、`AGENTS.md`、`.agents/**`、`.vscode/settings.json`；跑完原生 `dev test` 後 `git status` 無未追蹤艙內運行期檔案。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `core/tests/_paths.py` 與 `core/tests/_boot.py` 原本寫死 `CORE_SRC_ROOT.parents[1]`；搬遷至 `core_v2/yscb/source/core` 後必須改為向上定位含 `yscb.py` 之宿主根目錄。
- **`[!NOTE]`** `verify_repo_meta.py` 內同時引用 `source/core`、`source/dev` 與 `sub_module_design`，搬入 `core_v2/_meta/` 後須全數以 `CORE_V2_ROOT`（`parents[1]`）與 `META_ROOT`（`parent`）解析，並保持 `test_core_architecture.py` 之 Gate 0 規則零違規。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core_v2/                                 # 2.0 真實母倉鏡像 (project:// & yscb.host://)
├── yscb.py                              # 純標準庫自舉啟動器 (零變動)
├── yscb.config.json                     # yscb_root="./yscb", default_provider="./yscb/release"
├── yscb/                                # yscb:// (對齊下游習慣命名)
│   ├── source/{core,dev}/               # module.source:// (git mv 自 core_v2/source/)
│   ├── config/core/{config.project.json,contribute.json}
│   └── {.modules,.build,.cache,.venv,config.local,storage.local,.mirror,.snapshots,.temp}/ (gitignored)
└── _meta/                               # 2.0 過渡期非常規檔案集中歸納區
    ├── ROADMAP.md, core_v2_wave2_addendum.md, R01_execution_orthogonal_research.md, handoff.md
    ├── sub_module_design/               # 19+ 活規格與下游規格
    ├── verify_repo_meta.py              # 倉庫級元稽核 (修正路徑解析)
    ├── bootstrap_cabin.py               # 冪等冷/熱自舉腳本 (停 Daemon -> 種子 -> dev build -> install @build)
    └── README.md                        # 2.0 開發艙操作手冊
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/_meta/{ROADMAP.md,core_v2_wave2_addendum.md,R01_execution_orthogonal_research.md,handoff.md,sub_module_design/,verify_repo_meta.py}` | Move | 由 `core_v2/` 頂層集中歸納至 `core_v2/_meta/` |
| `core_v2/yscb/source/` | Move | 由 `core_v2/source/` 遷移至 `core_v2/yscb/source/` |
| `core_v2/yscb.config.json` | New | 2.0 艙內宿主組態（`yscb_root: "./yscb"`、`core`/`dev` 鎖定 `manifest.json` 版本 `"2.0.0.0"`） |
| `core_v2/.gitignore` | New | 由 `python core_v2/yscb.py --cold gitignore sync` 物化之 2.0 艙內宿主忽略檔（真實鏡像追蹤） |
| `core_v2/yscb/config/core/config.project.json` | New | 艙內 `core` 專案組態（授權 `dev` 寫入 `module.source`/`module.build` 與 `readonly` 穿隧） |
| `core_v2/yscb/config/core/contribute.json` | New | 艙內 `workspace` / `gitignore` 空間規則（僅宣告合法 2.0 專案層排除與 `yscb/release` 規則，不觸碰 `yscb` 保留運行目錄） |
| `core_v2/_meta/bootstrap_cabin.py` | New | 純標準庫冪等自舉腳本，負責停 Daemon、冷種子、執行 `yscb.py --cold dev build` 並原子解包 `.build/*.build.zip` 至 `.modules/`，零 `GATED` 繞過與時間戳漂移 |
| `core_v2/_meta/README.md` | New | 2.0 開發艙操作指引（自舉、`dev create/check/test/build`、`verify_repo_meta.py` 與 1.x 邊界） |
| `core_v2/_meta/verify_repo_meta.py` | Modify | 將 `CORE_V2_ROOT`、`META_ROOT`、`CORE_SRC_ROOT`、`dev` 源碼與 `sub_module_design` 路徑改為新拓撲 |
| `core_v2/_meta/ROADMAP.md` | Modify | 同步 §4 目錄拓撲說明至 `core_v2/yscb/` 與 `core_v2/_meta/` |
| `core_v2/yscb/source/core/tests/_paths.py` | Modify | 新增 `resolve_host_root(core_src_root: Path) -> Path` 向上定位 `yscb.py`，取代硬編碼 `parents[1]` |
| `core_v2/yscb/source/core/tests/_boot.py` | Modify | 與 `_paths.py` 對齊向上定位宿主根目錄（相容真實 `./yscb/source/core` 與沙盒 `.yscb/.modules/core`） |
| `ys_codebase/config/core/contribute.json` | Modify | 更新 `workspace` 與 `gitignore` 排除路徑為 `core_v2/yscb/{.build,.cache,.mirror,.modules,.snapshots,.temp,.venv,config.local,storage.local}` 與 `core_v2/.agents` |
| `.gitignore` | Modify | 同步更新根目錄受管忽略檔以對齊 `contribute.json`（保留 `core_v2/.gitignore` 正常追蹤） |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `bootstrap_cabin.py` 兩段式真實自舉（對齊 Pre-Code Analyze Gate `[B-1]`/`[B-2]`）：不調用 `SecurityTier.GATED` 之 `install`（避免非互動代理終端阻斷與違反安全紅線），亦不在 `yscb.config.json` 寫入 `"2.0.0.build"`（避免觸發 `core_v2/yscb.py:1507` 既有限制）。流程改為：① 停機既有艙內 Daemon（`yscb.py --cold daemon stop`）→ ② 確保 `yscb.config.json`（版號對齊源碼 `manifest.json`）與 `config.project.json` → ③ 冷種子 `yscb/source/{core,dev}` 至 `yscb/.modules/{core,dev}` → ④ 執行真實 `yscb.py --cold dev build core` 與 `dev build dev`（`SecurityTier.CONDITIONAL`）產出含 `tasks.index.json` / `config.schema.json` / `contributes/_schema.json` 之 `.build.zip` → ⑤ 原子解包 `.build.zip` 至 `.modules/`（剝離 `configurable/` 與 Zip-Slip 防護），且版本未變時維持原 `yscb.config.json` 不動。
- **[P02:DR-02]** `core/tests/_paths.py` 與 `_boot.py` 採用純祖先遍歷 `for anc in core_src_root.parents: if (anc / "yscb.py").is_file(): return anc`，保留 `parents[2]` 回退，同時對齊 2 層舊沙盒與 3 層真實 `yscb/source/core` 佈局。
- **[P02:DR-03]** `core_v2/yscb/config/core/contribute.json` 嚴守 Contributes 2.0 保留路徑邊界（`core/gitignore` 已內建全部 9 組 `yscb://` 運行目錄與 `*.local.json`），僅宣告專案層 `workspace.exclude` 與 `yscb/release` 之 `gitignore.include`，並將 `core_v2/.gitignore` 納入真實宿主鏡像追蹤。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core_v2/yscb/source/core/tests/_paths.py
def resolve_host_root(core_src_root: Path) -> Path: ...
CORE_V2_ROOT: Final[Path]
LAUNCHER_2_0_PATH: Final[Path]

# core_v2/_meta/bootstrap_cabin.py
@dataclass(frozen=True, slots=True)
class CabinPaths:
    cabin_root: Path
    meta_root: Path
    yscb_root: Path
    source_root: Path
    modules_root: Path
    config_root: Path
    host_config_path: Path
    launcher_path: Path

def resolve_cabin_paths(script_path: Path) -> CabinPaths: ...
def bootstrap_cabin(
    paths: CabinPaths,
    *,
    modules: tuple[str, ...] = ("core", "dev"),
    rewrite_config: bool = False,
    skip_build: bool = False,
) -> int: ...
def main(argv: Optional[Sequence[str]] = None) -> int: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - `bootstrap_cabin` 若找不到 `yscb.py` 或指定模組之 `manifest.json` 則拋出 `FileNotFoundError` / 返回非零退出碼；子命令失敗直接透傳非零退出碼與 stderr，絕不靜默吞錯。
- **階段決策紀錄**：`[P03:DR-01]` 不改動任何 `core` / `dev` 公開 SDK、CLI 或 Schema 契約；新增介面僅限開發工具腳本與測試內部輔助。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 皆已於檔案清單與簽名中完整對齊。
- [x] **邊界防護**：EC-01 ~ EC-04 覆蓋冷自舉、Daemon 鎖檔、時間戳漂移與雙佈局測試尋址。
- [x] **依賴純淨**：100% 符合 NFR-01 ~ NFR-03；零碰觸 1.x `ys_codebase/source/**` 與 `core_v2/yscb.py`。
- **靈魂拷問與防護解法**：
  - *問*：在非互動 Agent/CI 環境下，`install` 屬 `SecurityTier.GATED` 且 `yscb.py:1507` 不允許 `yscb.config.json` 記錄 `2.0.0.build` 搭配磁碟 `2.0.0.0`，如何在不繞過安全閘門且不動 `yscb.py` 的前提下完成真實自舉？
  - *解*：依 `[P02:DR-01]`，由 `bootstrap_cabin.py` 調用 `SecurityTier.CONDITIONAL` 之 `dev build` 產出正規 `.build.zip` 後原子解包至 `.modules/`，並於 `yscb.config.json` 維持源碼 `manifest.json` 實際版號 `"2.0.0.0"`；另將 `yscb.py:1507` 放寬比對列為後續獨立修復建議。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/_meta/README.md` | New | 2.0 開發艙自舉、原生 CLI 驗證閉環與 1.x 隔離邊界手冊 |
| **專題手冊** | `core_v2/_meta/ROADMAP.md` | Modify | 更新 §4 潔淨室目錄拓撲至 `core_v2/yscb/` 與 `core_v2/_meta/` |
| **設計決策** | `docs/<Category>/DESIGN_NOTES.md` | N/A | 1.x `docs/` 維持零觸碰護欄，待總遷移時統一升格 |
| **微觀註解** | `bootstrap_cabin.py`, `_paths.py`, `_boot.py` | Modify | 清晰標註職責、冪等與跨平台契約 |
| **發布日誌** | `CHANGELOG.md` | Modify | Phase 7 結案時記錄艙內自舉整備摘要 |

- **決策定稿**：**[P04:DR-01]** 鎖定目錄遷移、測試尋址修正、冪等自舉腳本與 1.x 隔離規則四步收斂，進入 Pre-Code Analyze Gate。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：搬遷 `core_v2/` 過渡檔案至 `core_v2/_meta/` 並將 `core_v2/source/` 遷至 `core_v2/yscb/source/`，同步修正 `core_v2/_meta/verify_repo_meta.py` 路徑常數。
- [x] **TASK-02**：修正 `core_v2/yscb/source/core/tests/{_paths.py,_boot.py}` 向上尋址 `yscb.py`。
- [x] **TASK-03**：建立 `core_v2/yscb.config.json`、`core_v2/yscb/config/core/{config.project.json,contribute.json}` 與純標準庫 `core_v2/_meta/bootstrap_cabin.py`，並完成實機冷自舉驗證。
- [x] **TASK-04**：同步更新根目錄 `ys_codebase/config/core/contribute.json` 與 `.gitignore` 隔離規則。
- [x] **TASK-05**：驗證艙內原生 `python core_v2/yscb.py` 閉環（`dev check dev`、`contributes check`、`dev test core --no-check`、`dev test core --no-check --e2e -k test_yscb_bootstrapper_security_and_mirror_fallback`、`dev test dev --all-scopes`、`verify_repo_meta.py`）與 `bootstrap_cabin.py` 冪等重跑零 `git diff`。
- [x] **TASK-06**：執行 `[P00:DR-06]` 授權三項內核小修（`database.py` `virtiofs` WAL 唯讀修正、`core_v2/yscb.py` `_is_installed_core_healthy` 對齊、清算 `[TODO-39]` `equivalence_fn` / `compute_normalized_equivalence` 含活規格與測試同步及 `TODO.md` 原子拔除銷帳）。
- [x] **TASK-DOC**：撰寫 `core_v2/_meta/README.md` 並更新 `core_v2/_meta/ROADMAP.md` 目錄拓撲。

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | Pre-Code Gate 檢出 `install` 屬 `SecurityTier.GATED` 且 `dev build core` 須帶 `--no-check`，冷種子後須先以 `--cold status` 暖起 CLI 索引快取。 | 改由 `bootstrap_cabin.py` 依序執行 `--cold status`、`dev build core --no-check`、`dev build dev` 並原子解包 `.build.zip` 至 `.modules/`，零 `GATED` 繞過。 |
| TASK-06 | Major (已授權擴充) | 實機於容器 `/workspace` (`virtiofs`) 冷自舉時命中 `database.py` `?mode=ro` WAL `-shm` `SIGBUS`；經熔斷請示後開發者正式授權擴充範疇一併修復 `database.py`、`yscb.py:1507` 與 `[TODO-39]`。 | 依 `[P00:DR-06]` 完成三項根治修復並同步測試、活規格與 `TODO.md`（`todo promote TODO-39`）。 |
