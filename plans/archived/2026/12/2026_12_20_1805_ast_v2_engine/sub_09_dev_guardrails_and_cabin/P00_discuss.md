# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Dev 2.0 守門補齊、Tier 1 測試沙盒加固與開發艙純 Day-0 瘦身 (`sub_09_dev_guardrails_and_cabin`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：作為 2.0 基座加固最後一波（Wave H3），補齊 Dev 2.0 全部 P0/P1 守門缺口（`config/dev` `core` 豁免、`contributes/*.json` 驗證、Daemon 安全 AST 規則、`check_validators` 擴充點、Tier 1 測試沙盒與 `TestRequirement.VENV`、`releaser` 健壯性），將 `bootstrap_cabin.py` 瘦身為純 Day-0 冷種工具，並在 `core_v2/` 完成全套 dogfooding 總驗收。
- **核心目標**：讓 `dev check --all`、`dev test dev --all-scopes`、`dev test ast --all-scopes`、`dev release-check core/dev/ast` 與 `verify_repo_meta.py` 全數 0 失敗 0 跳過，徹底為 Wave 2（`agents-workflow 2.0`、`knowledge-db 2.0`、`vscode-support 2.0`、`gdrive-support 2.0`）築牢工程守門。
- **既有組件復用與查重 (Reuse Discovery)**：復用 Core 2.0 `contributes/_schema.json` 與 `core.schema.inspect` 驗證 `contributes/*.json`；比照 `ast` `post_parse_tasks` 模式於 `DevModule` 宣告 Contributes 2.0 `check_validators` 擴充點；復用 `_NoSymlinkEnvBuilder` 解決 Linux virtiofs `lib64` 符號連結限制。
- **邊界排除 (Explicitly Excluded)**：不修改 `core` / `ast` 源碼（除確認 `dev check --all` 與整合測試通過外）、不實作 `dev clean`（P2 延後）、不觸碰 1.x 主線與 `.vscode/settings.json`。
- **架構影響範圍**：`core_v2/yscb/source/dev/`、`core_v2/yscb/config/dev/config.project.json`、`core_v2/_meta/{bootstrap_cabin.py,verify_repo_meta.py,README.md,sub_module_design/dev/dev.md}`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** **消除 `--no-check` 拐杖 (`C1`)**：於 `core_v2/yscb/config/dev/config.project.json` 宣告 `core` 微內核豁免清單，確保 `dev check core`、`dev check --all`、`dev build core` 與 `dev release-check core` 全線 0 FAIL。
- **[P00:DR-02]** **恢復 v1 靜態守門深度 (`C2` + P1)**：補回 `contributes/<target>.json` 語法與 Schema 驗證、Daemon 安全 AST 規則（未受管 Thread / Daemon 殺手 API / `global` / `sdk.py` 純度 / Tier 1 第三方依賴宣告）與真實他模組包名跨模組匯入檢測。
- **[P00:DR-03]** **泛型 `check_validators` 擴充點**：對接未來 `aw compile` / `aw plan check` 掛載 `dev check` 之規格，以純 Contributes 2.0 介面宣告於 `yscb.dev.sdk`。
- **[P00:DR-04]** **Tier 1 測試沙盒與純 Day-0 開發艙 (`C3`)**：啟用 `TestRequirement.VENV`、修復共享 `venv_group` 查表與多 `site_packages_dirs` 掛載、以裸宿主 Python 執行 Tier 1 的 `run_cli`/`run_yscb`、於 `sandbox_provisioner.py` 補 `_NoSymlinkEnvBuilder` 與 `configurable/*.tmpl` 部署；將 `bootstrap_cabin.py` 瘦身為純 Day-0 冷種工具（已有 `core`+`dev` 時導向 `dev build` + `install @build`）。

---

## 3. 開放議題與確認紀錄

- 開發者已確認 `sub_09` 範疇與 `core_v2/` 實機 dogfooding 總驗收要求；收口後交付統一 Windows 原生實機驗收指令。
