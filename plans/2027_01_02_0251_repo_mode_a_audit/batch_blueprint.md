# 批次子計畫藍圖與授權契約 (Batch Blueprint)

> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

> **批次自治紀律**：本藍圖獲開發者簽核後，須**先執行 `python yscb.py aw plan check` 過站推前沿至 `aw.batch-review`**，再透過 `python yscb.py aw plan insert aw.sub-plan@<s1> ...` 插隊執行並由中繼子計畫各自自治選用合適工作流；各中繼子計畫仍須通過自身全套必要驗證與門禁，僅豁免中繼人工簽核停靠，最終統一收斂至 `aw.batch-review` 總驗收。

---

## 1. 批次總目標與範圍邊界 (Batch Goal & Scope)

- **批次總目標與驗收準則**：
  - 依據前置全倉唯讀靜態審計總成報告 [R12_repo_macro_synthesis.md](./R12_repo_macro_synthesis.md) 及分片報告 [R01_core_foundation_meta.md](./R01_core_foundation_meta.md)–[R11_mod_gcp_gdrive.md](./R11_mod_gcp_gdrive.md)，以 **`[Mode A]`（允許破壞性收斂清理並於同波次同步更新全倉呼叫端）** 沿單向依賴拓撲 DAG 由底向上全量收斂全倉 **143 項生產碼淨問題**（`P0: 22`、`P1: 92`、`P2: 29`，含 16 項執行期 Bug／契約斷裂／資源洩漏、11 項邏輯與安全邊界漏洞、15 項正交職責拆分與跨層解耦、24 項零價值死碼與 1 行轉發殼清理、56 項重複骨架與複雜度／強型別優化、21 項常數與文件打磨）以及 **81 支測試檔純化工程**（收斂為 **74 支 1:1 正準子系統測試檔**：`Keep: 58`、`Merge: 16`、`Delete: 7`，將誤埋 `@e2e_test` 之 `>2,500L` 純記憶體單元測試遷回預設軌並補齊 **63 組 `ET-*` `T-06` 負向邊界測試**）。
  - **微契約收斂預設裁決（對應 `R01 P1-04` / `R12 §3`）**：依 `[Mode A]` 零引用清理原則，將全倉 0 生產呼叫之 `FlightLogRouter.module_log_path`（原 `3+1` 日誌中未接線之 `+1` 預留口）裁撤收斂為純 3 軌飛行日誌，並於 `sub_01` 之 `P07` 同步更新 `docs/core/foundation.md` 與對應測試。
  - **全局最終驗收標準**：
    1. 九大第一方模組全數通過 `python yscb.py dev check <mod> --strict`（零錯誤、零警告、零殘留契約產物）與 `python yscb.py dev test <mod> -j 2`（含對應 E2E／負向測試套件 100% 綠燈，且 `-W error::ResourceWarning` 零句柄洩漏）。
    2. 每一子計畫完成後即執行 Track A 本地熱部署（`python yscb.py dev build <mod>` 與 `python yscb.py install <mod>@build --force`；涉及工作流資產／貢獻變更時接續執行 `python yscb.py aw compile` 與 `python yscb.py aw release`），確保下游子計畫恆基於最新 `@build` 實機基線推進。
    3. 全倉雙層文件與連結治理通過 `python yscb.py kdb docs check`（`D1`–`D4` 零違規）、`python yscb.py doctor` 核心與本地模組檢查全綠，且 `git status --short` 零測試沙盒殘留汙染。

- **既有資產查重與復用**：
  - **前置審計 SSOT（禁止重複執行審計）**：各子計畫直接消費母計畫目錄下對應之 `../R01_*.md`–`../R12_*.md`、`.agents/skills/code-audit/references/refactoring-playbook.md`、`.agents/skills/test-audit/references/test-smells-rubric.md` 與 `.agents/skills/standards-testing/SKILL.md`，於 `P07` 附上重構前後對照表（Before/After Table），嚴禁於子計畫內重跑 `/code-audit` 或 `/test-audit`。
  - **平台共用底座復用**：
    1. `core.foundation` 統一承載跨域基石常數與時戳（`HOST_CONTROL_FILENAMES` 歸入 `core.foundation.primitives`、`now_utc_and_epoch_ms` 歸入 `core.foundation.observability`，均轉匯出於 `core.foundation.__all__`）。
    2. `core.surface.sdk.advanced` 公開零參數冪等啟動入口 `ensure_local_sdk_bootstrap() -> None`，並由 `dev.testing` 統一提供免完整 `YscbClient` 之輕量沙盒 `ScopedVfs` 建構輔助與預設含 `NullProfiler()` 之標準測試替身基底，徹底根除 6 大模組重複之 `_prof.py` 墊片與下游測試私有 `core.*` 匯入。
    3. 跨模組選配擴充點統一採用 `try: from yscb.<target>.sdk import ... except ImportError:` 搭配 `dataclasses.fields` 1:1 欄位對齊單元測試（對齊 `agents-workflow/_cli_dtos.py` 既有成熟鏡像模式）。

- **明確排除邊界 (Out-of-Scope)**：
  1. **嚴守 `S6` 三大禁拆閘門**：明確排除對 `R12 §2.3` 所列 35 座高內聚共享鎖狀態機、自指紋規則管線與單檔純標準庫啟動器（如 `yscb.py`、`foundation/codec.py`、`dev/checker.py`、`execution/runtime/dispatcher.py`、`filesystem/storage/database.py`、`agents-workflow/plan_engine.py`、`gdrive-workspace/reconciler.py`、`ast/ast_engine/linker.py` 等）進行按行數強拆。
  2. **不含業務新功能或未授權公開 CLI 語意變更**：100% 維持既有命令列行為、邊界 I/O 與錯誤碼等價（僅修正審計確認之實質 Bug 與失真契約），且生產程式碼註解嚴禁殘留任何審計／工單編號（`NP0-XX`、`D1-D5`、`S1-S6`、`T-01`、`F-XX`、`DR-XX`）。
  3. **排除 Track B `[GATED]` 正式版號晉升與發布**：各子計畫僅執行 Track A `@build` 熱部署與 `aw release`；正式版號遞增（`python yscb.py dev bump`）、清理 `.changes/` 或遠端發布留待母計畫 `aw.batch-review` 總驗收通過後，另由開發者於同回合授權執行。
  4. **排除純技能提示詞散文審計（`/skill-audit`）與黑盒執行期目錄手動修改**：`yscb/.modules/`、`storage.local/`、`config.local/`、`.venv/` 維持唯讀黑盒。

---

## 2. 子計畫拆解與依賴拓撲 (Sub-Plans & Dependency Topology)

為同時滿足 **(1) `core` 六域內部單向依賴（`foundation -> filesystem -> metadata -> packaging -> execution -> surface`）**、**(2) 九大模組外部單向依賴 DAG（`core -> dev/ast -> kdb/aw* -> vscode/gcp -> gdrive`）**、**(3) `core/tests/` 跨檔方法遷移零寫入碰撞** 以及 **(4) 單一子計畫變更半徑可控**，全倉劃分為 **4 大拓撲波次、共 10 個依序推進之 `code.full` 子計畫**：

```mermaid
flowchart TD
    subgraph W1["Wave 1: Core 微內核六域、根啟動器與 Core E2E 測試純化"]
        S01["01: core_foundation_fs (R01a + R02)"] --> S02["02: core_meta_pkg_root (R01b + R03)"]
        S02 --> S03["03: core_exec_surface (R04 + R05 + R06-code)"]
        S03 --> S04["04: core_e2e_purification (R06-tests, 11->7 files)"]
    end
    subgraph W2["Wave 2: 研發工具鏈與 Tier-1 AST 引擎"]
        S04 --> S05["05: mod_dev_and_testing (R07 + Guard-01/03)"]
        S05 --> S06["06: mod_ast (R08 + Guard-04)"]
    end
    subgraph W3["Wave 3: 知識庫治理與工作流雙模組同步收斂"]
        S06 --> S07["07: mod_knowledge_db (R10a)"]
        S07 --> S08["08: mod_agents_workflow_suite (R09 + Guard-05)"]
    end
    subgraph W4["Wave 4: VS Code 雙半部擴充與 GCP / Drive 雲端協作"]
        S08 --> S09["09: mod_vscode_support (R10b Py + TS bundle)"]
        S09 --> S10["10: mod_gcp_and_gdrive (R11 gcp -> gdrive)"]
    end
```

| 順序 | 子計畫 Slug | 預定工作流 | 交付目標摘要 | 前置依賴 |
| :---: | :--- | :--- | :--- | :--- |
| 01 | `core_foundation_fs` | `code.full` | **Core 底層雙域（`foundation` + `filesystem`，對應 `R01a` + `R02`）**：(1) 落地資料化 `ConditionalValueRedactionRule` 並保底 `FlightLogRouter.record_perf` 預設脫敏（`[NP0-14]` / `[Guard-02]`）；(2) 將 `primitives.py` 按四正交軸拆分為 `{primitives,env_policy,json_strict,glob_matcher}.py`（`[NP0-15]`），並定錨 `HOST_CONTROL_FILENAMES` 與 `observability.now_utc_and_epoch_ms` 全倉 SSOT（`[Guard-06]`）；(3) 修復 `space` `dirty_paths` 純 `lstat` 探測（`[NP0-04]`）與 POSIX `O_NONBLOCK` 快徑 `os.set_blocking(fd, True)`（`[NP0-05]`），拆出 `vfs/policy.py` 與 `space/control_plane.py`（`[NP0-16]`）；(4) 收斂兩域 `P1/P2` 死碼／轉發殼／參數簇，純化 10 支底層單元測試（自 `test_space.py` 剝離 `~1,150L` `vfs`/`storage` 越界測試並補齊 `observability.streams` 與 `ET-FS/SPC` 負向測試）。 | 無 |
| 02 | `core_meta_pkg_root` | `code.full` | **Core 中層雙域與根啟動腳本（`metadata` + `packaging` + `yscb.py` + `scripts/*`，對應 `R01b` + `R03`）**：(1) 修復 `yscb.py` `HTTPError`／重導向 Socket 洩漏與 URL userinfo 檢核（`[NP0-01]`）、`bootstrap_cabin.py` `try...finally` 原子組態回滾（`[NP0-02]`）、`ci_release_pipeline.py` `~=`／預發行版號解析與有界 HTTP 下載（`[NP0-03]`）及 `matrix._config_write_lock` 死分支（`[NP0-06]`）；(2) 自 `installer/models.py` 拆出 425L `zip_guard.py`（`[NP0-17]`），拔除 `DependencySolver`、`ImmutableVenvPool`、`*_robust_rmtree`、`_fetch_remote_json` 與 `aggregator.__getattr__` 等空殼／死碼並收斂 `yscb.py` 業務旗標耦合；(3) 於子計畫內閉環完成 `test_packaging_installer.py` `~1,950L` 錯置 `metadata`/`env` 測試歸位、清除 `launcher` 88 個死匯入，並新增 `scripts/*` 行為與負向測試。 | `core_foundation_fs` |
| 03 | `core_exec_surface` | `code.full` | **Core 上層雙域與雙層 SDK 門面收斂（`execution` + `surface`，對應 `R04` + `R05` + `R06-code`）**：(1) 將 `sdk/advanced/__init__.py` 轉為 PEP 562 惰性門面（`[NP0-07]`），移出 6 個內部可變啟動工廠註冊器並同步公開冪等 `ensure_local_sdk_bootstrap()`（`[NP0-09]` / `[Guard-01]`），同時保留 `cli.__init__::cli_redaction_flag_spec` 合法門面（`[Guard-02]`）；(2) 修復 `lookup_compiled_module_contracts` 多態支援類別與包裝器（`[NP0-08]`）、收斂 `sdk/client_discovery.py` 三軸重複實作（`[NP0-18]`，保留逐模組 fail-open 哨兵）、修正 `rpc` `HELLO.peer_pid`、拔除 `worker_entry` `--stdin` 分支、`execution` 7 組死碼與 `bootstrap` 46 個零外部引用匯出；(3) 將 `test_runtime_daemon_{a,b}.py` 重組為 1:1 `test_execution_{runtime,daemon}.py`、修復未實際呼叫之 `T-01` 安全探針與 `_paths`/`_boot` 選配命名耦合，補齊 `ET-SURF-01..06` 並執行 `core@build --force` 熱部署。 | `core_meta_pkg_root` |
| 04 | `core_e2e_purification` | `code.full` | **Core E2E／RC 測試套件 11$\to$7 檔收斂與冷啟動加速（對應 `R06-tests`）**：於 `core` 全六域生產碼與單元接收檔穩定後原子執行：(1) 將誤埋於 `@e2e_test` 之 `>2,500L` 零子行程純記憶體測試歸還預設軌單元檔，整併並刪除 4 支歷史碎片檔（`test_surface_cli_e2e_core_{a,b,c}.py`、`test_rc_e2e_b.py`），將 `test_rc_e2e_a.py` 正名為 `test_runtime_daemon_e2e.py`；(2) 合併 `_e2e_fixture.py` 單次批次孤兒行程掃描（消除 `tearDown` `2N` 次 Windows PowerShell 冷啟動）、修復 `_cli_e2e_helpers.py` `proc.stdin` 洩漏並記憶化 20x 重複 `_package_core_release_zip` 建置、清除每檔 60–101 個死匯入；(3) 強化 18 處寬鬆斷言並補齊 `ET-CLI-E2E-01..05`（含 `[CRITICAL]` `purge`/`rollback` 子行程阻斷與篡改 `--approve` 權杖測試），完成 `core` 全軌道回歸與 `core@build` 更新。 | `core_exec_surface` |
| 05 | `mod_dev_and_testing` | `code.full` | **研發工具鏈與全倉測試底座收斂（`dev` + `dev.testing`，對應 `R07` + `[Guard-01, 03]`）**：(1) 將 `dev/testing/fixtures.py` 改接 `ensure_local_sdk_bootstrap()` 並於 `dev/ast_rules.py` 正式啟用 `importlib.import_module` 動態反射攔截（`[Guard-01]`）；(2) 於 `dev.testing` 提供輕量沙盒 `ScopedVfs` 建構輔助與內建 `NullProfiler()` 之標準測試替身基底（供下游消除私有 `core.*` 匯入與 `_prof.py` 墊片）；(3) 靜態化 `StressTestGuard.run_concurrent`、收斂無鎖全域 `_PKG_DISTS_CACHE` 與 18 參數 `DevAuditSession`、拔除 `dev/_prof.py`；(4) 移除 `LogicalTestFixture` 6 支 1 行轉發殼與死碼，**並於同一子計畫原子更新 `vscode-support/tests/` 2 檔共 29 處呼叫端**（`[Guard-03]`）；(5) 拔除 `dev/tests/` 私有 `core.*` 匯入與裸 `shutil.rmtree`，補齊 `ET-01..06` 並部署 `dev@build --force`。 | `core_e2e_purification` |
| 06 | `mod_ast` | `code.full` | **Tier-1 語法圖譜引擎收斂（`ast`，對應 `R08` + `[Guard-04]`）**：(1) 修復 `collect_status_stats` 在 `default_spaces` 子集 `-s` 下重算雜湊假陽性 `is_stale=True` 缺陷（`[NP0-10]`）；(2) 補齊暖駐 `L0Service` `.scm`/`.regions.scm` 快取失效鉤子並將原生 `tree_sitter.QueryError` 統一轉譯為 `YscbError`（`[NP0-11]`）；(3) 抽離零鎖唯讀 `ast_engine/space_status.py` 解除冷查詢拖載寫入鏈（`[NP0-20]`），並將 `ast/sdk.py` 正交拆分為 `ast/sdk/{__init__,contracts,selector,render}.py` 純契約套件（`[NP0-19]` / `[Guard-04]`）；(4) 清理 `MemberCategoryFilter`、`store.py` 12 項無用轉匯出、全域冗餘快取與 `_prof.py`，提煉 `_ast_space_helper.py`、補齊 `ISOLATED_SANDBOX` 與 `ET-AST-01..04`，部署 `ast@build --force` 並實機驗證 `ast sync`/`status`。 | `mod_dev_and_testing` |
| 07 | `mod_knowledge_db` | `code.full` | **知識庫文件治理與詞彙引擎收斂（`knowledge-db`，對應 `R10a`）**：先於工作流模組穩定 `kdb.sync-docs` 門禁：(1) 補齊 `module_entry.py` `Sequence` 匯入（消除 `get_type_hints` `NameError`）並下沉 `_collect_covered_space_files`；(2) 統一 `docs_check` 與 `execute_gate_sync_docs` 快取探針管線、收斂 5 處 `SpaceClient` 批次退避骨架與 9–11 參數快取資料簇；(3) 刪除 4 個零引用內部 `__init__.py` 重匯出桶、無效 `stamp_watermark=True` 預設分支與 `_prof.py` 墊片；(4) 將 `test_governance_unit.py` 正名為 `test_governance.py`，去重 30+ 個內聯替身類別、解除 `gate_sync_docs` 過度 Mock、補齊 `ET-KDB-01..05`，部署 `knowledge-db@build --force` 並驗證 `kdb docs check`。 | `mod_ast` |
| 08 | `mod_agents_workflow_suite` | `code.full` | **工作流微內核與軟體工程包雙模組原子同步收斂（`agents-workflow` + `agents-workflow-coding`，對應 `R09` + `[Guard-05]`）**：(1) 清除微內核 5 處軟體領域洩漏（`[NP0-21]`：刪除 `P07_walkthrough.md` 與 `P01` 硬編碼特判、將 `extract_active_requirement_ids` 遷回 `agents-workflow-coding`、參數化 `VerifyMarkdownInput.allowed_bracket_tokens`、泛化 `contributes/vscode-support.json` 遮罩）；(2) 拔除 `compiler.py` 27 項相容重匯出、3 處 1 行轉發殼、`HAS_VSCODE_SUPPORT_SDK`/`VIEW_PROTOCOL_VERSION` 死旗標與兩模組 `_prof.py`；(3) 按無狀態正交家族拆分 `builtins_plan_hooks.py`（修復 `run_check_discuss` 降級掃描）與 `gates.py`，收斂 18–19 參數 `_TierCompilePlan`；(4) 整併刪除 2 支碎片測試檔（8$\to$6 檔）、移除英文散文硬 Grep、補齊 `ET-01..08`，**同波同步建置安裝兩模組 `@build --force` 並執行 `aw compile` 與 `aw release`**。 | `mod_knowledge_db` |
| 09 | `mod_vscode_support` | `code.full` | **VS Code 雙半部模組與 TypeScript 擴充捆包收斂（`vscode-support`，對應 `R10b`）**：(1) 修復 `workspace_sync.py` 之 `DevCheckFinding` 與 `yscb.dev.sdk.CheckFinding` 4 欄位契約失配並以強型別 `TaskRef` 測試鎖定（`[NP0-12]`）；(2) 將 `extension_src/src/extension.ts` 1,744L `activate()` 單一閉包拆分為 5 個獨立可測控制器模組，根治重複 Config `WebviewPanel` 與已關閉 Git 倉庫監聽器 `Disposable` 洩漏（`[NP0-22]`），重新打包驗證 bundle `< 200 KiB` 與 SHA-256 同步；(3) 為 `vscode-support/sdk.py` 補齊 `__all__`、強型別化 `DaemonStatusSnapshot`、收斂重複 JSON Schema `$ref` 密鑰走訪器；(4) 整併刪除碎片檔 `test_bundle_sync.py`（5$\to$4 檔）、擴充 `extension.test.mjs` 控制器單元測試與 `ET-VSC-01..06`，部署 `vscode-support@build --force`。 | `mod_agents_workflow_suite` |
| 10 | `mod_gcp_and_gdrive` | `code.full` | **GCP 憑證傳輸底座與 Google Drive 協作同步終端收斂（`gcp-support` $\to$ `gdrive-workspace`，對應 `R11`）**：按內部依賴序先 `gcp-support` 後 `gdrive-workspace`：(1) 於 `yscb.gcp_support.sdk` 匯出強型別 `AuthStatusOutput`、`GCP_AUTH_STATUS_REF` 與共用傳輸常數，修復寬泛 `except YscbError` 吞沒 `STORAGE_CORRUPT`、分解 `_upload_resumable` 與 5 處 `401` 重試骨架，改接 `dev.testing` 沙盒 VFS 拔除 `_test_helpers.py` 私有 `core.*` 匯入並部署 `gcp-support@build --force`；(2) 修復 `GdriveWorkspaceModule.on_init` 與冷呼叫 `status` 惰性開庫契約（`[NP0-13]`，確保未綁定工作區與 `yscb doctor` 零建庫副作用），改接 `GCP_AUTH_STATUS_REF`、移除 `HAS_VSCODE_SUPPORT_SDK`／測試轉發殼／`_prof.py`，完成 `reconciler`/`scanner`/`drive_client` `S1/S3/S4/S5` 收斂、拔除 `_fake_drive.py` 私有 `core.*` 匯入、補齊 `SECURITY_GATED`／`ROUTE_SHADOW`／`Detached HEAD`／OAuth `5xx` 負向測試並部署 `gdrive-workspace@build --force`。 | `mod_vscode_support` |

- **跨子計畫六大強制協同護欄（`[Guard-01]`–`[Guard-06]`，源自 `R12 §2.3`）**：
  1. **`[Guard-01]`**：`03: core_exec_surface` 封閉 `sdk.advanced` 可變註冊器時必須同提交公開 `ensure_local_sdk_bootstrap()`，隨後 `05: mod_dev_and_testing` 始可移除 `fixtures.py` 動態匯入並開啟 `ast_rules.py` 之 `import_module` 攔截。
  2. **`[Guard-02]`**：`01: core_foundation_fs` 抽象化 `redaction.py` 時必須確保無參數／未注入之 `FlightLogRouter.record_perf` 仍持有預設脫敏保護，且 `03: core_exec_surface` 必須保留 `cli/__init__.py::cli_redaction_flag_spec` 門面匯出。
  3. **`[Guard-03]`**：`05: mod_dev_and_testing` 移除 `LogicalTestFixture` 6 支 1 行轉發殼時，必須於同一子計畫同步更新 `vscode-support/tests/` 29 處呼叫端，嚴防跨波次測試中斷。
  4. **`[Guard-04]`**：`06: mod_ast` 將 `ast/sdk.py` 套件化為 `ast/sdk/` 時，同步更新 `ast/tests/test_e2e_scenarios_and_extensions.py:L86` 單檔路徑斷言。
  5. **`[Guard-05]`**：`08: mod_agents_workflow_suite` 必須於同一子計畫內原子修改、同步建置安裝 `agents-workflow@build` 與 `agents-workflow-coding@build`，並立即執行 `aw compile` 與 `aw release`，嚴禁兩模組跨波次拆開部署。
  6. **`[Guard-06]`**：`01: core_foundation_fs` 先行建立 `core.foundation` 之 `HOST_CONTROL_FILENAMES` 與 `now_utc_and_epoch_ms` 正準落點並更新 `test_core_architecture.py` 白名單，供 `02`、`03` 直接複用。

---

## 3. 批次授權與雙軌熔斷協議 (Batch Waiver & Triage Policy)

- **中繼子計畫停靠授權**：經本藍圖簽核後，授權於連續巡航期間豁免各中繼 `aw.sub-plan` 之逐站人工簽核停靠（各子計畫內部所有必要交付、門禁與實機驗證不得略過），統一收斂至母計畫 `aw.batch-review` 總驗收。
- **阻斷性異常（Blocking）紅線**：
  1. 觸發 **Two-Strike**（同一子計畫之 `dev check --strict`、`dev test`、TypeScript bundle 建置或 `aw plan check` 連續兩次修復嘗試仍失敗）。
  2. 發現未列入 `R01`–`R12` 之跨模組公開 SDK 破壞性契約衝突，或違反 `[Guard-01]`–`[Guard-06]` 導致下游已安裝 `@build` 模組、`yscb.py` 啟動器或現有 `aw` 工作流引擎無法運作。
  3. 實證發現某項 `S6` 拆檔或 `Mode A` 清理會破壞 100% 行為／錯誤碼語意等價或觸碰 `Out-of-Scope` 之 35 座受保護狀態機。
  - **處置動作**：**立即停手熔斷**，於當前子計畫（或返回母計畫）插入 `aw.discuss@<topic>` 執行 5-Whys 根因分析並呈交開發者拍板，嚴禁硬寫相容 Hack 或繞過斷言。
- **非阻斷性異常（Non-Blocking）緩決規則**：
  1. 經 `ast refs` + `ast grep` 驗證完全侷限於單一檔案內部之次要 `P2` 打磨項、非核心選配邊界訊息微調，或受宿主環境限制（如未綁定真實 Google OAuth／雲端帳號之純外部實網互動）而不影響沙盒自動化驗證與下游子計畫契約之獨立遺留項。
  - **處置動作**：詳實登錄至母計畫 `deferred_issues.md`（單調編號 `DI-01`, `DI-02`...，載明來源子計畫、實證現象、確認非阻斷之依據與建議處置選項），跳過該局部項繼續巡航推進，最終於 `aw.batch-review`（`batch_summary.md` `§2`）逐條呈交開發者統一裁決。

---

## 4. 批次藍圖簽核 (Blueprint Approval)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 子計畫清單、依賴順序與雙軌熔斷協議給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [x] 確認子計畫拆解清單、依賴拓撲、批次中繼停靠豁免授權與阻斷／非阻斷雙軌熔斷協議
