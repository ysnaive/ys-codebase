# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. **`core` 唯讀遙測與雙層溯源 (`CORE-ADD-01` & `CORE-ADD-02`)**：於 `DaemonStatusSnapshot` 向後相容補齊 5 欄即時遙測（`daemon_rss_mb`、`total_in_flight_tasks`、`active_background_turns`、`queued_background_events`、`periodic_schedules`）與無磁碟 I/O 之 `PeriodicTriggerLoop.snapshot_schedules()`；於 `ConfigStore` 新增 `inspect_module_layers()` 回傳 `ModuleConfigLayersSnapshot`，由 `core.config.inspect` 依呼叫者隔離回傳 `project_layer`、徹底剔除機密鍵之 `local_layer` 與 `configured_local_secrets`。
  2. **`vscode-support 2.0` Python 靜態投影器與 `ViewProtocol v1` 契約**：建立 `yscb/source/vscode-support/`（Tier 0、純標準庫、`pip_dependencies = {}`），實作 Token-Preserving 頂層 JSONC 無損修補（僅託管 6 鍵、相容既有非託管尾逗號、單行同偏移順序保真）、Regular Package `typings/yscb/` 防 `yscb.py` 遮蔽 SDK 橋接、單檔 Schema 物化與孤兒清理、路線 A 本地擴充四步原子合成（含 `"extensionKind": ["workspace"]` 與 `CONTRIB_ID_PATTERN` 白名單）及 `dev check` 雙閘門防漂移驗證器。
  3. **`vscode-support 2.0` TypeScript 路線 A 本地擴充**：於 `extension_src/` 實作 `RpcConnectionFsm` 四態機（Protocol v2、同端 `workspace_root` 隔離、零 Idle TTL 污染）、位元組安全短句柄 `.jsonl` 讀取與 `profiler_summary.by_task`/`trace_id` 雙源合併、Nonce CSP 雙層 Config GUI（`--cold --json` `TaskOutcome` 解包、機密零 `argv` 無參喚醒 RPC 寫入）、兩階段 `SemanticUri` `realpathSync.native` 沙盒、四階實跑 `pythonExe` 探針及 28 鍵 `null`-Overlay 免 Shell 真實 PTY 執行器，預編譯為單檔 `assets/extension/dist/extension.js`（42,935 B）。
- **關鍵設計取捨**：
  - 採路線 A 本地擴充搭配 `"extensionKind": ["workspace"]`，徹底達成多版本專案隔離與 Dev Container 免埠轉發同域執行；`extension_src/` 與 `node_modules/` 經 `.yscbignore` 排除出正式發布包。
  - 依 `core` 既有 AST 架構規則將 `ConfigStore.inspect_module_layers` 回傳改為具名凍結 `ModuleConfigLayersSnapshot`；`vscode-support` 僅依 2.0 新規格接管 6 託管鍵，不引入 1.x 墊片。
  - Pre-UX 盲眼靜態審查發現之 5 項 Must Fix（`--cold --json` `TaskOutcome` 解包、`profiler_summary.by_task`/`trace_id` 對齊、`status_bar`/`diagnostics` 接線、`core.*` CLI 前綴剝離、Config GUI 雙層顯示與 `array`/`object` JSON 解析）與 2 項防禦建議皆已修補並補齊回歸測試。
- **驗證成果摘要**：
  - `dev check --all --strict`：**8/8 PASS**（含 `vscode-support` 13 檔與 `core` 140 檔，`fails=0, warns=0`）。
  - `dev test vscode-support --all-scopes --no-check -j 2`：**14/14 PASS**（含 Auto-Contract 5/5、JSONC/Bridge/Projector、Synthesizer/Validator、Bundle Sync）；`dev build vscode-support` 驗證 31 檔 zip 零 `extension_src/`／`node_modules/` 殘留。
  - Node.js TS 單元測試（`npm run typecheck && npm run build && npm test`）：`tsc --noEmit` 0 錯、**7/7 PASS**（480 ms）。
  - `core` 靶向驗證：`test_core_kernel_ast_and_internal_dag`、`test_config_inspect_dual_layer_provenance_and_isolation`、`test_daemon_shell_and_controls` 皆通過並完成 `core@build` 熱部署（註：容器 `virtiofs` 無 symlink 權限導致既有 symlink 測試跳過／需於原生環境覆驗，屬既知限制 `TODO-42`）。
  - `kdb docs check --strict --cold`：**44 篇託管文檔 `errors=0, warns=0`**。
  - UX 簽核：開發者明示 `sub_01` `[跳過/免測]` 結案，留待 `sub_02+` 實機專案落地與下游適配一併驗收。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/execution/daemon/service.py` | Modify | `DaemonStatusSnapshot` 補齊 5 欄遙測與 `PeriodicTriggerLoop.snapshot_schedules()` |
| `yscb/source/core/core/metadata/config/matrix.py` | Modify | 新增 `ModuleConfigLayersSnapshot`、`ConfigStore.inspect_module_layers()` 與機密剔除邏輯 |
| `yscb/source/core/core/surface/bootstrap/system_groups.py` | Modify | `config_inspect` 按呼叫者隔離回傳 `project_layer`、`local_layer` 與 `configured_local_secrets` |
| `yscb/source/core/tests/_runtime_daemon_suite.py` | Modify | 補齊 `DaemonStatusSnapshot` 5 欄遙測、`CONTROL_STATUS` 與 `PeriodicTriggerLoop.snapshot_schedules()` 斷言 |
| `yscb/source/core/tests/_cli_e2e_suite.py` | Modify | 補齊 `core.config.inspect` 同倉跨模組與頂層雙層溯源斷言 |
| `yscb/source/core/tests/test_surface_sdk.py` | Modify | 新增無 Symlink 依賴之 `test_config_inspect_dual_layer_provenance_and_isolation` |
| `yscb/source/vscode-support/.yscbignore` | New | 排除 `extension_src/`、`node_modules/` 與 Python 快取於打包 zip 外 |
| `yscb/source/vscode-support/manifest.json` | New | Tier 0 模組清單（必選 `core`，選配 `dev`/`agents-workflow`/`knowledge-db`，`pip_dependencies = {}`） |
| `yscb/source/vscode-support/README.md` | New | 下游用戶手冊（CLI、組態、路線 A 啟用與 `Contributes 2.0` 擴充點） |
| `yscb/source/vscode-support/configurable/config.project.json.tmpl` | New | 預設組態範本（`auto_sync`, `sync_local_extension`, `sync_pylance_stubs`, `status_poll_ms`） |
| `yscb/source/vscode-support/contributes/core.json` | New | 註冊 `spaces.gitignore` 忽略 `.vscode/schemas/` 與 `.vscode/extensions/yscb-vscode/` |
| `yscb/source/vscode-support/contributes/dev.json` | New | 註冊 `check_validators` 任務 `vscode-support.validate_contributes_and_bundle` |
| `yscb/source/vscode-support/contributes/vscode-support.json` | New | 自貢獻 `manifest.json` 與 `yscb.config*.json` 元 Schema 綁定 |
| `yscb/source/vscode-support/contributes/knowledge-db.json` | New | 註冊 `LocalWorkspaceExtension` 與 `ViewProtocol` 領域詞條 |
| `yscb/source/vscode-support/contributes/agents-workflow.json` | New | 注入 `HOW_TO_YSCB_MODULES` 與 `HOW_TO_CONFIG_MODULES` 速查卡 |
| `yscb/source/vscode-support/assets/usage_guide.md` | New | 模組快速用法引導卡 |
| `yscb/source/vscode-support/assets/config_guide.md` | New | 組態與 Dev Container 健檢引導卡 |
| `yscb/source/vscode-support/assets/schemas/manifest.schema.json` | New | Core 2.0 模組 `manifest.json` 元 Schema |
| `yscb/source/vscode-support/assets/schemas/yscb_config.schema.json` | New | 宿主 `yscb.config*.json` 元 Schema |
| `yscb/source/vscode-support/assets/extension/resources/yscb-activity.svg` | New | Activity Bar 單色向量圖示 |
| `yscb/source/vscode-support/assets/extension/dist/extension.js` | New | 預編譯零執行期依賴單檔擴充包（42,935 B） |
| `yscb/source/vscode-support/assets/extension/bundle_manifest.json` | New | `extension_src/src/*.ts` 與 `dist/extension.js` SHA-256 防漂移清單 |
| `yscb/source/vscode-support/sdk.py` | New | `L0` 零 I/O 公開契約（`VscodeSupportConfig`、`ViewProtocol v1`、`VSCODE_EXTENSION_POINTS`、3 支 `TaskRef`） |
| `yscb/source/vscode-support/module_entry.py` | New | `L4` 宣告式模組入口（`vscode status/sync/revert`、3 `@on_event`、`validate_contributes_and_bundle`） |
| `yscb/source/vscode-support/vscode_support/__init__.py` | New | 內部套件初始化檔 |
| `yscb/source/vscode-support/vscode_support/_paths.py` | New | 純字串 POSIX 相對路徑、Zero-Touch `ScopedVfs` 寫入（含 Windows 退避重試）與遞迴列舉 |
| `yscb/source/vscode-support/vscode_support/jsonc.py` | New | Token-Preserving 頂層 JSONC 無損註解與逗號修補引擎 |
| `yscb/source/vscode-support/vscode_support/stub_bridge.py` | New | Regular Package `typings/yscb/` 雙形態鏡像與 `stubPath`/`extraPaths` 衝突偵測組裝器 |
| `yscb/source/vscode-support/vscode_support/schema_projector.py` | New | 消費 `core.schema.inspect` 與 `json_schemas` 物化 `.vscode/schemas/` 與孤兒清理 |
| `yscb/source/vscode-support/vscode_support/ext_synthesizer.py` | New | 四步原子合成 `.vscode/extensions/yscb-vscode/`、`yscb-workspace.json` 與動態 `package.json` |
| `yscb/source/vscode-support/vscode_support/workspace_sync.py` | New | `status`/`sync`/`revert` 期望狀態對帳統籌與 `dev check` 驗證器實作 |
| `yscb/source/vscode-support/extension_src/.gitignore` | New | 忽略 `node_modules/`、`out/` 與 `package-lock.json` |
| `yscb/source/vscode-support/extension_src/package.json` | New | 開發期 TS 編譯與測試腳本（`dependencies = {}`） |
| `yscb/source/vscode-support/extension_src/tsconfig.json` | New | 嚴格 TypeScript 編譯組態 |
| `yscb/source/vscode-support/extension_src/build.mjs` | New | 確定性 `esbuild` 打包與 `bundle_manifest.json` 生成腳本 |
| `yscb/source/vscode-support/extension_src/src/types.ts` | New | `WorkspaceManifest`、`DaemonStatusSnapshot`、`ViewProtocol v1` 與 `ConfigInspectData` 型別定義 |
| `yscb/source/vscode-support/extension_src/src/safetyRouter.ts` | New | 兩階段 `SemanticUri` 沙盒、`pythonExe` 四階探針、`buildCliArgvFromTask` 與雙級環境淨化執行器 |
| `yscb/source/vscode-support/extension_src/src/rpcClient.ts` | New | `RpcConnectionFsm` 四態機、同端 `workspace_root` 校驗與 Protocol v2 訊框編解碼 |
| `yscb/source/vscode-support/extension_src/src/offlineStore.ts` | New | 短句柄位元組安全 `.jsonl` 讀取、離線零喚醒 Config 讀取與 `profiler_summary`/`trace_id` 合併 |
| `yscb/source/vscode-support/extension_src/src/viewCoordinator.ts` | New | 防雪崩 `RefreshCoordinator`、硬排除過濾、深度/節點裁剪與內建樹建構 |
| `yscb/source/vscode-support/extension_src/src/configWebview.ts` | New | Nonce CSP 雙層 Config GUI、`TaskOutcome` 解包與三態 `writeOnly: true` 機密零 `argv` 寫入 |
| `yscb/source/vscode-support/extension_src/src/extension.ts` | New | 本地擴充啟動入口、焦點節流心跳、三內建視圖與貢獻視圖／狀態列／診斷掛載 |
| `yscb/source/vscode-support/extension_src/test/extension.test.mjs` | New | Node.js 原生 `node:test` TS 核心單元與邊界測試（7/7 PASS） |
| `yscb/source/vscode-support/tests/__init__.py` | New | 模組測試套件入口 |
| `yscb/source/vscode-support/tests/test_jsonc_and_projector.py` | New | JSONC、SDK 橋接、Schema 投影、`sync`/`revert` 冪等與衝突告警測試 |
| `yscb/source/vscode-support/tests/test_ext_synthesizer.py` | New | `sdk.py` 契約、`CONTRIB_ID_PATTERN`、路線 A 合成、反向清理與 `dev` 驗證器測試 |
| `yscb/source/vscode-support/tests/test_bundle_sync.py` | New | 雙閘門 `extension_src/` 與 `bundle_manifest.json` SHA-256 同步測試 |
| `docs/README.md` | Modify | 納入 `vscode-support` 模組 7 類文檔全景入口 |
| `docs/_project/ARCHITECTURE.md` | Modify | 更新系統架構圖下游業務模組清單納入 `vscode-support` |
| `docs/core/execution.md` | Modify | 同步 `DaemonStatusSnapshot` 5 欄遙測與 `PeriodicTriggerLoop.snapshot_schedules` |
| `docs/core/metadata.md` | Modify | 同步 `ConfigStore.inspect_module_layers` 與 `ModuleConfigLayersSnapshot` |
| `docs/core/spec.md` | Modify | 同步 `config inspect` 雙層來源溯源與跨模組／跨倉隔離契約 |
| `docs/vscode-support/README.md` | New | `vscode-support` 2.0 系統知識庫總覽（`coding.overview`） |
| `docs/vscode-support/spec.md` | New | `vscode-support` 2.0 下游使用端規格書（`coding.spec` 伴生 SSOT） |
| `docs/vscode-support/design.md` | New | `vscode-support` 2.0 內部 `L0->L4` 與 TS 擴充設計（`coding.design`） |
| `docs/vscode-support/reference.md` | New | `vscode-support` 2.0 CLI、組態與 `ViewProtocol v1` 查表（`coding.reference`） |
| `docs/vscode-support/DESIGN_NOTES.md` | New | `vscode-support` 2.0 五項防坑設計備忘（`coding.adr`） |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/README.md`、`docs/_project/ARCHITECTURE.md`、`docs/core/{execution,metadata,spec}.md`、`docs/vscode-support/{README,spec,design,reference}.md` | 已更新／新建 | 已實讀全部 7 篇受波及候選（`docs/core/{surface,reference,DESIGN_NOTES}.md` 確認現況一致免更），補齊 `vscode-support` 7 類文檔並通過 `kdb docs check --strict --cold`（44 篇 0 errors / 0 warns） |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/vscode-support/DESIGN_NOTES.md`（`docs/core/DESIGN_NOTES.md` 免更） | 已新建 | 收錄 `DN-01`~`DN-05` 跨平台／Pyright／JSONC／PTY `null`-Overlay／Dev Container 防坑不變量 |
| **微觀 (Docstrings)** | `yscb/source/core/core/{execution/daemon/service,metadata/config/matrix,surface/bootstrap/system_groups}.py`、`yscb/source/vscode-support/**/*.py` | 已更新／新建 | 全部公開 API 具完整 Docstring 與 Why-Driven 註解，零工單標籤殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留（`ast grep` 0 命中）。
- [x] **驗證與雙層文檔對齊**：自動化測試與靜態合規全綠無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(vscode-support,core): implement vscode-support 2.0 Route A local extension, SDK bridge, and Core telemetry hooks
```
