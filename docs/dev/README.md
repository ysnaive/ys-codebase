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
  - "./toolchain.md"
  - "./DESIGN_NOTES.md"
  - "../_project/OVERVIEW.md"
  - "../core/README.md"
last_updated: "2026-12-26"
---

# `dev 2.0` 模組架構總覽

`dev` 是 YS-Codebase 2.0 的官方 **Tier 0** 開發者工具鏈模組（100% Python 3.11+ 標準庫、零第三方依賴、零 `git` 子行程耦合），負責生態系模組從腳手架建置、靜態憲法守門、確定性契約打包、二層隔離沙盒測試，到宣告式變更集與純淨發布之全生命週期治理。

> 深入內部機制請參閱 [工具鏈內部設計手冊](./toolchain.md)；修改高風險不變量前請先查閱 [設計備忘與防坑邊界](./DESIGN_NOTES.md)。專案宏觀背景見 [全域總覽](../_project/OVERVIEW.md) 與 [Core 2.0 微內核總覽](../core/README.md)。

---

## 1. 靜態邊界與模組布局

- **依賴邊界**：僅允許匯入 Python 標準庫、`core.surface.sdk` 與 `core.surface.sdk.advanced`（零內部 `core.*` 豁免）。
- **純契約公開 SDK（`yscb.dev.sdk`）**：`yscb/source/dev/sdk.py` 為所有公開 DTO、強型別組態（`DevConfig`）、擴充點規格（`DEV_EXTENSION_POINTS`）、14 支 `TaskRef` 與領域事件（`DEV_MODULE_RELEASED_EVENT`）的唯一真理來源；內部 `dev/models.py` 統一由 `yscb.dev.sdk` 轉匯出，避免模組雙載入導致類別身分分裂。
- **零下游發布管線假設**：`dev release` 僅負責將純淨 `<ver>.zip` 與雙軌 `index.json` 寫入 `module.release://`，並依依賴 DAG 順序發射 `DEV_MODULE_RELEASED_EVENT`；遠端推送、版控與外部儲存交由下游事件訂閱者解耦承接。

| 路徑 | 職責邊界 |
| :--- | :--- |
| `module_entry.py` | 宣告 `DevModule`（`id = "dev"`）與 7 個 `TaskGroup`（共 14 支 CLI/SDK 任務），維護行程內 `_py_audit_cache` |
| `sdk.py` / `dev/models.py` | 公開契約 SSOT（`yscb.dev.sdk`）與 `CORE_COMPILE_CONTRACTS_REF` 內部編譯請求 DTO |
| `dev/scaffold.py` | `dev create` 骨架引擎，純 `ScopedVfs` 寫入最小 2.0 模組（`manifest.json` 經唯讀穿隧寫入） |
| `dev/discovery.py` | 共用 `module.source://` 掃描、`.yscbignore` 解析與區段級 POSIX glob 匹配 |
| `dev/checker.py` / `dev/ast_rules.py` | 46 條六大類別無特例靜態規則（含工作區啟動器靜態守門）、`core.compile_contracts` 契約驗證與外部 `check_validators` 調度 |
| `dev/builder.py` | 三契約編譯與記憶體確定性 Zip 封裝（`@build.zip` 保留 `tests/`；發布 `.zip` 排除 `tests/` 且 ≤ 20 MiB） |
| `dev/tester.py` / `dev/sandbox_provisioner.py` | 四階段兩段式（Parallel → Serial）測試調度、單模組閉包模板配給、Tier 1 影子 venv 與滾動清理 |
| `dev/testing/` | 隔離 Worker 子行程橋接層（三軸宣告、三層基類、Auto-Contract 2.0、`-k` 布林篩選、強型別斷言） |
| `dev/releaser.py` | `.changes/*.json` 變更集折疊、`manifest.json` 穿隧編修、DAG 純淨發布交易與 `index-patch` |

---

## 2. 擴充貢獻與強型別組態 (`DevConfig`)

- **`contributes/core.json`**：貢獻 `module.release://`（指向 `yscb://release`）、`spaces.readonly`（保護 `module.release://**` 與 `module.source://*/manifest.json`，由 `dev` 經 `ScopedVfs.*_through_readonly()` 穿隧寫入），以及兩條 `gated_allow_rules`（放行本機 `@build` 熱部署與零寫入 `dev release --dry-run` 免 `--approve` 權杖）。
- **`contributes/agents-workflow.json`**：註冊 `manual-yscb-dev` 技能並注入 `HOW_TO_YSCB_MODULES`、`HOW_TO_CONFIG_MODULES` 與 `AGENTS_CLI_GUIDE` 插槽。
- **`DEV_EXTENSION_POINTS`（`check_validators`）**：允許下游模組透過 `contributes/dev.json` 註冊外部 `dev check` 驗證任務（`MergeStrategy.EXTEND`），於非 `--static-only` 模式下按 `trigger_contributes_targets` 觸發。

| `config://dev` 區段 | 組態型別 | 核心欄位與預設值 |
| :--- | :--- | :--- |
| `check` | `CheckConfig` | `rule_overrides`（預設豁免 `dev/testing/*.py` 橋接與 `dev/tester.py` 執行緒池）、`rule_severities`（`FAIL` / `WARN` / `OFF`） |
| `test` | `TestConfig` | `max_kept_sandboxes = 3`、`default_timeout_sec = 300.0`、`default_jobs = 0`（自動上限 8） |
| `release.retention` | `ReleaseRetentionConfig` | `max_revisions_per_triplet = None`、`max_triplets = None`（預設全版本保留不刪檔） |

---

## 3. CLI 指令與公開 SDK 矩陣

14 支任務均採 `DispatchMode.HYBRID`，並暴露對應常數於 `yscb.dev.sdk`：

| CLI 指令 | `TaskId` / SDK `TaskRef` | 安全分級 | 職責摘要 |
| :--- | :--- | :---: | :--- |
| `dev create <name> [--desc]` | `dev.create` (`DEV_CREATE_REF`) | `CONDITIONAL` | 建立 `module.source://<name>/` 標準 2.0 骨架（禁止保留 ID） |
| `dev check [name] [-a] [--static-only] [--strict]` | `dev.check` (`DEV_CHECK_REF`) | `SAFE` | 執行 46 條六類靜態規則、三契約編譯、外部驗證器與 `--all` 工作區啟動器靜態守門 |
| `dev build [name] [-a] [--no-clean] [--no-check]` | `dev.build` (`DEV_BUILD_REF`) | `CONDITIONAL` | 預檢、編譯三契約並輸出確定性 `module.build://<mod>/<ver>.build.zip` |
| `dev test [name] [-a] [--e2e\|--stress\|--perf\|--manual\|--full\|--all-scopes] [--network] [-k] [--list]` | `dev.test` (`DEV_TEST_REF`) | `SAFE` | 執行二層隔離沙盒測試、Auto-Contract 2.0 與強制 `-W error::ResourceWarning` |
| `dev change add <mod> --{major\|minor\|patch\|revision} -m "..." [--urgency]` | `dev.change.add` (`DEV_CHANGE_ADD_REF`) | `CONDITIONAL` | 寫入獨立無衝突碎片 `<mod>/.changes/<ts>_<rand6>.json` |
| `dev change list [mod]` | `dev.change.list` (`DEV_CHANGE_LIST_REF`) | `SAFE` | 列出待消費碎片並預覽折疊後目標 `SemVer4` 版號 |
| `dev change clear <mod>` | `dev.change.clear` (`DEV_CHANGE_CLEAR_REF`) | `GATED` | 清空指定模組未發布之 `.changes/` 碎片 |
| `dev manifest show <mod>` | `dev.manifest.show` (`DEV_MANIFEST_SHOW_REF`) | `SAFE` | 唯讀檢視 `manifest.json` 欄位與依賴 |
| `dev manifest set <mod> [--description\|--entry\|--venv-group\|--clear-venv-group\|--eager-warmup]` | `dev.manifest.set` (`DEV_MANIFEST_SET_REF`) | `CONDITIONAL` | 穿隧修改非版號欄位並重鎖（刻意不提供 `version` 旗標） |
| `dev manifest dep <mod> <dep> [constraint] [--optional] [--hint] [--remove]` | `dev.manifest.dep` (`DEV_MANIFEST_DEP_REF`) | `CONDITIONAL` | 穿隧維護 `dependencies` 或 `optional`（`{"version", "hint"}`） |
| `dev manifest pip <mod> <pkg> [constraint] [--remove]` | `dev.manifest.pip` (`DEV_MANIFEST_PIP_REF`) | `CONDITIONAL` | 穿隧維護 `pip_dependencies`（嚴驗 PEP 503/440） |
| `dev release-check [mod] [-a] [--with-tests] [--all-scopes]` | `dev.release_check` (`DEV_RELEASE_CHECK_REF`) | `SAFE` | 驗證 Gate 1 靜態合規、Gate 2 變更集、Gate 3 版號單調性與選配測試 |
| `dev release [mod] [-a] [--dry-run] [--with-tests] [--all-scopes] [--sync-launcher]` | `dev.release` (`DEV_RELEASE_REF`) | `GATED` | 依 DAG 序升版打包、更新 `index.json`、選配同步 `yscb.py` 並發射事件 |
| `dev index-patch <mod> --ver <v> [--status] [--yanked\|--no-yanked] [--urgency] [--summary] [--dep]` | `dev.index_patch` (`DEV_INDEX_PATCH_REF`) | `GATED` | 穿隧修補 `module.release://<mod>/index.json` 並重算 `versions` |

- **公開領域事件**：`DEV_MODULE_RELEASED_EVENT`（事件名 `dev.module_released`，`ordered=True`，載荷 `ModuleReleasedEventPayload` 含 `module_id`、`old_version`、`new_version`、`zip_uri`、`index_uri`、`sha256`、`urgency`、`summary`、`pruned_versions`）。
