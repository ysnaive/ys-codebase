# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 統一能力橋接與 Dev 2.0 骨架 / `dev create` / `dev build` (`sub_01_core_bridge_and_dev_build_create`)  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_13_1140_core_v2_dev_toolchain_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 `2026_12_13_1140_core_v2_dev_toolchain_umbrella` 增量推進 `dev 2.0` 首個子計畫，確立「Core 統一能力無特例 + `CoreConfig` 可覆寫預設值」架構方向，優先落地 Core 契約編譯橋接、`dev 2.0` 模組骨架、`dev create` 與 `dev build`（含自我打包驗證），前期暫停全量跑測並以專屬輕量測試檔驗證。
- **核心目標**：
  1. **消除 Core 硬編碼 `dev` 特例**：將 `AccessPolicy` 改由 `config://core` 驅動（預設含 `dev` 開箱即用且可完全覆寫／移除／授予任意自訂模組），並將模組契約編譯能力以公開 `SDK_ONLY` 系統 Task 暴露，使 `dev` 100% 遵循純下游 SDK 邊界。
  2. **閉環 `TODO-35` 與 `TODO-31`**：修復 `factory.py` fallback probe 寫入 `_schema.json` 格式不匹配 Bug（`.points_schema` $\to$ `.to_json()`），並讓 `dev build` 編譯三份靜態契約（`tasks.index.json`、`config.schema.json`、`contributes/_schema.json`）與確定性跨平台 Zip（`create_system = 3`）。
  3. **最小可自舉閉環**：落地 `core_v2/source/dev/`（Tier 0，版號 `2.0.0.0`），實作 `dev create` 與 `dev build`（支援 `core`、`dev` 自身與任意源碼模組），完成 `dev build dev` $\to$ `core.install dev@build` 實機驗證。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用 Core 既有泛型 `AccessPolicy` 及其內建授權協議邊界守門（`filesystem/vfs/scoped.py`），僅將 `factory.py` 與 `services.py` 兩處 5 行硬編碼改為共用組態解析函式，經 `AccessPolicy(...)` 建構校驗並轉拋 `CONFIG_INVALID`（零跨套件私有符號匯入）。
  - 復用 Core 既有 `compile_tasks_index`、`SchemaExporter.export`、`compile_extension_points().to_json()`、`parse_manifest_dict`、`ProtectedModuleLoader` 與 `factory.py` 隔離子行程編譯原語，零重複造輪。
  - 復用 Core `installer/provider.py` 既有 `.build/<mod>/<ver>.build.zip` 搜尋契約；`dev` 模組內 `.yscbignore` 過濾直接以純標準庫 `fnmatch` / `PurePosixPath` 實作，維持 100% 純 `core.surface.sdk`（及 `sdk.advanced`）匯入邊界。
- **邊界排除 (Explicitly Excluded)**：
  - `dev check 2.0` 與 `test_gate0.py` 抽離（延至 `sub_02`）；`dev build` 於本子計畫暫不掛接 `dev check`。
  - `dev test 2.0`、`TestBench` 與既有測試移植（延至 `sub_03`）。
  - `dev bump-*`、`dev release-check`、`dev release`、`dev release-git`、`dev index-patch` 與 `contributes/dev.json` 測試宣告 Schema（延至 `sub_04`）。
  - Core 2.0 全量 9 套件回歸跑測（依主計畫增量測試策略暫停，僅跑專屬測試檔 + `gate0` 守門）。
  - 1.x 主線（`ys_codebase/source/**`、`docs/**`）零異動。
- **架構影響範圍**：
  - `core_v2/source/core/core/`：`filesystem/vfs/` 或 `execution/runtime/services.py`（共用 `AccessPolicy` 組態解析）、`surface/bootstrap/{factory,system_module}.py`（修復 `_schema.json` Bug、新增公開 `SDK_ONLY` 契約編譯 Task、串接組態化 `AccessPolicy`）、`configurable/config.project.json.tmpl` 與對應 Active Living Spec（`composition_and_bootstrap.md`）。
  - `core_v2/source/dev/`：新增 `manifest.json`、`module_entry.py`、`configurable/config.project.json.tmpl`、`.yscbignore` 與內部 `dev/` 子模組（`scaffold.py`、`builder.py`、`models.py`）。
  - `core_v2/tests/test_dev_build_create.py`：本階段專屬輕量驗證測試檔（後續於 `sub_03` 移植至 `dev/tests/`）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 統一無特例架構 + `CoreConfig` 可覆寫預設值（方案 B）**：
  - Core 程式碼全面移除硬編碼 `ModuleId("dev")` 特例；`AccessPolicy` 改由 `config://core` 的 `vfs_access`（`extra_writable_schemes` + `readonly_tunnel_modules`）動態解析，未顯式設定時提供 `dev` 開箱預設值，專案組態可完整覆寫、移除或授予任何自訂模組（由 `AccessPolicy` 建構子既有白名單守門，絕不開放核心私有/隔離協議）。
  - `dev` 模組 100% 僅匯入 `core.surface.sdk` 與 `core.surface.sdk.advanced`（純標準庫），不享有任何內部域或 `core.foundation` 直接匯入豁免。
- **[P00:DR-02] Core 公開 `SDK_ONLY` 契約編譯系統任務（閉環 `TODO-35`）**：
  - 由 `CoreSystemModule` 新增唯讀 `SDK_ONLY` 系統任務（如 `core.compile_contracts`），統一驗證源碼目錄 `manifest.json` 並隔離編譯回傳 `tasks.index.json`、`config.schema.json`、`contributes/_schema.json`；任何下游模組皆可經 `ctx.call` 調用。
  - 同步修復 `factory.py:252` 與 `factory.py:2104` fallback probe 誤存 `.points_schema` 之 Bug，改為標準 `ContributesSchemaBundle.to_json()` 格式。
- **[P00:DR-03] Tier 1 模組無 `.venv` 副作用之兩段式編譯策略**：
  - 編譯目標為 `core` 時直接由 `CoreSystemModule` 編譯；其餘模組優先於隔離子行程使用當前 Core Python 載入編譯（鼓勵 2.0 模組延遲匯入第三方 `pip` 套件）；若遇 `ImportError`/`ModuleNotFoundError` 且工作區 `.venv` 池已有對應環境則自動回退該 `.venv` Python 子行程；若皆不可用則回傳明確 `remediation`，嚴禁於 `dev build` 內隱式觸發 `pip install`。
- **[P00:DR-04] 編譯產物零源碼污染與跨平台確定性 Zip（閉環 `TODO-31`）**：
  - `tasks.index.json`、`config.schema.json`、`contributes/_schema.json` 僅寫入 `module.build://<mod>/<ver>.build.zip` 歸檔內，不回寫污染 `module.source://<mod>/`。
  - Zip 全程採固定時間戳（如 `(2020, 1, 1, 0, 0, 0)`）、排序路徑與 `ZipInfo.create_system = 3`，確保 Windows / Linux 產出位元一致之 SHA-256；預設清空目標 `.build/<mod>/`（提供 `--no-clean`），保留 `tests/`，排除 `.yscbignore` 與快取檔。
- **[P00:DR-05] `sub_01` 指令藍圖與漸進測試策略**：
  - 提供 `dev create <name> [--desc "..."]`（生成 2.0 標準骨架，預設版號 `0.1.0.0`）與 `dev build [name] [--all] [--no-clean]`（`SecurityTier.CONDITIONAL`），`dev` 自身版號起跳 `2.0.0.0`。
  - 遵循主計畫漸進驗證策略：撰寫 `core_v2/tests/test_dev_build_create.py` 覆蓋組態授權、契約編譯、`_schema.json` 修復、`dev create`、`dev build core/dev/<mod>` 與 `core.install dev@build` 實機安裝，並加跑 `gate0` 確保 Core 2.0 零回歸。

---

## 3. 開放議題與確認紀錄

- 全部 5 項核心架構決策（`[P00:DR-01]` ~ `[P00:DR-05]`）皆已獲開發者明確確認，無剩餘阻塞議題，狀態鎖定為 `Confirmed`。
