# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件受開發者顯式授權啟動 `code.iterate` 高頻短循環源碼開發流程：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行（`<= 100 LOC`）修訂上限。
- **強制底線**：全程維持「零臆測（Zero Speculation）」、「零敷衍修補（Zero Shallow Patches）」、第一方架構邊界隔離與實機回歸測試紀律；高頻迭代結束後直通 `code.p06`（全量 `REV-XX` 追溯測試與開發者簽核）及 `code.p07`（雙層文檔對齊結案）。
- **授權範圍與目標**：
  - 建立 YS-Codebase 2.0 單一整合發布流水線（`.github/workflows/release-pipeline.yml` 與純標準庫腳本 `scripts/ci_release_pipeline.py`），取代舊 1.x `ci.yml` 與 `release-publish.yml`。
  - 落實開發者拍板規則：`ubuntu-latest` Python 3.11、無新版本即 Skipped、支援 `index-only patch` 自動同步、策略 II 依賴裝載（雲端優先 + 本輪待發覆蓋）、單模組通過即發布 + 依賴拓撲阻斷保護、WIF 逐檔上傳 `gs://dl.ysnaive.com/yscb/`（禁用 `rsync --delete`）。
  - 定稿 `CHANGELOG.md` 2.0.0.0 摘要、修正 `yscb/config/gdrive-workspace/config.project.json` `default_branch` 為 `main`、新增歷史分支 LTS 維護發布 Roadmap 提案、設定 `gcp-support`/`gdrive-workspace` 初版目標為 `1.0.0.0`（含依賴對齊）。
  - 經開發者顯式當輪授權後執行 9 模組首發 `dev bump`、先推 `core_v2` 乾跑驗證、封存 `origin/legacy/1.x`、Fast-Forward 取代 `main` 觸發正式上架，並以潔淨沙盒實測 `https://dl.ysnaive.com/yscb/`。

---

## 1. 迭代紀錄清單 (Short-Cycle Iterations)

### [REV-01] 建立 2.0 單一整合發布流水線、定稿 CHANGELOG 與 LTS Roadmap
- **異動檔案**：
  - `.github/workflows/release-pipeline.yml`（新增，取代移除之舊 1.x `.github/workflows/ci.yml` 與 `.github/workflows/release-publish.yml`）
  - `scripts/ci_release_pipeline.py`（新增純標準庫 CI 偵測／策略 II 依賴裝載／驗證／拓撲阻斷發布規劃器）
  - `yscb/config/gdrive-workspace/config.project.json`（`default_branch` 由 `core_v2` 改為 `main`）
  - `yscb/source/gdrive-workspace/manifest.json`（透過 `dev manifest dep` 將 `gcp-support` 依賴更新為 `>=1.0.0.0`）
  - `CHANGELOG.md`（定稿 `2.0.0.0` 正式架構首發摘要與 9 模組版號清單）
  - `plans/roadmap/lts_maintenance_branch_release.md`（新增歷史分支 LTS `revision+1` 維護發布長期提案）
- **變更摘要**：
  - 建立三階段單一整合 Workflow（`detect` → `verify` matrix `fail-fast: false` → `publish`），限定僅 `refs/heads/main` 的 `push` / `workflow_dispatch` 觸發 WIF 認證與 `gcloud storage cp` 逐檔上傳（禁用 `rsync --delete`）。
  - 實作純標準庫 `scripts/ci_release_pipeline.py`：支援無新版本跳過（Skipped）、`index-only patch` 自動同步、歷史版本不可變欄位防竄改與防回退、策略 II 依賴裝載（雲端優先＋本輪待發覆蓋）、`dev check --strict` + `dev build --release` SHA-256 核對 + `dev test --all-scopes`、以及固定點依賴拓撲阻斷保護（Cascade Hold）。
  - 完成 `gdrive-workspace` `default_branch` 與 `gcp-support >=1.0.0.0` 依賴對齊、`CHANGELOG.md` 定稿及 LTS Roadmap 建檔。
- **實機驗證結果**：
  - `python yscb.py dev check --all --strict`：10/10 PASS（`fails=0, warns=0`）
  - `python yscb.py kdb docs check --strict`：48/48 託管文檔通過（`errors=0, warns=0`）
  - `python yscb.py dev test gdrive-workspace -j 2`：28/28 PASS
  - `python yscb.py aw roadmap list`：正確辨識 `lts_maintenance_branch_release.md`
  - `scripts/ci_release_pipeline.py` 合成測試全過（Day-0 空雲端、部分失敗＋依賴拓撲阻斷、全部通過拓撲排序、版本最新 Skipped、`index-only patch`、不可變 `sha256` 竄改攔截）且實測連線 `https://dl.ysnaive.com/yscb` `detect` 正常回報 `launcher_pending=true`（`2.0.0.0`、`detect_errors={}`）

### [REV-02] 修復 `dev` 發布 DAG 誤將雙向 `optional` 視為硬環，並完成首發 9 模組 `dev bump`
- **異動檔案**：
  - `yscb/source/dev/dev/releaser.py`（`_topological_sort_modules` 改僅依硬依賴 `dependencies` 建 DAG，雙向 `optional` 軟貢獻不再誤報環）
  - `yscb/source/dev/tests/test_release.py`（新增 `test_bump_all_allows_mutual_optional_dependencies` 回歸測試）
  - `yscb/source/gcp-support/manifest.json`、`yscb/source/gdrive-workspace/manifest.json`（由 `dev bump` 升版至 `1.0.0.0` 並重新鎖定唯讀）
  - `yscb/release/<mod>/index.json`（9 份首發帳本：`core`/`dev`/`ast`/`knowledge-db`/`agents-workflow`/`agents-workflow-coding`/`vscode-support` 為 `2.0.0.0`，`gcp-support`/`gdrive-workspace` 為 `1.0.0.0`）
  - `yscb/config/agents-workflow/skills/release-modules/SKILL.md`（對齊 2.0 發布流水線、`dev index-patch`、保留 `@build` 不覆寫 `yscb.config.json` 與 `ci_release_pipeline.py detect` 預檢）
- **變更摘要**：
  - 根治 `dev bump --all` 遇到 Contributes 2.0 雙向 `optional` 貢獻（`agents-workflow` ↔ `vscode-support` ↔ `knowledge-db`）誤觸 `Cyclic module dependency detected` 的缺陷，並熱部署 `dev@build`。
  - 經開發者當輪授權執行 `dev bump --all --sync-launcher`，依 DAG 順序機械產出 9 模組首發帳本與純淨 `.zip`（`.zip` 受 `.gitignore` 隔離不入倉），並同步 `module.release://yscb.py` 與 `.sha256`。
- **實機驗證結果**：
  - `python yscb.py dev test dev -j 2`：81/81 PASS（含新補雙向 `optional` 回歸測試）
  - `python yscb.py dev bump --all --sync-launcher`：9/9 `[RELEASED]` + `[OK] Synced launcher -> module.release://yscb.py`
  - `python3 scripts/ci_release_pipeline.py detect --remote-url https://dl.ysnaive.com/yscb`：精準偵測 9/9 待發布模組 + `launcher_pending=true`、`detect_errors={}`
  - `python yscb.py dev check --all --strict`：10/10 PASS（`fails=0, warns=0`）

### [REV-03] 切換母倉正式版 Dogfooding 並推送 `origin/core_v2` 執行 CI 乾跑驗證
- **異動檔案**：
  - `yscb.config.json`（全 9 模組由 `.build` 切換為本地 `./yscb/release` 正式版：`7 × 2.0.0.0` + `2 × 1.0.0.0`）
  - `yscb/config/agents-workflow/skills/release-modules/SKILL.md`（同步對齊母倉本地 `./yscb/release` 正式版 dogfooding 流程）
- **變更摘要**：
  - 經開發者顯式授權執行 `install core dev ast knowledge-db agents-workflow agents-workflow-coding vscode-support gcp-support gdrive-workspace --force`，讓本母倉直接 dogfooding 剛產出之 2.0.0.0 / 1.0.0.0 正式版；同步 `aw compile && aw release --force`。
  - 提交 `REV-01`~`REV-03` 全部變更（含 9 份 `yscb/release/<mod>/index.json`、新 `release-pipeline.yml`、`scripts/ci_release_pipeline.py`、`CHANGELOG.md`、`yscb.config.json`、LTS Roadmap 與 `TODO-49`）並推送 `origin/core_v2` 啟動 GitHub Actions 9 模組 `--all-scopes` 乾跑驗證。
- **實機驗證結果**：
  - `python yscb.py install ... --force`：9/9 模組成功切換至 `2.0.0.0` / `1.0.0.0`（`snap_20261228T154030596180Z_0083`）
  - `python yscb.py aw compile && python yscb.py aw release --force`：31 skills / 109 artifacts / `warnings=0`
  - `python yscb.py status`：`Daemon: online | Modules: 9 | Spaces: 18 | Venvs: 1`
  - `python3 scripts/ci_release_pipeline.py detect --remote-url https://dl.ysnaive.com/yscb`：9/9 待發布模組 + `launcher_pending=true` + `detect_errors={}`

### [REV-04] 修復 CI `prepare-deps` 冷啟動觸發 `auto_restore_on_drift` 之誤還原問題
- **異動檔案**：
  - `scripts/ci_release_pipeline.py`（`prepare_deps` 於呼叫 `bootstrap_cabin.py --force-reseed` 前先重置 CI 暫態 `yscb.config.json` 之 `installed_modules: {}`）
- **變更摘要**：
  - 解決 GitHub Actions 首次 `core_v2` 乾跑（Run `52328496403`）中因 `yscb.config.json` 記錄 9 模組正式版而觸發 `auto_restore_on_drift` 並與未打包 `.zip` 產生 SHA-256 衝突的問題；確保冷啟只種子化 `core` + `dev`，後續再由策略 II 精準裝載依賴。
- **實機驗證結果**：
  - `/tmp` 全新 `git clone` 實測：`bootstrap_cabin.py --force-reseed` 零錯誤通過（`Modules: 2`），`dev build core --release` SHA-256（`2b5071f0910f...`）與 `yscb/release/core/index.json` 完全一致；提交並推送 `origin/core_v2` 觸發第二輪 GitHub Actions 乾跑驗證。

### [REV-05] 根治 Python 3.11 CI 乾跑全 6 項問題（環境隔離、依賴／Tier 1 預建、AW 測試語系與 `dev` 3.11 掃描器）
- **異動檔案**：
  - `.github/workflows/release-pipeline.yml`（將 `YSCB_CI_APPROVE_GATED=1`、`YSCB_NO_UPDATE_CHECK=1` 收斂至僅 `prepare-deps` 步驟，避免外洩靜音 `core` E2E 更新提示測試）
  - `scripts/ci_release_pipeline.py`（`prepare-deps` 納入直接 `optional` 依賴拓撲、Tier 1 受測模組 `.venv` 預建、`dev build --cold` 與 `daemon stop --force` 消除 `daemon_busy`）
  - `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`（`TestPlanEngineAndBacklogE2E.setUp` 顯式設 `agents-workflow` 沙盒語系 `zh-TW`，純改測試零 SHA-256 變動）
  - `yscb/source/dev/dev/ast_rules.py`、`yscb/source/dev/tests/test_checker.py`（新增 Python 3.11 語法失敗回退掃描器 `_scan_py311_fstring_backslashes_text`，使 3.11 與 3.12+ 統一報告 `PY311_FSTRING_BACKSLASH`）
  - `yscb/release/dev/index.json`、`yscb.config.json`（經授權重刷 `dev@2.0.0.0` 發布帳本新 SHA-256 `1fec2a02045c...` 並切換回本地正式版 `2.0.0.0`）
- **變更摘要**：
  - 一次根治第二輪 GitHub Actions Python 3.11 乾跑（Run `52329610265`）發現的 6 項真實問題，並確認 `agents-workflow` 正式包 SHA-256 維持不變、`dev@2.0.0.0` 帳本已同步最新修補。
- **實機驗證結果**：
  - `python yscb.py dev check --all --strict`：10/10 PASS
  - `python yscb.py dev test dev -j 2`：81/81 PASS（含 Python 3.11 回退掃描器單元斷言）
  - `python yscb.py dev test agents-workflow --all-scopes -j 2`：69/69 PASS
  - `python yscb.py dev bump dev` + `install dev --force`：`dev` 更新至新 `2.0.0.0`（`sha256=1fec2a02045c...`）並切回正式版 dogfooding；`ci_release_pipeline.py detect` 9/9 待發布、0 錯誤。

### [REV-06] 補齊 CI `prepare-deps` 於 `agents-workflow` 安裝時之母倉 `dev_validator` 同儕模組
- **異動檔案**：
  - `scripts/ci_release_pipeline.py`（當 `agents-workflow` 在依賴清單中時，依策略 II 同步裝載 `knowledge-db` 與 `vscode-support` 供 `dev_validator` 編譯母倉 `config://agents-workflow/`）
- **變更摘要**：
  - 承接 Run `52333341865`（`core`/`ast`/`agents-workflow`/`dev`/`vscode-support`/`gdrive-workspace`/`yscb.py` 均已在真實 Python 3.11 `--all-scopes` 通過），補齊剩餘 3 個模組（`agents-workflow-coding`、`gcp-support`、`knowledge-db`）在 `dev check --strict` 執行 `AW_COMPILE_DIAGNOSTIC` 時缺少的兩個 Tier 0 同儕模組，零模組源碼與 `index.json` 異動。
- **實機驗證結果**：
  - 本地檢驗 `_collect_topo_deps` + `install_plan` 對全 9 模組展開正確；提交並推送 `origin/core_v2` 啟動第四輪 GitHub Actions 全 9/9 乾跑驗證。

### [REV-07] 修復 `agents-workflow-coding` E2E 沙盒語系與 `prepare_iterate_dev` 骨架雙斷言
- **異動檔案**：
  - `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py`（`TestAwCodingPackagingAndGatesE2E.setUp` 及 `test_testing_off...` 顯式設 `language: "zh-TW"`；對齊 `06b1d30e` 新增之 `prepare_iterate_dev` 自動骨架行為並同時驗證骨架 `FAIL` 與缺檔 `NOT_STARTED`）
- **變更摘要**：
  - 承接 Run `52334783713`（其他 8 模組與 `yscb.py` 均全綠，僅剩 `agents-workflow-coding` 4 支 E2E 失敗），純改測試檔零生產碼與 SHA-256 影響。
- **實機驗證結果**：
  - `python yscb.py dev check agents-workflow-coding --strict`：PASS（0 fail / 0 warn）
  - `python yscb.py dev test agents-workflow-coding --all-scopes -j 2`：15/15 PASS
  - `python yscb.py dev build agents-workflow-coding --release --no-check --json`：SHA-256 維持 `4fae9a4831dc...` 零變動；提交並推送 `origin/core_v2` 執行最終 9/9 全綠乾跑。

### [REV-08] 建立 `reports/` 第 4 層開發者報告目錄並撰寫 `v2.0.0.0` 演進與實證報告
- **異動檔案**：
  - `reports/README.md`（建立時間凍結里程碑報告目錄約定與索引）
  - `reports/2026-12-28_v2.0.0.0_launch.md`（撰寫 YS-Codebase 2.0.0.0 演進脈絡、`v0 → v1 → v2 → v2-en` 跨語言量化實證總評與 10 項首發產物 Checkpoint）
  - `CHANGELOG.md`（於 `2.0.0.0` 節加入報告直連）
- **變更摘要**：
  - 補齊文檔架構中獨立於 `kdb` 託管 `docs/` 現況 SSOT 的時間凍結里程碑報告層（`reports/`）；彙整 `plans/archived/` 真實遙測與 Run `3640e6ac` 10/10 綠燈結果，零模組源碼與 SHA-256 影響。
- **實機驗證結果**：
  - GitHub Actions `core_v2 @ 3640e6ac`：9 大模組 + `yscb.py` 全數 `10/10 Verified (Ready)`
  - `python yscb.py kdb docs check --strict`：48/48 PASS（`errors=0, warns=0`）
  - `python yscb.py dev check --all --strict`：10/10 PASS（`fails=0, warns=0`）

### [REV-09] 重測 Python Ultra-Hard 真實數據、完成正式封版合併上架與線上 Clean-Room E2E 驗收
- **異動檔案**：
  - `reports/2026-12-28_v2.0.0.0_launch.md`（精簡移除過度開發者內部敘述與 `§3.2`，補入 `20261228_ultra_v2_final_3way` 零環境稅真實實測數據與三段直白跨代解讀）
- **變更摘要**：
  - 於外部 Clean-Room 沙盒重測 `conan_2015` 正式封版三槽位（`T1 Neon 59T/9.31M/867s`、`T2 Neon 206/241 85.5% 新高`、`T2 Helium 66T/4.93M/377s 9/9 破冰`），寫入 `reports/2026-12-28_v2.0.0.0_launch.md` 徹底消除 `*` 扣除註記。
  - 經開發者顯式授權執行正式封版推送：提交 `reports/` 與 `CHANGELOG.md`（`3ea3530b`）推至 `origin/core_v2`，推送 `origin/legacy/1.x`（`b9ba4706`），將 `main` Fast-Forward 至 `core_v2` 並打上 `v2.0.0.0` tag 推送觸發 GitHub Actions 正式發布至 `gs://dl.ysnaive.com/yscb/`。
- **實機驗證結果**：
  - GitHub Actions `origin/main` Release Pipeline：10/10 驗證通過並透過 OIDC/WIF 正式上架至 `gs://dl.ysnaive.com/yscb/`
  - 線上 HTTPS 20/20 物件（`yscb.py`、`.sha256`、9 模組 `index.json` 與 `.zip`）：全數 HTTP `200`、正確 `Cache-Control` 且 SHA-256 與本機封版 100% 位元級一致
  - `python3 scripts/ci_release_pipeline.py detect --remote-url https://dl.ysnaive.com/yscb`：`has_work: false`（`verify_targets: []`、`launcher_pending: false`、`detect_errors: {}`）
  - `/tmp/yscb-e2e-live` Clean-Room 下游實機流程：`curl https://dl.ysnaive.com/yscb/yscb.py` → `init`（`core 2.0.0.0`）→ `install knowledge-db agents-workflow agents-workflow-coding`（自動連帶安裝 Tier 1 `ast 2.0.0.0` 與 `.venv`）→ `ast outline app.py` → `aw release --force`（91 份 / 0 warnings）→ `kdb docs list` → `self-update --allow-bootstrap-mutation` 全數通過並完成清除

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

> **停靠守門**：高頻迭代進行中請保持下方核取方框為未勾選 `- [ ]`，可持續於 `§1` 遞增追加 `### [REV-XX]` 紀錄；待開發者明確確認高頻迭代結束後再勾選 `- [x]`，並執行 `python yscb.py aw plan check` 推進至 `code.p06` 進行全量 `REV-XX` 追溯驗收。

- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收
