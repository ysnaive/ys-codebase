---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb/source/dev/module_entry.py"
  - "yscb/source/dev/sdk.py"
  - "yscb/source/dev/contributes/core.json"
  - "yscb/source/dev/dev/scaffold.py"
  - "yscb/source/dev/dev/checker.py"
  - "yscb/source/dev/dev/builder.py"
  - "yscb/source/dev/dev/tester.py"
  - "yscb/source/dev/dev/releaser.py"
related_docs:
  - "./README.md"
  - "./toolchain.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "../core/README.md"
last_updated: "2026-12-28"
---

# `dev 2.0` 下游模組作者行為規格書 (`spec`)

本文件為 `dev 2.0` 對下游生態系模組作者與工作區操作者呈現之**外部預期行為唯一真理（SSOT）**，定義 14 支 CLI 指令契約、`dev check` 憲法與 UX 文檔門禁、`dev test` 隔離沙盒與超時規範、`@build` 本地熱部署白名單，以及 Track B `[GATED]` 發布管線之預期行為與缺陷判定基準。精確旗標與代碼查表見 [精確查表規格](./reference.md)。

---

## 1. CLI 指令行為契約

### 1.1 模組骨架與 `manifest.json` 唯讀穿隧 (`dev create` / `dev manifest`)

- **`dev create <name> [--desc "..."]` (`CONDITIONAL`)**：
  - 驗證 `<name>` 符合 `ModuleId` 語法且非保留 ID（`core`、`locks`、`wheels`、`daemon`、`project`、`logs`），且 `module.source://<name>/` 尚未存在；失敗時拒絕覆寫。
  - 建立標準 Core 2.0 最小骨架：`manifest.json`（`schema_version: 2`、`version: "0.1.0.0"`、`dependencies: {"core": ">=2.0.0.0"}`，經唯讀穿隧寫入並自動上鎖）、`README.md`、`module_entry.py`、`configurable/config.project.json.tmpl`、`.yscbignore` 與 `tests/__init__.py`。
- **`dev manifest show|set|dep|pip`**：
  - `module.source://*/manifest.json` 受 `contributes/core.json` 宣告之 `spaces.readonly` 保護；非版號編輯一律由 `dev manifest` 穿隧原子寫入並自動恢復唯讀鎖。
  - `dev manifest show <mod>`（`SAFE`）：唯讀顯示版本、入口、依賴、`venv_group` 與 `eager_warmup`。
  - `dev manifest set <mod>`（`CONDITIONAL`）：支援 `--description`、`--entry`（強制存在於源碼內且禁路徑穿越）、`--venv-group`（須符 `^[A-Za-z0-9_-]+$` 且不得以 `mod_` 開頭，與 `--clear-venv-group` 互斥）、`--eager-warmup` / `--no-eager-warmup` 與可重複之 `--onboarding`。**刻意不提供 `version` 旗標**，杜絕手改版號破壞單調性。
  - `dev manifest dep <mod> <dep> [constraint]`（`CONDITIONAL`）：維護 `dependencies` 或 `--optional`（可附 `--hint`）；禁止自依賴，未帶 `--remove` 時強制檢核合法 `VersionConstraint`。
  - `dev manifest pip <mod> <pkg> [constraint]`（`CONDITIONAL`）：維護 `pip_dependencies`，強制執行 PEP 503 套件名正規化與 PEP 440 版本規範驗證（允許空字串表不限版本）。

### 1.2 靜態憲法與 UX 合規守門 (`dev check`)

- **無特例統一檢查**：`dev check [name | --all/-a] [--static-only] [--strict]`（`SAFE`）對所有源碼模組套用同一組 **47 條六大類別規則**（`MANIFEST` / `STRUCTURE` / `IMPORT` / `QUALITY` / `ISOLATION` / `CONTRACT`，含驗證 `manifest.json:onboarding` 指令真實性之 `INVALID_ONBOARDING_COMMAND`），預設全部嚴重度為 `FAIL`。
- **退出碼裁決**：預設僅 `fail_count == 0` 即回傳退出碼 `0`；加 `--strict` 時須同時滿足 `fail_count == 0` 且 `warn_count == 0`。
- **目錄與檔案範圍分流**：
  - 一般源碼 `.py`：執行全量語法、Python 3.11 f-string 反斜線、`symtable`、品質、匯入邊界（Tier 0 禁第三方、`sdk.py` 禁相對匯入與內部依賴）與長駐 Daemon 隔離規則。
  - `tests/*.py`：檢核 UTF-8 語法與 `PY311_FSTRING_BACKSLASH`；凡 `tests/test_*.py` 亦檢核 `TEST_BASE_CLASS_VIOLATION`（禁止直接繼承 `unittest.TestCase`，須改繼承 `dev.testing` 基類）。
  - 源碼零殘留契約：若 `module.source://<mod>/` 存在 `tasks.index.json`、`config.schema.json` 或 `contributes/_schema.json`，強制報 `STALE_CONTRACT_ARTIFACT`。
  - 下游 UX 文檔守門：模組根 `README.md` 必存在且非空（`MODULE_README_MISSING`）；模組根 `README.md` 及 `docs/`、`assets/` 下 `.md` 禁止硬編碼內部源碼路徑（`DOCS_PATH_POLLUTION`）；面向下游之 `README.md`、`assets/usage_guide.md`、`assets/config_guide.md` 禁止外洩內部流程／設計標籤（`DOCS_INTERNAL_TAG_POLLUTION`，但模組內 `docs/` 不受此標籤限制）。
- **契約與外部驗證器**：未帶 `--static-only` 時，額外檢核 `contributes/<target>.json` Schema、執行 `core.compile_contracts` 並觸發透過 `contributes/dev.json` 註冊之 `check_validators` 擴充驗證器。
- **工作區啟動器守門**：執行 `dev check --all` 時，若工作區存在 `yscb.host://yscb.py` 或 `project://scripts/bootstrap_cabin.py`，自動追加一份 `workspace-launcher` 報告。
- **宣告式策略覆寫**：僅允許透過 `config://dev` 的 `check.rule_overrides`（區段級 POSIX glob）與 `check.rule_severities`（`FAIL` / `WARN` / `OFF`）調整；任何未知規則名、保留非模組 ID 或路徑穿越（`..` / `\`）直接拋 `CONFIG_INVALID`。

### 1.3 確定性本地與無副作用正式建置 (`dev build`)

- `dev build [name | --all/-a] [--release] [--no-check] [--no-clean]`（`CONDITIONAL`）預設先執行靜態預檢（`static_only=True`），再呼叫 `core.compile_contracts` 於記憶體編譯 `tasks.index.json`（必產）與可選之 `config.schema.json`、`contributes/_schema.json`，組裝跨平台位元一致的封包：
  - **預設開發包**：輸出至 `module.build://<mod>/<ver>.build.zip`（保留 `tests/`，排除 `.changes/`、`.yscbignore` 與快取檔），且僅在新封包完成編譯與打包後，才依預設（未帶 `--no-clean`）清除同目錄舊 `.build.zip`。
  - **無副作用正式包（`--release`）**：以 `for_release=True` 排除 `tests/` 且強制 `<= 20 MiB`，經唯讀穿隧寫入 `module.release://<mod>/<ver>.zip`；絕不清理 `module.release://<mod>/` 既有歷史 `.zip` 或 `index.json`（`--no-clean` 於 `--release` 時忽略），亦不改動 `manifest.json`、`.changes/` 或 `index.json`。
- 兩種模式皆絕不於 `module.source://<mod>/` 寫入任何中繼產物。

---

## 2. 隔離沙盒測試、軌道防火牆與資源／超時預算 (`dev test`)

### 2.1 軌道選擇與執行階段

| 旗標組合 | 納入執行之 `TestKind` | 備註 |
| :--- | :--- | :--- |
| 預設（無軌道旗標） | `Logical` + `Contract` | 包含 Auto-Contract 2.0（除非傳入 `--no-contract`） |
| `--e2e` / `--stress` / `--perf` / `--manual` | 僅選中指定之顯式軌道（可組合多旗標） | 例：僅傳 `--e2e` 時只執行 `E2E` 軌道 |
| `--full` | `Logical` + `Contract` + `E2E` + `Stress` | 完整 CI 驗收（不含 `Performance` 與 `Manual`） |
| `--all-scopes` | `Logical` + `Contract` + `E2E` + `Stress` + `Performance` | 不含 `Manual`（須另顯式傳 `--manual`） |

- **兩段式排程**：同一模組內先以平行階段（`Parallel Phase`，受 `-j` / `test.default_jobs` 管控，預設 `min(max(1, cpu_count), 8)`；`--sequential` 等價 `-j 1`）執行一般單元，再依序於串行階段（`Serial Phase`）執行 `Stress`、`Performance`、`Manual`、宣告 `CLEAN_ROOM | VENV` 或標記 `@non_parallelizable` 之單元。
- **內建同步與禁裸跑**：預設自動執行前置靜態預檢與 `@build` 打包同步（僅沿用既有建置時加 `--no-build`）。所有繼承 `dev.testing` 基類之測試均強制驗證 `YSCB_DEV_TEST_WORKER_CONTEXT_FILE`，禁止直接透過 `python -m unittest` 裸跑繞過沙盒。

### 2.2 資源零洩漏、超時與反假綠守門

- **強制 `ResourceWarning` 升格為錯誤**：Worker 子行程一律以 `-X utf8 -B -W error::ResourceWarning` 啟動，每個測項結束皆執行 `gc.collect()` 並經 `sys.unraisablehook` 捕捉 `__del__` 資源洩漏；測試本體通過但回收期出現未處理例外時改判 `error`。
- **分層超時預算**：
  1. 單測軟超時優先序：`方法 @test_timeout` > `方法 @stress_test(timeout_ms=...)` > `類別 @test_timeout` > `類別 @stress_test` > `LogicalTestFixture.default_timeout_ms`（預設 `30,000 ms`；壓測預設 `60,000 ms`）；逾時會將已通過個案轉判 `FAIL`。
  2. 單 Worker 硬超時：`--timeout <sec>` 優先於 `test.default_timeout_sec`（預設 `300.0` 秒；設 `0` 視同關閉，內部映射 `86400.0` 秒）；Discovery 階段固定上限 `60.0` 秒。
- **反假綠雙重守門**：
  1. **反零執行假綠**：若 `passed + failed + errors == 0` 且未傳 `--allow-empty`，該模組直接判 `FAIL`。
  2. **`--perf` 0-skip 守門**：啟用 `--perf` 時若出現任何 `skipped` 測項，該模組直接判 `FAIL`。
- **環境與網路隔離及失敗現場**：Worker 子行程一律注入 `YSCB_TEST_SANDBOX=1` 並顯式清空 `YSCB_LOCALE=""`（防止沙盒繼承宿主工作區語系覆寫），未帶 `--network` 時另注入 `YSCB_OFFLINE=1`；完整日誌寫入 `cache://dev/test-logs/<mod>_latest.log`；通過之 Worker 沙盒立即清理，失敗沙盒依 `test.max_kept_sandboxes`（預設 `3`）全域滾動保留。

---

## 3. Track A 本地熱部署白名單 (`gated_allow_rules`)

安裝 `dev` 模組後，`contributes/core.json` 向 Core 2.0 註冊兩條 Fail-Closed 正則白名單，將受控指令由 `[GATED]` 降級為免 `--approve=<token>` 直通：

| 規則鍵 | 精確白名單正則 | 放行邊界與拒放情境 |
| :--- | :--- | :--- |
| `dev.install_local_build` | `^install(?: [a-z0-9_-]+@build)+(?: --force)?(?: --offline)?$` | 僅放行 1 至多個本機 `<mod>@build` 規格與選配 `--force` / `--offline`；混入正式版號、`--provider` 或 `--ignore-sha256` 一律退回 `[GATED]` |
| `dev.bump_dry_run` | `^dev bump(?: [a-z0-9_-]+)?(?: --all)?(?: --all-scopes)? --dry-run(?: --sync-launcher)?(?: --with-tests)?$` | 僅放行含 `--dry-run` 之零寫入預覽且嚴格限定旗標集合與順序；省略 `--dry-run` 一律維持 `[GATED]` |

- **標準 Track A 閉環**：`dev check <mod> --strict` → `dev test <mod>`（內建同步，無須先跑 `dev build`）→ `dev build <mod> && install <mod>@build --force`（裝後無須重跑 `dev test`；若改動技能或工作流貢獻，裝完 `@build` 後再執行 `aw compile` / `aw release`）。

---

## 4. Track B `[GATED]` 變更集、無副作用正式建置與升版管線 (`dev change` / `dev build --release` / `dev bump` / `dev index-patch`)

- **無副作用正式包重現 (`dev build --release`, `CONDITIONAL`)**：依當前 `manifest.json` 呼叫 `package_module_zip_bytes(for_release=True)` 將純淨 `<ver>.zip` 經唯讀穿隧寫至 `module.release://<mod>/<ver>.zip`；嚴禁清空 `module.release://<mod>/` 既有 `index.json` 或歷史 `.zip`，亦不改動 `manifest.json` / `index.json` / `.changes/`。
- **變更集碎片 (`dev change add|list|clear`)**：
  - `dev change add <mod> --{major|minor|patch|revision} -m "<summary>" [--urgency critical|recommended|optional]`（`CONDITIONAL`）寫入獨立無衝突檔 `module.source://<mod>/.changes/<YYYYMMDDTHHMMSSZ>_<rand6>.json`；`dev change list [mod]`（`SAFE`）預覽單次折疊後目標 `SemVer4`（最高 `bump`、最高 `urgency`、按檔名保序去重以 `"; "` 串接摘要）；`dev change clear <mod>`（`GATED`）清空未發布碎片。
- **發布預檢 (`dev release-check`, `SAFE`) 與升版發布 (`dev bump`, `GATED`)**：
  - 僅依硬依賴 `dependencies` 拓撲排序目標模組（Contributes 2.0 雙向 `optional` 軟貢獻不視為依賴環；硬依賴有環即失敗）；多模組發布若上游失敗，下游必要依賴模組自動級聯略過並報錯。
  - 依序檢核四道門禁：**Gate 1**（完整 `dev check` 含契約）、**Gate 2**（至少 1 筆合法 `.changes/*.json`）、**Gate 3**（目標 `SemVer4` 嚴格大於 `index.json` 全部歷史版本與現存 `.zip` 且絕不重複）、**選配 Gate 4**（`--with-tests` 執行 `dev test`，可搭 `--all-scopes`）。
  - 正式發布於單模組交易中依序穿隧更新 `manifest.json`、封裝純淨 `<ver>.zip`（強制排除 `tests/` 且 `<= 20 MiB`）並穿隧更新 `module.release://<mod>/index.json`（可選套用 `ReleaseRetentionConfig` 二維視窗）；提交前任一失敗自動刪除半成品 `.zip` 並還原 `manifest.json` 原文，同時保留 `.changes/`。
  - 提交後刪除已消費 `.changes/`、移除超窗舊 `.zip`、依 DAG 序發射有序事件 `DEV_MODULE_RELEASED_EVENT`；若附 `--sync-launcher` 且全數成功，穿隧同步 `yscb.host://yscb.py` 至 `module.release://yscb.py` 與 `yscb.py.sha256`。
- **事後帳本修補 (`dev index-patch`, `GATED`)**：穿隧修補 `module.release://<mod>/index.json` 單一版本之 `status`（切回 `active` 必檢核對應 `.zip` 存在）、`yanked`、`urgency`、`summary` 與 `--dep mod=constraint`（`mod=` 移除），並重算僅含 `active` 且未 `yanked` 之升冪 `versions` 清單。

---

## 5. 非預期行為與缺陷判定基準

凡出現以下任一情況，一律視為 `dev 2.0` 缺陷而非預期行為：
1. `dev build` 或 `dev check` 於 `module.source://<mod>/` 殘留或寫入任何編譯產物／中繼檔。
2. 相同源碼於 Windows 與 Linux 產出不同 SHA-256 之 `.build.zip` 或 `<ver>.zip`。
3. 測項出現未關閉控制代碼（`ResourceWarning`）、`executed == 0`（未帶 `--allow-empty`）或 `--perf` 出現 `skipped` 卻仍回傳退出碼 `0`。
4. `dev bump` 於提交前失敗卻殘留已升版 `manifest.json`、半成品 `.zip` 或誤刪 `.changes/*.json`。
5. `gated_allow_rules` 放行含非 `@build` 規格、`--provider`、`--ignore-sha256` 或未帶 `--dry-run` 之正式發布指令。
