---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/vscode-support/manifest.json"
  - "yscb/source/vscode-support/sdk.py"
  - "yscb/source/vscode-support/module_entry.py"
  - "yscb/source/vscode-support/vscode_support"
  - "yscb/source/vscode-support/extension_src/src"
related_docs:
  - "../README.md"
  - "./spec.md"
  - "./design.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "../core/README.md"
last_updated: "2026-12-26"
---

# `vscode-support` 2.0 模組總覽 (`README`)

`vscode-support`（CLI 別名 `vscode`，公開契約 `yscb.vscode_support.sdk`）為 YS-Codebase 2.0 之 Tier 0 官方 IDE 工作區投影、即時觀測與宣告式 GUI 擴充底座模組，採「純標準庫 Python 靜態工作區投影器 + VS Code 1.89+ 原生路線 A 本地擴充」同倉雙半部架構。

---

## 1. 模組邊界與依賴拓撲

```mermaid
flowchart TD
    CORE["core >= 2.0.0.0 (必選)"]
    VS["vscode-support (Tier 0, pip_dependencies={})"]
    DEV["dev >= 2.0.0.0 (選配: check_validators)"]
    AW["agents-workflow >= 2.0.0.0 (選配: HOW_TO_* 插槽)"]
    KDB["knowledge-db >= 2.0.0.0 (選配: lexicon 詞條)"]
    DOWN["下游業務模組 (contributes/vscode-support.json)"]

    VS --> CORE
    DEV -. "驗證器" .-> VS
    AW -. "速查卡" .-> VS
    KDB -. "詞典" .-> VS
    DOWN -- "ViewProtocol v1 (views / status_bar / json_schemas / diagnostics)" --> VS
```

- **雙半部零執行期依賴**：Python 半部為 100% Python 3.11+ 標準庫（`pip_dependencies = {}`）；TS 本地擴充執行期零第三方 npm 依賴（預編譯單檔 `assets/extension/dist/extension.js < 200 KiB`），開發期 `extension_src/` 與 `node_modules/` 經 `.yscbignore` 排除出正式封包。
- **無擴充優雅退化**：即使未啟用本地擴充或使用其他編輯器，Python 半部產出之 `.vscode/settings.json`、`.vscode/schemas/` 與 Pylance `typings/yscb/` 仍獨立生效。

---

## 2. 模組文檔導航

| 文檔 | `doc_type` | 讀者視角與核心內容 |
| :--- | :--- | :--- |
| [下游使用端規格書 (`spec.md`)](./spec.md) | `coding.spec` | 外部可觀測行為、路線 A 隔離契約、機密保護與 Bug 判準（SSOT） |
| [內部架構與狀態機 (`design.md`)](./design.md) | `coding.design` | `L0 -> L4` 分層、JSONC 詞法修補、SDK 橋接、RPC 四態機與沙盒管線 |
| [精確查表規格 (`reference.md`)](./reference.md) | `coding.reference` | CLI 指令、`VscodeSupportConfig`、`ViewProtocol v1` DTO 與四擴充點 Schema |
| [設計備忘與防坑邊界 (`DESIGN_NOTES.md`)](./DESIGN_NOTES.md) | `coding.adr` | `yscb.py` 遮蔽根治、JSONC 逗號邊界、Dev Container 隔離與 `null`-Overlay 紅線 |
