# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：建立 YS-Codebase 2.0 單一整合 CI/CD 發布流水線（`.github/workflows/release-pipeline.yml` + `scripts/ci_release_pipeline.py`）、完成 9 大第一方模組（7 項 `2.0.0.0` + `gcp-support`/`gdrive-workspace` `1.0.0.0`）與 `yscb.py` 首發記帳、建立 `reports/` 第 4 層里程碑報告目錄與 `reports/2026-12-28_v2.0.0.0_launch.md`（含重測 `conan_2015` 零環境稅實測數據）、封存 `origin/legacy/1.x` 並將 `main` Fast-Forward 至 `core_v2` 觸發 OIDC/WIF 正式上架 `gs://dl.ysnaive.com/yscb/`。
- **關鍵設計取捨**：
  - 採 `ubuntu-latest` Python 3.11 單一整合三階段流水線（無新版本即 Skipped、自動偵測 `index-only patch`、策略 II 雲端優先＋本輪待發覆蓋裝載、平行驗證＋固定點依賴拓撲阻斷 Cascade Hold、逐檔上傳禁用 `rsync --delete`）。
  - 根治 3 項發版乾跑暴露之實戰缺陷：`dev bump --all` 僅依硬依賴建 DAG（容許 Contributes 2.0 雙向 `optional`）、Python 3.11 f-string 反斜線詞法回退掃描、及 `agents-workflow`／`agents-workflow-coding` E2E 沙盒語系鎖定 `zh-TW`。
  - 母倉維持 `./yscb/release` 正式版 dogfooding，僅開發中模組採 `@build`；LTS 維護發布列入 `plans/roadmap/lts_maintenance_branch_release.md`。
- **驗證成果摘要**：GitHub Actions `core_v2 @ 3640e6ac` 與 `main @ 3ea3530b` 全 10/10 綠燈通過並成功上架 GCS；線上 `https://dl.ysnaive.com/yscb/` 20/20 物件 HTTP `200` 且 SHA-256 100% 位元一致；`ci_release_pipeline.py detect` 回報 `has_work: false`；`/tmp/yscb-e2e-live` Clean-Room 下游 `curl` → `init` → `install`（連帶 Tier 1 `ast` `.venv`）→ `ast outline` → `aw release` → `kdb docs list` → `self-update` 全過；`kdb docs check --strict` 48/48 0E/0W。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `.github/workflows/release-pipeline.yml` | New | 2.0 單一整合三階段發布流水線（`detect` → `verify` → `main` WIF `publish`） |
| `.github/workflows/ci.yml` | Delete | 移除舊 1.x CI Workflow |
| `.github/workflows/release-publish.yml` | Delete | 移除舊 1.x 孤兒分支發布 Workflow |
| `scripts/ci_release_pipeline.py` | New | 純標準庫 CI 偵測、策略 II 依賴裝載、模組驗證與 Cascade Hold 發布規劃器 |
| `CHANGELOG.md` | Modify | 定稿 `2.0.0.0` 首發摘要、9 模組清單與 `reports/2026-12-28_v2.0.0.0_launch.md` 直連 |
| `reports/README.md` | New | 建立 `reports/` 時間凍結里程碑報告目錄約定與索引 |
| `reports/2026-12-28_v2.0.0.0_launch.md` | New | 撰寫 YS-Codebase 2.0.0.0 演進歷程、`v0 → v1 → v2 → v2-en` 量化實證與首發產物清冊 |
| `plans/roadmap/lts_maintenance_branch_release.md` | New | 新增歷史分支 `lts/*` 維護發布長期提案 |
| `plans/roadmap/TODO.md` | Modify | 新增 `TODO-49`（`aw` 支援 `@{dynamic}` 動態統計巨集） |
| `yscb.config.json` | Modify | 母倉全 9 模組切換至 `./yscb/release` 首發正式版 dogfooding |
| `yscb/config/agents-workflow/skills/release-modules/SKILL.md` | Modify | 對齊 2.0 發布流水線、`dev index-patch` 與本地正式版 dogfooding 流程 |
| `yscb/config/gdrive-workspace/config.project.json` | Modify | `default_branch` 改為 `main` |
| `yscb/release/core/index.json` | New | `core@2.0.0.0` 首發帳本 |
| `yscb/release/dev/index.json` | New | `dev@2.0.0.0` 首發帳本 |
| `yscb/release/ast/index.json` | New | `ast@2.0.0.0` 首發帳本 |
| `yscb/release/knowledge-db/index.json` | New | `knowledge-db@2.0.0.0` 首發帳本 |
| `yscb/release/agents-workflow/index.json` | New | `agents-workflow@2.0.0.0` 首發帳本 |
| `yscb/release/agents-workflow-coding/index.json` | New | `agents-workflow-coding@2.0.0.0` 首發帳本 |
| `yscb/release/vscode-support/index.json` | New | `vscode-support@2.0.0.0` 首發帳本 |
| `yscb/release/gcp-support/index.json` | New | `gcp-support@1.0.0.0` 首發帳本 |
| `yscb/release/gdrive-workspace/index.json` | New | `gdrive-workspace@1.0.0.0` 首發帳本 |
| `yscb/source/dev/dev/releaser.py` | Modify | `_topological_sort_modules` 改僅依硬依賴 `dependencies` 建 DAG |
| `yscb/source/dev/dev/ast_rules.py` | Modify | 新增 Python 3.11 語法失敗回退掃描器 `_scan_py311_fstring_backslashes_text` |
| `yscb/source/dev/tests/test_release.py` | Modify | 新增雙向 `optional` 依賴 `dev bump --all` 回歸測試 |
| `yscb/source/dev/tests/test_checker.py` | Modify | 對齊 Python 3.11 與 3.12+ `PY311_FSTRING_BACKSLASH` 跨版本檢核斷言 |
| `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py` | Modify | `TestPlanEngineAndBacklogE2E.setUp` 鎖定 `zh-TW` 沙盒語系 |
| `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` | Modify | 鎖定 `zh-TW` 沙盒語系並補齊 `prepare_iterate_dev` 骨架雙斷言 |
| `yscb/source/gcp-support/manifest.json` | Modify | 經 `dev bump` 升版至 `1.0.0.0` |
| `yscb/source/gdrive-workspace/manifest.json` | Modify | 對齊 `gcp-support >=1.0.0.0` 並經 `dev bump` 升版至 `1.0.0.0` |
| `docs/_project/OVERVIEW.md` | Modify | `§4` 補入 `reports/` 里程碑報告載體定位 |
| `docs/dev/spec.md` | Modify | `§4` 同步 `dev bump` 僅依硬依賴 `dependencies` 拓撲排序契約 |
| `docs/dev/toolchain.md` | Modify | 同步 `§1.1` Python 3.11 回退掃描器與 `§4` 硬依賴 DAG 圖示 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/_project/OVERVIEW.md`、`docs/dev/spec.md`、`docs/dev/toolchain.md`（另實讀 `docs/gcp-support/README.md`、`docs/gdrive-workspace/README.md` 確認免更） | 已更新 | 實讀全部 6 篇候選文檔，同步硬依賴 DAG、3.11 回退掃描器與 `reports/` 載體定位；`kdb docs check --strict` 48/48 0E/0W |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/dev/DESIGN_NOTES.md` | 免更 | 已實讀確認既有 DN-01~DN-09 與現況完全一致，無新增反直覺妥協 |
| **微觀 (Docstrings)** | `yscb/source/dev/dev/releaser.py`、`yscb/source/dev/dev/ast_rules.py`、`scripts/ci_release_pipeline.py` | 已更新 | 新增與修改函式皆具清楚職責說明，零工單編號與除錯殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試與線上 Clean-Room 端到端驗證全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
docs(plan): sync dev/overview docs and archive v2.0.0.0 release infra & launch plan
```
