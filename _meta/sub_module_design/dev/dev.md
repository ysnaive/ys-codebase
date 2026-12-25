# 子模組架構設計規格：`dev 2.0`（模組開發工具鏈、靜態憲法守門、二層隔離測試與純淨發布管線）

> **所屬功能域**：`獨立開發工具鏈模組 (core_v2/yscb/source/dev/)`  
> **模組類型**：`Tier 0`（100% Python 3.11+ 標準庫，零第三方依賴，零 `git` 子行程耦合）  
> **依賴上限（Allowed Imports）**：`core.surface.sdk`、`core.surface.sdk.advanced`（純下游統一邊界，零內部 `core.*` 豁免）  
> **狀態**：`Active Living Spec — Implementation-Aligned SSOT`

---

## 1. 模組定位與架構原則

`dev 2.0` 為運行於 `Core 2.0` 微內核之首個官方 Tier 0 工具鏈模組，負責模組全生命週期治理（腳手架、靜態憲法檢查、契約編譯建置、二層隔離沙盒測試、宣告式變更集、唯讀 `manifest.json` 穿隧編輯與純淨發布）。核心原則：

1. **統一無特例哲學**：所有靜態規則預設 `FAIL`，嚴禁於引擎硬編碼任何模組名豁免；所有例外集中透過 `config://dev`（`DevConfig`）宣告。
2. **開發期版號凍結與唯讀防誤觸**：透過 `contributes/core.json` 貢獻 `module.release://`（指向 `yscb://release`，支援專案覆寫）與 `dev/readonly` 空間（鎖定 `module.release://**` 與 `module.source://*/manifest.json`）；移除手動 `dev bump-*`，改由 `dev change add` 增量寫入獨立碎片檔，由 `dev release` 發布期確定性單次折疊；`manifest.json` 日常非版號修改走 `dev manifest` 穿隧，緊急手動解鎖復用 Core 內建 `yscb file-lock`。
3. **零下游發布管線假設與事件解耦**：`dev release` 只專注將純淨發布包與雙軌 `index.json` 寫入 `module.release://` 並依依賴 DAG 順序發射 `DEV_MODULE_RELEASED_EVENT`；退役 `dev release-git`，`git_tree_sha` / Clean Worktree / 遠端上傳（GCS / Cloudflare R2 / Git 分支）全數留給下游事件訂閱者（如未來 `git-support`）。
4. **純契約公開 SDK（`yscb.dev.sdk`）**：`core_v2/yscb/source/dev/sdk.py` 為全數公開 DTO、強型別組態、`TaskRef` 與 `DEV_MODULE_RELEASED_EVENT` 之唯一真理來源（SSOT），僅依賴標準庫與 `core.surface.sdk`，由 `dev/models.py` 反向重匯出。

---

## 2. 擴充貢獻與強型別組態契約

### 2.1 `contributes/core.json`
- **`uri_schemes.module.release`**：宣告 `target_uri = "yscb://release"`（由 Core 物化為獨立可寫目錄掛載，`dev` 為原生 `provider_module`）。
- **`spaces.readonly`**：宣告 `entries = ["module.release://", "module.source://"]`、`include = ["module.release://**", "module.source://*/manifest.json"]`，依 Core R1-b 唯讀授權機制（源自 `AccessPolicy.extra_writable_schemes`）保護所有模組 `manifest.json` 與已發布產物；`dev` 身為宣告端透過 `ScopedVfs.*_through_readonly()` 原生穿隧寫入並自動重鎖。
- **`check_validators` 擴充點（Contributes Slot）**：下游模組可透過 `contributes/dev.json` 註冊 `check_validators` 自訂靜態驗證任務，於 `dev check` 階段按宣告掛載並回報結構化檢核結果。

### 2.2 `DevConfig`（`config://dev`）與隔離測試宿主橋接層
- `check: CheckConfig`：`rule_overrides: Mapping[str, Mapping[str, tuple[str, ...]]]`（區段級 POSIX glob 檔案豁免；`core` 微內核豁免於母倉 `config://dev` 宣告）與 `rule_severities: Mapping[str, str]`（`FAIL` / `WARN` / `OFF`）。
- **隔離測試宿主橋接層（`dev/testing/`）**：`dev/testing/*.py` 專責於測試子行程中建置與回收宿主沙盒（`WorkspaceTestFixture` / `CleanRoomTestFixture`）、隔離子行程執行與橋接測試夾具，屬測試期宿主邊界橋接層；因此 `CheckConfig.rule_overrides` 預設對 `dev` 宣告 `dev/testing/*.py` 檔案級豁免（涵蓋 `FORBIDDEN_HOST_PATHLIB`、`FORBIDDEN_OS_ENVIRON`、`FORBIDDEN_SUBPROCESS`、`FORBIDDEN_DYNAMIC_REFLECTION` 與 `FORBIDDEN_SYS_PATH_MUTATION`）。專案若於 `config://dev` 客製覆寫 `check.rule_overrides["dev"]`，須保留 `dev/testing/*.py` 對應例外以確保 `dev check dev` 正常通過。
- `test: TestConfig`：`max_kept_sandboxes = 3`、`default_timeout_sec = 300.0`、`default_jobs = 0`。
- `release: ReleaseConfig`：`retention: ReleaseRetentionConfig(max_revisions_per_triplet = None, max_triplets = None)`（預設兩軸皆 `None`，全版本保留不刪檔；啟用時依二維度滑動視窗將超窗舊版轉 `pruned` 並刪除實體 `.zip`）。

---

## 3. 五大核心能力與 CLI 指令矩陣

| 指令群組 | CLI 指令 | `TaskId` / `SDK Ref` | 安全分級 | 核心職責與不變量 |
| :--- | :--- | :--- | :---: | :--- |
| **腳手架** | `dev create <name> [--desc]` | `dev.create` (`DEV_CREATE_REF`) | `CONDITIONAL` | 於 `module.source://<name>/` 建立標準 2.0 骨架（`manifest.json` 經唯讀穿隧寫入） |
| **靜態守門** | `dev check [name] [-a] [--static-only] [--strict]` | `dev.check` (`DEV_CHECK_REF`) | `SAFE` | 34 條 A~E 通用無特例規則（Manifest v2、跨模組 SDK 匯入、品質／0 `SyntaxWarning`、宿主隔離、契約編譯） |
| **契約建置** | `dev build [name] [-a] [--no-clean] [--no-check]` | `dev.build` (`DEV_BUILD_REF`) | `CONDITIONAL` | 預跑靜態檢查 + 編譯三契約，輸出確定性 `<ver>.build.zip`（`create_system=3`、保留 `tests/`、排除 `.changes/` 與 `.yscbignore`） |
| **沙盒測試** | `dev test [name] [-a] [--e2e\|--stress\|--perf\|--manual\|--full\|--all-scopes] [--network] [-k] [--list]` | `dev.test` (`DEV_TEST_REF`) | `SAFE` | YsLib 三軸正交宣告、三層測試基類（`LogicalTestFixture` / `WorkspaceTestFixture` / `CleanRoomTestFixture`）、Auto-Contract 2.0、兩段平行／串行引擎（依賴模組複製略過 `tests/`）、強制 `-W error::ResourceWarning` |
| **變更集** | `dev change add <mod> --{major\|minor\|patch\|revision} -m "..." [--urgency]` | `dev.change.add` (`DEV_CHANGE_ADD_REF`) | `CONDITIONAL` | 寫入 `<mod>/.changes/<ts>_<rand6>.json`（四升版旗標互斥必選一，零合併衝突） |
| **變更集** | `dev change list [mod]` | `dev.change.list` (`DEV_CHANGE_LIST_REF`) | `SAFE` | 檢視待消費變更碎片並預覽折疊後目標版號 |
| **變更集** | `dev change clear <mod>` | `dev.change.clear` (`DEV_CHANGE_CLEAR_REF`) | `GATED` | 清空指定模組未發布之 `.changes/` 碎片 |
| **清單管理** | `dev manifest show <mod>` | `dev.manifest.show` (`DEV_MANIFEST_SHOW_REF`) | `SAFE` | 唯讀檢視 `manifest.json` 欄位 |
| **清單管理** | `dev manifest set <mod> [--description\|--entry\|--venv-group\|--clear-venv-group\|--eager-warmup]` | `dev.manifest.set` (`DEV_MANIFEST_SET_REF`) | `CONDITIONAL` | 穿隧更新非版號欄位並自動重鎖（設計上無 `version` 參數，禁止繞過變更集改版號） |
| **清單管理** | `dev manifest dep <mod> <dep> [constraint] [--optional] [--hint "..."] [--remove]` | `dev.manifest.dep` (`DEV_MANIFEST_DEP_REF`) | `CONDITIONAL` | 穿隧增改刪 `dependencies` / `optional`（`optional` 依 Core v2 規範寫入 `{"version", "hint"}` 並嚴驗 `ModuleId` 與 `VersionConstraint`） |
| **清單管理** | `dev manifest pip <mod> <pkg> [constraint] [--remove]` | `dev.manifest.pip` (`DEV_MANIFEST_PIP_REF`) | `CONDITIONAL` | 穿隧增改刪 `pip_dependencies`（嚴驗 PEP 503/440） |
| **發布預檢** | `dev release-check [mod] [-a] [--with-tests] [--all-scopes]` | `dev.release_check` (`DEV_RELEASE_CHECK_REF`) | `SAFE` | 預設純靜態快檢（Gate 1 靜態合規、Gate 2 合法 `.changes/`、Gate 3 版號不可重複且嚴格單調大於全歷史含 `pruned`）；`--with-tests` 選配觸發測試 |
| **純淨發布** | `dev release [mod] [-a] [--dry-run] [--with-tests] [--all-scopes] [--sync-launcher]` | `dev.release` (`DEV_RELEASE_REF`) | `GATED` | 依 DAG 拓撲序：預檢 → 單次折疊升版 → 穿隧寫 `manifest.json` → 編譯打包純淨 `<ver>.zip`（排除 `tests/` 與 `.changes/`、≤ 20 MiB）→ 穿隧寫 `index.json`（套用選配 `retention`）→ 清空 `.changes/` → 選配同步 `yscb.host://yscb.py -> module.release://yscb.py` 並同步產出 `module.release://yscb.py.sha256` 校驗檔 → 發射 `DEV_MODULE_RELEASED_EVENT`；失敗原子回滾 |
| **帳本修補** | `dev index-patch <mod> --ver <v> [--status] [--yanked\|--no-yanked] [--urgency] [--summary] [--dep mod=c]` | `dev.index_patch` (`DEV_INDEX_PATCH_REF`) | `GATED` | 穿隧修補 `module.release://<mod>/index.json` 並同步維護 `versions` 活躍清單 |

---

## 4. 公開 SDK 門面 (`yscb.dev.sdk`) 與領域事件契約

- **純契約單一真理**：`core_v2/yscb/source/dev/sdk.py` 僅允許匯入 Python 標準庫與 `core.surface.sdk`，嚴禁相對匯入與內部 `core.*`／`dev.*` 實作依賴。
- **公開 `TaskRef`（14 支）**：`DEV_CREATE_REF`、`DEV_CHECK_REF`、`DEV_BUILD_REF`、`DEV_TEST_REF`、`DEV_CHANGE_ADD_REF`、`DEV_CHANGE_LIST_REF`、`DEV_CHANGE_CLEAR_REF`、`DEV_MANIFEST_SHOW_REF`、`DEV_MANIFEST_SET_REF`、`DEV_MANIFEST_DEP_REF`、`DEV_MANIFEST_PIP_REF`、`DEV_RELEASE_CHECK_REF`、`DEV_RELEASE_REF`、`DEV_INDEX_PATCH_REF`。
- **公開強型別事件（1 支）**：
  - `DEV_MODULE_RELEASED_EVENT = define_event("dev.module_released", ModuleReleasedEventPayload, ordered=True, ...)`
  - `ModuleReleasedEventPayload` 欄位：`module_id`、`old_version`、`new_version`、`zip_uri`、`index_uri`、`sha256`、`urgency`、`summary`、`pruned_versions`。
  - 下游模組（如未來 `git-support` 或雲端同步插件）於 `manifest.json` 宣告依賴 `dev` 後，透過 `@on_event(DEV_MODULE_RELEASED_EVENT)` 訂閱即可無耦合接手後續版控／上傳管線。

---

## 5. 變更集、發布封裝與 `index.json` 契約

1. **開發期變更碎片（`module.source://<mod>/.changes/<YYYYMMDDTHHMMSSZ>_<rand6>.json`）**：
   - 必填欄位：`bump`（`major | minor | patch | revision`）、`urgency`（`critical | recommended | optional`）、`summary`（非空單行字串）、`created_at`（UTC ISO-8601）。
   - 折疊規則：多筆碎片同次發布僅觸發**單次升版**——取最高 `bump`（`major > minor > patch > revision`）、最高 `urgency`（`critical > recommended > optional`），摘要依檔名序保序去重以 `"; "` 串接。
2. **確定性封裝差異（`builder.package_module_zip_bytes`）**：
   - `@build.zip`（`for_release=False`）：編譯三契約（`tasks.index.json`、`config.schema.json`、`contributes/_schema.json`）、`ZipInfo.create_system = 3`、保留 `tests/`、排除 `.changes/` 與 `.yscbignore`。
   - 正式 `<ver>.zip`（`for_release=True`）：同上確定性封裝，額外強制排除 `tests/` 並檢核封包 ≤ `20 MiB`（`MAX_RELEASE_PACKAGE_BYTES`）。
3. **雙軌帳本（`module.release://<mod>/index.json`）與交易回滾**：
   - 頂層欄位完全對齊 Core 2.0 `ins_parse_remote_index`：`module_id`、`description`、`versions`（所有 `status == "active"` 且 `yanked == false` 之升冪清單；`release.retention` 滑動視窗裁剪仍涵蓋 `yanked: true` 之 `active` 版本以確保已撤回 `.zip` 正常淘汰轉 `pruned`，裁剪完成後再由 `versions` 剔除 `yanked: true`，`dev index-patch` 亦同步維持該不變量）、`releases`（以規範 `SemVer4` 為鍵，含 `version / sha256 / status / dependencies / urgency / summary / yanked / released_at`，其中 `released_at` 為 UTC ISO-8601 格式 `YYYY-MM-DDTHH:MM:SSZ` 且不寫入已廢棄之 `type` 欄位）。
   - 失敗回滾不變量：`dev release` 若於穿隧升版、編譯打包或寫入 `index.json` 任一環節失敗，於 `finally` 刪除已寫入之半成品 `.zip` 並原子還原 `manifest.json` 原文，同時保留 `.changes/*.json` 零遺失。

---

## 6. 必測驗收門檻 (Verification Gate)

1. **靜態與 SDK 契約**：`dev check dev` 0 `FAIL`；`yscb.dev.sdk` 零內部匯入且與 `dev.models` 類別身分 100% 同一。
2. **唯讀防誤觸與穿隧**：`dev/contributes/core.json` 動態掛載 `module.release:// -> yscb://release` 與 `dev/readonly`；一般模組直寫 `manifest.json` 或 `module.release://` 拋 `READONLY_VIOLATION`，而 `dev create / manifest / release / index-patch` 均成功穿隧並重上 OS 唯讀位。
3. **變更集、發布回滾、二維視窗與事件**：驗證多筆 `.changes/` 折疊、`--dry-run` 零副作用、超限／編譯失敗時 `manifest.json` 與 `.changes/` 完整回滾、選配 `release.retention` 二維修剪、DAG 批次發布順序與 `DEV_MODULE_RELEASED_EVENT` 下游訂閱觸發。
4. **實機 `core_v2/yscb.py` CLI 與 3+1 日誌／效能樹 Dogfooding**：以 `dev release` 產出 `core` + `dev` 本地發布倉，於乾淨目錄透過真實 `python core_v2/yscb.py init / install / dev check / dev test --list / --profile` 驗證 `.cache/logs/{daemon,daily,perf,modules}/` 3+1 JSONL 落檔與效能樹輸出。
