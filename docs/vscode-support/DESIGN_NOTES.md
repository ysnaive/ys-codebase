---
doc_type: "coding.adr"
status: "active"
source_paths:
  - "yscb/source/vscode-support/vscode_support/stub_bridge.py"
  - "yscb/source/vscode-support/vscode_support/jsonc.py"
  - "yscb/source/vscode-support/vscode_support/ext_synthesizer.py"
  - "yscb/source/vscode-support/extension_src/src/safetyRouter.ts"
  - "yscb/source/vscode-support/extension_src/src/rpcClient.ts"
  - "yscb/source/vscode-support/extension_src/src/offlineStore.ts"
  - "yscb/source/vscode-support/extension_src/src/dashboardWebview.ts"
  - "yscb/source/vscode-support/extension_src/src/viewCoordinator.ts"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./design.md"
  - "./reference.md"
last_updated: "2026-12-28"
---

# `vscode-support` 2.0 設計備忘與防坑邊界 (`DESIGN_NOTES`)

本文件僅收錄 `vscode-support` 2.0 中反直覺之跨平台妥協、Pyright 解析優先序與不可打破之安全邊界。

---

## DN-01：為何必須同時寫入 `typings/yscb/__init__.py` 與 `python.analysis.stubPath`

> [!CAUTION]
> 切勿將 SDK 橋接僅加入 `python.analysis.extraPaths` 或省略 `typings/yscb/__init__.py` 與 `<pkg>/__init__.py`！

- **工程根因**：每個 YS-Codebase 2.0 工作區根目錄皆存在啟動腳本 `./yscb.py` 與無 `__init__.py` 之 `./yscb/`。依 Pyright 解析優先序（Step 1 `stubPath` → Step 2a `workspaceRoot` → Step 2b `extraPaths`）與 PEP 420（Regular Package > Single-File Module > Namespace Package），若缺少 `stubPath` Step 1 攔截與實體 `__init__.py`，Pyright 必優先命中 `./yscb.py` 導致所有 `from yscb.<pkg>.sdk import ...` 報錯 `'yscb' is not a package`。

---

## DN-02：單行 JSONC 同偏移雙重零寬度編輯順序

> [!CAUTION]
> 切勿將 `patch_jsonc_top_level` 的編輯排序簡化為僅依 `(start, end)` 降冪而省略原始佇列序號 `seq`！

- **工程根因**：對單行物件如 `{"a": 1}\n` 追加新鍵時，`last_retained.value_end` 與 `close_idx` 落在同一字元偏移（`}`），同時會產生「補逗號 `,`（`seq=0`）」與「插入新鍵區塊（`seq=1`）」兩筆零寬度插入。必須依 `(start, end, seq)` 降冪套用（先插入新鍵區塊、再於同偏移前面補 `,`），否則逗號會被推至新鍵後方造成語法損毀。

---

## DN-03：`TerminalOptions.env` 必須顯式賦值 `null` 而非僅 `delete`

> [!CAUTION]
> 切勿將 `buildSanitizedHumanPtyEnvDelta` 改為 `buildSanitizedBaseEnv` 之鍵刪除語意！

- **工程根因**：Node.js `child_process.execFile({ env })` 為整塊環境替換（`delete clone[k]` 即移除）；但 VS Code `vscode.window.createTerminal({ env })` 為 **Overlay 疊加合併**語意——省略鍵名會保留遠端 PTY Host 與 `terminal.integrated.env.*` 既有繼承變數，唯有顯式賦值 `null` 才會移除該變數。故 28 個 AI/CI 標準鍵與前綴鍵必須顯式寫入 `delta[k] = null`，並於 `TERM=dumb` 時強制補回 `xterm-256color`，確保 `CallerMode` 穩定判定為 `HUMAN_TTY`。

---

## DN-04：Dev Container Bind Mount 跨端 `daemon.json` 與 `npm --no-bin-links`

> [!CAUTION]
> 切勿移除 `rpcClient.ts` 建連前之 `isSameEndpointWorkspace` 校驗與 `PythonExecutableResolver` 實跑探針！

- **工程根因**：在宿主機與 Linux Dev Container 共用 Bind Mount 工作區（含 `--network=host`）時，宿主機啟動之 `daemon.json` 或 macOS/Windows `.venv` 會直接出現在容器掛載內。透過 `realpathSync.native` 比對 `daemon.json.workspace_root === realYscbRoot` 可於 0 次 TCP 建連下隔離異端 Daemon，並以 `execFileSync` 實跑探針跳過跨 OS `ENOEXEC` 直譯器。此外在 Windows 宿主 `virtiofs` 上開發 `extension_src/` 時須以 `npm install --no-bin-links` 安裝開發依賴以避開無 Symlink 權限限制。

---

## DN-05：`.jsonl` 截斷讀取必先於原始 `Buffer` 定位 `0x0A`

> [!CAUTION]
> 切勿先對截斷區塊呼叫 `.toString("utf8")` 再用字串 `.indexOf("\n")` 丟棄殘缺首行！

- **工程根因**：當 `offset > 0` 切在 3-byte 或 4-byte UTF-8 字元中間時，先解碼會產生 U+FFFD 亂碼或錯位；而當單行長度超過讀取視窗（`64 KiB`）時 `Buffer.indexOf(0x0A)` 為 `-1`，須整塊安全丟棄回傳 `[]` 避免將半行誤解析或崩潰。

---

## DN-06：側邊欄 `WebviewView` 右鍵上下文、嚴格 CSP 進度條與背景刷新防自循環

> [!CAUTION]
> 切勿於側邊欄 `WebviewView` 使用 `webview == <id>` 匹配 `webview/context`、於嚴格 CSP 內寫入行內 `style="width:..."`，或在未扣抵自發 RPC 的情況下直接以 `tasks_handled` 遞增觸發全量刷新！

- **工程根因**：
  1. VS Code 內建 `webview == <id>` 僅套用於編輯器 `WebviewPanel`，不套用於側邊欄 `registerWebviewViewProvider`；側邊欄 `webview/context` 選單條件必須匹配節點 `data-vscode-context` 注入之自訂鍵 `yscbViewId == <full_view_id>`。
  2. `style-src 'nonce-...'`（無 `'unsafe-inline'`）會靜默剝離 HTML 元素的行內 `style="width:..."`，導致柱狀圖與進度條全寬顯示；所有動態寬度條須改採內聯 SVG `<rect width="..."/>` 呈現屬性。
  3. 擴充背景呼叫 `vscode_view`/`vscode_diagnostics` 亦會推進 Daemon `tasks_handled`，`DaemonRefreshTracker` 必先以 `recordSelfDispatch()` 預扣自發額度，僅在外部 CLI／Agent 產生 `externalDelta > 0` 時觸發增量刷新，徹底杜絕每輪心跳自循環。
