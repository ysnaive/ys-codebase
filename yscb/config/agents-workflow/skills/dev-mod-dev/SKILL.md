---
name: dev-mod-dev
description: 修改 yscb/source/dev/ 前必讀：守護 dev 2.0 工具鏈六大維度不變量（manifest.json 唯讀穿隧鎖、三契約零殘留、gated_allow_rules Fail-Closed 正則、dev.testing 資源警告與 virtiofs 並發、雙層快取指紋與 SDK 單一身分）。觸發情境：編輯 yscb/source/dev/ 源碼、dev/testing 測試框架、contributes/*.json、assets/ 或組態範本前。
---

# `dev` 2.0 模組維護防呆與六維不變量守門 (`dev-mod-dev`)

修改 `yscb/source/dev/` 前必讀本技能並查閱 `docs/dev/` 系統知識庫；通用開發流程見 @{skill}("manual-yscb-dev")。

## 1. 組態、模式與 CLI 開關陷阱

- **`check.rule_overrides["dev"]` 覆寫替換風險**：專案 `config://dev/config.project.json` 若宣告 `rule_overrides["dev"]` 會整組覆寫 `sdk.py` 的 `_default_check_rule_overrides()`，必須完整保留 6 條橋接規則（含 `FORBIDDEN_UNMANAGED_THREAD` 對應 `dev/tester.py`、`dev/testing/requirements.py`），否則 `dev check dev` 立即失敗。
- **`dev check` 開關語意**：`--static-only` 跳過 `core.compile_contracts` 與外部 `check_validators`；`--strict` 將 `WARN` 升級為非零退出；`--all` 額外啟用 `workspace-launcher` 靜態守門（檢核 `yscb.host://yscb.py` 與 `project://scripts/bootstrap_cabin.py`）。
- **`dev test` 軌道與守門開關**：預設跑 `Logical + Contract`；單傳 `--e2e`/`--stress`/`--perf`/`--manual` **僅執行該指定軌道**；`--full` = `Logical+Contract+E2E+Stress`；`--all-scopes` 加 `Performance`（仍不含 `Manual`）。`executed == 0` 預設失敗（除非 `--allow-empty`）；`--perf` 強制 0-skip；未帶 `--network` 注入 `YSCB_OFFLINE=1`。
- **`dev release` 模式**：`--dry-run` 零磁碟異動（受 `gated_allow_rules` 放行）；`--sync-launcher` 僅於非 `--dry-run` 且全數成功時穿隧寫入 `module.release://yscb.py` 與 `.sha256`。

## 2. 協同演進與隱藏耦合

- **SDK 單一類別身分 (`sdk.py` → `dev/models.py`)**：所有公開 DTO、`DevConfig`、`TaskRef`、`DEV_EXTENSION_POINTS` 與 `DEV_MODULE_RELEASED_EVENT` 僅定義於 `sdk.py`，`dev/models.py` 統一由 `yscb.dev.sdk` 轉匯出；**嚴禁**在內部重複定義同名 dataclass，防跨模組 `_yscb_v2_sdk_*` 身分分裂。
- **橋接檔清單三處同步**：增刪 `dev/testing/` 或 `dev/tester.py` 受豁免檔案時，須同步核對 `sdk.py`（`_default_check_rule_overrides`）、`configurable/config.project.json.tmpl` 與母倉 `yscb/config/dev/config.project.json`。
- **雙層文檔與 UX 規則對齊**：異動 CLI 旗標、47 條規則（含 `INVALID_ONBOARDING_COMMAND`）或 `DevConfig` 後須同步更新 `docs/dev/{spec,reference,toolchain}.md` 與隨包 `README.md` / `assets/*_guide.md`（下游文檔受 `DOCS_PATH_POLLUTION` 與 `DOCS_INTERNAL_TAG_POLLUTION` 硬檢核，禁殘留內部標籤與源碼路徑）。

## 3. 隔離邊界與選配依賴守門

- **Tier 0 純標準庫 + 純 SDK 邊界**：僅允許匯入 Python 3.11+ 標準庫與 `core.surface.sdk(.advanced)`（零內部 `core.*`、零第三方套件、零 `git` 子行程、零 `pickle`）；`sdk.py` 禁相對匯入與內部依賴（`SDK_PURITY_VIOLATION`）。
- **零模組名特判**：`checker.py` / `ast_rules.py` 嚴禁硬編碼 `if mod_id == "core":` 或 `"dev"`；啟動器稽核以純 `ScopedVfs` 探測掛於 `dev check --all`。
- **`manual-yscb-dev` 選配技能條件編譯守門**：`yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md` 指向 `standards-docs` 時必保留條件守門：
  `@{literal.begin}()@{if.begin}(has_skill="standards-docs")（詳見 @{skill}("standards-docs")）@{if.end}()@{literal.end}()`
  確保未安裝 `knowledge-db` / `standards-docs` 之工作區執行 `aw compile` 零斷鏈。

## 4. 鎖、快取、事件與跨平台約束

- **雙層稽核快取與引擎指紋**：記憶體 `_py_audit_cache`（上限 `2048`）搭配 `cache://dev/py_audit_cache.json`，由 `_compute_py_audit_engine_fp()` 雜湊 `KNOWN_RULE_IDS` 數與 `_PY_AUDIT_ENGINE_URIS`（`ast_rules.py`、`checker.py`、`discovery.py`）；拆分新規則檔必同步加入該清單。
- **`-W error::ResourceWarning` 與 `virtiofs` `-j 2` 超時預算**：`dev/tester.py` 以 `-X utf8 -B -W error::ResourceWarning` 啟動所有 Worker，並由 `_UnitTestResult`（`sys.unraisablehook` + `gc.collect()`）與 `LogicalTestFixture.tearDown()` 捕捉洩漏，**嚴禁拔除**。於 Linux 容器 `virtiofs` 跑全量 `dev test` 優先加 `-j 2`（預設上限 8 易放大 stat/WAL 逾時）；超時採分層優先（方法 `@test_timeout` > `@stress_test` > 類別層 > 預設 `30,000ms`/`60,000ms`；Worker 硬上限 `300s`）。
- **跨平台確定性 Zip 與安全刪沙盒**：`dev/builder.py` 必鎖定 `ZipInfo.create_system = 3`、`(2020, 1, 1, 0, 0, 0)` 與 `0o644 << 16`（保 Windows/Linux SHA-256 一致）；清理沙盒 `.venv/` 必經 `delete_sandbox_tree()` → `safe_rmtree_sandbox()`，嚴禁裸 `shutil.rmtree` 穿透符號連結／NTFS Junction 誤刪宿主環境。
- **發布提交點與有序事件**：`DEV_MODULE_RELEASED_EVENT`（`ordered=True`）與 `.changes/` 清理僅能於 `committed = True`（`manifest.json` + `<ver>.zip` + `index.json` 落盤）後執行；`ReleaseRetentionConfig` 淘汰視窗必先納計 `yanked: true` 版本再自 `versions` 剔除。

## 5. 靜默 API 與安全不變量

- **`manifest.json` 唯讀鎖**：`contributes/core.json` 鎖定 `module.source://*/manifest.json` 與 `module.release://**`；異動非版號欄位一律經 `@{task}("dev.manifest.set")` / `@{task}("dev.manifest.dep")` / `@{task}("dev.manifest.pip")`，嚴禁手改 `version`。
- **零墓碑 `STALE_CONTRACT_ARTIFACT`**：`tasks.index.json`、`config.schema.json`、`contributes/_schema.json` 僅於打包期記憶體編譯，嚴禁寫入或留存於 `module.source://<mod>/`。
- **`gated_allow_rules` Fail-Closed 正則**：`contributes/core.json` 之 `dev.install_local_build`（`^install(?: [a-z0-9_-]+@build)+(?: --force)?(?: --offline)?$`）與 `dev.release_dry_run`（`^dev release(?: [a-z0-9_-]+)?(?: --all)?(?: --all-scopes)? --dry-run(?: --sync-launcher)?(?: --with-tests)?$`）嚴禁放寬為通配，防繞過 `--provider`/`--ignore-sha256` 或正式發布守門。
- **Worker SDK 映射與防裸跑**：`_SandboxSdkMetaFinder` 必掛於 `sys.meta_path` **尾部**（不搶佔 `ProtectedModuleLoader`）；`LogicalTestFixture.setUp()` 強制校驗 `YSCB_DEV_TEST_WORKER_CONTEXT_FILE` 禁裸跑 `unittest`。

## 6. 建置、測試與發布協同順序

- **Track A 閉環**：`dev check dev --strict` → `dev test dev -j 2`（內建 `@build` 同步，免先跑 `dev build`；沿用舊包才加 `--no-build`）→ `dev build dev && install dev@build --force`（裝後免重跑 `dev test`）。
- **貢獻資產切換順序**：凡異動 `yscb/source/dev/assets/` 或 `contributes/`，**必先**完成 `dev build dev && install dev@build --force`，再執行 `aw compile` / `aw release`。
- **Track B `[GATED]` 紅線**：正式 `dev release`（非 `--dry-run`）、`dev change clear`、`dev index-patch` 均屬 Default-Deny `[GATED]`，未獲當輪明確授權嚴禁主動執行。

## 7. 系統知識庫導航 (`docs/dev/`)

- [README.md](@{path}("kdb.docs://dev/README.md"))（總覽）｜[spec.md](@{path}("kdb.docs://dev/spec.md"))（下游行為 SSOT）｜[toolchain.md](@{path}("kdb.docs://dev/toolchain.md"))（內部架構）｜[reference.md](@{path}("kdb.docs://dev/reference.md"))（CLI / 47 規則 / `dev.testing` 查表）｜[DESIGN_NOTES.md](@{path}("kdb.docs://dev/DESIGN_NOTES.md"))（防坑備忘）

## 常見踩坑指南 (Gotchas)

- **忽略 `--dry-run` 旗標順序**：`dev.release_dry_run` 正則採嚴格旗標順序（`[--all] [--all-scopes] --dry-run [--sync-launcher] [--with-tests]`），顛倒順序將退回 `[GATED]` 需權杖。
- **在 `dev/testing/` 外新增 `pathlib.Path` / `os.environ`**：`dev check` 無模組特判，宿主 I/O 嚴格收斂於受豁免之 `dev/testing/*.py` 橋接層，其餘一律走 `ScopedVfs` / `TaskContext`。
