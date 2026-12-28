---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/dev/manifest.json"
  - "yscb/source/dev/module_entry.py"
  - "yscb/source/dev/sdk.py"
  - "yscb/source/dev/contributes/core.json"
  - "yscb/source/dev/contributes/agents-workflow.json"
  - "yscb/source/dev/dev/scaffold.py"
  - "yscb/source/dev/dev/models.py"
related_docs:
  - "./spec.md"
  - "./toolchain.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "../_project/OVERVIEW.md"
  - "../core/README.md"
last_updated: "2026-12-28"
---

# `dev 2.0` 模組總覽

`dev` 是 YS-Codebase 2.0 的官方 **Tier 0** 開發者工具鏈模組（100% Python 3.11+ 標準庫、零第三方依賴、零 `git` 子行程耦合），負責生態系模組從腳手架建置、靜態憲法守門、確定性三契約封裝、二層隔離沙盒測試，到宣告式變更集與純淨發布之全生命週期治理。

---

## 1. 閱讀導航

| 文檔 | 類型 | 讀者視角與核心內容 |
| :--- | :--- | :--- |
| [下游規格書 (`spec.md`)](./spec.md) | `coding.spec` | 下游模組作者行為 SSOT：14 支指令預期行為、`dev check` 憲法與 UX 規則、`dev test` 沙盒／軌道／超時、`@build` 白名單與 Track B 發布管線 |
| [工具鏈內部設計 (`toolchain.md`)](./toolchain.md) | `coding.design` | 維護者視角：AST 靜態檢查與雙層快取、確定性契約建置器、沙盒配給與 Worker 橋接、變更集折疊與 DAG 發布交易引擎 |
| [精確查表規格 (`reference.md`)](./reference.md) | `coding.reference` | 查表視角：14 支 CLI 完整旗標、47 條 `dev check` 規則代碼、`DevConfig` 欄位、`dev.testing` API、`check_validators` 擴充點與公開 SDK |
| [設計備忘與防坑邊界 (`DESIGN_NOTES.md`)](./DESIGN_NOTES.md) | `coding.adr` | 修改 `dev` 前必讀：跨平台確定性 Zip、宣告式豁免、零墓碑契約、`ResourceWarning`、`virtiofs` 與 `gated_allow_rules` 紅線 |
| [專案全域總覽](../_project/OVERVIEW.md) / [Core 2.0 總覽](../core/README.md) | `coding.overview` | 專案宏觀拓撲與 Core 2.0 微內核底座契約 |

---

## 2. 靜態邊界與模組布局

- **依賴邊界**：僅允許匯入 Python 3.11+ 標準庫、`core.surface.sdk` 與 `core.surface.sdk.advanced`（零內部 `core.*` 豁免）。
- **純契約公開 SDK（`yscb.dev.sdk`）**：`yscb/source/dev/sdk.py` 為所有公開 Input/Output DTO、強型別組態（`DevConfig`）、擴充點（`DEV_EXTENSION_POINTS`）、14 支 `TaskRef` 與領域事件（`DEV_MODULE_RELEASED_EVENT`）的唯一真理來源；內部 `dev/models.py` 統一由 `yscb.dev.sdk` 轉匯出，避免雙載入導致類別身分分裂。
- **零下游發布管線假設**：`dev bump` 僅負責升版組態更新、將純淨 `<ver>.zip` 與雙軌 `index.json` 寫入 `module.release://` 並依依賴 DAG 順序發射 `DEV_MODULE_RELEASED_EVENT`；無副作用重現打包由 `dev build --release` 承接，遠端推送與版控完全交由下游訂閱者或 CI 解耦承接。

| 路徑 | 職責邊界 |
| :--- | :--- |
| `module_entry.py` | 宣告 `DevModule`（`id = "dev"`）與 7 個 `TaskGroup`（共 14 支 CLI 任務及 1 支非 CLI 健檢探針 `dev.health_check`，皆採 `HYBRID`），維護行程內 `_py_audit_cache` |
| `sdk.py` / `dev/models.py` | 公開純契約 SSOT（`yscb.dev.sdk`）與 `CORE_COMPILE_CONTRACTS_REF` 內部契約編譯請求 DTO |
| `dev/scaffold.py` | `dev create` 骨架引擎，純 `ScopedVfs` 建立最小 Core 2.0 模組（`manifest.json` 經唯讀穿隧寫入） |
| `dev/discovery.py` | `module.source://` 掃描、`.yscbignore` 預編譯（`CompiledExcludePatterns`）、區段級 POSIX glob 與 PEP 503/440 解析 |
| `dev/checker.py` / `dev/ast_rules.py` | 47 條六大類別無特例靜態規則（含 `--all` 啟動器靜態守門）、雙層稽核快取、`core.compile_contracts` 與外部 `check_validators` 調度 |
| `dev/builder.py` | 三契約記憶體編譯與跨平台確定性 Zip 封裝（`@build.zip` 保留 `tests/`；發布 `.zip` 排除 `tests/` 且 ≤ 20 MiB） |
| `dev/tester.py` / `dev/sandbox_provisioner.py` | 四階段兩段式（Parallel → Serial）隔離測試調度、最小依賴閉包模板、Tier 1 影子 venv 與滾動清理 |
| `dev/testing/` | 隔離 Worker 子行程橋接層（三軸宣告、三層測試基類、Auto-Contract 2.0、`-k` 布林篩選、強型別斷言） |
| `dev/releaser.py` | `.changes/*.json` 變更集折疊、`manifest.json` 穿隧編修、DAG 純淨發布交易與 `index-patch` |

---

## 3. 擴充貢獻與核心組態摘要

- **`contributes/core.json`**：貢獻 `module.release://`（映射 `yscb://release`）、`spaces.readonly`（保護 `module.release://**` 與 `module.source://*/manifest.json`，僅 `dev` 經唯讀穿隧寫入）、兩條 Fail-Closed `gated_allow_rules`（預放行純本機 `install <mod>@build` 熱部署與零寫入 `dev bump --dry-run`），以及 `health_checks.source_hygiene`（註冊 `dev.health_check` 供 `yscb doctor` 聚合）。
- **`contributes/agents-workflow.json`**：註冊 `manual-yscb-dev` 技能（採 1 Hub `SKILL.md` + 4 份 `references/`：`sdk_and_cli_contract.md`、`contributes_and_skill_packs.md`、`testing_and_sandbox.md`、`acceptance_and_release.md` 之漸進式揭露架構，並內含 `has_skill="standards-docs"` 條件編譯守門），並注入 `HOW_TO_YSCB_MODULES`、`HOW_TO_CONFIG_MODULES` 與 `AGENTS_CLI_GUIDE` 插槽。
- **`contributes/dev.json` 擴充點**：提供 `check_validators`（`MergeStrategy.EXTEND`），允許下游模組註冊外部 `dev check` 驗證任務；完整規格與 `DevConfig` 預設值見 [精確查表規格](./reference.md)。
