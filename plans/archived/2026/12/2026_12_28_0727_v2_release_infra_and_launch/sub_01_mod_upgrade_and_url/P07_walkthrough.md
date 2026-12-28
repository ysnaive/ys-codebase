# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. 將 `yscb.py`（`DEFAULT_PROVIDER_URL`、`DEFAULT_SELF_UPDATE_URL`）與 `core`（`CLI_DEFAULT_PROVIDER_URL`、`CLI_DEFAULT_SELF_UPDATE_URL`）預設遠端來源全面切換至 `https://dl.ysnaive.com/yscb`（與 `/yscb.py`）。
  2. 重構 `dev` 模組建置與升版職責：統一由 `dev build <mod> [--release]` 負責開發包與無副作用正式包確定性重現（`module.release://<mod>/<ver>.zip`，絕不清空目錄或修改 `manifest.json`/`index.json`/`.changes/`）；原 `dev release` 更名為 `dev bump`（`[GATED]`、`DEV_BUMP_REF`、`dev.bump_dry_run` 白名單），消除 `build`/`release` 字面重疊。
  3. 根治測試沙盒宿主語系外洩（`DR-S01-01`）：`dev/tester.py::_build_worker_env()` 顯式清空 `YSCB_LOCALE=""` 並將本倉 `yscb/config/core/config.project.json` 語系鏈補齊為 `["zh-TW", "zh", "en"]`。
  4. 同步所有受影響測試、套件與專案層 Skill、以及兩層文件，完成 `@build` 熱部署與 `aw compile` / `aw release`。
- **關鍵設計取捨**：
  - `dev build --release` 強制略過 `clean` 邏輯並以 `write_bytes_through_readonly` 單檔寫入，保護 `module.release://<mod>/` 既有的 `index.json` 與歷史版本 `.zip`。
  - `dev bump` 沿用 `ReleaseModuleInput`/`ReleaseModuleOutput` 與 `DEV_MODULE_RELEASED_EVENT`，維持低耦合且預設順手落出已編譯之 `<ver>.zip`。
- **驗證成果摘要**：
  - 熱部署 `core@build`、`dev@build`、`agents-workflow@build` 後實測：`dev check --all --strict` 10/10 PASS（0F/0W）；`dev test core -j 2` 114/114 PASS；`dev test dev -j 2` 80/80 PASS；`aw compile`（31 skills, 109 artifacts, 0W）與 `aw release --force`（written=109, 0W）；`kdb docs check --strict` 48 篇託管文檔 0E/0W。
  - 人工 UX 驗收已由開發者核准 `[跳過/免測]` 並於 `sub_02` 順帶驗收。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb.py` | Modify | 預設 Provider / Self-Update URL 切換至 `https://dl.ysnaive.com/yscb`（`/yscb.py`） |
| `yscb/source/core/core/surface/cli/entrypoint.py` | Modify | `CLI_DEFAULT_PROVIDER_URL` / `CLI_DEFAULT_SELF_UPDATE_URL` 同步切換至 `https://dl.ysnaive.com/yscb` |
| `yscb/source/core/tests/test_launcher_audit.py` | Modify | 新增 `test_launcher_and_core_default_urls_sync` 雙邊同步與獨立性守門測試 |
| `yscb/config/core/config.project.json` | Modify | 本倉語系回退鏈補齊為 `["zh-TW", "zh", "en"]` |
| `yscb/source/dev/sdk.py` | Modify | `BuildModuleInput` 增 `release: bool = False`、`render_text` 區分正式包標籤、`DEV_RELEASE_REF` 更名 `DEV_BUMP_REF` |
| `yscb/source/dev/dev/models.py` | Modify | 重匯出 `DEV_BUMP_REF` 取代 `DEV_RELEASE_REF` |
| `yscb/source/dev/dev/builder.py` | Modify | `_build_single_module` / `build_modules` 實作 `--release` 無副作用寫入 `module.release://` 且禁刪舊檔 |
| `yscb/source/dev/dev/releaser.py` | Modify | `release_modules` 提示指令改為 `cmd_hint="bump"` |
| `yscb/source/dev/dev/tester.py` | Modify | `_build_worker_env` 顯式清空 `YSCB_LOCALE=""` 隔離宿主工作區語系外洩 |
| `yscb/source/dev/module_entry.py` | Modify | `BuildGroup.build` 更新 `--release` 摘要；`ReleaseGroup.release` 更名為 `bump`（`dev.bump`） |
| `yscb/source/dev/contributes/core.json` | Modify | `dev.release_dry_run` 更新為 `dev.bump_dry_run` 嚴格非萬用正則 |
| `yscb/source/dev/contributes/agents-workflow.json` | Modify | `AGENTS_CLI_GUIDE` slot 巨集更新為 `@{task}("dev.bump")` |
| `yscb/source/dev/tests/test_builder.py` | Modify | 新增 `--release` 確定性重現、零狀態異動、保留歷史檔與 `dev bump` SHA-256 一致性測試 |
| `yscb/source/dev/tests/test_release.py` | Modify | 遷移至 `DEV_BUMP_REF` 並新增 `dev release` 移除、`dev bump --dry-run` 白名單與 `[GATED]` 阻斷測試 |
| `yscb/source/dev/tests/test_progress.py` | Modify | 進度回報測試遷移至 `DEV_BUMP_REF` |
| `yscb/source/dev/tests/test_sdk.py` | Modify | 增補 `DEV_BUMP_REF.task_id == "dev.bump"` 契約斷言 |
| `yscb/source/dev/tests/test_runner.py` | Modify | 新增 `test_worker_env_clears_inherited_host_locale` 防語系洩漏測試 |
| `yscb/source/dev/README.md` | Modify | 同步 `dev build --release`、`dev bump`、`DEV_BUMP_REF` 與白名單說明 |
| `yscb/source/dev/assets/usage_guide.md` | Modify | 同步 `dev.build --release` 與 `dev.bump` 快捷指令卡 |
| `yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md` | Modify | 同步 `dev.bump`、`dev.build --release` 與 `dev.bump_dry_run` |
| `yscb/source/dev/assets/skills/manual-yscb-dev/references/acceptance_and_release.md` | Modify | 同步 Track B `dev.bump` 與 CI `dev.build --release` 重現流程 |
| `yscb/source/dev/assets/skills/manual-yscb-dev/references/sdk_and_cli_contract.md` | Modify | 同步版號晉升指引至 `dev.bump` |
| `yscb/source/agents-workflow/assets/skills/manual-yscb-cli/SKILL.md` | Modify | `[GATED]` 範例由 `dev release --dry-run` 改為 `dev bump --dry-run` |
| `yscb/config/agents-workflow/skills/release-modules/SKILL.md` | Modify | 同步 `dev.bump` 批次發布流程 |
| `yscb/config/agents-workflow/skills/dev-mod-guardrails/references/core.md` | Modify | 同步 `dev.bump` 與 `dev.bump_dry_run` 護欄 |
| `yscb/config/agents-workflow/skills/dev-mod-guardrails/references/dev.md` | Modify | 同步 `dev build --release`、`dev bump` 與 `dev.bump_dry_run` 護欄 |
| `docs/dev/README.md` | Modify | 同步 `dev build --release`、`dev bump` 與 `dev bump --dry-run` 總覽 |
| `docs/dev/spec.md` | Modify | 同步 `dev.bump_dry_run` 正則與 Track B 建置／升版規格 |
| `docs/dev/toolchain.md` | Modify | 同步打包引擎與 `gated_allow_rules` 說明 |
| `docs/dev/reference.md` | Modify | 同步 CLI 矩陣 `dev build --release` 與 `dev bump`（`DEV_BUMP_REF`） |
| `docs/dev/DESIGN_NOTES.md` | Modify | 同步 `DN-03` 與 `DN-09` Fail-Closed `dev.bump_dry_run` 紅線 |
| `docs/core/guide.md` | Modify | 同步維護範例為 `dev change add` + `dev bump` |
| `docs/core/surface.md` | Modify | 同步受控子模式範例為 `dev bump --dry-run` |
| `docs/_project/ARCHITECTURE.md` | Modify | 同步模組貢獻範例為 `dev.bump_dry_run` |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/dev/{README,spec,toolchain,reference}.md`、`docs/core/{guide,surface}.md`、`docs/_project/ARCHITECTURE.md` | 已更新 | 已實讀受影響 `docs/` 並同步所有 `dev build --release`、`dev bump`、`DEV_BUMP_REF` 與 `dev.bump_dry_run` 敘述；`kdb docs check --strict` 0E/0W |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/dev/DESIGN_NOTES.md` | 已更新 | 同步 `DN-03` 與 `DN-09` 之 `dev.bump_dry_run` Fail-Closed 正則紅線 |
| **微觀 (Docstrings)** | `yscb/source/dev/{sdk.py,module_entry.py,dev/builder.py,dev/releaser.py,dev/tester.py}`、`yscb/source/dev/README.md` | 已更新 | 公開 DTO / Task Docstring 與 Why-Driven 註解已同步，零工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core,dev): switch default URLs to dl.ysnaive.com, split dev build --release and dev bump, and isolate sandbox locale
```
