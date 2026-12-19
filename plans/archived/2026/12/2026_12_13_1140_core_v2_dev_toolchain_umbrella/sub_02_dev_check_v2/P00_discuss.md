# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 Dev 靜態憲法檢查引擎 (`dev check 2.0`)  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_13_1140_core_v2_dev_toolchain_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：推進 Umbrella `sub_02`，聚焦實作 **`dev check 2.0`**；將 `core_v2/tests/` 視為無 `dev` 前之過渡程式碼（僅作規範參考，後續全數移除），不針對特定模組名稱寫死特判，建立「所有模組一視同仁」之通用靜態憲法檢查引擎，並與 `sub_01` `vfs_access` 採相同哲學以統一宣告式組態控制規則例外，A~D 類規則預設全部 `FAIL`，預設執行 `core.compile_contracts` 契約驗證且由 `dev build` 預跑保障當前源碼最新合規態。
- **核心目標**：
  1. 在 `core_v2/source/dev/` 新增純標準庫＋純 SDK 門面之通用靜態檢查器（`dev/checker.py`、`CheckGroup` / `dev check [name] [--all] [--static-only] [--strict]`），涵蓋 Manifest/結構、跨模組匯入邊界、語法/型別/反模式衛生、隱式狀態與宿主隔離、以及契約可編譯性五大維度。
  2. 為 `DevModule` 宣告強型別 `config_type = DevConfig`（對應 `config://dev` 與自動編譯之 `config.schema.json`），以統一宣告式規則覆寫（`check.rule_overrides` / `check.rule_severities`）提供檔案級規則豁免與嚴重度覆寫，達成**零硬編碼模組名特判**。
  3. 串接 `dev build`：預設於打包前預跑 `dev check --static-only`（附 `--no-check` 旗標可略過），確保每次建置前源碼皆處於最新合規態且不重複執行二次 `core.compile_contracts` 子行程。
  4. 確保 `dev check dev` 與 `dev create` 產出之新模組開箱 100% `PASS`，並新增針對性測試檔 `core_v2/tests/test_dev_check.py`（註冊於 `test_gate0.py`）與同步更新 [dev.md](../../../core_v2/sub_module_design/dev/dev.md)。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用 `sub_01` 之 `CORE_COMPILE_CONTRACTS_REF`（`core.compile_contracts`）、`dev/builder.py` 的模組掃描（`_discover_source_modules`）與 `.yscbignore`／POSIX glob 匹配邏輯（抽離為共用的輕量 helper 或直接復用，避免重複實作）。
  - 復用 Core 2.0 SDK 原生 `Module.config_type` + `ctx.load_config(DevConfig)` 機制載入 `config://dev`，零手寫組態檔讀取。
  - 參考 `core_v2/tests/test_gate0.py` 之通用靜態規則設計（`symtable`、未使用 import/變數、禁 `Any`/`assert`/`print`/`@lru_cache`/動態反射等），但不直接 import 過渡期 `core_v2/tests/`。
- **邊界排除 (Explicitly Excluded)**：
  - 不修改 1.x 主線（`ys_codebase/source/**`、`docs/**`）。
  - 本階段不移除 `core_v2/tests/` 既有過渡測試套件（待 `sub_03` `dev test 2.0` 落地後分批遷移移除），亦不在 `dev` 內實作 `core` 專屬 6 大域 DAG 或 Active Living Spec Markdown 簽名比對。
  - 本階段不實作行內註解抑制語法（如 `# yscb: noqa`）；例外一律走 `config://dev` 宣告式組態集中審計。
  - 本階段不實作 `dev test 2.0`、`dev release` / `bump-*` 與 `contributes/dev.json` 跨模組規則貢獻（留待 `sub_03`/`sub_04`）。
- **架構影響範圍**：
  - `core_v2/source/dev/`：新增 `dev/checker.py`、`dev/config.py`（或整併於 `dev/models.py`），更新 `module_entry.py`（掛載 `CheckGroup` 與 `config_type = DevConfig`）、`dev/models.py`、`dev/builder.py`（`--no-check` 與前置靜態檢查）、`configurable/config.project.json.tmpl`、`tests/`。
  - `core_v2/source/core/`：原則上**零改動**（若實作驗證 `SchemaExporter` / `load_config` / `compile_contracts` 發現真實 Core 缺陷，始發起 `/discuss` 或同步修補並加跑 `gate0`）。
  - `core_v2/tests/`：新增 `test_dev_check.py` 並註冊至 `test_gate0.py`；視需要微調 `test_dev_build_create.py` 中僅複製 `manifest.json` 之精簡 `core` fixture（補齊合法 `entry` 或明確測試 `--no-check`）。
  - `core_v2/sub_module_design/dev/dev.md`：更新 Stage 2 設計規格，修正舊草稿允許 `core.foundation.*` 之記載。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 過渡測試定位與零對象特判哲學**：確認 `core_v2/tests/` 全數屬無 `dev` 前之過渡程式碼（後續由 `dev check` / `dev test` 接管並移除）；`dev check 2.0` 採與 `sub_01` `vfs_access` 一致之統一無特例架構，引擎內**嚴禁寫死任何模組名特判**（零 `if mod_id == "core"` 分支），所有模組一視同仁。
- **[P00:DR-02] 統一宣告式規則覆寫 (`config://dev`)**：`DevModule` 透過 `config_type = DevConfig` 宣告 `check.rule_overrides`（`{module_id: {rule_id: [posix_glob, ...]}}`）與 `check.rule_severities`（`{rule_id: "FAIL" | "WARN" | "OFF"}`），模板預設皆為空 `{}`（零隱性豁免、零對特定模組之反向耦合）；任何需要底層宿主 I/O（如 `open`/`subprocess`/`os.environ`）之模組皆須於專案組態顯式背書檔案級豁免，未授權或非法規則 ID／嚴重度立即拋出 `ErrorCode.CONFIG_INVALID`。
- **[P00:DR-03] 五大通用檢查維度與全 `FAIL` 基線**：
  - **A. Manifest 與結構 (`MANIFEST` / `STRUCTURE`)**：`manifest.json` v2 12 鍵閉集、`id == 目錄名`、`SemVer4`、保留 ID、`entry` 合法存在、依賴/PEP440 語法；禁 `scripts/hook.*.py`；禁源碼殘留手寫編譯產物（`tasks.index.json`、`config.schema.json`、`contributes/_schema.json`）。
  - **B. 跨模組匯入邊界 (`IMPORT`)**：統一公式——自身內部套件（相對匯入或與模組內頂層目錄/檔案對應之匯入）自由匯入，跨模組僅允許公開 SDK（`yscb.<dep>.sdk` 且 `<dep>` 宣告於 `dependencies`/`optional`；匯入 `core.*` 時若自身 `id != "core"` 僅允許 `core.surface.sdk` 與 `core.surface.sdk.advanced`）；Tier 0 禁未知第三方套件；禁 `pickle`。
  - **C. 語法、型別與反模式 (`QUALITY`)**：`ast.parse` + 0 `SyntaxWarning`；`symtable` 零未定義符號與未使用局部變數；禁重複/未使用頂層 import（`__init__.py` 除外）、重複函式定義（`@overload` 除外）、可變預設參數；禁 `Any`、`# type: ignore`、裸 `assert`、裸 `print()`、`@lru_cache`/`@cache`、`eval`/`exec`/`__import__`/`getattr`/`setattr`/`hasattr`/`delattr`/`vars`/`dir`/`__dict__`。
  - **D. 隱式狀態與宿主隔離 (`ISOLATION`)**：禁 `os.getcwd`/`getcwdb`/`chdir`/`fchdir`、`.abspath()`/`Path.cwd()`、`sys.path` 寫入、`os.environ` 讀寫與 `getenv`/`putenv`/`unsetenv`（含 `_YSCB_*` 私有環境變數）、裸 `open()`、`os.path`、`pathlib.Path`（允許純路徑 `PurePath`/`PurePosixPath`/`PureWindowsPath`）、`subprocess`、`threading.Lock`/`RLock`。
  - **E. 契約可編譯性 (`CONTRACT`)**：預設呼叫 `core.compile_contracts` 驗證最新源碼可無誤編譯契約（支援 `--static-only` 略過子行程編譯）。
  - A~D 預設全部 `FAIL`；保留 `WARN` 分級與 `--strict`（將 `WARN` 升級為 `FAIL`）以配合 `rule_severities` 覆寫與未來擴充。
- **[P00:DR-04] `tests/` 目錄邊界**：`source/<mod>/tests/**` 不套用 B/C/D 執行期隔離與 `assert`/`Path` 規則，僅執行 `ast.parse` 語法與 0 `SyntaxWarning` 檢核，避免誤殺合法測試碼。
- **[P00:DR-05] `dev build` 預檢連動**：`dev build` 預設於編譯打包前自動預跑 `dev check --static-only`（保證打包當下為最新合規態，且避免重複啟動兩次 `core.compile_contracts` 子行程），同時提供 `--no-check` 旗標供特殊除錯或增量工作流顯式略過；若預檢失敗，絕不污染源碼亦不破壞既有 `.build/<mod>/`。
- **[P00:DR-06] 增量驗證策略**：延續主計畫暫停全量 9 套件跑測策略，本階段新增 `core_v2/tests/test_dev_check.py`（註冊於 `test_gate0.py`）執行雙模式（`-B` / `-O -B`）驗證；若觸及 `core_v2/source/core/` 則加跑 `gate0` 守門。

---

## 3. 開放議題與確認紀錄

- 全部核心決策已於 P00 討論收斂拍板（無殘留開放議題）。
- 計畫分流：**Full Track**（新增 `dev check` 引擎、`DevConfig` 公開組態契約與 `dev build` 預檢連動，修改 $> 100$ 行）。
