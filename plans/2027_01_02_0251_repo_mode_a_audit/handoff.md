# 中斷現場凍結交接快照 (Handoff Snapshot)

> **凍結時間**：2027-01-02 15:37  
> **當前前沿步階**：`aw.sub-plan@core_exec_surface#03`  
> **狀態帳本**：[plan.md](./plan.md)  

> **閱後即焚交接機制**：本檔專供跨對話交接暫存高密度上下文；新對話執行 `python yscb.py aw plan resume` 讀取後系統將自動焚毀清除本檔並推進至後續步階，請勿將長期規格僅留存於此處。

---

## 1. 當前進度與已完成事實 (Current Progress)

- **已落檔與通過步階**：
  1. **全倉唯讀靜態審計（`R01`–`R12`）與批次藍圖（`aw.batch-plan`）**：12 份調研報告（[R01_core_foundation_meta.md](./R01_core_foundation_meta.md) 至 [R12_repo_macro_synthesis.md](./R12_repo_macro_synthesis.md)）與 10 子計畫拓撲藍圖 [batch_blueprint.md](./batch_blueprint.md) 已全數簽核過站，插入 `sub_01`–`sub_10` 共 10 個子計畫。
  2. **`sub_01_core_foundation_fs`（已 `CLOSED` + Git Checkpoint `6bbbf3e1`）**：完成 `core.foundation`（`primitives.py` 四軸拆分、`ConditionalValueRedactionRule` 宣告式脫敏與 `DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES` 保底、裁撤 `FlightLogRouter.module_log_path`、定錨 `HOST_CONTROL_FILENAMES` 與 `now_utc_and_epoch_ms`）及 `core.filesystem`（`space` `dirty_paths` 純 `lstat`、POSIX `O_NONBLOCK` `set_blocking(True)`、拆出 `vfs/policy.py` 與 `space/control_plane.py`、6 支測試套件歸位與負向測試補強）。
  3. **`sub_02_core_meta_pkg_root`（已 `CLOSED`，本提交一併落盤）**：完成 `core.metadata`（`matrix._config_write_lock` 死分支清除、移除 `aggregator.__getattr__`、匯出並接線 `CoreHealthCheckContribution` 與 `ModuleConfigLayersSnapshot`、抽離 `config/surface_registry.py` 與 `S1/S4/S5` 收斂）及 `core.packaging` + `yscb.py` + `scripts/*`（`yscb.py` `HTTPError`／重導向串流關閉、URL `userinfo` 攔截、移除 65 項 `_BOOT_VALUE_PREFIX_FLAGS` 上層旗標硬編碼；抽離 `installer/zip_guard.py`；`bootstrap_cabin.py` `try...finally` 原子組態回滾；`ci_release_pipeline.py` 預發行 `SemVer4`/`~=` 解析與原子寫盤；自 `test_packaging_installer.py` 遷回 ~2,058L `metadata`/`env` 測試並修復 Windows 260 字元 `MAX_PATH` 沙盒路徑超限）。
  4. **當前磁碟與安裝基線**：`core@2.0.1.0.build`（198 files）已熱部署；`python yscb.py dev check --all --strict`（10/10 模組 0 fails / 0 warns）、`python yscb.py dev test core -j 2`（`passed=167, failed=0, errors=0`）、`test_surface_cli_e2e_launcher` 與 `test_packaging_installer` E2E、以及 `python yscb.py kdb docs check`（48 篇託管文檔 `errors=0, warns=0`）全數綠燈。
- **已解決之關鍵邊界**：
  - `[Guard-06]` 已於 `sub_01` 落地（`core.foundation.HOST_CONTROL_FILENAMES` 與 `core.foundation.now_utc_and_epoch_ms` 已公開匯出並登錄 `test_core_architecture.py`）。
  - `[Guard-02]` 前半段已於 `sub_01` 落地（`FlightLogRouter.__init__` 已支援選填 `redaction_spec` 且未注入時保有預設脫敏規則）；後半段（保留 `cli/__init__.py::cli_redaction_flag_spec` 並於 `WorkspaceKernel` 接線）由下一站 `sub_03` 承接。

---

## 2. 未完事項與關鍵上下文 (Pending Items & Key Context)

- **未完成／進行中細項**：
  - 尚餘 **8 個子計畫（`sub_03` 至 `sub_10`）** 與最終 **`aw.batch-review`** 待執行；目前 `sub_03_core_exec_surface/plan.md` 已由引擎 JIT 建立為乾淨空白 `IDLE` 帳本（工作區無任何半成品程式碼修改）：
    - `03: sub_03_core_exec_surface`（`core.execution` + `core.surface`，對應 `R04` + `R05` + `R06` 生產碼 `C-01, C-04`）
    - `04: sub_04_core_e2e_purification`（`core/tests` E2E & RC 11$\to$7 檔刪除整併、`>2,500L` 純記憶體測試遷回單元軌、`tearDown` 單趟孤兒掃描與 `_package_core_release_zip` 記憶化，對應 `R06` 測試）
    - `05: sub_05_mod_dev_and_testing`（`dev` + `dev.testing`，對應 `R07` + `[Guard-01, 03]`）
    - `06: sub_06_mod_ast`（`ast` Tier-1，對應 `R08` + `[Guard-04]`）
    - `07: sub_07_mod_knowledge_db`（`knowledge-db`，對應 `R10a`）
    - `08: sub_08_mod_agents_workflow_suite`（`agents-workflow` + `agents-workflow-coding` 雙模組同站原子修改與部署，對應 `R09` + `[Guard-05]`）
    - `09: sub_09_mod_vscode_support`（`vscode-support` Py + TS bundle，對應 `R10b`）
    - `10: sub_10_mod_gcp_and_gdrive`（`gcp-support` $\to$ `gdrive-workspace`，對應 `R11`）
- **踩坑與阻塞警示 (Gotchas & Blockers)**：
  1. **開發者指定之子代理模型與上下文節流規範（口頭拍板共識，必守）**：
     - 主代理僅負責 `plan.md` 帳本推進（`plan set-active` / `plan add` / `plan check` / `aw.close`）與 Git 提交；每一子計畫實作、測試、`@build` 部署與 `P01-05_auto.md` / `P06_test_plan.md` / `P07_walkthrough.md` 撰寫，一律透過 `invoke_subagent`（`TypeName: "self"`）委派獨立子代理並釘選 **`Model: "Gemini Neon (High)"`** 執行（前置 `R01`–`R12` 已詳盡定界，無須使用旗艦模型）。
  2. **逐站 Git Checkpoint 與最後一站（`sub_10`）人工驗收停靠紅線（口頭拍板共識，必守）**：
     - **`sub_03` 至 `sub_09`**：依 `batch_blueprint.md` §3 豁免人工停靠，於 `P06_test_plan.md` §3 勾選 `- [x]` 標註 `[跳過/免測]`，完成 `code.p07` + `aw.close` 並切回母計畫 `plan check` 後，**每完成一個子計畫即執行一次 `git add -A` + `git commit` 建立 Checkpoint**。
     - **`sub_10_mod_gcp_and_gdrive`（最後一個子計畫）**：**嚴禁跳過 UX 驗收或自動結案 Commit**！完成實作、測試與 `@build` 熱部署後，`P06_test_plan.md` §3 必須維持未勾選 `- [ ] **UX-01**：...（待開發者驗收簽核）`，執行 `plan check --auto` 停靠於 `code.p06` `[WAITING_APPROVAL]` 交由開發者實機驗收。
  3. **Windows 宿主環境注意事項**：宿主 Shell 為 Windows PowerShell 5.1（鏈接命令使用 `;` 並檢查 `$LASTEXITCODE`），且 `LongPathsEnabled=0`（新增沙盒測試暫存目錄命名須保持精簡，避免突破 260 字元上限）；單次檔案寫入／替換嚴禁超過 150 行。
- **壓縮脈絡與關鍵座標（跨站強制護欄 `[Guard-01]`–`[Guard-05]`）**：
  - **`[Guard-01]`（`sub_03` $\to$ `sub_05`）**：`sub_03` 封閉 `yscb/source/core/core/surface/sdk/advanced/__init__.py:L43-50,L77-79,L96-98` 之 6 個內部啟動註冊器（`register_sdk_core_session_factory` 等）時，**必須同步於 `core.surface.sdk.advanced` 公開零參數冪等 `ensure_local_sdk_bootstrap() -> None`**；待 `sub_03` 部署 `core@build` 後，`sub_05` 始將 `yscb/source/dev/dev/testing/fixtures.py:L283-284` 改接該公開函式並於 `yscb/source/dev/dev/ast_rules.py` 啟用 `importlib.import_module` 攔截。
  - **`[Guard-02]`（`sub_03`）**：處理 `R05 P1-02` 收斂 `yscb/source/core/core/surface/cli/__init__.py` 匯出時，**必須保留 `cli_redaction_flag_spec`**（不可刪除），供 `surface.bootstrap` 注入 `WorkspaceKernel` / `FlightLogRouter`。
  - **`[Guard-03]`（`sub_05`）**：移除 `yscb/source/dev/dev/testing/fixtures.py:L196-257` 之 `LogicalTestFixture` 6 支 1 行 `assert_*` 轉發殼時，**必須於 `sub_05` 同一子計畫內同步更新** `yscb/source/vscode-support/tests/test_jsonc_and_projector.py`（20 處）與 `yscb/source/vscode-support/tests/test_ext_synthesizer.py`（9 處）共 29 處外部呼叫改用 `from dev.testing import assert_outcome_ok, assert_cli_ok`。
  - **`[Guard-04]`（`sub_06`）**：將 `yscb/source/ast/sdk.py` 拆為 `yscb/source/ast/sdk/{__init__,contracts,selector,render}.py` 時，同步更新 `yscb/source/ast/tests/test_e2e_scenarios_and_extensions.py:L86` 單檔路徑斷言。
  - **`[Guard-05]`（`sub_08`）**：`agents-workflow` 與 `agents-workflow-coding` 必須同站同步修改、同步安裝 `@build --force` 並執行 `python yscb.py aw compile` 與 `python yscb.py aw release`。

---

## 3. 接手下一步明確指令 (Immediate Next Actions)

- **第 1 步重啟行動**：
  1. 執行 `python yscb.py aw plan resume --model "<Model>"` 消費並焚毀本 `handoff.md`，恢復母計畫前沿至 `aw.sub-plan@core_exec_surface#03`。
  2. 讀取 `plans/2027_01_02_0251_repo_mode_a_audit/batch_blueprint.md`、`R04_core_execution.md`、`R05_core_surface.md` 與 `R06_core_dag_and_e2e.md`（僅生產碼 `C-01, C-04`），執行 `python yscb.py aw plan set-active 2027_01_02_0251_repo_mode_a_audit/sub_03_core_exec_surface` 與 `python yscb.py aw plan add code.full --auto --model "<Model>"`。
  3. 透過 `invoke_subagent`（`TypeName: "self"`, `Model: "Gemini Neon (High)"`）派發獨立子代理執行 `sub_03_core_exec_surface`（嚴守 `[Guard-01]` 與 `[Guard-02]`，完成後部署 `core@build --force`、結案 `sub_03` 並建立 Git Checkpoint Commit，接續推進 `sub_04`–`sub_10`）。
