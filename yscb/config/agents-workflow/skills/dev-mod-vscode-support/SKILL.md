---
name: dev-mod-vscode-support
description: 修改 yscb/source/vscode-support/ 前必讀：涵蓋 Python/TS 雙半部同步與 bundle_manifest 雜湊、stubPath 防 yscb.py 遮蔽、JSONC 同偏移編輯序、TerminalOptions.env null-Overlay、RPC v2 零 TTL 污染、hidden_modules 防鎖死及 virtiofs 建置測試編排。觸發情境：編輯、重構或除錯 yscb/source/vscode-support/ 內 Python 源碼、extension_src/、contributes/*.json 或測試前。
---

# `vscode-support` 模組開發攔截清單與架構紅線 (`dev-mod-vscode-support`)

修改 `yscb/source/vscode-support/` 前必讀本頁與系統知識庫真理（總覽：`@{path}("kdb.docs://vscode-support/README.md")`、規格：`@{path}("kdb.docs://vscode-support/spec.md")`、設計：`@{path}("kdb.docs://vscode-support/design.md")`、查表：`@{path}("kdb.docs://vscode-support/reference.md")`、防坑 ADR：`@{path}("kdb.docs://vscode-support/DESIGN_NOTES.md")`）。完整本地開發閉環遵循 @{skill}("manual-yscb-dev")。

## 1. Python / TypeScript 雙半部同步與打包紅線

- **`extension_src/` 異動必重建並同步雜湊**：凡修改 `extension_src/src/*.ts`，必執行 `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test`，重新產出單檔 `assets/extension/dist/extension.js`（體積必 `< 200 KiB`）與 `assets/extension/bundle_manifest.json`（SHA-256 須 100% 一致，受 `dev check` 與 `test_bundle_sync.py` 雙重守門）。
- **`.yscbignore` 零洩漏隔離**：打包 `.build.zip` 必排除 `extension_src/` 與 `node_modules/`，僅隨包攜帶預編譯之 `assets/extension/dist/extension.js`、`bundle_manifest.json` 與 SVG 圖示。
- **Windows 宿主 `virtiofs` 依賴安裝**：容器內安裝 `extension_src/` 開發依賴必附 `--no-bin-links`（`npm install --no-bin-links --no-audit --no-fund --no-package-lock`），並透過 `node node_modules/typescript/bin/tsc --noEmit` 執行型別檢查。

## 2. 組態開關、`hidden_modules` 與靜態投影不變量

- **`VscodeSupportConfig` 契約（`sdk.py`）**：`status_poll_ms` 必落於 `[500, 30000]`；`hidden_modules` 每個元素必匹配 `MODULE_ID_PATTERN`（`^[a-z][a-z0-9_-]{0,63}$`）並去重排序。
- **`hidden_modules` 零重載與防鎖死**：`hidden_modules` 僅投影至 `yscb-workspace.json`（不改動 `package.json` 結構以避免觸發視窗重載），由 `extension.ts` 執行期暫停對應模組之 `views`、`status_bar`、`diagnostics` 與背景輪詢；`core` 與 `vscode-support` 內建系統視圖永不被隱藏，且 **`stub_bridge.py` 嚴禁讀取 `hidden_modules`**（Pylance `yscb.<mod>.sdk` 永遠保持可用）。
- **Pylance 防 `./yscb.py` 遮蔽（`stub_bridge.py`）**：必於 `cache://@/typings/yscb/` 同時寫入 `yscb/__init__.py` 與各模組 `<pkg>/__init__.py` 並寫入 `python.analysis.stubPath`（Step 1 優先於根目錄 `./yscb.py`），嚴禁僅靠 `extraPaths` 替代。
- **單行 JSONC 同偏移零寬度編輯序（`jsonc.py`）**：套用編輯必依 `(start, end, seq)` 降冪排序，確保單行物件追加新鍵時先插入新鍵再於同偏移前面補 `,`，絕不破壞註解與既有非託管鍵。
- **反方向清理對稱性**：關閉 `sync_local_extension` 或 `sync_pylance_stubs` 或執行 `revert` 時，必完整清理對應物化目錄與 6 個託管頂層鍵。

## 3. 路線 A 擴充安全、RPC v2 與離線不變量 (`extension_src/`)

- **休眠零喚醒與零 Idle TTL 污染**：`RpcConnectionFsm` 僅以 `fs.realpathSync.native` 驗證 `daemon.json.workspace_root === realYscbRoot` 後才建連 127.0.0.1 RPC v2（跨端 Bind Mount 0 次 TCP 建連）；背景觀測與 `CONTROL_STATUS`（含狀態列與 Daemon 面板共用輪詢）嚴禁刷新 Daemon Idle TTL；點擊休眠狀態列不得未經操作就隱性拉起 Daemon。
- **Core RPC 與 CLI 編碼對齊**：`HELLO` 採 `protocol: 2`；`CONTROL_*` 走 `stream_id: 0` + `meta.req_id`；`--cold --json` 回傳 `TaskOutcome`（`{ok, value: {summary, data}}`）；`core.*` 任務於 CLI 根部掛載需去除前導 `core.`；`perf/*.jsonl` 使用 `trace_id` 且 `profiler_summary` 採 `by_task`。
- **PTY 環境淨化與機密零 `argv`**：`vscode.window.createTerminal({ env })` 為 Overlay 合併語意，`buildSanitizedHumanPtyEnvDelta` 必對 28 個 AI/CI 鍵與前綴顯式賦值 `null` 並於 `TERM=dumb` 補 `xterm-256color`；機密欄位僅走本機 127.0.0.1 TCP RPC，嚴禁進入任何 CLI `argv` 或 Node.js 直讀 `config.local`。
- **沙盒 URI 與 `.jsonl` 讀取**：`resolveSandboxedUri` 必攔截 `..`、未綁定 `@/`、跳脫／懸空 symlink 與機密黑名單（`config.local`、`daemon.json`、`.env*`、`.git/config`）；`readJsonlChunkSafe` 截斷讀取必先於原始 `Buffer` 搜尋 `0x0A` 再解碼 UTF-8。

## 4. `Contributes 2.0` 與套件契約紀律

- **識別碼白名單（`CONTRIB_ID_PATTERN`）**：所有擴充鍵名與 `ViewActionSpec.id` 必嚴格匹配 `^[a-z][a-z0-9_]{0,63}$`（禁止連字號 `-` 與字元注入）。
- **四步原子物化序（`ext_synthesizer.py`）**：必維持 `SVG → dist/extension.js → yscb-workspace.json → package.json` 寫入順序，與 `extension.ts` 雜湊漂移偵測一致。
- **三契約零殘留與唯讀鎖**：`manifest.json` 受 `readonly` 鎖保護（嚴禁手改 `version`）；嚴禁將 `tasks.index.json`、`config.schema.json`、`contributes/_schema.json` 殘留於源碼目錄。

## 5. 構建、測試與熱部署順序

1. **TS 雙端驗證**：`cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test`
2. **Python 合規與沙盒測試**：`@{task}("dev.check") vscode-support --strict` → `@{task}("dev.test") vscode-support -j 2`（預設 `Logical + Contract` 軌道且內建沙盒同步，免先跑 `dev build`；僅大幅跨模組或核心投影契約改動時才靶向加 `--all-scopes`）
3. **本機熱部署與同步**：`@{task}("dev.build") vscode-support && @{task}("core.install") vscode-support@build --force`（裝後免重跑 `dev test`；若需刷新母倉投影再執行 `vscode sync`）
4. **雙層文檔同步**：異動 `sdk.py`、組態或擴充點時，同步對齊 `docs/vscode-support/{spec,design,reference,DESIGN_NOTES}.md` 與隨包 `README.md`、`assets/{usage_guide,config_guide}.md`。
