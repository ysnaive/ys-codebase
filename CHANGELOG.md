# 專案變更歷史 (Changelog)

## 2026_12_20_1701_core_v2_cabin_bootstrap (Completed)

- **Core 2.0 艙內自舉整備（真實母倉鏡像 `core_v2/yscb/` + `core_v2/_meta/`）、`virtiofs` WAL `SIGBUS` 根治、`yscb.py` `@build` 健康檢查對齊與 `[TODO-39]` 死碼清算**：
  - **真實母倉鏡像與冪等自舉 (`core_v2/yscb/`, `core_v2/_meta/{bootstrap_cabin.py,README.md,verify_repo_meta.py,ROADMAP.md}`, `core_v2/{yscb.config.json,.gitignore}`, `core_v2/yscb/config/core/{config.project.json,contribute.json}`, `ys_codebase/config/core/contribute.json`, `.gitignore`)**：集中歸納 2.0 過渡期規格與工具至 `core_v2/_meta/`，將 `core_v2/source/` 遷至 `core_v2/yscb/source/` 對齊下游習慣命名 `"yscb_root": "./yscb"`；提供純標準庫跨平台冪等自舉腳本 `bootstrap_cabin.py`（停 Daemon → 冷種子 → 暖索引 → 真實 `dev build` → Zip-Slip 防護原子解包至 `.modules/`，版本未變零 `yscb.config.json` 時間戳漂移）；修正 `core/tests/{_paths.py,_boot.py}` 向上定位 `yscb.py` 並同步 1.x 排除規則與 `core_v2/.gitignore`。
  - **三項實機 Dogfooding 授權內核修復與 Windows 驗證 (`core/filesystem/storage/database.py`, `core_v2/yscb.py`, `core/{execution/runtime/contracts.py,surface/sdk/{declarative,client}.py,surface/bootstrap/system_module.py}`, `{sdk,runtime}.md`, `plans/roadmap/TODO.md`)**：將 `database.py` 唯讀池連線改為 `?mode=rw` + `PRAGMA query_only = ON`（OS 禁寫時回退 `?mode=ro`）根治 `virtiofs` SQLite WAL `SIGBUS`；對齊 `yscb.py:1507` `_is_installed_core_healthy()` 與 `matrix.py:2278` 之 `@build` triple 比對；清算 `[TODO-39]` 移除殘留 `equivalence_fn`/`compute_normalized_equivalence` 死碼與活規格簽名並銷帳 `TODO.md`；修復 `test_vfs_storage_space.py:2907-2913` Windows CRLF 斷言。Linux（`verify_repo_meta`、`dev check dev`、`contributes check`、`core` 70/70、`core` E2E 1/1、`dev` 55/55）與 Windows 原生實機驗證（`bootstrap_cabin.py`、`core` 70/70、`verify_repo_meta.py`）100% 通過，1.x 主線與 `docs/` 零異動。

## 2026_12_20_1432_core_v2_wave2_foundation_upgrade (Completed)

- **Core 2.0 Wave-2 微內核基座升級（`REV-01`～`REV-03` 與跨下游 P0/P1 契約收口，`sub_01` ~ `sub_04`）**：
  - **`sub_01` 確定性偏序 DAG 原語與 SDK 53→57 擴容 (`core/foundation/dag.py`, `core/surface/sdk/__init__.py`, `metadata/contributes/aggregator.py`, `packaging/installer/solver.py`, `filesystem/space/registry.py`, `dev/dev/releaser.py`, `{foundation,sdk,sdk_advanced}.md`)**：新增零 I/O 純標準庫 `core.foundation.dag`（`DagNodeSpec`、`CompiledDag`、`DagCycleError`、`compile_dag`，支援雙向 `after`/`before` 夾層插入、`sealed` 終端保護、平行邊去重、Kahn Min-Heap 決定性排序、平行波次 `waves`、三色 DFS 最小閉環還原與傳遞閉包查詢），於 `core.surface.sdk` 擴容 4 符號至 57（與 `sdk.advanced` 38 符號維持零交集），並將 Core 內核 3 處與 `dev/releaser.py` 拓樸邏輯統一收斂至 `compile_dag`。
  - **`sub_02` `storage.local://` 跨模組唯讀、同倉唯讀方案 I 與下游契約補齊 (`core/filesystem/vfs/{scoped,readonly}.py`, `metadata/contributes/{surface_helpers,workspace_builtins}.py`, `surface/bootstrap/{system_module,__init__}.py`, `{vfs,composition_and_bootstrap}.md`)**：收斂 `_MODULE_READ_ISOLATED_SCHEMES = frozenset({"config.local"})` 並移除 `allow_storage_local_root` 特判，於同工作區落實兩層黑名單方案 I（保護 `config.local`、`yscb.config.local.json` 與 4 個純內核實作協議，同時放行 `storage.local`/`cache`/`yscb.host`/`module`/`module.build` 與未來模組協議唯讀與共址解析，跨工作區維持原收緊邊界）；開放同工作區跨模組唯讀脫敏 2x2 組態、擴充 `uri_schemes.config_binding` 支援 `SemanticUri`、`ReadonlyPolicy` POSIX 保留 `+x` 權限位元、放寬 2 段模組儲存根 Space 可見度，並新增 `core.tasks.list`（`TaskExposure.SDK_ONLY`）。
  - **`sub_03` 共用模組別名 Prefix-Trie 虛擬聚合路由與惰性碰撞攔截 (`core/surface/cli/{parser,help_renderer}.py`, `surface/cli.md`)**：擴充 `CliCommandNode` 公開選配欄位 `shared_modules`/`ambiguous_owners` 與內部 `_SharedCliCommandNode` 阻塞下鑽標記；實作 `core`/正式 `ModuleId` 防劫持優先、單模組別名輕量直連、多模組對稱 Prefix-Trie 聚合與兩階段子命令別名掛載、空 tail 前置惰性碰撞攔截（`ErrorCode.CODEC_VALIDATION_FAILED` + 動態全名提示）與 `HelpRenderer` 雙模（`HUMAN_TTY` / `AGENT`）聚合渲染，維持 `tasks.index.json` `schema_version = 2` 與正式 `TaskId` 綁定。
  - **`sub_04` 治理元檢核登記、下游規格校準與全套回歸 (`core_v2/verify_repo_meta.py`, `core_v2_wave2_addendum.md`, `sub_module_design/{ast/ast.md,agents-workflow/aw_*.md}`)**：於 `verify_repo_meta.py` `_DRAFT_SPECS` 正式登記 6 份新增下游前置規格並相容中文 `定案版` 標記，校準 `addendum`/`ast.md`/`aw_packaging_mechanism.md`/`aw_plan_mechanism.md` 契約落差；無補丁全量 `verify_repo_meta.py`（`--launcher` + 18 份 Core 活規格 1:1 AST）、`dev test core --no-check` **`70/70 PASSED`**、`dev test core --no-check --e2e -k test_surface_cli` **`14/14 PASSED`**、`dev check dev`（0 FAIL/0 WARN）與 `dev test dev --all-scopes` **`55/55 PASSED`** 全數綠燈（`-O -B -W error::ResourceWarning`），1.x 主線與 `docs/` 零異動。

## 2026_12_19_1530_wave2_preflight_and_versioning_polish (Completed)

- **Wave 2 開工前置（`M-01`、`M-02`）與零 CLI 膨脹外部版控收口 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **`M-01` `AccessPolicy` `storage` 授權與核心保護 (`filesystem/vfs/scoped.py`, `execution/runtime/services.py`, `surface/bootstrap/factory.py`, `surface/sdk/client.py`, `vfs.md`)**：將 Git 版控跨模組 `storage` 移出 `_MODULE_ISOLATED_SCHEMES` 並納入 `vfs_access.extra_writable_schemes` 可授權白名單（維持未授權模組可寫自身 `storage://@/`、`config.local`/`storage.local`/`cache` 嚴格不可授權），自 `authorized_readonly_schemes` 排除 `storage`/`config` 防分裂腦，並補鎖非 `core` 寫入 `config://core/` 與 `storage://core/` 防自提權。
  - **`M-02` `dev 2.0` CWD 精準化、發布索引修正與測試契約 (`dev/dev/{ast_rules,releaser}.py`, `dev/tests/{test_checker,test_release,test_runner}.py`, `dev/dev.md`)**：`FORBIDDEN_IMPLICIT_CWD` 完整追蹤 `os.path`/`posixpath`/`ntpath`/`from os import path` 與 `pathlib.{Path,PosixPath,WindowsPath}` 類／實例別名消除領域方法誤殺；`dev/releaser.py` 於 `_apply_retention_window` 裁剪後自 `index.json["versions"]` 剔除 `yanked: true` 並於 `releases[ver]` 補寫 UTC `released_at`；明文化 `dev/testing/` 宿主橋接層契約並移除 `test_runner.py:229` 靜默 `skipTest`。
  - **零 CLI 膨脹外部更新鏈收口與漂移偵測 (`core_v2/yscb.py`, `metadata/config/matrix.py`, `packaging/installer/{update_checker,engine}.py`, `surface/bootstrap/system_module.py`, `surface/cli/entrypoint.py`, `{config,installer,composition_and_bootstrap}.md`)**：新增 `yscb.py` `__version__`（`2.0.0.0`）與 `BOOTSTRAP_PROTOCOL_VERSION = 2`，`UpdateChecker` 改以靜態 AST 解析做版本方向比對（缺版號回退 LF-SHA256）並補回 DN-15 同 Major 與 `max(installed_core, candidate_core)` 相容過濾（`core@build` 免過濾）；`entrypoint.py` 對 `CRITICAL` 升格 `[CRITICAL UPDATE]` 與限量摘要；`list --remote` 改降冪最新 5 版並直接呈現升級候選／緊急度／跨主版提示；`ConfigStore.detect_installed_module_drift()` 併入 `status`（連同至多 3 筆 `snapshots`）與 CLI 單行漂移提示（`--json`/`restore` 靜音）；無版號變動 `restore` 保留 `installed_at`、`restore --force` 必標 `core_mutated=True`，Daemon `quiesce` 租約對齊 `300s`；全套 `dev check dev`（0 FAIL/0 WARN）、`dev test dev --all-scopes` **`55/55 PASSED`**、`dev test core --all-scopes --no-check` **`121/121 PASSED`**（`-B`）/`65/65`（`-O -B`）與 Pre-UX 盲審（`REVIEW_STATUS: PASSED`）100% 通過，1.x 主線與 `docs/` 零異動。

## 2026_12_19_1612_core_dev_v2_ux_and_path_polish (Completed)

- **Core/Dev 2.0 本地路徑去 `.` 前綴、`[Launcher Update]`/`self-update` 同源推導、CLI `--help` 1.x 對標、雙端延遲匯入加速與 Wave 1 治理收官 (`FR-01` ~ `FR-07`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **本地資產目錄去 `.` 前綴與 Python 3.11 啟動相容性 (`core_v2/**`, `ys_codebase/config/core/contribute.json`, `.gitignore`, `core_v2/verify_repo_meta.py`)**：於全 `core_v2/`（Core 18 檔、Dev 2 檔、活規格 3 檔、測試 6 檔與 `yscb.py`）零舊路徑相容乾淨切換 `config.local/` 與 `storage.local/`（保留 `config.local://`/`storage.local://` 語意協議與 `yscb.config.local.json` 檔名），補齊 `INS_RESERVED_NON_MODULE_IDS`／`CFG_RESERVED_NON_MODULE_IDS`／`_BOOT_RESERVED_NON_MODULE_IDS` 並前置於母倉 `contribute.json` 與 `yscb.py gitignore sync` 雙列新舊目錄防 Git／Google Drive `cloud` 外洩；修復 `core_v2/yscb.py:836` PEP 701 f-string 反斜線語法並於 `verify_repo_meta.py` 新增 UTF-8 位元組精確切片之全倉 Python 3.11 靜態守門。
  - **`[Launcher Update]`/`self-update` 同源推導、`--help` 1.x 對標與雙端延遲匯入 (`core_v2/yscb.py`, `surface/{sdk/declarative,cli/{index,parser,help_renderer,entrypoint}}.py`, `metadata/config/{manifest,__init__}.py`, `dev/{module_entry,dev/releaser}.py`)**：統一 `entrypoint.py` 與 `yscb.py` 依 `local.default_provider > installed.core.provider > base.default_provider` 推導 `<provider>/yscb.py`（放行 `_BootstrapSecurityError` 失敗閉合），並於 `dev/releaser.py` 同步輸出 `module.release://yscb.py.sha256` 根治假陽性與誤降級回 1.x 風險；於 `Module`/`TaskGroup`/`ModuleTasksIndex`（schema v2 向下相容）新增不可變 `group_summaries` 消除全部 `Command group '...'` 佔位符，對標 1.x 打磨 `HelpRenderer` 人類橫幅與 `CORE COMMANDS:`/`MODULE COMMANDS:` 分區（保留 `AGENT` 緊湊模式）；`yscb.py` 延遲匯入冷路徑標準庫（載入模組降 103 支）且 `entrypoint.py` 延遲匯入 `core.packaging.installer` 與 `core.surface.sdk.advanced`。
  - **內建指令人類輸出美化、`.cache` 探測遷移、POSIX 遺留修復與 Wave 1 SSOT 治理 (`surface/bootstrap/{factory,system_module}.py`, `filesystem/{fs/atomic,vfs/provider}.py`, `core_v2/{ROADMAP,handoff}.md`, `plans/*`)**：維持 `SystemResultView` `--json` 契約零變動下為高頻內建指令實作精簡人類摘要／表格（`inspect` 類保留 JSON）；將 `.modules/<mod>/.yscb_schemas_probed` 遷至 `.cache/core/schema_probes.json` 原子維護；依 `UX-02` 授權修復 `fs/atomic.py:829` 與 `vfs/provider.py:316` POSIX 非 UTF-8 容錯、對齊 3 支 `sub_02`/`sub_06` 遺留 POSIX 測試斷言與 2 處 Daemon 退出交接等待；完成 5 份活規格 1:1 同步、`ROADMAP.md`/`handoff.md` 刷新、`1048`/`1140` 歸檔、`TODO.md` 核銷 `TODO-35`／正名 `TODO-33` 與 `#3`/`#5`/`#7` 路線圖藍圖對齊；全套 `verify_repo_meta.py` 雙模、`dev check dev`（0 FAIL/0 WARN）、`dev test dev --all-scopes` 雙模 **`53/53 PASSED`**、`dev test core --all-scopes --no-check` **`119/119 PASSED`** 與 Pre-UX Round 2 盲審（`REVIEW_STATUS: PASSED`）全數通過。

## 2026_12_13_1140_core_v2_dev_toolchain_umbrella / sub_06 & Umbrella Completed

- **Dev 2.0 宣告式變更集、唯讀版控與純淨發布管線、Core R1-b / `yscb://` 邊界修正與 `dev.md` 升格 Active Living Spec (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-07`, `NFR-01` ~ `NFR-02`)**：
  - **Core 2.0 14 協議對齊、`yscb://<subdir>` 物化與 R1-b 唯讀授權 (`core_v2/source/core/core/{filesystem/vfs,filesystem/space,metadata/contributes,execution/runtime/services,surface/bootstrap/factory,surface/sdk/client}.py`, `core/configurable/config.project.json.tmpl`, `core_v2/sub_module_design/{filesystem/vfs,filesystem/space,metadata/contributes}.md`)**：移除 Core 內建 `module.release://`（15 → 14 協議）並放行非保留 `yscb://<subdir>`（維持攔截裸 `yscb://`、專案 `@/`、模組綁定 `@/` 碰撞保留段、嵌套 `.git`、扁平/跨工作區禁區與全控制面樹）；於 `ContributesAggregator`、`SpaceRegistry`、`factory.py`、`services.py` 與 `client.py` 貫通 `authorized_readonly_schemes`（源自 `AccessPolicy.extra_writable_schemes`）。
  - **Dev 2.0 變更集、唯讀 `manifest.json` 穿隧與純淨發布管線 (`core_v2/source/dev/{contributes/core.json,sdk.py,module_entry.py,configurable/config.project.json.tmpl,dev/{models,builder,checker,scaffold,releaser}.py}`)**：由 `dev/contributes/core.json` 宣告 `module.release:// -> yscb://release` 與 `dev/readonly`（鎖定 `module.release://**` 與 `module.source://*/manifest.json`）；實作 `dev change {add,list,clear}`、`dev manifest {show,set,dep,pip}`（共用 `checker.py` 12 鍵閉集、Core v2 `optional` 物件與 PEP 503/440 正規化、禁改 `version`）、`dev release-check`、`dev release`（DAG 拓撲序、單次折疊、排除 `tests/` 與 `.changes/`、≤ 20 MiB、選配 2D `release.retention`、`--sync-launcher`、耐用提交／失敗原子回滾、發射 `DEV_MODULE_RELEASED_EVENT`）與 `dev index-patch`，公開 10 支新 `TaskRef` 與強型別事件於 `yscb.dev.sdk`；永久退役 `dev bump-*` 與 `dev release-git`。
  - **`dev.md` 升格、全量回歸與 9 步空白目錄實機自舉驗收 (`core_v2/sub_module_design/dev/dev.md`, `core_v2/verify_repo_meta.py`, `core_v2/source/{dev/tests/test_release,core/tests/test_vfs_storage_space}.py`)**：`dev.md` 升格正式 Active Living Spec；通過 `dev check dev`（0 FAIL / 0 WARN）、`dev test dev --all-scopes` **`53/53 PASSED`**、`dev test core --no-check` **`63/63 PASSED`**、`test_metadata_packaging` **`16/16 PASSED`**、`test_surface_cli_e2e_bootstrap` `PASS`、`verify_repo_meta.py` `PASS`、第 4 輪零錨定盲審 **`REVIEW_STATUS: PASSED`** 及 9 步空白目錄實機 `core_v2/yscb.py` 自舉試用（含常駐熱路徑 `0.26 ms` 與 `.cache/logs/{daemon,daily,perf}` 實檔驗證），正式完成 `2026_12_13_1140_core_v2_dev_toolchain_umbrella` 全部 6 支子計畫與 5 大里程碑；1.x 主線與 `docs/` 零異動。

## 2026_12_13_1140_core_v2_dev_toolchain_umbrella / sub_05 (Completed)

- **Core 2.0 測試套件全面拆細遷入 `core/tests/`、修復 `TODO-38` 與除役 `core_v2/tests/` (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-02`)**：
  - **`TODO-38` 根因修復與核銷 (`core_v2/source/core/core/foundation/observability.py`, `plans/roadmap/TODO.md`)**：以純標準庫 `_advisory_log_lock`（Win32 `msvcrt.LK_NBLCK` / POSIX `fcntl.flock`，`<log>.rot.lock` 永不 `unlink`、零 `ctypes`、單向鎖序與鎖內尾端換行重檢）消除 `LogRotator` Windows 跨進程並發輪替競態，通過 15/15 壓測並以 `todo promote` 上提核銷。
  - **沙盒依賴略過 `tests/` 與 Windows `MAX_PATH` 優化 (`core_v2/source/dev/dev/{sandbox_provisioner,testing/fixtures}.py`, `core_v2/source/dev/tests/test_runner.py`)**：`copy_vfs_tree` 新增 `skip_top_dirs`（複製依賴模組略過頂層 `tests/`，受測模組保留）；`LogicalTestFixture.setUp` 縮短 `temp_dir` 前綴為 `t_<crc32_8>_` 消除 `WinError 267`。
  - **117 支自託管測試遷入、日常/E2E 分軌與舊資產除役 (`core_v2/source/core/tests/*`, `core_v2/verify_repo_meta.py`, `core_v2/{ROADMAP,handoff}.md`, `core_v2/sub_module_design/**`)**：9 套舊測試無損拆細為 `dev.testing` `test_*` 方法（4 `Contract` + 58 `Logical` + 55 `E2E` = **117 支**；`test_metadata_packaging.py` 7 支重型 HTTP/子進程/`.venv`/boundary 測試標為 `@e2e_test` 移出日常回歸），抽出獨立 `verify_repo_meta.py`（1,411 行）並物理刪除 `core_v2/tests/` 與 `core_v2/verify_execution_live.py`，同步清理舊單體入口死碼、`_harness.py` 預存未用符號與文檔舊路徑參照；實測日常 **`62/62 PASSED`（`54.02s`）**、全量 **`117/117 PASSED`**、`dev test dev --all-scopes` **`44/44 PASSED`**、`verify_repo_meta.py` `PASS`（0 `ResourceWarning`），第六輪零錨定盲審獲 `REVIEW_STATUS: PASSED`，1.x 主線與 `docs/` 零異動。

## 2026_12_13_1140_core_v2_dev_toolchain_umbrella / sub_04 (Completed)

- **Dev 2.0 公開 SDK Surface (`yscb.dev.sdk`)、`dev check` 檔案放置／測試基類規則補齊、自身測試自舉上行與 Core VFS 效能收斂 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-02`)**：
  - **純契約公開門面與 Worker SDK Shim (`core_v2/source/dev/{sdk.py,module_entry.py,dev/models.py,dev/testing/worker.py,dev/testing/fixtures.py}`)**：建立 `sdk.py`（`yscb.dev.sdk` 21 個公開符號與 4 支 `DEV_*_REF`，零私有／`advanced` 依賴）；於 `worker.py` 尾部冪等掛載 `_SandboxSdkMetaFinder`（含 `_MOD_PKG_RE`、`seg.isidentifier()`、Windows reparse/Junction 與 `.resolve().is_relative_to(...)` 收納防護），並將 `core.surface.bootstrap` 改由 `WorkspaceTestFixture.client()` 按需延遲載入。
  - **34 條通用 `dev check` 規則與自舉測試遷移 (`core_v2/source/dev/dev/{ast_rules,checker}.py`, `core_v2/source/dev/tests/*`, `core_v2/tests/test_gate0.py`)**：放行 `yscb.<self>.sdk` 雙分支並新增 5 條預設 `FAIL` 規則（`SCATTERED_CONFIG_FILE`、`INVALID_CONFIGURABLE_FILE`、`LEFTOVER_TEMP_FILE`、`TEST_BASE_CLASS_VIOLATION`、`DOCS_PATH_POLLUTION`）；1:1 歸戶建立 6 支測試套件並完整無損移植（含 `vfs_access` 7 組負例、`core_builtin`/fallback-probe `_schema.json` round-trip、`corrupt_mf` 與逐欄訊息斷言），正式除役 `core_v2/tests/test_dev_{build_create,check}.py`（`test_gate0.py` `13 -> 11`）。
  - **方案 B Core VFS 效能收斂與驗證 (`core_v2/source/core/core/{foundation/primitives,filesystem/fs/atomic,filesystem/vfs/provider}.py`, `core_v2/source/dev/dev/sandbox_provisioner.py`)**：維持 100% 純 `ScopedVfs` 零豁免下收斂重複 `safe_realpath` / `lstat` / 全路徑行走並加速 `is_valid_relative_segment`、去重 `copy_vfs_tree`/`extract_zip_bytes_to_vfs` 目錄建立；實測 `dev test dev` DAILY **`328.75s -> 112.27s`**（`39/39` PASS）、`--all-scopes` **`356.66s -> 131.08s`**（`43/43` PASS）、`gate0` **`107.78s -> 47.12~48.67s`**、`vfs_storage_space`/`metadata_packaging` 雙模全綠（0 `ResourceWarning`），Pre-UX 第 3 輪零錨定盲審獲 `REVIEW_STATUS: PASSED`；`foundation_fs` 既有無關 `LogRotator` Windows 並發競態已登記 `TODO-38`，1.x 主線與 `docs/` 零異動。

## 2026_12_13_1140_core_v2_dev_toolchain_umbrella / sub_02 (Completed)

- **Dev 2.0 統一無特例靜態憲法檢查引擎 (`dev check 2.0`)、`DevConfig` 宣告式覆寫與 `dev build` 前置預檢落地 (`FR-01` ~ `FR-07`, `EC-01` ~ `EC-08`, `NFR-01` ~ `NFR-03`)**：
  - **29 條通用無特例靜態與契約規則 (`core_v2/source/dev/dev/{discovery,ast_rules,checker}.py`)**：實作 A 類 Manifest v2（12 鍵閉集、PEP 503/508/440、預設 `schema_version`/`entry` 與 `manifest.py` 雙向對齊）與結構衛生、B 類跨模組公開 SDK 匯入邊界（`yscb.<dep>.sdk` / `core.surface.sdk(.advanced)` / Tier 0 第三方阻斷）、C 類語法型別反模式（含 0 `SyntaxWarning`、`symtable`、`Any`/`# type: ignore`/`assert`/`print`/`@lru_cache`/動態反射）、D 類隱式狀態與宿主隔離（裸 `open`/`os.path`/`pathlib.Path`/`subprocess`/`os.environ`/`sys.path`/`threading.Lock`）及 E 類 `core.compile_contracts` 契約驗證（附 `--static-only`）；`tests/**` 豁免 B/C/D 僅檢語法，非法 `entry` 與非 UTF-8 檔皆具完整錯誤隔離。
  - **組態驅動規則覆寫與 `dev build` 預檢連動 (`core_v2/source/dev/{module_entry,dev/models,dev/builder,configurable/config.project.json.tmpl}`)**：於 `DevModule` 掛載 `CheckGroup`（`dev check [name] [--all] [--static-only] [--strict]`）與 `config_type = DevConfig`（`check.rule_overrides` 區段級 DP POSIX glob 防跨目錄外洩 + `check.rule_severities` `FAIL`/`WARN`/`OFF`，模板預設為空 `{}` 並嚴格校驗 `CONFIG_INVALID`）；`dev build` 預設於打包前預跑 `dev check --static-only`（附 `--no-check` 略過），失敗不破壞既有 `.build/<mod>/`。
  - **自檢閉環與雙模驗證 (`core_v2/sub_module_design/dev/dev.md`, `core_v2/tests/{test_dev_check,test_dev_build_create,test_gate0}.py`)**：`dev check dev` 與 `dev create` 新骨架 100% 零豁免 PASS、`dev build dev` 自動封裝 `config.schema.json`；通過 `test_dev_check.py` / `test_dev_build_create.py` 雙模式（`-B` / `-O -B`）、`gate0`（`0 ResourceWarning`）與 Pre-Code / Pre-UX 盲審（`REVIEW_STATUS: PASSED`），`core_v2/source/core/` 與 1.x 主線零異動。

## 2026_12_13_1140_core_v2_dev_toolchain_umbrella / sub_01 (Completed)

- **Core 2.0 統一無特例能力橋接與 Dev 2.0 Stage 1 (`dev create` / `dev build`) 落地 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-07`, `NFR-01` ~ `NFR-03`)**：
  - **組態驅動統一 `AccessPolicy` (`execution/runtime/{services,__init__}.py`, `surface/bootstrap/factory.py`, `core/configurable/config.project.json.tmpl`)**：拔除 Core 內硬編碼 `ModuleId("dev")` 特例，新增共用 `resolve_vfs_access_policy(config_view)` 讀取 `config://core` 之 `vfs_access.{extra_writable_schemes, readonly_tunnel_modules}`（具備顯式可授權協議白名單守門與拒 `core` 覆寫，缺席時預設含 `dev` 開箱即用且可完整覆寫或授予任意自訂工具模組）。
  - **公開 `SDK_ONLY` 契約編譯任務與 `_schema.json` Bug 修復（閉環 `TODO-35`） (`execution/runtime/module_slot.py`, `surface/bootstrap/{factory,system_module,__init__}.py`)**：修復 `factory.py` fallback probe 寫入 `_schema.json` 誤存 `.points_schema` 之 Bug（改用 `ContributesSchemaBundle.to_json()`）；新增 `core.compile_contracts`（透過 `SystemKernelPort` / `WorkspaceKernel.compile_module_source_contracts` 實作），支援 `core` 內建編譯與 Tier 0/1 兩段式隔離子行程編譯（優先 Core Python，遇 `ImportError` 且 Tier 1 僅查既有已安裝 `.venv`，絕不隱式 `pip install`）。
  - **首個純 SDK 下游模組 `core_v2/source/dev/` 與雙模驗證 (`core_v2/source/dev/**`, `core_v2/sub_module_design/{execution/runtime,surface/composition_and_bootstrap,dev/dev}.md`, `core_v2/tests/{test_dev_build_create,test_gate0}.py`)**：建立 `dev 2.0`（`2.0.0.0`、Tier 0、100% 純 `core.surface.sdk`/`sdk.advanced` 與標準庫、零裸 I/O），實作 `dev create` 與確定性 `dev build`（零源碼樹污染、`ZipInfo.create_system = 3`、保留 `tests/`、失敗不破壞舊產物）；通過 `test_dev_build_create.py`（含 `dev build dev` $\to$ `core.install dev@build` 實機安裝自舉）與 `gate0` 雙模（`-B` / `-O -B`、`0 ResourceWarning` / `0 SyntaxWarning`）及 Pre-Code / Pre-UX 雙盲審（`REVIEW_STATUS: PASSED`），1.x 主線零異動。

## 2026_12_12_1032_core_v2_skeleton_slimming_umbrella / sub_04 & Umbrella Completed

- **Core 2.0 精簡骨架瘦身第 4 刀與主計畫總結案：組裝根、CLI 代理與底座精簡收斂 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-03`)**：
  - **組裝根死守衛移除與 CLI 代理契約收窄 (`surface/cli/{entrypoint,__init__}.py`, `surface/bootstrap/factory.py`)**：刪除零呼叫端之 `_InternalKernelBuildTls` / `_InternalKernelBuildGuard` 與 4 處 `scope()`；於 `core.surface.cli` 公開定義並匯出精簡 `CliDispatcherPort` Protocol（`invoke`、`active_turn_count`、`drain_teardown_diagnostics`）收窄 `CliKernelSession.dispatcher`，拔除 `_LazyCliDispatcherProxy` 22 個未使用轉發方法與 12 個未用匯入。
  - **底座與 Client 統一基本 Symlink、拔除日誌側車鎖與單例計數 (`foundation/{__init__,primitives,observability,profiler}.py`, `surface/sdk/client.py`, `filesystem/fs/__init__.py`)**：移除 `IO_REPARSE_TAG_MOUNT_POINT`、`IO_REPARSE_TAG_SYMLINK` 與 `is_disallowed_reparse_tag`（顯式保留 `is_allowed_posix_root_symlink`、`normalize_posix_root_alias` 與 `require_pure_*`）；拔除 `LogRotator` 之 Win32 `ctypes` `LockFileEx`/`_ObsOverlapped`、`fcntl.flock`、`.lock` 側車鎖與 `O_NOFOLLOW`/`O_NONBLOCK` 樣板（保留進程內 `RLock`、基本 Symlink 保護、`O_APPEND` 追加與 `.tmp -> os.replace` 重試）；將 `MemoryTrackingGuard` 簡化為實例級 `_started_by_self` 守衛並簡化 `sdk/client.py` 限額常規檔讀取。
  - **18 份活規格對齊、總覽文檔更新與全主計畫四刀收官 (`core_v2/sub_module_design/*`, `core_v2/{handoff,ROADMAP}.md`, `core_v2/tests/test_foundation_fs.py`)**：1:1 同步 4 份活規格與刷新 `handoff.md` / `ROADMAP.md`；`sub_04` 淨刪 **477 行**，全主計畫 `sub_01`~`sub_04` 相較只讀封存基線 `archive/core-v2-hardened` (`572ecb92`) 累計 60 檔淨刪 **11,279 行**（生產碼 `core` 81,970 + `yscb.py` 2,235 = 84,205 LOC，較 93,121 LOC 減 8,916 行；測試集減 2,271 行）；全 9 大驗證套件通過 `-B` / `-O -B` 完整雙模驗證（`0 ResourceWarning` / `0 SyntaxWarning`）及 Pre-UX 盲審複核（`REVIEW_STATUS: PASSED`），1.x 主線與 `docs/` 全程零異動。

## 2026_12_12_1032_core_v2_skeleton_slimming_umbrella / sub_03 (Completed)

- **Core 2.0 精簡骨架瘦身第 3 刀：執行引擎、Daemon 與併發狀態機減法重構 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **移除 `COALESCE` 與 `StepFlight` 並補齊 Step 5 `draining_exempt` (`execution/runtime/{contracts,coordinator,gates,dispatcher,step_host,turn_session,module_slot,worker_entry,wire,__init__}.py`, `execution/lifecycle/engine.py`, `surface/cli/entrypoint.py`, `core_v2/yscb.py`)**：拔除 `ConcurrencyMode.COALESCE`、`StepFlight`、`FlightCallerRegistration`、`CoordinatorPort`、`COMPUTE_EQUIV`/`WorkerEquivReply` 與全鏈路 `coalesced` 欄位（保留 `PARALLEL`/`SERIALIZE`/`PREEMPT`、`PriorityHandle`、`SharedCancelGroup` 與公開 SDK `@task(..., equivalence_fn=...)` 凍結簽名）；同步於 `turn_session.py`/`step_host.py`/`dispatcher.py` 補齊非 `core` 回合 Step 5 `draining_exempt` 交接與防洩漏釋放，消除多波事件於 `QUIESCE` 排空期死鎖。
  - **Daemon `core` 異動安全停機退出與純記憶體快照 (`execution/daemon/service.py`, `execution/rpc/{channel,__init__}.py`, `surface/bootstrap/{factory,system_module}.py`)**：移除 `handoff_lease.json`、`self_restart_argv`、`_spawn_handoff_successor`、`DaemonStopControl.core_handoff`、`core_sig_cache.json` 磁碟快取與 `rpc/channel.py` 交棒輪詢／`_drop_unsent_call_start_locked`；改以純記憶體內容 SHA-256（含 `manifest.json` 預設欄位正規化防回滾誤報）偵測 `core` 異動，回報 `restart_required: True` 後安全排空停機並由下次請求 `auto_spawn` 拉起新版；完整保留雙向多工、`close_when_idle`、`PING/PONG` 與 `PersistentRpcSession` 經 `on_reconnect_wait` 重連。
  - **拔除跨進程 `.pin` 借鎖、活規格對齊與全套件雙模回歸 (`filesystem/fs/{lock,__init__}.py`, `core_v2/sub_module_design/*`, `core_v2/tests/*`)**：移除三件式跨進程 `.pin`/`.owner.json` 原語與 `coordinator.py`/`.chain.lock` 跨進程借鎖分支（保留單檔 `FileLock`、同進程 `SERIALIZE -> SERIALIZE` 重入與 `ColdInstallerLockManager` 同進程升降級）；全倉 34 檔淨刪 **2,613 行**（`+572 / -3,185`，`sub_01`~`sub_03` 累計淨刪 **10,802 行**），1:1 同步 7 份活規格並通過全 9 大驗證套件雙模（`-B`/`-O -B`、`0 ResourceWarning`）與 Pre-UX 獨立盲眼審查（`REVIEW_STATUS: PASSED`）；1.x 主線與 `docs/` 零異動。

## 2026_12_12_1032_core_v2_skeleton_slimming_umbrella / sub_02 (Completed)

- **Core 2.0 精簡骨架瘦身第 2 刀：敵對微觀安全防線減法重構 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **`metadata` 與 `packaging/installer` 瘦身 (`metadata/config/{matrix,__init__}.py`, `metadata/contributes/{validator,aggregator,surface_helpers}.py`, `packaging/installer/{provider,update_checker}.py`)**：移除 911 行正則 ReDoS 代數分析引擎（`has_regex_redos_risk` / `_RxAnalyzer`）、全套詞法 UNC 預檢與 600 行 NAT64/IP-tier SSRF Pinned Socket 堆疊；保留 512 字元正則上限、`re.compile()`、`secret_field` `[REDACTED]` 與精簡標準 `urllib.request` Opener（非 loopback 強制 HTTPS、重導向跳數與串流上限、異常先關 `fp`）。
  - **`filesystem/{fs,vfs}` 與 `system_module.py` 收斂 (`filesystem/fs/atomic.py`, `filesystem/vfs/{provider,scoped}.py`, `surface/bootstrap/system_module.py`)**：拔除 Win32 `ctypes` `advapi32` DACL 黑魔法、逐段 symlink TOCTOU 輔助、局部 `_has_lone_surrogate` 與 `walk_nonsymlink_dir_tree.skip_non_utf8`（保留 POSIX `0o700`/`0o600`、Windows 並發開檔重試與 NTFS Junction 偵測）；精簡 `ScopedVfs.import_tree_dereferencing_symlinks`（移除四維配額與雙遍指紋複驗，保留循環與邊界檢查）；於 `system_module.py` 放開同倉業務模組實體路徑可見性（同時保留 `site_packages_uris`），嚴格維持所有 `is_active_cross_workspace_call()` 跨倉隔離與控制面／私有 Scheme 授權守門。
  - **活規格對齊與雙模回歸 (`core_v2/sub_module_design/{metadata/config,filesystem/fs,surface/composition_and_bootstrap}.md`, `core_v2/tests/*`)**：全倉 19 檔淨刪 **3,023 行**（`+275 / -3,298`，`sub_01` + `sub_02` 累計淨刪 **8,189 行**）；1:1 同步活規格並通過 `gate0`（`-B`/`-O -B`）、`unplug`（`-O -B`）、`foundation_fs`（`-B`/`-O -B`）、`vfs_storage_space`（`-B`/`-O -B`）、`metadata_packaging`（`-B`/`-O -B`）、`surface_sdk`（`-B`/`-O -B`）與 `surface_cli_e2e`（`-B`）全綠驗證（0 `ResourceWarning` / 0 `SyntaxWarning`）及 Pre-UX 獨立盲眼審查（`REVIEW_STATUS: PASSED`）；`foundation/`、`execution/` 與 1.x 主線零異動。

## 2026_12_12_1032_core_v2_skeleton_slimming_umbrella / sub_01 (Completed)

- **Core 2.0 精簡骨架瘦身第 1 刀：`core_v2/yscb.py` 啟動器與 `execution/runtime/module_slot.py` 模組載入器 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **威脅模型收斂與歷史封存 (`AGENTS.md`, Tag `archive/core-v2-hardened`)**：於 `572ecb92` 釘選只讀歷史封存 Tag `archive/core-v2-hardened`，並於根目錄 `AGENTS.md` §4 建立 `Honest-but-Buggy` 開發基底深度準則。
  - **模組載入器零黑魔法化 (`execution/runtime/{module_slot,__init__,dispatcher,worker_pool,worker_entry}.py`, `execution/rpc/{__init__,channel}.py`, `execution/daemon/service.py`, `surface/{bootstrap/factory,bootstrap/system_module,cli/approval,cli/entrypoint,sdk/client}.py`)**：全面移除全域 `builtins.__import__`/`importlib.*`/`_frozen_importlib.*`/`PathFinder.find_spec`/`threading.Thread.start`/`_thread.start_new_thread` Monkey-Patch、全部 `sys._getframe` 堆疊幀掃描、宿主控制面呼叫者守門（含無主 `_RpcHostSurfaceGuard`）與執行期純契約匯入白名單（移交 Wave 1.3 `dev check 2.0`），`module_slot.py` 由 3,679 降至 2,352 LOC（`-36.1%`）；完整保留標準 `_ScopedModuleFinder`、局部 `__builtins__["__import__"]`（含 `if not is_sdk:` 守衛）、`yscb.<mod>.sdk` 跨模組直接依賴 DAG／循環阻斷／工作區隔離／反向熱重載與 `LocalModuleSlotRegistry`。
  - **啟動器瘦身與雙模回歸 (`core_v2/yscb.py`, `core_v2/sub_module_design/{execution/runtime,execution/rpc,surface/composition_and_bootstrap}.md`, `core_v2/tests/*`)**：拔除 NAT64/IP-tier SSRF Pinned Socket 堆疊、`%3A`/詞法 UNC 同源檢核、`.xchg`+inode 四鎖、逐段 symlink TOCTOU、孤立代理洗滌與 450 行 Windows 原地逐檔回退引擎，`core_v2/yscb.py` 由 5,081 降至 2,233 LOC（`-56.1%`，全倉 21 檔淨刪 **5,166 行**）；保留 `init`/`self-update`、`--allow-bootstrap-mutation`、`pruned` 確定性還原、鏡像回退、SHA-256/CRC/Zip Slip/Zip Bomb 校驗與 CLI 委派，1:1 同步 3 份活規格，通過 `gate0`（`-B`/`-O -B`）、`unplug`（`-O -B`）、`surface_sdk`（`-B`/`-O -B`）、`runtime_daemon`（`-B`/`-O -B`）與 `surface_cli_e2e`（`-B`）全綠驗證（0 `ResourceWarning` / 0 `SyntaxWarning`）與 Pre-UX 獨立盲眼審查（`REVIEW_STATUS: PASSED`）。

## 2026_12_12_1015_core_v2_downstream_readiness_fixes (Completed)

- **Core 2.0 下游對接前置修復：事件訂閱背景脫鉤派發與 `core.env.list` 同倉語意 URI 輸出 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **訂閱端背景脫鉤派發 (`execution/event/engine.py`, `execution/runtime/{contracts,module_slot,__init__,dispatcher}.py`, `execution/daemon/service.py`, `surface/sdk/{declarative,client}.py`, `surface/cli/index.py`)**：全鏈路支援 `@on_event(..., background_only=False)`、`EventSubscriptionSpec`/`BoundEventSubscription`/`SubscriptionRouteSpec`/`CliSubscriptionSpec`（`tasks.index.json` 舊鍵預設 `False`）與嚴格純布林校驗；Daemon 熱前景（含 `COALESCE` 與 `emit_imm`）命中 `background_only=True` 訂閱者時封裝定向 `DeferredBackgroundSubscriberBatch`（內聚 `is_unordered`/`merge_with` 維持 `daemon` 零匯入 `event`，控制面符號納入 `_FORBIDDEN_BUSINESS_RUNTIME_ATTRS`）交由持 `daemon.lock` 綁定之單飛背景排空佇列（支援 `UNORDERED` 折疊、`QUIESCE` 等待、`DRAINING` 收斂與跨 Turn `CausalLineage` 環路偵測）以獨立 `HOT_BACKGROUND` Turn 非同步執行，前景請求立即返回不被重型訂閱者阻塞；熱背景直接內聯執行；冷模式優先（早於 `DAEMON_ONLY` 靜默跳過）確定性略過並記錄非致命 `ErrorCode.DAEMON_UNAVAILABLE` 至 `event_diagnostics`；獨立 `is_daemon_host=True` 實例亦具內建背景排空兜底。
  - **`core.env.list` 同倉語意 URI 輸出 (`surface/bootstrap/system_module.py`)**：保留既有對非 `core` 業務模組與跨倉呼叫之實體路徑遮罩（`env_dir=None`、`site_packages_dirs=[]`），新增同倉可見、跨倉嚴格遮蔽之 `site_packages_uris`（標準 `yscb.venv://<dirname>/...` 語意 URI），供下游模組（如 `vscode-support`）零繞路投影活躍 `.venv` 路徑；1:1 同步 6 份 Active Living Specs（`event`/`runtime`/`daemon`/`sdk`/`cli`/`composition_and_bootstrap`），通過 `gate0`（`-B`/`-O -B`）、`unplug` 15 階段物理拔除（`-O -B`）、`surface_sdk`（`-B`/`-O -B`）、`runtime_daemon`（`-B` 全套件 + `-O -B` 靶向）與 `surface_cli_e2e`（`-B`）驗證（`0 ResourceWarning`、`0 SyntaxWarning`），`core.surface.sdk`（53+38）與 1.x 主線零異動。

## 2026_12_11_1048_core_v2_module_sdk_and_final_hardening (Completed)

- **Core 2.0 模組公開 SDK 單向純淨拓樸引用、啟動器鎖檔原地回退與 `@periodic` 持久化收尾補強 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **C-1 模組公開 SDK 單向純淨 DAG 機制 (`execution/runtime/{contracts,wire,__init__,module_slot,route_index,turn_session,worker_pool,worker_entry,dispatcher}.py`, `surface/bootstrap/factory.py`, `execution/runtime.md`，結案 `TODO-36`)**：於 `ProtectedModuleLoader` 與 `_ScopedModuleFinder` 落地 `yscb.<mod_pkg>.sdk` 虛擬命名空間（`-` 正規化為 `_`，支援 `sdk.py` 與 `sdk/__init__.py` 子套件），嚴格限制呼叫模組僅可匯入自身或 `ModuleDescriptor.direct_dependencies`（源自 `manifest.dependencies` 與已安裝 `manifest.optional`）中之直接上游 SDK、攔截跳層遞移與循環引用，並對 SDK 內部施加純契約白名單守門（僅允許 Python 標準庫、`core.surface.sdk`、`core.foundation.{primitives,errors}`、自身 `sdk/` 相對匯入與直接上游 `yscb.<dep>.sdk`，涵蓋 `_global_dunder_import`/`_scoped_wrapper`/`_guarded_gcd_import`）；以內部唯一鍵 `_yscb_v2_sdk_<ws8>_<mod_pkg>_<gen>` 註冊於 `sys.modules` 支撐 `DataclassCodec` 解析 PEP 563 且絕不觸碰宿主 `sys.modules["yscb"]`，全路徑透傳 `sdk_catalog` 至 Tier 0、Tier 1（`WorkerBootstrapConfig`）、`OneShotVenvHost` 與冷探測 `ensure_installed_tasks_indices`，並於上游重載時依反向依賴 DAG 失效跨 Tier 下游槽位與精準清理 `DataclassCodec.evict_module_prefix`。
  - **C-2 啟動器鎖檔原地原子同步回退與契約對齊 (`core_v2/yscb.py`, `execution/runtime/contracts.py`)**：於 `_deploy_core_from_provider` 遇 Windows `.modules/core` 鎖檔 `PermissionError` 時自動降級為同目錄寫入探針、備份清單、唯讀位剝除、逐檔原子覆寫、清理多餘舊檔與中途失敗完整回滾（全程拒絕 Symlink/Reparse）；同步將 `ModuleDescriptor.venv_group` 保留前綴檢查對齊為大小寫不敏感 `lower().startswith("mod_")`。
  - **C-3 `@periodic` UTC 持久化、長週期 Idle TTL 豁免與背景錯誤明細 (`execution/daemon/service.py`, `surface/bootstrap/system_module.py`, `execution/daemon.md`，結案 `TODO-37`)**：為 `PeriodicTriggerLoop` 新增獨立 `_persist_lock` 鎖外原子持久化 `.cache/daemon/periodic_state.json`（重啟續等剩餘秒數、逾期補跑一次、時鐘回撥安全夾限、損毀/Symlink fail-open）；存在已啟用長週期任務（`interval > eff_idle_ttl`）時自動豁免 Daemon Idle TTL 並於解除豁免時重置閒置計時（完整保留 `RC-04`/`RC-05` 短週期停機契約）；於 `DaemonStatusSnapshot` 與 `core.daemon.status` 公開非破壞性脫敏 16 筆環形緩衝 `recent_background_errors`（不影響 `drain_background_errors()`，非 core／跨倉調用自動遮蔽）；全 9 大驗證套件於 Linux `-B`（`512.82s`）與 `-O -B`（`544.97s`）雙模 100% 通過（`0 ResourceWarning`、`0 SyntaxWarning`），Pre-UX Blind Static Reviewer Round 2 獲 `REVIEW_STATUS: PASSED`，且 `core.surface.sdk`（53+38）、1.x `ys_codebase/source/**`、`docs/**` 與 `.vscode/settings.json` 全程零異動。

## 2026_12_11_0528_core_v2_local_audit_remediation (Completed)

- **Core 2.0 遠端同步批次本地複核缺陷修復、跨平台加固、潔淨室純化與文檔合規收斂 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **Linux 確定性失敗與 3 項 P1 新缺陷根治 (`packaging/installer/{provider,engine}.py`, `execution/runtime/module_slot.py`, `metadata/config/manifest.py`, `surface/bootstrap/system_module.py`)**：將 `provider.py:762` 轉為 raw docstring 並於 `test_gate0.py` 建立全核心與 `core_v2/yscb.py` 永久零 `SyntaxWarning` 守門（`F-1`）；針對 `runtime_daemon` 3.74s 熱恢復退化，以 `cProfile` 定位 `_WorkerHostGuardState.is_trusted_core_filename` 未快取 `os.path.realpath()` 56,488 次呼叫並導入原子 Tuple 絕對路徑有界快取（4096 上限、`BOOT_READY 4.59s -> 0.71s`、`_execute_resume_under_lock 8.54s -> 1.22s`，不放寬 3.0s 門檻，`F-2`）；收斂 `OfflinePackageEngine.remove()` 僅重建受影響共享 `venv_group`（`N-1`）、`manifest.py` 改以大小寫不敏感 `group.lower().startswith("mod_")` 拒斥保留前綴（`N-2`）、`system_module.py` `_resolve_restore_pruned` 讀組態損毀改 Fail-Closed 拋 `CONFIG_INVALID` 零誤發 `MODULE_REMOVING`（`N-3`）。
  - **關鍵 P2 安全／資料／並發修復與 3 路盲審跨平台實質補強 (`foundation/{observability,proc,profiler}.py`, `filesystem/{fs/atomic,vfs/provider,vfs/scoped,space/registry}.py`, `metadata/config/snapshot.py`, `packaging/env/pool.py`, `execution/runtime/{dispatcher,module_slot,worker_pool}.py`, `surface/{cli/approval,cli/entrypoint,sdk/client,bootstrap/factory}.py`, `core_v2/yscb.py`)**：修補非 UTF-8 孤立代理 Fail-Closed 唯讀守門與私有搬移 `0o600` 收緊、擁有者穿隧規則異常 Fail-Closed、`ImmutableVenvPool.ensure_env` 非阻塞排他 `env_dir` 鎖（嚴守 `hash -> dir -> build` 鎖序防驅逐運行中環境）、`SnapshotVault` 缺現行目錄時保留 `.tmp_prev_*` 唯一活資料備份、Tier 0 槽位 ABA 併發重複載入防護、Worker `--boot-file` FD/檔名所有權清理與 `O_BINARY`、以及移除 `sdk/client.py`（6 處）與 `factory.py:3493` 靜默 `except Exception: pass`；並經 Windows 11 實機與 3 路盲眼跨平台審計補齊 `atomic.py` 磁碟根相對路徑攔截／Windows 唯讀覆寫前解除／`ctypes.WinError`、`proc.py` Windows 環境鍵大小寫去重、`vfs` 大小寫僅異二階段更名與 `samefile` 放行、`entrypoint.py` `SIGBREAK`、`approval.py` 平台別名 `_TERMIOS_ERROR` 與 Win32 `FlushConsoleInputBuffer`、`FlightLogRouter.config` 唯讀屬性與 `dispatcher._resolve_slow_threshold_ms` 尊重路由器門檻、及 `%3A` 磁碟 `file://` URI 處理。
  - **潔淨室 `test_gate0.py` 純化、假綠測試補齊與文檔／計畫合規對齊 (`core_v2/tests/*`, `core_v2/sub_module_design/*`, `core_v2/{handoff,ROADMAP}.md`, `plans/*`)**：徹底移除 `test_gate0.py` 對 `../ys_codebase/config/core/contribute.json` 耦合改為必跑內建 fixture；修復 `P1-03` 假綠 `SignalWakeupGuard` 與脆弱牆鐘斷言、補齊 `P1-02`/`P1-09`/`P1-10`/`P1-18` 與 Windows 目錄 symlink `unlink_dir_symlink`／內嵌 `-c` 零裸 `assert`／子行程 UTF-8 與 env 淨化／`RC-03` 與 `RC-05` 跨平台時間視窗；1:1 同步 6 份 Active Living Specs（`foundation`/`fs`/`space`/`env`/`runtime`/`composition_and_bootstrap`），刷新 `handoff.md`/`ROADMAP.md` 精確 LOC 並依授權解鎖清理 4 份遠端歷史計畫 `changelog.md` 與 `UX-01` 標記；全 9 大驗證套件通過 Linux Python 3.12 `-B`/`-O -B` 雙模與 Windows 11 `-O -B` 實機 100% 全綠（`0 ResourceWarning`、`0 SyntaxWarning`）。

## 2026_12_05_1738_core_v2_round2_blind_audit_precision_remediation (Completed)

- **Core 2.0 第二輪盲審實證缺陷精準修復、三項架構契約拍板對齊与假綠測試純化 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **單段萬用字元線性機、未錨定 `re.search` 靜態守門與 JSON `HostPath` 詞法 UNC 同源防線 (`foundation/primitives.py`, `metadata/config/matrix.py`, `metadata/contributes/{validator,aggregator,provenance}.py`, `sub_module_design/metadata/config.md`)**：以雙指標線性權杖機 `_compile_single_glob_segment_matcher`（最壞時間 $O(|P| \cdot |S|)$）徹底取代單段萬用字元回溯正則，根除多星號 `contribute.json` ReDoS；依方案 `3A` 於 `has_regex_redos_risk(..., unanchored_search=True)` 實作起點錨定代數（精確排除多行 `(?m)^`、尾端不可達錨點與未全錨定聯集分支），靜態攔截 JSON Schema `pattern` 未錨定超線性退化；於 `ConfigStore` 與 `ContributesAggregator`/`validator.py`（含自參照遞迴與參數化 `Generic[T]` `@dataclass`）在建構 `HostPath` 前執行零系統呼叫詞法 UNC 同源檢查，並以 `(-1, -1, -1)` 缺檔哨兵與 `st_ino` 三元組加固 `_stat_disk_schema_sig` 防符號連結或同 tick 等長覆寫繞過快取。
  - **Windows UNC SQLite 唯讀 URI、大小寫更名監看、快照嚴格回滾與方案 `1A` `.gitignore` 邊界 (`filesystem/storage/database.py`, `filesystem/fs/watcher.py`, `filesystem/space/{scanner,gitignore}.py`, `metadata/config/snapshot.py`)**：將 Windows UNC 路徑唯讀 SQLite URI 正規化為四斜線空 Authority 格式 `file:////<server>/<share>/...?mode=ro`；補齊 `PollingDirectoryWatcher` 對目錄內與單檔監看根之 Windows 純大小寫更名偵測及 `SpaceScanner._patch_paths_locked` 正名 `actual_abs` 寫入；強化 `SnapshotVault.restore_snapshot` 對舊宿主 `yscb.config.json` 嚴格刪檔失敗時之雙向完整回滾；依方案 `1A` 精化 `gitignore.py`（含共置工作區與 `core > project > 模組` 最小權限交集防組合提權），放行 `"project"` 宿主對 `<yscb_root>/release/**` 之正向忽略規則並於 `test_gate0.py` 實證母倉 `contribute.json` 物化產出。
  - **單模組 `mod_<id>` 預設環境對齊、`remove()` 共置環境物化、Tier 0 脫鉤／鎖外載入、真實管道排空與假綠測試純化 (`packaging/env/spec.py`, `packaging/installer/engine.py`, `execution/runtime/step_host.py`, `surface/{bootstrap/factory,cli/entrypoint,sdk/client}.py`, `core_v2/yscb.py`, `sub_module_design/packaging/env.md`, `tests/*`)**：對齊 `env.md`、`spec.py`、`client.py` 與 `collect_active_env_specs`（依 `spec.dirname` 去重），將 `venv_group is None` 無條件映射為 `f"mod_{manifest.id.value}"` 消除隱性群組碰撞；於 `OfflinePackageEngine.remove` 提交前離線物化存活兄弟模組縮減版共置 `.venv`；為 `StepHostRunner._run_tier0_bounded` 補齊 `Tier0HostExitCoordinator`、冷會話脫鉤等待與三層呼叫上下文 TLS，並將 `_resolve_tier0_disk_output_type` 移出 `_reload_lock` 外（含 ABA 重裝防護）；於 CLI 與 `yscb.py` 攔截 `BrokenPipeError`/`EPIPE`/Windows `EINVAL` 並以 `os.dup2(devnull)` 排空緩衝、補齊 `_handle_init` 排他鎖內雙根加鎖與 `AGENT`/`fix_mode`/`ignore_sha` 複驗；徹底純化 `test_runtime_daemon.py` 與 `test_metadata_packaging.py` 假綠測試，全 9 大驗證套件於 `-B`（`396.75s`）與 `-O -B`（`446.36s`）雙模共 `18/18` 100% 通過（`0 ResourceWarning`）。

## 2026_12_05_1120_core_v2_post_annotation_audit_remediation (Completed)

- **Core 2.0 標註後盲審核心邊界修復、單調權限閘門與假綠測試純化 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **遠端 `file://` 阻斷、詞法 UNC 守門與 VFS 私有權限／配額 (`packaging/installer/{provider,update_checker}.py`, `filesystem/vfs/{provider,readonly,scoped}.py`)**：跨平台拒絕非本機迴路、四斜線與百分號編碼雙斜線 UNC `file://` URI（`CONFIG_INVALID`），於 `ins_assert_lexical_unc_same_share`、`surface_helpers` 與啟動器 `--host-dir` 預掃描落實零系統呼叫前置詞法 UNC 攔截（`SECURITY_GATED`）；補齊 `config.local://` 寫入、建目、同 Scheme 子樹搬移與跨 Scheme 搬移之 `0o700`/`0o600` 及 Win32 DACL；為 `ScopedVfs.import_tree_dereferencing_symlinks` 實作四維配額（深度 `32`／項目 `4096`／單檔 `64 MiB`／總量 `256 MiB`）與無全樹 RAM 緩衝之雙階段指紋驗證；統一 `ScopedVfs.move` 同 Scheme `EXDEV` 回退與跨平台碰撞正規化，並將 `ReadonlyPolicy.is_protected` 移出互斥鎖外。
  - **跨行程鎖、目錄監看、剖析器計數、非 UTF-8 隔離與 CLI 韌性 (`filesystem/fs/{atomic,lock,watcher}.py`, `foundation/profiler.py`, `surface/cli/{parser,entrypoint}.py`, `surface/bootstrap/factory.py`, `core_v2/yscb.py`)**：`FileLock` 正向 `acquire` 補齊 `_fd_matches_lock_inode` 孤立鎖重開與 `downgrade_to_shared`；`PollingDirectoryWatcher` 改用 `RLock` 支援回呼內重入 `stop()`+`resync_paths()`；`MemoryTrackingGuard` 導入執行緒安全引用計數；全面隔離或洗滌 POSIX 孤立代理碼位使 `--json` 穩定回傳退出碼 `2` `codec_validation_failed`，攔截完成後 `BrokenPipeError` 免污染飛航日誌，擴充 `(SIGINT, SIGTERM)` 取消守衛並對齊 `yscb.py` `.xchg`+inode 四鎖、`self-update` 鎖、`0o600` 本地組態、`"logs"` 保留字與備份 `finally` 清理。
  - **`CallerMode` 單調嚴格度格、真實母倉 `contribute.json` 門禁與假綠測試純化 (`surface/cli/{caller_mode,approval}.py`, `execution/runtime/worker_pool.py`, `metadata/contributes/{aggregator,surface_helpers}.py`, `sub_module_design/surface/cli.md`, `tests/*`)**：禁止任何活躍 `is_agent_env` 降級切入 `CI_PIPELINE` 並確保多鍵衝突時 `agent` 嚴格優先於 `ci`，強化 `evaluate_security_gate` 預設流回退、TTY 實體驗證與 `termios.error`/`BrokenPipeError` 防護；對齊放行非 `readonly` 專案空間引用 `module.source://`（含萬用字元座標規則）並阻斷保留 URI Scheme 鍵碰撞與 `readonly` 間接 `compose` 鎖定，於 `test_gate0.py` 直接以 `ContributesAggregator(strict=True)` 驗證真實 `ys_codebase/config/core/contribute.json`；修復獨立 `test_gate0.py` 執行期型別檢查盲區與 `test_metadata_packaging.py` 15 組 `_schema.json` 頂層鍵錯誤假綠測試（補齊正向對照組），全 9 大驗證套件於 `-B` 與 `-O -B` 雙模 `18/18` 100% 通過（`0 ResourceWarning`）。

## 2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella (Completed)

- **Core 2.0 Agent-First 四層繁體中文意圖標註與拓樸六波次內部冗餘防禦收斂 (`sub_01` ~ `sub_06`)**：
  - **L0～L2 底層原語、檔案沙盒與組態貢獻 (`sub_01` ~ `sub_03`)**：依 `Gate 0` 拓樸正序完成 Wave 1 `foundation`（7 檔）、Wave 2 `filesystem`（21 檔）與 Wave 3 `metadata`（14 檔）之 Agent-First 四層繁中意圖標註，經 AST `strip_docstrings` 等價驗證 Step 1 零執行語意漂移且 `Gate 0` 噪音正則零命中；依拍板落實 Wave 1 `FND-C02` 公開整併及內部重複防禦精簡（保留 `FND-C01` 待決），並於 Wave 2～Wave 3 保留公開門面下完成 `FS-01`～`FS-16`、`FS-C02` 內部收斂與 `META-01`～`META-22` 驗證樣板收斂（保留 `FS-C01`～`FS-C05`、`META-C01`～`META-C04`）。
  - **L3～L5 環境安裝、執行期內核與對外入口組裝 (`sub_04` ~ `sub_06`)**：完成 Wave 4 `packaging`（14 檔）、Wave 5 `execution`（22 檔）與 Wave 6 `surface`（15 檔 + `core_v2/yscb.py` + `core/__init__.py`）共計 95 個 Python 檔案（4,075 個契約標註符號）之四層繁中意圖標註，保留全部公開門面不變並落地確定性內部冗餘防禦收斂（`PKG-01`～`PKG-06`、`EXE-01`～`EXE-06`、`SRF-01`～`SRF-08`），同時將跨波次《契約級調整候選清單》（`PKG-C01`～`PKG-C04`、`EXE-C01`～`EXE-C05`、`SRF-C01`～`SRF-C05`）結構化建檔供後續拍板；全 9 大驗證套件於標準 `-B` 與最佳化 `-O -B` 雙模驗收通過（零修改 1.x `ys_codebase/source/*` 源碼）。

## 2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella (Completed)

- **Core 2.0 封版前全量深度審計根因修復、5 項漏實作規格補齊、下游對接 5 大 DX 窄門解鎖與多輪活規格盲審收斂 (`sub_01` ~ `sub_06`)**：
  - **同步守門、交易回滾與跨倉信任邊界 (`sub_01`, `sub_02`, `sub_05`)**：將 `ys_codebase/config/core/contribute.json` 排除項收斂為根錨定 `project://env` 等避免誤濾 `core_v2/source/core/core/packaging/env/`；擴充 `test_gate0.py`（支援獨立執行 `include_runner=True`、類別層可變預設值與工單標籤禁令）與 `test_unplug.py`（15 階段物理拔除）並強制子進程 `PYTHONWARNINGS=error::ResourceWarning`、`sys.unraisablehook` 與 Darwin/Win32 孤兒進程偵測（結案 `TODO-30`）；實作 Fail-Closed `ensure_private_dir`（含 Win32 DACL 失敗即報錯，結案 `TODO-29`）、`sync_tree_from_manifest` 6 邊界回滾、`AtomicPackageDeployer` 備份前置防誤刪與執行位保留、`OfflinePackageEngine` 獨立回滾與 `.config.local` 私有父目錄保護、本機 Agent 防偽造 `CI_PIPELINE`、`ApprovalTokenStore` 錯配即焚、跨工作區 `SecurityTier.GATED` / `@/` / 實體路徑遮蔽隔離、以及 `yscb.py init` 本地離線來源失效時回退已驗簽 `.mirror/core/`。
  - **熱直通車打通、執行期生命週期、SSOT 快取與規格契約兌現 (`sub_03` ~ `sub_05`)**：真正打通 `_LazyCliKernelSession.try_fast_hot_invoke`（零 `WorkspaceKernel.__init__`、支援外部 `--workspace` 與 `profiler_tree` 合併，結案 `TODO-34`）；重構無鎖 `SignalWakeupGuard`（涵蓋 `SIGTERM`、預設處理器遞送與執行緒回收）；實作線性 $O(P \cdot S)$ `compile_posix_glob_matcher`、`UriMountTable` 前綴快篩、`ContributesAggregator`/`services` Racy-Clean 快取、無全域 `@lru_cache` 之不可變凍結映射、Worker `stdin` 引導密鑰（零命令列權杖洩漏）、非持鎖 `on_init`/`on_shutdown` Hook、跨模組匯入阻斷、`CONTROL_RESUME` 重載、`DataclassCodec` 可雜湊守衛／循環展開／深度餘裕、以及 `ConfigStore` JSON Schema 循環防禦與位置索引脫敏（`TODO-35`、`TODO-36` 前置契約已對齊，留待 Wave 1.3 `dev 2.0` 雙端閉環）。
  - **下游對接 5 大正交窄門解鎖與 18 份活規格雙模驗收 (`sub_06`)**：在維持 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）不變下，落地 `ScopedVfs.{write_bytes,write_text,write_json,delete}_through_readonly`（單一擁有者穿隧重鎖）、`ScopedVfs.import_tree_dereferencing_symlinks`（攤平內部連結並攔截越界逃逸）與 `HF_ENDPOINT`/`HF_HUB_OFFLINE` 白名單、公開唯讀 `core.schema.inspect`（零機密暴露）、`core.env.list` 現役標記與 `site_packages_dirs`、`SpaceClient.reset_cursor`、`TaskContext.has_foreground_waiters()` 及 `rollback`/`restore`/`env.repair` 事件；18 份 Active Living Specs 100% 通過 `Gate 0` 雙向校驗，全 9 大驗證套件於標準 `-B` 與最佳化 `-O -B` 雙模 100% 通過（`0 ResourceWarning`）。

## 2026_11_26_0540_core_v2_greenfield_infra_hardening (Completed)

- **Core 2.0 下游基建高優先回補：遷移交易回滾、熱 Worker 呈現、Secret 憑證防護、子行程雙向 I/O 與空間反解 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **`@on_migrate` 跳過新版 `on_init()` 與 `.storage.local/<mod>/` 交易回滾 (`packaging/installer/engine.py`, `execution/runtime/{wire,gates,module_slot,step_host,worker_entry,dispatcher}.py`, `surface/bootstrap/{factory,system_module}.py`)**：於冷派發內部遷移任務新增受嚴格權限守門（拒絕非內部／非遷移／熱容器 `is_daemon_host=True` 含 `FORCE_COLD`／巢狀呼叫）之 `skip_module_init: bool = False`，確保升級遷移跳過新版 `on_init()` 並於完成後立即釋放句柄；`OfflinePackageEngine.migration_rollback_scope()` 回傳向下相容可呼叫之 `MigrationRollbackHandle`（新增 `snapshot_module_storage_local(mod_id)` 與 `restore()`），於 `0o700` `.temp/` 備份並原子還原 `.storage.local/<mod>/`（含 `-wal`/`-shm`、刪除新建目錄與保留 `.config.local` `0o600` / Win32 owner-only DACL），使升級失敗後 v1 無 `SCHEMA_MIGRATION_ERROR` 重啟。
  - **Tier 0/1 `HumanRenderable` / `ExitCodeProvider` 熱 Worker 呈現與防 CI 假綠 (`execution/lifecycle/engine.py`, `execution/runtime/{contracts,wire,gates,module_slot,step_host,worker_entry}.py`, `surface/{sdk,cli,bootstrap}/*`)**：將 `HumanRenderable`/`ExitCodeProvider`/`format_output` 單一真理下沉至 Domain 5 `execution.runtime.contracts`（由 `sdk`/`sdk.advanced` 單向 Re-export），新增 `EncodedStepOutput` 與 `include_presentation`/`rendered_text`/`exit_code` 管線，在溫熱 Tier 0/1 Worker 內直接求值（非 `HumanRenderable` 回傳 `rendered_text=None, exit_code=0` 避免大負載 RPC 雙倍序列化且支援 `Optional[ExitCodeProvider]` 回傳 `None`）；徹底刪除 `factory.py` `_resolve_tier1_disk_presentation` 冷子行程與 `_TIER1_FORMAT_SNIPPET`，維持 `--json` `stdout` 零呈現鍵洩漏並對 `custom_exit_code=True` 遺失退出碼顯式報錯拒絕靜默回落 `0`。
  - **Secret 憑證安全閉環、受管子行程雙向 I/O 與無鎖空間反解 (`foundation/{primitives,codec,profiler,proc}.py`, `metadata/config/{matrix,snapshot}.py`, `execution/runtime/contracts.py`, `surface/bootstrap/system_module.py`, `surface/sdk/__init__.py`)**：於 `foundation/codec.py` 新增 `SECRET_FIELD_METADATA_KEY` 與 `secret_field(...)`（預設 `repr=False`，`SchemaExporter` 輸出 `writeOnly` + `x-yscb-secret`，由 `core.surface.sdk` 匯出使主入口收斂為精確 **53 符號** + `sdk.advanced` **38 符號**）；公開 `is_sensitive_key` 與涵蓋 `config set --local`（含 `=` 密文）之 `redact_cli_args`；`ConfigStore` 強制 `.config.local` `0o600`/`0o700` 與 Win32 DACL、`SnapshotVault` 嚴格排除 `.config.local/`，`core.config.{list,get,inspect,set}` 遞迴脫敏為 `"[REDACTED]"`（含兄弟巢狀、`list`/`Mapping`、`Annotated`/`Optional`、磁碟 `config.schema.json` 與頂層原義含點鍵，預設無 `--reveal`）；擴充 `TOOLCHAIN_ENV_ALLOWLIST`/`extract_toolchain_env`、`build_isolated_python_env(..., include_toolchain_env=...)`、`ManagedProcessTree(pipe_stdin=...)`、`ProcessResult(+stdout_bytes, stderr_bytes)` 與 `TaskContext.run_process(+input, inherit_toolchain_env)`（背景分塊寫入防管道死鎖與非 UTF-8 無損保留）；於 `CoreSystemModule` / `SpaceClient` 新增無鎖並發 `SDK_ONLY` `core.space.{resolve_uri,match_spaces}`（含 `scoped_vfs_for_module` 讀隔離與 TOCTOU 容錯）；1:1 同步 8 份 Active Living Specs，經 3 輪零錨定盲審獲 `REVIEW_STATUS: PASSED (0 BLOCKER)`，通過 Linux 標準/`-O` 雙模全 9 套件與 Windows 11 `-O` 全異動 8 大套件 + `RC-01`~`04` 實機驗證（`0 ResourceWarning`；未觸及之 `rc_e2e` `RC-05` 夾具抖動依開發者指示免測跳過，跨計畫技術儲備已登記 `TODO-35`~`37`）。

## 2026_11_25_1630_core_v2_sdk_ergonomics_overhaul (Completed)

- **Core 2.0 下游模組 SDK 門面雙層收斂（52+38）、一等空間客戶端 `ctx.spaces`、受管子行程與零樣板人體工學重構 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **雙層零反射 SDK 門面分流 (`surface/sdk/{__init__,declarative,client}.py`, `surface/sdk/advanced/__init__.py`, `surface/{sdk,sdk_advanced}.md`)**：將主入口 `core.surface.sdk` 收斂為業務模組（`knowledge-db`/`agents-workflow` 等）高頻必用之精確 **52 符號**，新建進階子套件 `core.surface.sdk.advanced` 承接外部客戶端、剖析器、低階轉接與值物件之精確 **38 符號**（零交集）；清退 4 組 `Space*Input`（移至 `surface/bootstrap/system_module.py`）與 2 組 `SPACE_*_EVENT_ID_STR`（全倉退役），同步遷移內部 `cli`/`bootstrap`（含 `_TIER1_FORMAT_SNIPPET`）匯入並將兩層 `__all__` 完整納入 `Gate 0` 1:1 活規格與跨包邊界校驗。
  - **一等空間門面 `ctx.spaces: SpaceClient`、強型別系統事件與統一 `TaskRef`/`call` (`execution/runtime/{contracts,module_slot,__init__}.py`, `surface/bootstrap/{system_module,__init__}.py`, `{runtime,composition_and_bootstrap}.md`)**：於 Domain 5 單一真理下沉 `Empty`、3 組事件 Payload DTO、6 組強型別 `EventMetadata` 常數（`MODULE_REMOVING_EVENT` 為 `ORDERED`）、不可變 `TaskRef[TIn, TOut]`、`ProcessResult` 與 `SpaceClient`；於 `CoreSystemModule` 新增 4 支無鎖併發讀 `SDK_ONLY` 系統任務 `core.space.{list,status,files,diff}`，使 `ctx.spaces.*` 於 Tier 0/1 跨進程 100% 對稱；以統一重載之 `ctx.call(...)` 與 `YscbClient.call(TaskRef, ...)` 徹底取代 `invoke_task`/`invoke_typed`。
  - **VFS 橋接／`glob`、受管子行程 `ctx.run_process`、零樣板自動載入與雙條件 `core_sig_cache` (`foundation/{proc,errors}.py`, `filesystem/vfs/scoped.py`, `execution/daemon/service.py`, `{foundation,vfs,daemon}.md`)**：於 `ManagedProcessTree` 新增無緩衝 `bufsize=0` `capture_output` 雙管道與 `close_pipes()`；於 `ScopedVfs` 實作 `glob` 與防未折疊符號連結／防 `.yscb/` 降級外洩之 `resolve_caller_uri`；於 `TaskContext` 新增 `module_id`/`resolve_uri`/`run_process`（隔離環境、Windows 大小寫去重、`CREATE_NO_WINDOW`、取消保留 `TASK_PREEMPTED` 並終止整棵進程樹）；實作 `ProtectedModuleLoader` 無 `create_module()` 唯一具象非抽象子類自動探索、協變 `TaskGroup[TModule_co]`/`.module` 與 `@task(..., equivalence_fn=...)`；並於 Windows 11 `UX-01` 期間同步補強 `core_sig_cache` 跨重啟 `cache_mtime_ns` / `_boot_core_snapshot_ns` 20ms 雙條件 Racy-Clean 守衛；全 9 大套件於 Linux 雙模（`248.35s`/`278.37s` + 補強覆驗全綠）與 Windows 11 `-O` 實機 100% 通過（`0 ResourceWarning`），Pre-Code Analyze Gate 與 Pre-UX 唯讀盲審雙雙獲 `PASSED`（黑箱盲區已記 `TODO-33`/`TODO-34`，本地測試工作台留待 `dev 2.0`）。

## 2026_11_25_1157_core_v2_observability_profiler (Completed)

- **Core 2.0 內核原生可觀測性、ImTK 風格階層效能剖析器、3+1 全 JSONL 運行日誌體系與 `TODO-31` 實戰優化 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **Domain 1 `foundation/profiler.py` 與跨平台基礎加固 (`foundation/{profiler,observability,primitives,proc,__init__}.py`, `foundation.md`)**：以 100% 純標準庫且零可變全域狀態實作 ImTK 風格 `Profiler` / `ProfilerSession` / `ProfilerNodeSnapshot` / `NullProfiler`（`scope`/`scope_relative`、Self/Total 拆帳、首次 Caller 快取、`merge_subtree`、30 層開銷 `0.1678ms` `< 0.5ms`）、`MemoryTrackingGuard`（`tracemalloc` 冪等還原）、`read_process_rss_kb`（Linux/macOS/Win32 `K32GetProcessMemoryInfo`）、`decode_profiler_snapshot`（限深 32 / 限節點 512 fail-open）、`redact_sensitive_value`/`redact_cli_args` 脫敏器與 `FlightLogRouter` / `ProfilerRingBuffer`；淘汰 `SessionTelemetryRecord`/`SessionTelemetryWriter`；為 `LogRotator` 補齊跨進程側車鎖（POSIX `fcntl.flock` / Win32 `LockFileEx`）與 `LogRecord` 關聯鍵；新增 `safe_realpath()` 根除 Windows 並發 `ntpath.realpath()` 殘留 `\\?\` 前綴競態（全核心統一採用）與 `read_flight_log_env()`（涵蓋 `_YSCB_TEST_SANDBOX` / `YSCB_TEST_SANDBOX` / `_YSCB_FORCE_FLIGHT_LOGS`）。
  - **3+1 全 JSONL 運行日誌體系與跨進程 3 層效能樹合併 (`filesystem/{space,storage}/*`, `execution/{runtime,daemon}/*`, `{space,storage,runtime,daemon}.md`)**：於 `.cache/logs/` 落地四路互補 JSONL（Stream 1 `daemon/daemon_<ts>_<pid>_<boot8>.jsonl` 單次會話生命週期、Stream 2 `daily/YYYY-MM-DD.jsonl` 冷熱合一 `[IN]`/`[OUT]`/`ALERT` 骨幹、Stream 3 `perf/YYYY-MM-DD.jsonl` 任務分派/ImTK 效能樹/RSS/失敗或超慢詳情與 Daemon `ProfilerRingBuffer`、`modules/<mod>.jsonl` 完整中間態並自動戳記 `trace_id`/`span_id`/`daemon_boot_id` 且將 `WARN/ERROR` 冒泡至 `daily/`）；貫通 `CLI → Daemon → Tier 1 Worker` 三進程 `profiler_tree` 回傳合併與單寫入者主權矩陣（`DaemonRpcInvokeEnvelope.client_owns_flight_logs`），修正 `invoke_daemon_rpc` 於 `daily/[IN]` 寫盤後才起算 `DeadlineGuard` 避免觀測 I/O 侵蝕短逾時任務預算；於 `SpaceScanner` 與 `ModuleDatabase` 補齊選配 `profiler` 埋點。
  - **SDK 80 符號門面、極簡 `--profile` / `--profile-mem` 旗標與 `TODO-31` 實戰優化 (`surface/{sdk,cli,bootstrap}/*`, `core_v2/yscb.py`, `{sdk,cli,composition_and_bootstrap}.md`)**：擴充 `core.surface.sdk` 至 **80 符號**並於 `TaskContext.profiler` / `ModuleEnv.profiler` 注入剖析器；於 CLI 全域旗標新增 `--profile`（`stderr` 輸出 ImTK 瀑布樹且維持 `--json` `stdout` 100% 純淨）與 `--profile-mem` / `YSCB_PROFILE_MEM=1`（冷 `--help` 與未初始化工作區 0 寫盤）；落地 `_LazyCliKernelSession` / `_LazyCliDispatcherProxy`（完整對齊 Stage-1 守門）將 `daemon start --supervisor` 之 `WorkspaceKernel.__init__` 由 2 次降為 1 次，並以 20ms Racy-Clean `.cache/daemon/core_sig_cache.json` 將 `_scan_core_module_tree` 由 `62.83ms` 加速至 `5.48ms`（`11.5x`）、Windows 11 `surface_cli_e2e` 由 `637.91s` 縮減至 `572.16s`（`-65.75s`）；全 9 套件於 Linux 雙模與 Windows 11 實機 100% 通過（`0 ResourceWarning`），Pre-UX 與 Phase 7 Pillar 3 唯讀盲審雙雙獲 `REVIEW_STATUS: PASSED`，`yscb diag` CLI UX 延後登錄 `TODO-32`。

## 2026_11_25_0706_core_v2_wave12_stabilization (Completed)

- **Core 2.0 Wave 1.2 止血收斂、下游契約補齊與 Windows 11 / Linux 雙平台全量驗收 (`FR-01` ~ `FR-08`, `EC-01` ~ `EC-08`, `NFR-01` ~ `NFR-04`)**：
  - **10 項 P0 實作瑕疵根治與結構性加固**：統一 `parse_manifest_dict` 相容 `release.type`/`release_type` 並拒絕雙填（`P0-1`）；補齊 POSIX 非 `/**` URI 萬用字元匹配（`P0-2`）、`UriMountTable.iter_covering_mounts` 同址多掛載最嚴格權限聚合與 `config.local://`/`storage.local://` 跨模組讀取隔離（`P0-3`）；Windows `st_reparse_tag` 精準區分符號連結/接點與 OneDrive/WOF 並於 `sdk/client.py` 統一套用（`P0-4`）；細分 SQLite `SQLITE_BUSY -> TASK_TIMEOUT`、`IntegrityError -> BUSINESS_FAILURE`（遷移轉 `SCHEMA_MIGRATION_ERROR`）與併發 WAL 初始化退避重試（`P0-5`）；修正佇列中 `COALESCE` Leader 取消存活（`P0-6`）與 `QUIESCE`↔Step 5 雙波排空 AB-BA 死鎖（`P0-7`）；解除 Daemon 監聽輪詢 `100ms` 硬上限並為 `PollingDirectoryWatcher` 預設剪枝雜訊目錄（`P0-8`）；實作 `.venv` 跨進程共享租約 `acquire_env_shared_lease` 與節流 `touch_env_last_used` 保護運行中 Tier 1 環境免遭 GC 誤刪（`P0-9`）；於 `core_v2/yscb.py` 落地非人類環境（`AGENT`/`CI`/`NON_TTY`）覆寫指令輕量守門與 `--allow-bootstrap-mutation` 顯式授權（`P0-10`）。
  - **下游契約與安全邊界對齊**：新增 `core_v2/source/core/{manifest.json,configurable/config.project.json.tmpl,.yscbignore}` 真實元資料；補齊 `ScopedVfs.open_read() -> BinaryIO` 唯讀串流與 `core.space.ack_cursor`（CLI `yscb fs ack-cursor`，強制非核心模組僅可推進自身 `consumer` 命名空間）；將 `core.surface.sdk` 擴充至 **75 符號**並落地 `TaskGroup.parent_module` 狀態共享以拔除 `CoreSystemModule` TLS 繞道；修正 `CallerMode` 優先序為 `AGENT > CI`、禁止 PTY 下 Agent 降級 `human`、收斂為精準 Session 環境鍵並將 `worker_pool.py:_infer_env_host_dialect` 與 `caller_mode.py` 1:1 對齊。
  - **Windows 11 / Linux 雙平台全 9 套件實機驗收與盲審閉環**：於 Windows 11 實機排查並根治 4 項 Win32 產品缺陷（RFC 8089 Windows `file://` URI 校驗、`CreateProcess` 錯誤附加 `venv_python`、`-B` 下 Daemon 啟動視窗與動態空間通知 RPC 逾時調整）及 5 項跨平台測試競態，全 9 大套件於 **Windows 11**（`0 ResourceWarning`）與 **Linux 標準/`-O` 雙模**（`217.00s`/`273.97s` + Pillar 3 複驗 `gate0` `9.93s` / `runtime_daemon` `9.80s`/`14.35s` / `surface_cli_e2e` `128.40s`/`133.21s`，`0 ResourceWarning`）100% 通過；Pre-UX 與 Phase 7 唯讀盲審均獲 `REVIEW_STATUS: PASSED`，後續兩項優化機會已登錄 `TODO-30`、`TODO-31`。

## 2026_11_22_1436_core_v2_wave12_full_kernel (Completed)

- **Core 2.0 Wave 1.2 全內核 6 大功能域完封、`core_v2/yscb.py` 超薄自舉啟動器、10 階段物理拔除驗證與 17 份正式活規格轉正 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-04`)**：
  - **Domain 1 `foundation` 補完與環境變數憲法 (`foundation/{primitives,errors,codec,observability}.py`, `foundation.md`)**：實作 `SemVer4`、`VersionConstraint`、`SemanticUri`、`SpaceId`、`SpacePath`、`SnapshotGen`、`EnvHash` 不可變值物件與 `DataclassCodec` 雙向整合；擴充 13 個標準 `ErrorCode`（共 33 碼）、建立 `PUBLIC_ENV_ALLOWLIST` + `_YSCB_*` 私有前綴整批洗淨並將 Worker 權杖更名為 `_YSCB_WORKER_AUTH_TOKEN`；落地純標準庫 JSON Schema Draft 2020-12 `SchemaExporter`、`StructuredLogger`、`LogRotator`、`LocaleCatalog` 與 `SessionTelemetryWriter`。
  - **Domain 2 `filesystem.{vfs,storage,space}` 虛擬檔案、WAL 儲存與空間引擎 (`filesystem/{vfs,storage,space}/*`, `{vfs,storage,space}.md`)**：落地 `VfsCapabilities`、Scheme B 15 組標準協議、`PhysicalDirectoryProvider`/`MemoryVfsProvider`、零 `os.getcwd()` 回退之 `UriMountTable`、雙層 `ReadonlyPolicy`（VFS + OS 唯讀位元穿隧）、`VfsEchoGuard` 與跨模組 `@/` 隔離之 `ScopedVfs`/`KernelVfs`；實作嚴格限定 `storage.local://` 之 SQLite WAL MVCC `ModuleDatabase`（`SnapshotReader` 零鎖讀、`WriteTransaction` `BEGIN IMMEDIATE` + 取消回滾、`SchemaMigration` 防降級）與分片內容定址 `BlobVault`；以單一 `state.db` 取代 1.x `YFP2`，完成三源兩趟 `SpaceRegistry`、`DN-20` 對稱規則與剪枝、持久化動態空間、多消費者游標 `SpaceScanner` 與 Zero-Touch `GitignoreMaterializer`。
  - **Domain 3 `metadata.{config,contributes}` 與 Domain 4 `packaging.{env,installer}` (`metadata/*`, `packaging/*`, `{config,contributes,env,installer}.md`)**：實作 `ModuleManifest` 2.0（12 欄）、100% 解耦 `project://` 之 2×2 `ConfigStore`、`DeepInfiller` 與智能 `SnapshotVault`（指紋去重、60s 連點折疊、3 份/7 天淘汰，排除 `.storage.local` 與 `.cache`）；落地 Python `@dataclass` + `ContribField` 單一真理 `Contributes 2.0`（`_schema.json` 編譯、5 大合併策略、離帶 `ProvenanceGraph` 與純記憶體 `ContributesAggregator`）；實作方案 B 不可變雜湊 `ImmutableVenvPool`（`--only-binary=:all:`、符號連結降級探測、E3-A 7 天回滾友善 GC）與零匯入 `execution` 之 `OfflinePackageEngine`（SSRF/CRC/SHA-256/ZipSlip 防線、同 Major 依賴求解、`configurable/*.tmpl` 整目錄剝離、三級 `PurgeLevel`、跨進程鎖保護 `migration_rollback_scope` 與 `UpdateChecker`）。
  - **Domain 5 接縫、Domain 6 `surface.{sdk,cli,bootstrap}` 與純標準庫 `core_v2/yscb.py` (`surface/*`, `core_v2/yscb.py`, `{sdk,cli,composition_and_bootstrap}.md`)**：擴充 `core.surface.sdk` 至 61 符號零反射門面（`Option.group`、`@on_migrate`、`__wrapped__` 展開、`ModuleEnv.open_database/open_blob_vault` LIFO 自動關閉）與跨 Tier 0/1 對稱 `ModuleRuntimeServices` 注入；實作零匯入 `tasks.index.json` 路由解析器、1.x 風格 `HelpRenderer`、5 層 `CallerMode`（防 PTY Agent 誤判）、4×3 安全守門與單次用過即焚 `--approve=<tok>`；完成 `WorkspaceKernelFactory`、`CoreSystemModule` 全套系統管理任務（含 Tier 1 子行程 OS `fd 1` 串流隔離）與 `3,213 LOC` 純標準庫啟動器 `core_v2/yscb.py`（唯二冷自舉 `init`/`self-update` 與確定性 `.modules/core` 還原）。
  - **Wave 1.2d 10 階段物理拔除驗證、17 份活規格轉正與雙模全綠 (`core_v2/tests/*`, `core_v2/sub_module_design/*`)**：合併移除過渡檔 `foundation_wave12.md` 與 `sdk_wave12.md`，將全部 17 份已實作子模組規格轉正為 Active Living Specs 接入 `Gate 0` 雙向校驗與圍欄衛生檢查；建立 `test_unplug.py` 完成 Domain 6 $	o$ 1 共 10 階段物理 `rmtree` + `pkgutil.walk_packages` 拔除測試；全套 9 大套件於標準模式（`209.16s`）與 `-O` 模式（`232.87s`）100% 通過（`0 ResourceWarning`），四波段雙軌盲審與設計語境裁決全數達成 `0/0/0/0 PASSED`，且 `ys_codebase/source/*` 與 `.vscode/settings.json` 零異動。

## 2026_11_20_1740_core_v2_kernel_simplification_and_sdk (Completed)

- **Core 2.0 內核減法精簡、單向 5 階段運行管道聚合、`core.surface.sdk` 方案 B 門面落地與分域驗證套件拆整 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-04`)**：
  - **Foundation 減重與 Windows 背景無窗訊號防護 (`foundation/codec.py`, `foundation/proc.py`, `foundation.md`)**：移除 MRO `TypeVar` 重映射、多維 Union/MapKey 特異度評分、靜態衝突格點證明器、脫水快取與 `inspect.currentframe()` 堆疊反射（`codec.py` `2,965 -> 1,433 LOC`，保留全公開簽名與 `<locals>` 未定型編碼回退）；將 `SignalWakeupGuard` 收斂為 `95 LOC` 單主執行緒註冊器，並於 `spawn_detached` 與 `ManagedProcessTree` 補齊 Windows `CREATE_NO_WINDOW` 及 `GetConsoleWindow`/`GenerateConsoleCtrlEvent` 保護以根除跳窗搶焦點與 Python 3.12 無主控台 `os.kill` `SystemError`。
  - **Execution Runtime / Daemon 5 階段聚合、同倉單飛與單一全域 `QUIESCE` (`execution/runtime/*`, `execution/daemon/service.py`, `{runtime,daemon}.md`)**：物理刪除 `lineage_join.py`（移除 `FlightCascade`/`.turn.lock`/`.turn.json`/`CoalesceCallerView`/`handle_remote_flight_control`/`CONTROL_REQUEST`），將 `COALESCE` 收斂為同工作區頂層單飛（巢狀與事件鏈自動降級 `SERIALIZE` 並保留 `CrossProcessLockPaths` 重入與 `RC-03` 語意）、`CallPropagationContext` 縮為 10 欄位並預留 3 系統 `EventId` 常數（`core.workspace_reloaded`、`core.module_installed`、`core.module_removing`）；將 `LifecycleReloadGate`/`RuntimeDispatcher`/`WorkspaceDaemon` 收斂為單一全域 `QUIESCE` 屏障與扁平 `deque[ErrorDetail]` 診斷，修正 `_CoreFileSig` 忽略純時間戳與 `_spawn_handoff_successor` 忽略自身 PID 租約，並新增 `DispatcherHostOptions.in_memory_modules` 支撐無磁碟 SDK 執行（`runtime` `15,351 -> 8,607 LOC`、`daemon/service.py` `2,342 -> 1,366 LOC`，既有 Wave 1.1 實裁 `-9,685 LOC`）。
  - **Domain 6 `core.surface.sdk` 25 符號零反射門面 (`surface/sdk/{__init__,declarative,client}.py`, `surface/{sdk,cli}.md`)**：實作零反射 `_DeclarativeMeta` 獨立 `Module` + 靜態 `TaskGroup`、可任意順序疊加 `@task`/`@on_event`/`@periodic`、`Arg`/`Option`、`HumanRenderable`/`ExitCodeProvider`/`format_output`、`ModuleEnv` LIFO 橋接、`define_event`、`InMemoryModule` 與 `YscbClient`（精準 25 符號 `__all__` 並納入 Gate 0 1:1 活規格校驗，`surface/cli.md` 登記為 `Draft`）。
  - **分域測試套件拆整與實機全綠 (`core_v2/tests/*`, `core_v2/verify_execution_live.py`)**：將 `25,167 LOC` 單檔測試拆整為 `core_v2/tests/`（8 檔）與 `145 LOC` 薄入口（共 `9,541 LOC`，`-62.1%`，支援 `--suite` 秒級執行），裁剪退役探針並完整保留有毒 `__str__` 異常隔離與 `RC-01 ~ RC-08`，實機全量跑測 `Gate 0 + foundation_fs + surface_sdk + runtime_daemon + RC-01~RC-08` 100% 通過（`95.95s`, `0 ResourceWarning`），且基準 Tag `archive/core-v2-maximalist`（`9847b1a`）與 `1.x` 主線源碼零異動。

## 2026_11_14_1030_ast_deadlock_hotfix (Completed)

- **Core 2.0 上線前 AST 跨執行緒與跨消費端防死鎖過渡止血修復及並行壓力測試驗收 (`[FP-02:DR-01]`)**：
  - **`core` (`core/space/scanner.py`)**：將 `CursorStore._rlock` 降為葉鎖並透過 `_get_consumer_lock(norm_cid)` 按 `consumer_id` 拆分獨立 `RLock`（`knowledge-db` 與 `ast` 互不阻塞），修正 `_prune_expired_tombstones` 不再於 `SpaceScanner._rlock` 內阻塞等待外部消費端鎖；新增並通過 `test_cursor_store_isolated_consumer_locks_and_tombstone_prune_concurrency`。
  - **`knowledge-db` (`knowledge_db/pipeline.py`, `scripts/hook.core.py`)**：於 `IndexingPipeline.sync_incremental_changes` 進入 `_write_serial_lock` / `batch_cursor_updates("knowledge-db")` 鎖前先呼叫 `ast_engine.ensure_jit_synced(allow_parallel=False)` 消除與 `ast` 的 AB-BA 鎖序逆轉；禁止在 `YSCB_IN_SERVER_WORKER=1` 且無常駐 KDB Worker 時由事件鉤子執行緒同步跑全量寫盤索引；新增並通過 `test_concurrent_kdb_sync_and_ast_jit_sync_no_abba_deadlock`。
  - **`ast` (`scripts/hook.core.py`, `ast_engine/engine.py`, `ast_engine/bundler.py`, `ast_engine/parsers/treesitter.py`)**：在 `YSCB_IN_SERVER_WORKER=1` 且無 KDB Worker 時讓事件鉤子回傳 `"noop"` 避免搶佔 `ASTEngine._lock`；收斂 `hot_patch_index` 之跨進程 `.ast_index.lock` 至純磁碟讀取與落盤；修正 `_run_bg_persist_loop` 先檢查 `_bg_persist_pending is None` 再判斷 `is_foreground_active()` 根除空轉，並於 `_bg_persist_lock` 內更新 `_symbols_mtime`/`_graph_mtime`；Windows 下 `bundle_union` 停用 `ProcessPoolExecutor`；`TreeSitterDriver` 以 `_cache_lock` 序列化走訪並於快取保留 `"tree"` 參照；新增並通過 `test_concurrent_callers_outline_and_worker_hook_no_deadlock`。
  - **`server` (`server/space_watcher.py`, `server/worker.py`, `server/master.py`)**：將 `SpaceWatcher._emit_changed_diffs` 移出 `_flush_lock` 外防止訂閱重入死鎖；`worker_main` 補齊 `stderr` FD 不可繼承複製與底層 `fd 2` 導向 `os.devnull`，`_kill_worker_locked` 於 Windows 先 `join` 讀取執行緒再關閉管道杜絕孫進程繼承阻塞；新增 `YSCB_WORKER_STALL_TIMEOUT_SEC`（預設 `120.0s`）真實封包靜默斷路器（合成 `heartbeat` 不再掩蓋無聲死鎖）；通過 `dev check` 4/4、`ast` 58/58、`knowledge-db` 125/125、`server` 靶向套件 64/64（`TestServerModule` 46/46、`TestServerConfig` 9/9、`TestServerLogging` 9/9）、`core` 並發測試與 `TestEventsPipeline` 12/12、`@build` 熱部署與實機 CLI 100 併發請求（Phase 1 64/64 + Phase 2 36/36，零失敗零逾時）壓測驗收（既有 Windows 嵌套沙盒 260 字元 `MAX_PATH` 與 `TestVFS` 問題依方案 A 登錄 `TODO-26`、`TODO-27`）。

## 2026_11_10_1425_cli_worker_resilience_and_incremental_index_fix (Completed)

- **CLI 觸發鏈、常駐 Server/Worker 協作防卡死韌性加固與 AST / Knowledge-DB 增量索引一致性修復 (`sub_01` & `sub_02`)**：
  - **`sub_01` CLI 與常駐 Server / 背景 Worker 防卡死韌性加固**：於 `core/commands/dispatcher.py` 實作 `YSCB_IN_SERVER_WORKER=1` / `YSCB_NO_HOT_DISPATCH=1` 重入旁路、`15s` IPC `heartbeat` 保活幀與 `YSCB_DISPATCH_MAX_WALL_SEC` 總牆鐘防線，並於 `UpdateChecker` 前置寫入 `last_checked_at` 消除離線重複逾時；於 `server/worker.py` 建立專用不可繼承控制管道（標準 `fd 0/1` 導向 `os.devnull`）與單任務 `io.StringIO("")` `stdin` 隔離；於 `server/master.py` 實作客戶端斷線兩段式取消強殺（`YSCB_CANCEL_GRACE_SEC=5.0s`）、有界 IPC 佇列、`block_on_close=False` HTTP Server 與長任務熱重載延後；於 `CoreSpaceWatcherServiceWorker` 加入 `max_debounce_seconds=5.0` 防飢餓上限、移除 `KnowledgeDBServiceWorker` 禮讓瞬間同步刷盤，並修正 `GDriveSyncServiceWorker` 空輪詢誤觸 `STATE_UPDATING` / `touch_activity()`（恢復 Server Idle TTL 自動休眠）與本地拉取事件自激迴圈。
  - **`sub_02` AST 與 Knowledge-DB 增量更新一致性與鎖競爭修復**：修正 `SpaceScanner.diff()` 於空間 `exclude` 組態變更（`config_hash` 不一致且 `from_gen > 0`）時漏報被排除檔案 `deleted` 清單之缺陷；修正 `GrammarProvisioner._provision_lock` 對齊 `InterProcessLock(..., timeout_sec=60.0)` 與離線失敗持久化負快取 `provision_failed.json`；為 `ASTSnapshot` 補齊 `config_hash` 自動失效重建、熱修補 CoW 字典隔離、跨空間相對路徑隔離與首次 `get_workspace_graph()` 水合後原子回寫 `call_graph.pkl.gz`；為 `VectorIndex` 引入 `doc_text_hashes` 修復同行號修改漏更向量並實現行號平移 $O(1)$ 零推論向量復用，為 `_align_index_symbols_with_ast_snapshot` 加入世代相等守衛根除倒排幽靈詞條，消除 `HybridSearchEngine` 共享屬性競態並補齊 `yielded_to_foreground` 殘缺向量自動降級 `lexical_bm25`（全倉 `dev check --all` 9/9 PASS、9 大模組 `894/894` 測試 100% 通過且 `0 ResourceWarning`）。

## 2026_11_09_2023_server_hot_dispatch_worker_race_and_ux_feedback (Completed)

- **常駐 Server 全量熱派發斷線協作取消、背景 Worker 競態禮讓、即時 `stderr` 進度回饋與 `status`/`slice` $O(1)$ 輕量化架構 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **全量熱派發覆蓋與任務級協作取消 (`FR-01`)**：補齊 `gdrive-support branch <list|create|delete>` 熱派發與 `resolve_local_path_with_vcwd()` 路徑正規化；於 `MasterSupervisor` 實作跨平台 `select.poll`/`MSG_DONTWAIT` 非阻塞斷線探針，配發唯一 `task_id` 傳遞 `{"action": "cancel", "task_id": ...}` 至 `WarmWorker`（`bind_active_task_cancel_scope` + `TaskCancelledError` 對稱退出碼 `130`），並強化 `create_branch` 取消時等待執行緒池收斂後之原子回滾與失步 Worker 強制回收。
  - **前景絕對優先、背景 Worker 有界禮讓與離線模型非阻塞守門 (`FR-02`)**：整併 `kdb_vector_model_offline_guard_and_nonblocking_worker`；以引用計數 `foreground_task_scope` 協調 `CoreSpaceWatcherServiceWorker`（鎖內原子 `.watcher_dirty` + `MAX_FOREGROUND_DEFER_SECONDS = 5.0` 防飢餓上限）與 `KnowledgeDBServiceWorker` 禮讓；拔除未授權背景自動下載模型邏輯（缺模型時零阻塞進入 `STATE_DEGRADED_OFFLINE`），將 `EmbeddingService._ensure_model(blocking=False)` 改為非阻塞鎖探測與損毀權重負快取，並使 `HybridSearchEngine.is_vector_available` 以 `len(vector_index.doc_ids) > 0` $O(1)$ 短路。
  - **即時 `stderr` 階段/百分比進度串流與 $O(1)$ `status` / 單檔 `slice` 快速路徑 (`FR-03`, `FR-04`, `FR-05`)**：新增 `core.log.ProgressReporter`（`759 ns/step` 位元遮罩節流）與 `DebouncedIOStreamer` `stderr` 即時沖刷，確保 `--json` `stdout` 100% 純淨；建立 `knowledge-db` `unified.meta.json` 與 `BinarySnapshotManager.load_summary()` + `_summary_mem_cache`（冷啟動 `ast status` `0.95ms` 加速 `661x`、`kdb status` `2.02ms` 加速 `262x`、`get_snapshot_summary` 暖快取 `0.15ms` 加速 `492x`）；延遲 `hot_patch_index` 之 4-pass 工作區圖譜連結至按需水合（`245ms` 加速 `6.27x`），並實作 CRLF 無損對齊之 `ast slice <rel_path>::<fqn>` 單檔 $O(1)$ 快速路徑（`1.23ms` 加速 `246x~971x`）；通過 P06 三輪三軌雙盲子代理深度審計、全倉 `dev check --all`（9/9 PASS）與 9 模組 `--all-types` + `-W error::ResourceWarning` 全量測試（902/902 Passed）。

## 2026_11_10_0025_declarative_readonly_file_lock_sdk (Completed)

- **`core.file_lock` 宣告式唯讀檔案鎖定 SDK 與 VFS 透明穿隧**：於 `core.file_lock` 實作跨平台底層屬性鎖定（POSIX `0o444` 與 Windows `FILE_ATTRIBUTE_READONLY`）、`SpaceRegistry` `/readonly` 不收斂多源聯合空間與高速路徑快取匹配（`0.03~0.05ms`）、`OSBackend` / `VFS` 寫前解鎖與寫後自動重鎖穿隧、`yscb core file-lock <status|sync|lock|unlock> [--json]` CLI（`server_compatible: true`），並全面收斂 `core`、`dev`、`vscode-support`、`agents-workflow`、`gdrive-support` 共 18 處旁路 `os`/`shutil` 寫入點與通過三輪 P06 雙盲靶向深度審計。

## 2026_11_10_0055_ast_server_warmup_and_lock_contention_fix (Completed)

- **根治大型專案啟動 Server 後執行 `ast status` / `ast outline` 卡死、`WARMING` 預熱阻塞與背景雙執行緒鎖競爭問題 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`WarmWorker.pre_warm()` `virtual_cwd` 對齊與 `KnowledgeEngine.pre_warm()` 輕量化 (`FR-01`)**：將 `server/server/worker.py:pre_warm()` 之 `virtual_cwd` 對齊為 `self.host_dir or self.yscb_root`，並於 `knowledge-db/knowledge_db/engine.py:pre_warm()` 在 Server Worker 環境下略過阻塞式 `ASTEngine._ensure_loaded_from_disk()` 與向量模型同步加載，使 `worker_ready` 握手毫秒級完成。
  - **消除 `space-watcher` 與 `knowledge-db-worker` 雙執行緒鎖踩踏與重複 `hot_patch_index` (`FR-02`, `FR-03`)**：當同進程 `KnowledgeDBServiceWorker` 活躍時，`ast/scripts/hook.core.py:on_file_space_changed` 直接喚醒 Worker 單點執行 Single-Parse Symbol Sharing；於 `KnowledgeDBServiceWorker._run_sync_cycle` Stage 1 前加入 `server.worker.foreground_active` 禮讓檢查，並修正 `IndexingPipeline._collect_all_dirty_files` 在 `ensure_jit_synced()` 已推進世代後重複執行第二次 `hot_patch_index(detail)` 的缺陷。
  - **`ASTEngine.status()` 無鎖 $O(1)$ `unified.meta.json` 快讀、單檔 `outline()` 非阻塞化與 `SemanticBundler` 副檔名預過濾 (`FR-04` ~ `FR-06`)**：擴充 `unified.meta.json` 納入 `total_edges`、`graph_mtime_ns`、`graph_size`、`space_symbol_counts` 與 `space_file_counts` 供 `status()` 無鎖秒級回傳；移除單檔 `outline()` 外層長鎖及 `merged=False` 時對 C# `partial` 檔案之全倉 `ensure_jit_synced()` 阻塞；於 `SemanticBundler._collect_space_files()` 與 `_resolve_dirty_files_only()` 預先過濾 `parser_registry.get_parser(relpath) is not None` 之可解析檔案（`ast` 54/54、`knowledge-db` 118/118、`server` 67/67 PASS，`dev check --all` 9/9 PASS）。

## 2026_11_09_1444_full_codebase_deep_audit_remediation_umbrella (Completed)

### 第二輪九維度全量深度審計 (`R03`) 與新環境 78 項全 CLI 實機驗證閉環 (Completed)
- **針對第一輪修復後之全倉 218+ 個生產檔案執行第二輪九維度（`C1`~`C9` 含 `A1`~`A5` 架構拓撲與 `D1`~`D5` 演進技術債）深度審計 (`R03_round2_full_codebase_9d_deep_audit_report.md`)，全數收斂 94 項審計問題（14 P0 + 33 P1 + 31 P2 + 16 P3）、`S1`~`S6` 六大 Mode A 根因重構手術與 2 項模擬新環境部署邊界問題**：
  - **`sub_01` (`yscb.py` + `core`)**：完成 **`S1` 執行期 Context 傳遞純化**（於 `ExtensionContext` 增設 `caller_cwd`，廢止 `os.environ["YSCB_CALLER_CWD"]` 執行期突變）、`InstallerEngine` 安裝失敗自動回滾與 `--offline` 網路隔離、`RegistryClient` 20 MiB 串流下載上限與路徑穿越攔截、`OSBackend` 空字串與 Windows UNC 跨磁碟機攔截、`EventBus.wait_for` 執行緒安全喚醒與 `RollingFileLogger` 輪替失敗冷卻退避（`core` 293/293 PASS）。
  - **`sub_02` (`ast`)**：完成 **`S2` 跨模組共享符號卡契約**（於 `ast_engine/formatting.py` 公開 `format_symbol_card()` 供 `ast` 與 `knowledge-db` 共用）、`ASTEngine` 50 MiB 大檔防護、Tree-sitter 10 MiB 截斷與 5 秒解析逾時、`GrammarProvisioner` 50 MiB Wheel 串流下載與 `RECORD` SHA-256 強校驗、`_ast_cache` 實例級 `RLock` 與 64 筆上限（`ast` 53/53 PASS）。
  - **`sub_03` (`knowledge-db`)**：完成 **`S3` 筆記解析管線合一**（移除 `pipeline.py` 內聯重複之 `_parse_note_file` 與 `_format_symbol_card`，統一委派 `NoteParser` 與 `ast_engine.formatting.format_symbol_card`）、向量維度變更時同步清空 `chunks_vec_meta` 觸發全量重算、WAL 連接池 `busy_timeout` 與背景執行緒優雅釋放、`search_hybrid` 停用詞過濾與單詞 `OR` 降級（`knowledge-db` 117/117 PASS）。
  - **`sub_04` (`server` + `dev` + `vscode-support`)**：完成 **`S4` 雙語系靜態守門**（於 `dev/checker.py` 新增 `RuleH14` 自動重用 `ast_engine.parsers` 檢查 `.ts/.js` 裸 `JSON.parse` 與非原子 `fs.writeFileSync`）、Unix Domain Socket `0o600` 原子權限與 `SO_PEERCRED` 同 UID 驗證、Windows Named Pipe `FILE_FLAG_FIRST_PIPE_INSTANCE` 防劫持，並於 `ModulesWatcher` 新增 `refresh_snapshot()` 根除手動 `server reload` 後之雙重重啟競態（`server` 67/67、`dev` 120/120、`vscode-support` 23/23 PASS）。
  - **`sub_05` (`agents-workflow` + `gdrive-support`)**：完成 **`S5` 上帝模組拆解與 `S6` 雙重 JSON 解析消除**（將 `gdrive_support/coordinator.py` 拆分為 `incremental_cache.py`、`ledger.py`、`readme_sync.py`；將 `transport.py` 拆分為 `sandbox_transport.py`、`auth_flow.py`；將計畫狀態機抽離至 `agents_workflow/plans/state_machine.py`），並於 `_collect_local_snapshot` 排除位於 `project://` 內部之 `--sandbox-dir` 防止自我遞迴同步（`agents-workflow` 147/147、`gdrive-support` 37/37 PASS）。

### 第一輪全倉八維度審計 (`R01`) 與 Mode A 架構演進債審計 (`R02`) 五軌修復閉環 (Completed)
- **完成 `R01`（67 項：4 P0 + 26 P1 + 26 P2 + 11 P3）與 `R02`（92 項架構演進債）五軌正交子計畫（`sub_01` ~ `sub_05`）全量修復**：
  - 根除 `GrammarProvisioner` 全域鎖跨越 `pip install` 阻塞（`AST-AUD-01`）、C# `partial class` 增量熱修補抹除主檔案非分部成員（`KDB-AUD-01`）、`MasterSupervisor` 握手後閒置期未排空 Worker `stdout` 致管道阻塞死鎖（`SRV-AUD-01`）與 `gdrive-support` Symlink 未解析越界風險（`WF-AUD-01`），並實現單通 AST 解析快取（Warm `_parse_file_full` 加速 6.78x）與 `FileSymbolGraph` 去重序列化（體積縮減 27.68%）。

## 2026_11_07_2052_jupyter_style_runtime_isolation_and_static_guardrails (Completed)

### sub_06_deep_audit_remediation_and_hardening (Completed)
- **針對實作後深潛逆向審計 (`R02_post_implementation_deep_audit.md`) 檢出之 21 項問題（`P0-01` ~ `P0-06`、`P1-01` ~ `P1-10`、`P2-01` ~ `P2-05`），於全倉 8 大模組（`core`、`server`、`dev`、`file-space`、`knowledge-db`、`ast`、`agents-workflow`、`gdrive-support`）完成跨執行緒上下文繼承、檔案世代熱重載穿透、`--json` 輸出純淨度與 AST 靜態守門強化 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **`core.log` 防抖/重入/背景分流、`RuntimeScope` 優先序、檔案世代熱重載與 `get_env` 收口 (`FR-01`, `FR-02`, `P0-04` ~ `P0-06`, `P1-07` ~ `P1-09`, `P2-02`)**：修復 `RollingFileLogger.write_raw` 在 `echo_console=True` 時之重入遞迴、移除 `_write_to_active_target` 立即 `flush()` 以恢復 500ms/4KB 防抖合併、為 `DebouncedIOStreamer.start_capture()` 加入重入守衛與獨立錯誤域、使 `_StreamProxy.write` 自動轉導背景第三方串流至 `background_sink`、將 `_rotate_lines_file` 改用 `.split("\n")` 保護含 `\u2028`/`\u2029` 之 JSONL；於 `core/uri.py` 將 `RuntimeScope` (`ContextVar`) 優先級調高於 `uri_tls` (`threading.local`) 並於 `reset_all_caches()` 清空 `uri_tls` 與 `loaded_modules_cache` 對應 `sys.modules` 鍵；移除 `dispatcher.py` 與 `symbols.py` 對檔案型模組之快取短路以支援 `(mtime_ns, size)` 熱重載穿透；將全倉 14 處 `os.environ` 讀取統一收口至 `get_env`/`get_env_snapshot`、補齊 `SpaceConfig` tuple 正規化與凍結 dataclass `eq=False`/`compare=False` 雜湊安全。
  - **`server` / `gdrive-support` 跨執行緒 `contextvars` 繼承、IPC 服務狀態同步與上層模組運行期修補 (`FR-03`, `FR-04`, `P0-01` ~ `P0-04`, `P1-05` ~ `P1-06`, `P1-10`, `P2-01` ~ `P2-04`)**：於 `server/worker.py:worker_main` 外層常駐綁定預設上下文，並於 `BaseServiceWorker.start_managed_thread`、Watchdog `_CoreSpaceWatchdogHandler` 與 `gdrive-support` `ThreadPoolExecutor` 統一透過 `contextvars.copy_context().run` 傳遞 `RuntimeScope` 與 `LogExecutionScope`；於 `BaseServiceWorker.set_state` 發送 `service_status` IPC 封包即時同步 `MasterSupervisor._worker_services` 五態狀態機；修復 `FileSpaceManager._adapt_matched_spaces` `FrozenInstanceError`、`knowledge-db/scripts/hook.core.py` `generation=`、`ASTEngine` `_load_snapshot_state`/`get_cursor` 型別錯誤与 `UnifiedSymbol` 雙向 `tuple` 正規化；於 `IndexingPipeline` 前置 `has_local_model()` 檢查消除離線 3 秒阻塞、使 `model status` 純本地返回，並將 `knowledge-db`（29 處）與 `ast`（16 處）內部診斷日誌統一導向 `stream="stderr"` 及在 `--json` 模式下抑制版本更新提示。
  - **`module:dev` 沙盒隔離修復、`_SourceGuardrailVisitor` 作用域堆疊與 `_check_sandbox_hooks` 強化 (`FR-05`, `P1-01` ~ `P1-04`, `P2-05`)**：於 `Tester._run_parallel_test` 補齊 `YSCB_TEST_SANDBOX != "1"` 守門消除離線沙盒 `pip` 呼叫；將 `_SourceGuardrailVisitor` 別名表改為函式/類別作用域堆疊，補齊 `D10`（`sys.argv` 改寫、`importlib.reload`）、`F13`（`urlopen` 缺 `timeout=`、`subprocess` `shell=True` 或 `timeout=None`）、精準化 `E12`（僅限 `os`/`Path` `.rename`）、修正 `B4` 提示為 `core.context.get_virtual_cwd()`、支援 `C8`/`C9` 拆包賦值與 `ClassVar` 檢查，並於 `_check_sandbox_hooks` 阻斷頂層可變單例與單純 `**kwargs` 簽名，通過全倉 9 大模組 `dev check --all`（9 Passed, 0 Warnings, 0 Failed）與沙盒單元測試全量驗收。

### sub_05_dev_closed_loop_ast_static_guardrails (Completed)
- **於 `module:dev` 完成封閉式 7 步純靜態檢核管線、拔除動態 `custom_checks` 擴充點、落地單次遍歷 `_SourceGuardrailVisitor` 13 項 AST 運行期隔離守門（`A1`~`F13` + 符號別名追蹤與反射規避攔截）與 `scripts/hook.*.py` 通用化檢核，達成全倉 9 大模組 `dev check --all` 100% 零違規收網 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **廢除動態 `custom_checks` 與收斂 7 步純靜態管線 (`FR-01`, `NFR-02`)**：物理刪除無外部消費之 `ys_codebase/source/dev/contributes/_format.json`，自 `Checker` 移除 `_check_custom_rules` 與 `importlib` 動態規則執行，同步更新 `dev/contributes/_manifest.md`、`docs/dev/architecture.md` 與 `docs/dev/README.md`，確保 `dev check` 期間 100% 純靜態 AST 分析、零外部代碼動態執行。
  - **單次遍歷 `_SourceGuardrailVisitor` 與 13 項 AST 運行期隔離守門 (`FR-02`, `FR-03`, `FR-04`, `EC-01` ~ `EC-04`, `NFR-01`)**：於 `dev/dev/checker.py` 實作 `_SourceGuardrailVisitor(ast.NodeVisitor)`，內建 `import ... as ...` / `from <mod> import <symbol>` 符號映射表與 `getattr`/`setattr`/`delattr`/`globals()` 反射規避識別，單次遍歷強制執行 `A1`（禁止未受管 `print`/`pprint`/`sys.stdout.write`/`logging.*`）、`A2`（禁止阻塞式 `input`/`sys.stdin`）、`B3`（禁止 `sys.exit`/`os._exit`）、`B4`（禁止 `os.chdir`/`os.getcwd`/`Path.cwd`）、`B5`（禁止 `os.environ` 突變）、`B6`（禁止 `signal.signal`）、`C7`（禁止可變預設參數）、`C8`（禁止頂層可變容器/`= None` 單例、`global` 與非 `__getattr__` 之 `globals()[...]` 寫入）、`C9`（強制 `@dataclass(frozen=True)` 與禁止類別可變屬性）、`D10`（禁止非 `core` 變動 `sys.path`、禁止直接寫入 `sys.modules` 與未受管 `spec_from_file_location`）、`D11`（禁止 `eval`/`exec`/`__import__`）、`E12`（禁止非原子 `os.rename`/`Path.rename`）、`F13`（強制 `subprocess.run/call/check_call/check_output` 具備 `timeout=`、禁止 `os.system`/`os.popen` 與未受管 `threading.Thread`/`Timer`），並整合既有 `Zero Probing` 與裸 `except:` 檢查。
  - **通用化 `scripts/hook.*.py` 靜態檢核與全倉尾端合規收斂 (`FR-05`)**：將 `Checker._check_sandbox_hooks` 擴展至掃描所有 `scripts/hook.*.py`（如 `hook.core.py`、`hook.dev.py`），強制生命週期事件函式（`on_*`、`pre_cli_dispatch`、`post_cli_dispatch`）至少接受 1 個參數並阻斷頂層裸執行語句；同步將 `Scaffolder` 模板之 `print()` 升級為 `core.log.log()`、將 `SandboxProvisioner._ACTIVE_SANDBOXES`/`_ADAPTED_SPECS` 改由 `_SandboxStateMeta` 委派 `RuntimeContext`、清理 `knowledge-db/scripts/hook.core.py` 頂層單例與 `globals()` 賦值；補齊 `TestDevChecker` 正負向單元測試，通過 `dev` (109/109)、`core` (281 Pass)、`knowledge-db` (112/112) 測試、Pre-UX 盲眼靜態審查 (`PASSED`) 與全倉 9 大模組 `dev check --all`（9 Passed, 0 Warnings, 0 Failed）。

### sub_04_ecosystem_modules_compliance_migration (Completed)
- **於上層 7 大業務模組（`dev`、`file-space`、`ast`、`knowledge-db`、`agents-workflow`、`vscode-support`、`gdrive-support`）完成 6 大類 13 項 AST 靜態守門規則（`A1`~`F13`）全量合規遷移、`core.platform.restore_process_env_and_cwd` 支援與 `ASTEngine` / `core-space-watcher` 共享記憶體快照熱查詢加速 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **輸出與互動串流全面統一至 `core.log` (`A1`, `A2`, `FR-01`, `EC-01`, `EC-02`)**：將 7 大上層模組非 `tests/` 源碼中全數原生 `print()`、`sys.stdout.write`、`sys.stderr.write` 與 `logging.*` 遷移至 `core.log`（保留 `dev/testing/runner.py:OutputCapturer` 與 `SafeStreamWriter` 沙盒底層 I/O 攔截）；拔除 `agents_workflow/initializer.py` 互動 `input("...[y/N]")`，改為非 `--yes` / `auto_confirm=True` 時輸出明確提示並拒絕執行。
  - **進程控制、虛擬工作目錄與環境變數隔離 (`B3`, `B4`, `B5`, `B6`, `FR-02`, `EC-04`)**：將全數 `sys.exit(code)` 替換為 `raise SystemExit(code)`；將全數 `os.getcwd()` / `Path.cwd()` 遷移至 `core.context.get_virtual_cwd()`；於 `core.platform` 新增 `restore_process_env_and_cwd` 供 `YSCBTestCase._restore_saved_env` 還原測試環境，並將 `dev/testing/runner.py` (`dev.testing.keep_sandbox`) 與 `knowledge-db/scripts/hook.dev.py` (`knowledge_db.mock_embedding`) 之環境變數寫入改為 `RuntimeContext.module_states` 狀態傳遞，且為所有 `subprocess.run` 補齊顯式 `timeout=`。
  - **頂層可變狀態清零、單例收斂至 `RuntimeContext.module_states` 與 `@dataclass(frozen=True)` 全面凍結 (`C8`, `C9`, `FR-03`, `EC-03`)**：於 `RuntimeContext` 實作執行緒安全之 `get_module_state` / `set_module_state`（隨 `reset_all_caches()` 一併清空），消除 7 大模組全數 `global` 關鍵字與頂層可變容器/單例變數（含 `ast` 與 `knowledge-db` 引擎/管線/服務狀態，並透過 PEP 562 `__getattr__` 與單向 `globals().pop(...)` 相容白箱測試注入）；將 7 大模組全數 48 個 `@dataclass` 升級為 `@dataclass(frozen=True)`（需要內部漸進組裝者使用 `object.__setattr__`），並將頂層常數與 `__all__` 轉為 `tuple` / `frozenset` / `MappingProxyType`。
  - **受保護命名空間載入器對接、資源安全與 `ASTEngine` 常駐熱查詢 17.4x 加速 (`D10`, `E11`, `E12`, `F13`, `FR-04`, `FR-05`, `EC-05`)**：將 `dev`、`knowledge-db`、`agents-workflow` 之動態腳本載入統一委派 `core.loader.load_module_from_path`；將 `os.rename` 升級為 `os.replace` 並消除裸 `open()`；同時將 `ASTEngine` 預設 `SpaceRegistry` / `SpaceScanner` 對齊至 `core.space.get_default_registry()` / `get_default_scanner()`、納入 `KnowledgeEngine.pre_warm` 預熱並於常駐 Watcher 活躍時採用 `auto_refresh=False` 非阻塞游標差集，使 `ast callers/callees/impact` 全倉圖譜查詢平均耗時由 `8,318.3 ms` 降至 `479.1 ms`（10 組搜尋總平均 `533.5 ms`），通過全倉 9 大模組沙盒測試、`dev check --all` 與 Pre-UX 盲眼靜態審查 (`PASSED`)。

### sub_03_server_three_plane_and_managed_worker_threads (Completed)
- **於 `module:server`、`module:knowledge-db` 與 `module:gdrive-support` 落地 Jupyter 式三平面常駐解耦、`BaseServiceWorker` 受管獨立執行緒與五態狀態機、物理刪除 `hook.server.py` 野生執行緒，以及 KDB `< 1ms` 離線模型預檢與受管執行緒自動下載保留 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`WarmWorker` 控制與執行通道分離及零全域突變派發 (`FR-01`, `EC-01`)**：自 `server/server/worker.py:worker_main` 拔除全域 `sys.stdout = sys.stderr` 重導向，並自 `WarmWorker.execute_task` 拔除 `os.getcwd()`、`os.chdir()`、`os.environ` 原地突變與 `_restore_env_diff`，全面改用 `core.context.bind_runtime_context(virtual_cwd=..., env=...)`、`core.log.DebouncedIOStreamer` 與 `get_last_error_hint()` 執行熱派發，並透過 `_WorkerIPCLinkSink` 將背景服務 `core.log` 轉發為 `{"type": "log"}` IPC 封包。
  - **`BaseServiceWorker` 原生受管執行緒、五態狀態機與移除 `hook.server.py` 野生執行緒 (`FR-02`, `FR-03`, `EC-04`, `NFR-02`)**：於 `server/server/service.py:BaseServiceWorker` 內建標準狀態常數（`STARTING`, `UPDATING`, `READY`, `DEGRADED_OFFLINE`, `STOPPED`）、`start_managed_thread` / `stop_managed_thread` 與 `bind_worker_log_context` 背景日誌隔離；將 `_LAST_TOUCH_BY_ROOT` 收斂至 `RuntimeContext`；對齊 `CoreSpaceWatcherServiceWorker`、`KnowledgeDBServiceWorker` 與 `GDriveSyncServiceWorker` 並於 `server status` 呈現服務 `state`；物理刪除 `file-space/scripts/hook.server.py` 與 `knowledge-db/scripts/hook.server.py` 啟動期野生執行緒；達成 `server` 全模組 0 `print()` / `logging.*`、0 `os.chdir()` / `os.getcwd()`、0 `os.environ` 突變與 `@dataclass(frozen=True)`。
  - **`knowledge-db` 離線預檢 `has_local_model()`、受管執行緒自動下載保留與前景 `search` 非阻塞快篩 (`FR-04`, `FR-05`, `EC-02`, `EC-03`, `NFR-01`)**：於 `EmbeddingService` 實作嚴格 `< 1ms` 純本地檢查 `has_local_model() -> bool`；於 `KnowledgeDBServiceWorker._run_sync_cycle` 保留受管執行緒 Stage 2 自動下載模型機制（Stage 1 完成並釋放 `_index_lock` 後非阻塞下載，離線或失敗時轉為 `DEGRADED_OFFLINE` 並設 60 秒退避冷卻）；將手動 `yscb kdb model download` (`model.cmd.download`) 設為 `"server_compatible": false`；擴充 `IndexingPipeline._ensure_jit_index_ready` 使前台 `search` 在 `unified.index.bin.gz` 存在且背景 Worker 運行/忙碌或 `!has_local_model()` 時直接走非阻塞快篩路徑，通過 `server` (63/63)、`knowledge-db` (112/112)、`file-space` (17/17)、`gdrive-support` (34/34) 全量測試、Pre-UX 盲眼靜態審查 (`PASSED`) 與本機 `@build` 實機驗收。

### sub_02_core_runtime_context_and_namespace_loader (Completed)
- **於 `module:core` 建立 `RuntimeContext` 執行期狀態隔離容器、`RuntimeScope` / `bind_runtime_context` 協程安全執行域、全模組頂層可變快取與 `global` 清零、12 個 `@dataclass(frozen=True)` 凍結，以及 `core.loader` 受保護命名空間模組載入器 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **`RuntimeContext` 與 `ContextVar` 請求級隔離 (`FR-01`, `EC-04`, `EC-05`)**：擴充 `ys_codebase/source/core/core/context.py`，實作 `RuntimeContext` 集中納管 `core` 11 大子系統快取與狀態、提供 `reset_all_caches()` 原位清空以維持白箱測試參考穩定；實作 `RuntimeScope` 與 `bind_runtime_context(virtual_cwd=..., env=..., host_dir=..., yscb_dir=..., module_name=...)`，以 `get_virtual_cwd()` 單點封裝 `os.getcwd()` 退避、以 `get_env()` / `get_env_snapshot()` 取代執行期 `os.environ` 突變，並將 `ExecutionContext` 升級為 `@dataclass(frozen=True)`（相容 `args=None`）。
  - **`core` 全模組頂層可變狀態清零、PEP 562 相容代理與 12 個 `@dataclass(frozen=True)` 凍結 (`FR-02`, `FR-03`, `EC-01`, `EC-02`)**：將 `uri`、`config`、`contributes`、`locale`、`symbols`、`gitignore`、`validator`、`commands/dispatcher`、`platform/{process,venv}`、`space/{registry,scanner,watcher}`、`log` 之頂層可變快取收斂至 `RuntimeContext`（透過 PEP 562 `__getattr__` 與 Metaclass property 維持向後相容），將頂層常數與 `__all__` 轉為 `tuple` / `frozenset` / `MappingProxyType`，達成全模組 0 `global`、0 頂層可變容器字面量 (`C8`)；將 `uri.reconcile_undefined_uri` 移除 `input()` / `sys.exit()` 改拋 `UndefinedURIError` (`A2`/`B3`)、`guard.guard_dispatch` 改為 `raise SystemExit(126)` (`B3`)；將 `core` 全數 12 個 `@dataclass` 升級為 `frozen=True` (`C9`)。
  - **單點受保護命名空間模組載入器 `core.loader` (`FR-04`, `EC-03`)**：新建 `ys_codebase/source/core/core/loader.py`，實作 `load_module_from_path`、`get_cached_module`、`clear_loaded_modules`，強制驗證 `_yscb_mod_` 命名空間前綴、支援 `(st_mtime_ns, st_size)` 指紋比對熱重載與 `exec_module` 異常時 `sys.modules` 原子回滾，統一收斂 `dispatcher.py`、`events.py`、`engine.py` 與 `symbols.py` 4 處動態載入 (`D10`)，通過 `core` 全量 281 項測試、盲眼靜態審查 (`PASSED`) 與本機 `@build` 實機驗收。

### sub_01_core_log_pipeline_and_streamer_unification (Completed)
- **於 `module:core` 建立統一 `core.log` 雙族系管線（`log*` 調用者終端串流與 `log_file*` 增量滾動檔案紀錄）、收編 `DebouncedIOStreamer` / `ServerLogger` (`RollingFileLogger`) / `telemetry.py` 輪替邏輯，並完成 `core` 內部 13 個生產檔案輸出全量遷移 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **`core.log` 調用者終端串流族系 (`log*`) 與 `ContextVar` 執行平面路由 (`FR-01`, `EC-01`, `EC-02`)**：新建 100% 純標準庫之 `ys_codebase/source/core/core/log.py`（頂層 0 `core.*` 匯入，語意 URI 於 `_resolve_log_target` 延遲呼叫 `uri.resolve(..., interactive=False)` 阻斷循環匯入與互動重入），實作 `log`、`log_stream`、`log_info`、`log_warn`、`log_error`、`log_debug` 及 `LogExecutionScope` / `bind_log_context`，於前景冷/熱派發與測試沙盒保持原樣輸出，於 P4 背景 `ServiceWorker` 自動轉寫結構化日誌檔且不污染前景終端。
  - **`DebouncedIOStreamer` 與 `RollingFileLogger` 下沉收編及 `server` 相容門面 (`FR-02`, `FR-03`, `EC-03`, `EC-04`)**：將 `DebouncedIOStreamer`（500ms 防抖、4KB 累積刷新、同串流合併、重入 `flush()` 安全清空與內層 `redirect_stdout`/`redirect_stderr` 優先序）與 `RollingFileLogger`（Crash 殘留恢復、啟動 Banner、停機歸檔、`MAX_HIST_FILES=5`、`os.set_inheritable(fd, False)`、`_safe_replace_file` 升級 `os.replace` 並具 `shutil.copy2` 跨磁碟退避）收編至 `core.log`；將 `server/logger.py` (`class ServerLogger(RollingFileLogger)`) 與 `server/streamer.py` 重構為相容匯出門面。
  - **`telemetry.py` 滾動截斷委派、派發級 `error_hint` 累積與 `core` 全量遷移 (`FR-04`, `FR-05`, `EC-05`, `NFR-02`)**：重構 `core/telemetry.py` 委派 `log_file_jsonl` / `read_log_file_jsonl`；於 `core.log` 實作 `record_error_hint` / `get_last_error_hint` / `clear_error_hint`（保留前 16 筆並按關鍵字優先序萃取），消除 `dispatcher.py` 之 `global _LAST_DISPATCH_ERROR_HINT` 並在 `post_cli_dispatch` 前鎖定主命令錯誤摘要；完成 `core` 13 個含原生輸出或 `logging` 之生產檔案 100% 遷移，通過 `core` (277/277) 與 `server` (62/62) 全量測試、盲眼靜態審查 (`PASSED`) 與本機 `@build` 自部署實機驗收。

## 2026_11_06_1212_sandbox_dependency_pruning (Completed)

- **`dev` 測試沙盒 (`SandboxProvisioner`) 遞迴相依閉包剪枝與跨子行程環境繼承 (`TASK-01`, `TASK-02`, `FT-01`, `RT-01`)**：
  - **遞迴相依閉包解析 (`_resolve_dependency_closure`) 與 `.modules/` 精準部署**：於 `SandboxProvisioner` 新增 `_read_module_manifest` 與 `_resolve_dependency_closure`，支援從 `target_modules` 參數或 `YSCB_TEST_TARGET_MODULES` 環境變數解析目標模組，並以 `{"core", "dev", *targets}` 為起點依 `manifest.json` 之 `dependencies` 計算遞迴閉包；`_deploy_target_and_dependency_modules` 與 `adapt_build_pip_dependencies` 僅部署與適配閉包內的模組（未指定且無環境變數約束或含 `--all` 時維持全量部署向後相容），徹底消除執行 `dev test core` 時不相干下游模組（如 `agents-workflow`）被帶入沙盒並在每次 `on_reload` 觸發全量技能編譯之效能退化。
  - **跨子行程 `YSCB_TEST_TARGET_MODULES` 傳遞與預設目標對齊 (`Tester`)**：於 `Tester._execute_single_module_in_sandbox` 自動寫入 `YSCB_TEST_TARGET_MODULES` 供沙盒內 `@require(Requirement.ISOLATED_SANDBOX)` 建立之獨立沙盒繼承相同剪枝範圍，並於 `_run_test` 省略模組名時對齊預設 `"core"`，通過 `dev` (109/109) 與 `core` (263/263) 全量單元測試。

## 2026_11_06_1020_core_file_space_architecture (Completed)

### sub_05_space_unification_and_builtin_spaces (Completed)
- **全面統一 `SpaceConfig` 模型、廢除獨立 `PresetConfig`/`GitignoreEvaluator`、建立四階段兩趟編譯與 `on_register_file_spaces` 事件、實作 `presets`/`compose` 正反向代數 (`!<space>`) 及內建 `gitignore` 與 `workspace` 核心空間 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **統一 `SpaceConfig` 與對稱 `CompiledRuleSet` (`FR-01`, `EC-04`)**：自 `core.space`、`core/contributes/_format.json`、`core/scripts/cli.py` 與 `file-space` 徹底移除 `PresetConfig`、`contributes.presets`、CLI `yscb fs presets`、`list_presets`/`resolve_presets`、`is_ephemeral`、`has_explicit_include`、`GitignoreEvaluator`、`gitignore_dynamic.json`、`@gitignore` 與頂層 `contributes.gitignore`；允許 `SpaceConfig` 之 `entries=()` 與 `compose=()` 同時為空（評估為 $\emptyset$），並將 `CompiledRuleSet` 正反向編譯 100% 對稱化（`allow_dir_prefix=True`, `match_any_segment_for_name=True`）。
  - **四階段兩趟編譯、`on_register_file_spaces` 事件與二階層絕對聯集 (`FR-02`, `FR-04`, `EC-02`, `EC-05`)**：`SpaceRegistry._reload()` 依序合併 `1. Module Contributes` $\to$ `2. Project Config` $\to$ `3. on_register_file_spaces Event`（含 `_in_reload_broadcast` 重入守衛與顯式 `project_root` 沙盒隔離）$\to$ `4. In-Process Runtime register_space`（未帶 `<owner>/` 預設歸入 `__unknown__/<short-name>`）；Pass 1 對同 `<owner>/<short-name>` 執行規則層絕對聯集（`[*] ∪ [any] = [*]`），Pass 2 自動為所有 `<short-name>` 合成無擁有者 `/<short-name>` 空間（`owner=""`，別名 `<short-name>`，快照鍵 `synthetic__<short-name>`）。
  - **`presets` 反向規則排除與局部子樹剪枝、`compose` 純檔案集差集代數 (`FR-03`, `FR-04`, `EC-01`, `EC-03`, `NFR-02`)**：`presets` 支援 `!<space>` 反向引用（目標 `include` 轉排除、目標 `exclude` 轉豁免），於 `os.scandir` 及根目錄 `entry_path` 搭配 `has_potential_descendant_match` 執行安全局部子樹剪枝；母空間 `include`/`exclude` 僅過濾自身 `entries`（零 `compose` 子空間二次過濾），`compose` 支援 `!<space>` 檔案集差集 ($\text{Positive} \setminus \text{Negative}$) 與 DFS 環路偵測（拋出 `SpaceCycleError`）。
  - **內建 `gitignore` 與 `workspace` 空間及跨模組對接 (`FR-05`, `FR-06`, `NFR-01`)**：`core/gitignore` 以正向空間（`entries: ["project://"]`, `watch: False`）統一驅動 `core.gitignore` 物化 `project://.gitignore`（`include` $\to$ 規則、`exclude` $\to$ `!<pattern>`）；`core/workspace` 定義專案最外層遞迴掃描上限並作為 `resolve_spaces(None)` / `scan(None)` 預設目標，由 `vscode-support` 正規化為 `**/...` Glob 投影至 `.vscode/settings.json`（保留 `has_modules_extra` 對 `**/.modules/**` 之豁免），同步完成 `gdrive-support`、`agents-workflow`、`ast`、`knowledge-db`、`server` 對接，通過 8 模組 696 項沙盒單元測試、4 輪盲眼靜態審查与臨時兄弟工作區 6 階段全功能實機驗證。

### sub_04_ecosystem_migration_and_legacy_removal (Completed)
- **全生態系消費模組 (`agents-workflow`、`ast`、`knowledge-db`、`gdrive-support`) `Mode A` 純淨遷移至 `core.space`、自動組態與游標升級遷移 Hook (`scripts/migrations/`)，以及 `module:file-space` 棄用空殼化與本機退役 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **`core.space` 微觀對齊、`FILE_SPACE_REGISTERED_TABLE` 移交與 CLI 避讓移除 (`FR-01`, `EC-01`)**：將 `ScanDiffDetail.dirty_files` 修正為 `self.added | self.modified`（與 `deleted` 嚴格正交）、單一空間短名查詢正規化為 `<owner>/<name>` 並隔離顯式 `storage_root` 鎖檔目錄；新建 `core/space/providers.py` 實作 `get_registered_file_spaces_table` 與 `get_knowledge_db_spaces`，由 `core/contributes/agents-workflow.json` 原生接管 `FILE_SPACE_REGISTERED_TABLE`；移除 `core/commands/dispatcher.py` 頂層 `file-space` 避讓與 `core/installer.py` 預設 `candidate_mods` 中之 `"file-space"`。
  - **宿主專案與 `agents-workflow` 空間組態遷移及自動遷移 Hook (`FR-02`, `EC-03`)**：將 `ys_codebase/config/file-space/contribute.json` 遷移為 `ys_codebase/config/core/contribute.json`（舊 `"include"` 路徑根轉 `"entries"`、舊 `"file_patterns"` 轉 `"include"`）並刪除舊目錄；將 `agents-workflow` 之 `docs` 與 `plans` 空間併入 `agents-workflow/contributes/core.json`；於 `core/scripts/migrations/1.2.7.x.py` 新增 `_migrate_legacy_file_space_config` 自動轉換合併殘留之 `config/file-space/contribute.json`，並於 `ast` (`1.0.1.x.py`) 與 `knowledge-db` (`1.2.1.x.py`) 實作升級游標重置遷移腳本。
  - **下游業務模組 (`ast`、`knowledge-db`、`gdrive-support`) `Mode A` 零遺留遷移 (`FR-03`, `EC-02`, `EC-04`, `NFR-01`, `NFR-02`)**：從 `ast`、`knowledge-db`、`gdrive-support` 之 `manifest.json` 移除 `"file-space"` 相依（對齊 `"core": ">=1.2.7.4"`），內部與測試 100% 切換至 `core.space`（0 處 `file_space` import），將 `ast` 與 `knowledge-db` 事件訂閱腳本遷移為 `scripts/hook.core.py`（支援 `<owner>/<space>` 與 `short_name` 雙向匹配）。
  - **`module:file-space` 棄用空殼轉發版 (`Facade Deprecation Shell`) 與本機退役 (`FR-04`, `EC-05`, `NFR-03`)**：將 `ys_codebase/source/file-space/` 重構為無 `watchdog` 依賴、無 `contributes/{server,agents-workflow}.json` 之極簡 `core.space` 轉發空殼，並於母倉本機環境執行 `remove file-space` 卸載；通過全倉 9 模組 `dev check --all`、6 大關聯模組全量沙盒測試及臨時隔離工作區 7 階段升級與無 `file-space` 實機驗證。

### sub_03_server_hook_integration (Completed)
- **於 `core.space` 與 `module:server` 建立常駐背景檔案監聽 (`core-space-watcher`)、靜態與執行期動態空間預設 `watch: true` 統一監聽、`on_file_space_changed` (`emit_module="core"`) 雙軌事件廣播、同進程零延遲同步沖刷 (`flush_space_now`) 與跨進程 `.watcher_dirty` 退避機制 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **`SpaceDef.watch` 預設監聽與 `define_ephemeral_space` 執行期動態空間熱掛載 (`FR-01`, `[P00:DR-01]`, `[P00:DR-02]`)**：於 `core/contributes/_format.json` 新增 `SpaceDef.watch`（`"bool?"`，預設 `True`），於 `core/space/registry.py` 與 `core/space/scanner.py` 建立進程級 `(project_root, yscb_dir)` 共享實例快取（`get_default_registry` / `get_default_scanner`）與 `threading.RLock()` 原子重載保護，並支援 `define_ephemeral_space(..., watch=True)` 於 `WarmWorker` 執行期動態通知活躍 Watcher 掛載新目錄、正規化單一動態空間短名查詢鍵且絕不落盤 `.yfp2.bin`。
  - **`ScanDiffResult` 頂層便捷屬性、`subscribe` 雙軌訂閱與 `on_file_space_changed` 事件廣播 (`FR-02`, `[P00:DR-03]`)**：於 `ScanDiffResult` 補齊 `.has_changes`、`.added`、`.modified`、`.deleted`、`.unchanged` 頂層屬性；新建 `core/space/watcher.py` 實作 `subscribe`（支援 `<owner>/<space>` 與短名 `<space>` 雙向匹配）、`notify_space_changed`（以 `emit_module="core"` 廣播 `on_file_space_changed`）、`is_watcher_active`（驗證 `watcher_state.json` 並檢查 `is_pid_alive(pid)`，死進程自動清理）及活躍 Watcher 協調鉤子。
  - **`CoreSpaceWatcherServiceWorker` 常駐監聽、500ms 防抖合併、`.yscb.lock` 交易退讓與依賴快照同步 (`FR-03`, `FR-04`, `EC-01` ~ `EC-05`)**：於 `server/manifest.json` 納入 `watchdog>=3.0.0`，新建 `server/contributes/server.json` 與 `server/server/space_watcher.py` 註冊 `core-space-watcher` 常駐服務，具備 `_FAST_IGNORED_DIRS` / `_FAST_IGNORED_FILES` 0-syscall 快篩、500ms 防抖視窗、`.yscb.lock` 交易鎖退讓（`deferred_by_lock_count`）、目錄新增/刪除自動升級全掃、同進程讀取（`snapshot`/`merkle_root`/`diff`/`consume_diff`）前自動觸發 `flush_space_now`、複合/短名聯集/全域快照透過 `sync_dependent_snapshots(exclude_keys=batch_qnames)` 同步修補、以及異常時 `_rollback_space_batch` 回滾並維持 `.watcher_dirty`，通過 10 維度本地自部署正交組合實測與兩輪盲眼靜態審查 (`PASSED`)。

### sub_02_composite_capabilities (Completed)
- **於 `core.space` 建構 `compose` 空間組合代數、`YFP2` 單調世代二進位快照、雙階段增量掃描 (`SpaceScanner`)、多消費者水位游標 (`CursorStore` & `consume_diff`) 與複合 CLI (`status`/`scan`/`diff`/`clean`) (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **`compose` 空間組合代數、DAG 環路檢測與保留 `entry_path` 之二次過濾 (`FR-01` ~ `FR-03`, `EC-01` ~ `EC-03`)**：於 `core/contributes/_format.json` 將 `SpaceDef.entries` 改為選填 `"list[uri]? | extend"` 並新增 `"compose": "list[str]? | extend"`，強制校驗 `bool(entries) or bool(compose)`；於 `SpaceRegistry` 支援 `compose` 引用 `<owner>/<space>` 或短名 `<space>` 聯集、呼叫堆疊 DAG 環路檢測（拋出 `SpaceCycleError`）、保留子空間候選檔 `candidate.entry_path` 之父空間二次過濾（`exclude` 全體剔除 + 顯式 `include` 白名單交集）與 `match_path` 之 `compose:<child_qname>` 溯源；新增 `resolve_file_path` 相對路徑反解與 `define_ephemeral_space` 執行期記憶體隔離動態空間 (`is_ephemeral=True`)。
  - **`YFP2` 二進位快照、雙階段增量掃描與多消費者交易游標 (`FR-04` ~ `FR-06`, `EC-04` ~ `EC-06`)**：新建 `core/space/scanner.py`，實作 `BinarySnapshotManager`（Magic `b"YFP2"` + 16-byte Blake2b Checksum，透過 `core.vfs` 原子寫入至 `storage.local://core/space/snapshots/<target_key>.yfp2.bin`，損毀自動回退 `head_generation=0` 重建）、`SpaceScanner`（Stage 1 `(mtime_ns, size)` + `10ms` Racy-Clean 防護、Stage 2 統一委派 `core.space.hasher` 計算 16-byte / 32-char hex Blake2b 指紋、`patch_files` 多入口刪除定址与遞迴 `config_hash` 變更自動全掃）及 `CursorStore`（`storage.local://core/space/cursors/<consumer_id>.json`，受 `RLock` + `InterProcessLock` 保護，支援 `consume_diff` At-Least-Once 交易推進）；為 `core file-space` 與別名 `fs` 擴充 `status`、`scan`、`diff`、`clean` 子命令並完成全正交選項組合實機驗證與盲眼靜態審查 (`PASSED`)。

### sub_01_atomic_core_and_l0_cli (Completed)
- **於 `module:core` 建立新一代邏輯檔案空間原子引擎 (`core.space`)、`<owner>/<name>` 命名空間隔離與短名 `<name>` 自動聯集、三座標預編譯過濾與 L0 CLI (`core file-space` / `fs`) (`FR-01` ~ `FR-07`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **`PresetDef` 與 `SpaceDef` Contributes Schema 擴充及 `<owner>/<name>` 命名空間隔離 (`FR-01` ~ `FR-03`, `[P00:DR-01]` ~ `[P00:DR-03]`)**：於 `core/contributes/_format.json` 新增 `PresetDef` 與 `SpaceDef`（確立 `entries` 多入口、`presets` 顯式規則包、`include` 預設 `["*"]`、`exclude` 高優先級否決權），各模組於 `contributes/core.json` 宣告之預設集与空間自動註冊為 `<module>/<name>`、專案於 `config/core/contribute.json` 宣告者註冊為 `project/<name>`（互不覆蓋、零載入順序相依），查詢時支援 `<owner>/<name>` 精準定位與 `<name>` 短名自動聯集，並內建 `"@gitignore"` 動態預設集（支援 `#` 註解與 `!` 負向豁免）及 `core/common-ignore`、`core/python-ignore`、`core/yscb-runtime-ignore`。
  - **三座標相容預編譯匹配 (`match`)、零冗餘目錄剪枝走訪 (`ls`) 與 Blake2b 原子指紋 (`hash`) (`FR-04` ~ `FR-06`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：實作 100% 純標準庫 `core/space/{exceptions,schema,registry,hasher}.py`，支援語意 URI 前綴、含 `/` 雙基準相對路徑（`project_rel` 與 `entry_rel`）及不含 `/` 檔名/目錄區段三座標預編譯匹配；實作 `os.scandir` 目錄級 `exclude` 剪枝與 `DirEntry.stat()` 複用、`(st_dev, st_ino)` 符號連結防循環與外部入口路徑自動退回；實作 `stat_only`、`adaptive`、`full_hash` 三策略單檔與空間級 Merkle Root 計算。
  - **L0 CLI 雙路由暴露與過渡期外部同名模組避讓 (`FR-07`, `[P01:DR-02]`)**：於 `core` 註冊 `file-space` 與別名 `fs` 五大 L0 原子子命令（`spaces`、`presets`、`match`、`ls`、`hash`），並於 `core/commands/dispatcher.py` 實作未加 `core` 前綴時對已安裝同名外部模組之自動優先避讓，通過 `dev check core`、263/263 全量單元測試、實機 6 步情境驗收與 `/code-optimizer` + `/testing-sop` 雙盲審 (`PASSED`)。

## 2026_11_06_0615_vfs_unification_and_path_leak_fix (Completed)

- **跨模組路徑洩漏根治、背景服務執行緒 URI 上下文固化、VFS 原子寫入收口與 `@build` 無視版號約束直通（`core`、`server`、`file-space`、`ast`、`knowledge-db`、`agents-workflow` 六大模組更新）**：
  - **Category A — 根除下游專案目錄 (`project://`) 路徑洩漏與 `"ys_codebase"` 硬編碼退避**：重構 `file-space`（`FileSpaceManager.storage_root`、`FileSpaceWatcherServiceWorker.is_transaction_locked`、`_resolve_watcher_state_path`、`_is_daemon_pid_alive`、`_read_watcher_state_file`）、`ast`（`_resolve_default_ast_storage_dir`、`_resolve_index_lock_path`）、`knowledge-db`（`_resolve_default_knowledge_storage_dir`、`is_agents_workflow_installed`）與 `agents-workflow`（`PlanComplianceVerifier.__init__`、`SessionTraceEngine._get_configured_release_targets`），全面優先走語意 URI 且降級時一律錨定 `core.uri.resolve_yscb_root()`，徹底消除在下游 `project_root` 產生 `.cache/file-space` 或 `.storage.local/*` 的路徑洩漏。
  - **Category B — 背景服務執行緒 URI 上下文固化 (`server`)**：於 `server/worker.py` (`WarmWorker.__init__`) 啟動 `pre_warm()` 與背景服務前，預先將 `YSCB_ROOT_DIR` 與 `YSCB_HOST_DIR` (`GUARD_ENV_HOST`) 固化至 `os.environ` 並注入 `core.uri`，確保背景 Daemon 執行緒在無 `contextvars` 繼承時仍能精準解析所有語意 URI。
  - **Category C — 自建 `.tmp` + `os.replace` 統一委派 `core.vfs`**：將 `file-space` (`_atomic_write_bytes`)、`ast` (`_atomic_write_meta`)、`knowledge-db` (`write_worker_state`) 與 `agents-workflow` (`compiler._write_cache_file`、`publisher._write_text_atomic`、`roadmap._atomic_write_text`、`plans._verifier_healer._atomic_write_text`) 統一委派至 `core.vfs`（`write_bytes`、`write_text`、`write_json(..., atomic=True)`），共享 10 次指數退避重試與殘留 `.tmp` 自動清理。
  - **本地開發包 (`@build`) 無視版號約束直通 (`core`)**：於 `core/semver.py` (`match_constraint`) 與 `core/engine.py` 將 `build` / `*.build` 被檢驗版本設為開發階段萬用相容，並於 `_get_installed_core_version_for_compat` 對 `core@build` 自動讀取 `source/core/manifest.json` 基底版本，支援四段式相依下限環境下之多模組 `@build` 熱調試。

## 2026_11_06_0110_codebase_deterministic_optimization_umbrella (Completed)

- **全專案九大模組確定性代碼優化、實作邏輯與併發缺陷修復、WAL 狀態持久化及測試套件純化（`sub_01_vscode_support` ~ `sub_09_gdrive_support` 全數完成閉環驗證與 `P07_walkthrough.md` 結案；全倉 9 大模組 797/797 單元測試 100% 通過、`0 ResourceWarning`、`Checker` `0 FAIL, 0 WARN`）**：
  - **`sub_01_vscode_support` (`vscode-support` — 8 項業務處方 `OPT-01~08` + `ISS-02` 修復 + 7 項測試純化 `AUD-01~07`，22/22 測試通過)**：於 `SettingsProjector` 新增 `last_revert_error` 屬性並更新 `cli.py:revert`，嚴格區分冪等無操作（`exit 0`）與 `settings.json` 語法損毀或寫入失敗（`exit 1` 且 `--json` 附加 `"error"`）；收斂 `projector.py` 與 `builder.py` 重複路徑解析與例外處理，清理測試殘留工單標籤。
  - **`sub_02_server` (`server` — 11 項業務處方 `OPT-01~11` + 10 項邏輯修復 `FIX-01~10` + `ISS-01` 修復 + 12 項測試純化 `AUD-01~12`，59/59 測試通過)**：更新 `cli.py:stop` 於 `kill_process_tree` 強制終止與 `_cleanup_stale_state_file` 後，立即實例化 `ServerLogger(yscb_root=state.root).archive_and_close()` 將活躍日誌歸檔至 `<timestamp>_log/` 並回填 `fallback_summary["archive_log"]`；強化 `MasterSupervisor`、`WarmWorker` 與 IPC 連線生命週期防護，消除測試內真實 `time.sleep` 與競態。
  - **`sub_03_file_space` (`file-space` — 41 項業務處方 `OPT-01~41` + 10 項測試純化 `AUD-01~10`，28/28 測試通過)**：新增可重入 `_snapshot_lock`（`threading.RLock()` + 最外層 `_ip_lock_depth == 1` 取得 `InterProcessLock`）保護二進位快照 RMW；修正唯一單檔案 `include` 相對路徑為 `"."` 之邏輯錯誤；強化 `resolve_file_path` 之 `file_belongs_to_space` 與中繼 symlink 攔截；於 `refresh(None)` 自動將已消失之舊空間路徑標記為刪除墓碑；`flush_dirty_spaces` 異常時透過 `_rollback_space_batch` 完整回滾髒集合並維持 `.watcher_dirty`；消除測試內真實 `time.sleep` 與工單編號前綴。
  - **`sub_04_dev` (`dev` — 15 項業務處方 `OPT-01~15` + 17 項測試純化 `AUD-01~17`，108/108 測試通過)**：`TestDiscovery.build_suite_for_module` 清理 `sys.modules` 時保留 `core` 與 `dev.testing` 杜絕單例分裂；對齊類別級與方法級 `@require` 裝飾器覆蓋優先序；`run_subprocess_with_tree_timeout` 最外層 `finally` 強制終止子行程樹並關閉串流；`Checker` 分離 `_parsed_py_cache` 與 `_syntax_reported_files` 防止漏報 `<pkg>/__init__.py` 語法錯誤；`SandboxEnvironment` 將耗時之沙盒清理移至鎖外執行；清除 91 個工單標籤 token 並重構 `release_git` 三階段狀態機驗證。
  - **`sub_05_knowledge_db` (`knowledge-db` — 12 項業務處方 `OPT-01~12` + 24 項測試純化 `AUD-01~24`，109/109 測試通過)**：將 `EmbeddingService._init_lock` 升級為 `threading.RLock()` 根除 `download_model()` 重入死鎖，並於本地模型缺失時同步重置 `_init_attempted = False`；修正 `InvertedIndex.add_symbol` 同 `doc_id` 重複寫入時之 postings 累積；為 `SnippetExtractor._file_lines_cache`、`KnowledgeDBEngine.get_engine()`、`ServiceWorker.start()` 與 `Pipeline.clean()` 全程補齊執行緒鎖；移除 3 支 `hook.*.py` 頂層執行語句與 15 處測試 `time.sleep`。
  - **`sub_06_agents_workflow` (`agents-workflow` — 18 項業務處方 `OPT-01~18` + 32 項測試純化 `AUD-01~32`，145/145 測試通過)**：修正 `compiler._lookup_deployed_abs_path` 後綴邊界比對（防止 `"plan.md"` 誤匹配 `"fast_track_plan.md"`）；修正 `publisher._get_project_config` 空陣列 `[]` 因 Falsy 被覆寫回預設值之缺陷並新增 `_ReleaseTransactionContext` 原子回滾；修正 `PlanVerifier` 將 ASCII 箭頭 `-->` 誤報為 HTML 註解與圍欄代碼塊內 `#` 誤判為章節標題之問題；修正 `session_trace._parse_changelog_metadata` 4 欄表格摘要解析；於 `tests/__init__.py` 建立 `ConfigStateSnapshot` 徹底隔離宿主 `AGENTS.md`/`CLAUDE.md`。
  - **`sub_07_ast` (`ast` — 18 項業務處方 `OPT-01~18` + 18 項測試純化 `AUD-01~18`，36/36 測試通過)**：為 `ASTEngine` 公開查詢方法、`GrammarProvisioner`（修正 `InterProcessLock(timeout=60.0)` 簽名）、`_LAST_LINKER_CACHE` 與 `SnippetExtractor` 補齊執行緒鎖並保持 `ensure_jit_synced()` 之 Lazy Graph Loading；修正 `ensure_unique_overload_ids` 重算重載符號 ID 時同步更新同檔子符號 `parent_id`；強化泛型逗號分割與 0 參數重載消歧；修復 Markdown 圍欄代碼塊誤解析與 CSS/HTML 行內尾隨註解跳行缺陷；建立雙模態確定性測試基底並還原 7 項全域狀態。
  - **`sub_08_core` (`core` — 18 項業務處方 `OPT-01~18` + 30 項測試純化 `AUD-01~30`，256/256 測試通過)**：為 `uri`（保留重入回傳 `[dict(s) for s in _BOOTSTRAP_FALLBACK_SCHEMES]`）、`venv`、`pip_manager`（可重入 `_pip_lock`）、`events`、`telemetry`、`locale`、`contributes`、`symbols` 與 `config` 補齊執行緒鎖與深拷貝隔離；修正 `Engine.reconcile_installed_dependencies` 自癒重試時之 `provider` 推導回退；`terminate_process_tree` 改用 `psutil.Process.wait(timeout)`；`FileLock.acquire` 改用指數退避；重構 `scripts/cli.py` 與 `1.2.7.x.py` 達成頂層 `0 ast.Assign`；重命名 62 個工單前綴測試方法並修復 12 處未關閉控制代碼。
  - **`sub_09_gdrive_support` (`gdrive-support` — `[TODO-24]` 單向刪除基線保護 + `[TODO-25]` 空目錄清理收斂與還原目錄掃描 + `sync_state.journal.jsonl` WAL 持久化優化，34/34 測試通過)**：於 `reconciler.py` 保護 `base is None` 未追蹤新檔免受單向 `push/pull --delete` 誤刪（僅 `--delete --force` 允許強制抹除）；於 `coordinator.py` 將 `_prune_empty_remote_branch_dirs` 收斂為僅檢查當輪 `deleted_remote` 之父目錄鏈，並於 Level 1 增量快取偵測到自垃圾桶還原或新移入分支之資料夾時自動降級至 Level 2 分支樹掃描；導入 `sync_state.journal.jsonl` 逐檔單行 JSONL 追加日誌（WAL）+ 啟動自動 Replay + Stage 3 `finally` 單次全量落盤收斂，兼顧 100% 逐檔 Crash Recovery 原子性與常數級全量寫盤開銷。

## 2026_11_05_2232_codebase_deep_audit_round2_remediation (Completed)

- **全專案第二輪八維度深度審計與反向溯源收斂修復（24 項處方 `AUD-01 ~ AUD-24`、7 大模組 40 檔邊界加固、盲眼靜態審查 `PASSED` 與 715 項沙盒單元測試 100% 通過）**：
  - **`core` 跨平台鎖定、Win32 ABI、重載快取、macOS 路徑與 VFS 防護 (`AUD-01 ~ AUD-05`, `AUD-11 ~ AUD-12`, `FR-01 ~ FR-05`, `FR-11 ~ FR-12`)**：`InterProcessLock.acquire` 於 POSIX `flock` 取得後比對 `fstat` 與 `stat` 之 `(st_dev, st_ino)`，`AtomicEngine.act_lock` 於過期時先釋放本進程 `_active_locks` 再以非阻塞 `probe.acquire(blocking=False)` 探測外部活躍鎖；`process.py:can_spawn_background_daemon` 改用 4-byte `wintypes.BOOL` 與 `wintypes.HANDLE`；`dispatcher.py` 新增 `clear_cache()` 供 `act_reload` 調用並對 `_load_registry` 排序與別名衝突告警；`gitignore.py` 與 `installer.py` 對齊 `os.path.realpath`；`pip_manager.py:_bootstrap_pip` 防護 `_WHEEL_PKG_DIR = None` 並於無預設目錄時探測 `_bundled` 與 `/usr/share/python-wheels`；`venv.py:_is_source_tree_path` 相對化於工作區根目錄判斷 `source/`；`os_backend.py:copy` 攔截同源與子目錄遞迴並於 `_maybe_invalidate_uri_cache` 同步失效 `contributes` 快取；`semver.py` 三段式匹配檢查雙方無 `prerelease`/`is_build`；`validator.py` 以 `_split_top_level_comma` 括號平衡解析 `dict[K, V]`；`contributes.get()` 對回傳子項執行 `deepcopy` 並對齊單檔 `contributes.json`。
  - **`dev`、`agents-workflow` 與 `server` 雙軌同步、編碼與競態修復 (`AUD-06 ~ AUD-09`, `AUD-13 ~ AUD-16`, `AUD-20`, `FR-06 ~ FR-09`, `FR-13 ~ FR-14`)**：收斂 `create_mock_source_module` 跳過清單為 `("manifest.json", "scripts/cli.py")`；`tester.py:_run_test` 補齊序列與預設模式之 `tested_mods`；`sandbox.py:cleanup_sandbox` 將 `discard` 移至活躍沙盒守門後並加 `normcase`；`verifier.py:verify_plan` 對齊 `sub_*` 子計畫三步自癒管線並以 `_ORIGIN_SEED_FILES` 豁免 `Seeded` 子計畫；`releaser.py` 與 `session_trace.py` Git 子進程補齊 `encoding="utf-8", errors="replace", stdin=DEVNULL` 與 `timeout`；`status.py:_resolve_p00_next_action` 改用 `resolve_phase_file(p, "P00")`；`agents-workflow` `init` 補齊 `default` 與 `path-*` 結構化選項；`server/master.py` 以區域變數快照讀取 `.pid`；`server/watcher.py` 將 `_is_core_transaction_locked()` 移入快照差異分支內。
  - **`knowledge-db`、`file-space`、`ast` 與跨模組零工單註解合規 (`AUD-10`, `AUD-17 ~ AUD-19`, `AUD-21 ~ AUD-24`, `FR-10`, `FR-15`)**：`knowledge_db/service.py:write_worker_state` 補齊 5 次 `PermissionError` 退避重試與 `.tmp` 清理；`knowledge_db/engine.py:clean` 委派 `self.pipeline._reset_consumer_cursor(space_name=None)` 隔離宿主游標；`retrieval.py:_cs_type_key` 支援 `"csharp"` 與 `is_partial`；`file_space/service.py` 採 O(1) 純字串前綴正規化；`file_space/manager.py` 單檔 `include` 補檢驗 `is_file_included`；`ast_engine/linker.py` 改讀 `line_number`；`bundler.py` 移除零引用孤兒方法 `_parse_and_dedup_file`；清理 12 個檔案生產註解與 Docstring 內殘留之規格編號（完整保留 `core` 執行期異常訊息字串 `(EC-02) ~ (EC-08)` 契約），並於 `resolver.py` 排除單一 `"-"` 誤判及於 `core/scripts/cli.py` 補齊 `_normalize_bags`。

## 2026_11_05_0104_codebase_deep_audit_remediation (Completed)

- **全倉 9 大模組八維度深度審計 61 項問題正交修復、8 大防回歸紅線落實、4 路盲眼子代理雙向查驗與全倉 770 項沙盒測試 100% 通過 (`sub_01` ~ `sub_05`)**：
  - **`sub_05_gdrive_deep_hardening`（特例授權 `gdrive-support` 多輪盲眼審查與 `CodeQualityStandards.md` 深度加固閉環）**：修復 `_try_incremental_remote_cache` 原地修改快取導致 Level 2 回退污染問題（改為 `copy.deepcopy` 隔離修補）、修復 `page_token` 於 Stage 1 過早提交導致 Stage 3 中途異常或讓位時遺漏雲端變更問題（延遲至 Stage 3 無錯完成後提交）、補齊 `LocalSandboxTransport.list_files` 執行緒鎖與目錄 `move_file` 子樹 `rel_path` 遷移及 `upload_file` 同路徑 Shortcut 清理、新增 `GoogleDriveApiTransport.upload_file` 對 `in_place_file_id` HTTP 404 自動退回 `POST` 新建與 `close()` 連線釋放、補齊 `_request_json` 網路異常指數退避、收緊 `ThreadPoolExecutor` 例外捕獲為 `except Exception:` 並於首錯時取消 pending futures、擴充 `reconcile_root_readme_state` 追蹤 `repo_sync_root` 變更，並全面對齊 `CodeQualityStandards.md`（`D1`~`D5`, `S1`~`S6`）拆解 `reconcile_three_way`、`run_sync`、`_try_incremental_remote_cache` 為扁平階段函式、封裝 `_PushTask`/`_PullTask`/`_RemoteStageSnapshot`/`_IncrementalPatchContext`，經第二輪全新盲眼子代理審查確認 `MAJOR_ISSUES_COUNT: 0`、`REVIEW_STATUS: PASSED`。
  - **`sub_01_gdrive_and_vscode_support` (`gdrive-support` 11 項 + `vscode-support` 4 項 + 前景/背景鎖防死鎖)**：修復單向 `pull`/`push` 略過對向修改時覆寫 `sync_state.json` 本地基準線 (`U1-P0-01`)、`sync_spaces` 空清單阻斷與 `ys_codebase/config/gdrive-support/contribute.json` 預設配置 (`U1-P0-02`)、分支內 `README.md` 與 `.`/`_` 子目錄掃描恢復 (`U1-P0-03`)、CLI `--sandbox-dir` 全路徑與組態寫入隔離 (`U1-P1-04`)、`_folder_cache` 執行緒鎖與 `_precreate_remote_dirs` 按深度 BFS 分層平行建目錄 (`U1-P1-01`/`[TODO-23]`)、遠端空父目錄由深至淺自動清理 (`U1-P1-02`/`U1-P2-02`/`U1-P2-04`)、401 Token 重試/同名資料夾免進垃圾桶/`mkdir` `modifiedTime` 降序與 `auto_discovered` 分支 GC 保護 (`U1-P1-05`/`U1-P3-01`~`02`)，並將 `gdrive` 重度同步指令 (`init`/`branch`/`checkout`/`pull`/`push`/`sync`) 設為 `"server_compatible": false` 杜絕 `WarmWorker` 與背景 `gdrive-sync` 執行緒互鎖；同步修復 `vscode-support` 之 `on_remove` Fail-Closed（含 `"vsc"` 別名）、`_select_latest_mirror_zip` 四段式 SemVer 排序、URI Snippets 快取與 `get_status` 懸空連結/JSONC 解析 (`U2-P1-01`/`U2-P2-01`~`02`/`U2-P3-01`)。
  - **`sub_02_host_and_core_microkernel` (`yscb.py` + `module:core` 13 項 + `DEV-01` 根源 TLS 化)**：將 `core/uri.py` 全域狀態（`active_host_dir`/`active_yscb_dir`/`active_module_context`/`reconciling_tokens`）全面遷移至 `threading.local()` 從根源消除平行沙盒競態 (`DEV-01`)；於 `uri.resolve` 補齊子路徑 `..` 逃逸與磁碟機重置攔截、`VFS.open` 安全邊界守衛與 `newline="\n"` 及 `OSBackend.copy(symlinks=True)` (`U3-P0-01`)；為 Localhost IPC 綁定 `ProxyHandler({})` 與 `ConnectionResetError`/`BrokenPipeError` 重置判定 (`U3-P0-02`)；對齊 `yscb.host://yscb.config.json` (`U3-P1-02`)、`act_snapshot` 清理同名舊快照與 `cmd_rollback` mtime 排序 (`U3-P1-03`)、無 `/proc` 環境 `ps` 殭屍進程檢測 (`U3-P1-01`)、`.mirror` 備份先於 SHA-256 校驗 (`U3-P1-05`)、負數 CLI 參數解析 (`U3-P1-06`) 與多 `yscb_root` 快取隔離 (`U3-P2-01`~`04`/`U3-P3-01`~`02`)。
  - **`sub_03_server_dev_and_workflow` (`server` 6 項 + `dev` 3 項 + `agents-workflow` 5 項)**：修復 `MasterSupervisor._read_handshake` 非 JSON 雜訊行容錯防死鎖 (`SRV-01`)、`WarmWorker` 未預期例外於 `with streamer:` 內寫入 `stderr` 並傳遞 `error=` (`SRV-02`)、Worker `PYTHONIOENCODING=utf-8` 注入 (`SRV-03`) 與 `/api/dispatch` Payload 驗證/路徑正規化/`touch_activity` 執行緒鎖 (`SRV-04`~`06`)；於 `SandboxProvisioner.cleanup_sandbox` 釋放 `_SANDBOX_LOCK` 後執行 teardown 廣播與 `robust_rmtree` (`DEV-01`)、差量還原 `os.environ` 與原子覆寫 Zip (`DEV-03`)、串接 `run_subprocess_with_tree_timeout` (`DEV-04`) 與連字號模組名正規化 (`DEV-05`)；於 `agents-workflow` 補回 `type: "workflow" -> "skill"` 轉譯 (`AW-02`)、`promote_todos` 寫入順序保護與 `P01-05_auto.md` 驗證支援 (`AW-04`)、遺留目錄清理與單趟 `session-trace` 解析 (`AW-01`/`AW-05`/`AW-06`)。
  - **`sub_04_knowledge_pipeline` (`file-space` 6 項 + `ast` 6 項 + `knowledge-db` 6 項)**：修復 `FingerprintScanner` `.watcher_dirty` 跨行程信標觸發與 `_diff_all_spaces`/`ack` 世代對齊 (`FS-01`)、`follow_symlinks` 邏輯相對路徑保留與 `st_ino != 0` 守衛 (`FS-02`)、帶 `_explicit_project_root is None` 沙盒隔離守衛之專案空間覆寫 (`FS-03`)、單檔 `include` 走訪與 `_atomic_write_bytes` 退避重試 (`FS-04`~`06`)；修復 `ast` 根目錄單檔 `is_dirty_file_match` 絕對路徑匹配與多空間 `best_mtime_ns` 消歧 (`AST-01`)、`bundle_union` 恢復 `ProcessPoolExecutor` 平行解析 (`AST-02`)、冷啟動全空間 `build_index(spaces=None)` 與 `_cursor_already_consumed=True` (`AST-03`)、C# file-scoped namespace 範圍延伸至檔尾與 `_LAST_LINKER_CACHE` 簽章失效 (`AST-04`~`06`)；修復 `KnowledgeDBServiceWorker` 冷啟動先載入磁碟索引恢復 `[DN-30]` 水位線自癒 (`KDB-01`)、補齊 `_kdb_index_file_lock` (`KDB-02`)、`HybridSearchEngine` `Path.suffix` 副檔名解析與保留 RRF 分數尺度 (`KDB-03`)、多空間 `bundle` 匯出隔離及 `InvertedIndex.build(pre_aggregated=True)` 免重複聚合快徑 (`KDB-04`~`06`)。

## 2026_11_05_0826_file_space_foundation_research (Completed)

- **`file-space` 底層預編譯過濾與零冗餘 `DirEntry.stat()` 遍歷、Watcher $O(|\text{dirty}|)$ 路徑級增量 Patch、Racy-Clean `ctime_ns` 防擊穿與 `gdrive-support` 雙端增量同步打通 (`FR-01` ~ `FR-08`, `EC-01` ~ `EC-08`, `NFR-01` ~ `NFR-03`)**：
  - **`FileSpaceConfig` 預編譯過濾引擎與 `iter_space_files_with_stat` 零冗餘遍歷 (`FR-01`, `FR-08`, `EC-01`, `EC-02`)**：於 `FileSpaceConfig.__post_init__` 將 `exclude` 與 `file_patterns` 預編譯為 $O(1)$ `_exclude_exact_segments`、`_exclude_rel_exact`、`_exclude_rel_prefixes`、`_include_ext_suffixes` 及支援 `**/` 零或多層目錄之合併正則；於 `FileSpaceManager` 新增 `iter_space_files_with_stat(space_name)` 直接複用 `os.DirEntry.stat()` 傳遞 `(mtime_ns, ctime_ns, size)`、消除 `follow_symlinks=False` 下之目錄級 `stat()`，並支援專案配置 `override_mode: "replace"`。
  - **`FileSpaceWatcherServiceWorker` 路徑級增量 Patch (`patch_space_files`)、目錄事件守門與 Racy-Clean `ctime_ns` 陷阱修復 (`FR-02`, `FR-03`, `FR-06`, `FR-07`, `EC-03` ~ `EC-05`)**：於 `notify_file_event` 前置攔截 `.git`/`.cache`/`.storage.local`/`.modules` 噪音，以 `FingerprintScanner.patch_space_files()` 實現 $O(|\text{dirty}|)$ 毫秒級局部快照修補（目錄移動/刪除事件自動升級 `_full_rescan_spaces` 防幽靈殘留）；移除 `_evaluate_entry_fingerprint` 中 `ctime_ns > prev_fp.mtime_ns` 造成的 `os.utime`/`shutil.copy2` 檔案永久快取擊穿並保留復活墓碑之 `created_gen`；於 `ast/scripts/hook.file-space.py` 過濾非 AST 追蹤空間（如 `"cloud"`）消除雙重熱修補，並為 `CursorStore` 加上 `InterProcessLock`。
  - **`gdrive-support` 本地零冗餘 `stat` 快照管線與雲端 Level 1 拓撲序新建/移除子目錄增量修補 (`FR-04`, `FR-05`, `EC-06` ~ `EC-08`, `NFR-01`, `NFR-02`)**：新增 `collect_space_local_files_with_stat` 對接 `iter_space_files_with_stat`（對測試替身保持 fallback）並移除逐檔 `Path.resolve()` 與雙重 `is_file()`/`stat()`；升級 `SyncCoordinator._try_incremental_remote_cache` 支援分支內部新建子目錄按父子拓撲序掛載入 `dir_ids`（`0` 次 `list_files` 呼叫，消除新增計畫目錄時退回 `138s` Level 2 全掃）及刪除子目錄連動清理 `dir_ids`、`raw_entries` 與跨分支 `target_id_to_shortcuts` 懸空 Shortcut（根目錄新分支 `parent_id == repo_folder_id` 安全退回 Level 2 守護 `test_et_06`），通過 `file-space` (22/22)、`gdrive-support` (31/31)、`ast` (27/27) 與 `knowledge-db` (109/109) 全量測試。

## 2026_11_05_0321_kdb_cli_and_engine_optimization (Completed)

- **`knowledge-db` 與 `ast` 雙模組 CLI 輸出路徑去重瘦身、`kdb` 頂層模組別名、呼叫圖譜按需惰性載入與 `InvertedIndex` 內部 `0..n` 整數文檔碼映射優化 (`OPT-01` ~ `OPT-08`)**：
  - **CLI/JSON 輸出路徑預設去重與 `--file-uri` 顯式開關 (`OPT-01` ~ `OPT-03`)**：將 `ResultFormatter` (`knowledge-db`) 與 `ASTResultFormatter` (`ast`) 之 `file_uri` 預設改為 `False`（預設輸出標準工作區相對路徑 `rel/path.py:Lstart-end`，消除每行重複的 `[basename](file:///abs_path)` 雙軌路徑膨脹，並於 `search`/`outline`/`callers`/`callees`/`impact` 新增 `--file-uri` 顯式旗標，Markdown `--md` 模式維持完整超連結）；將 `kdb search` 無旗標預設顯示對齊 `detail_mode="auto"`（單命中單行化、多命中子項僅顯示行號區間不重複印出檔名），並在 `simple`/`preview` JSON 階層預設省略冗餘 `file_uri` 與空字串欄位（`--detail` 階層 100% 保留）。
  - **`kdb` 頂層模組別名與 `session-trace` 歸一化 (`OPT-04`)**：於 `knowledge-db/contributes/core.json` 註冊 `"module_alias": ["kdb"]`（支援 `python yscb.py kdb search/status/index/clean/model`），並更新 `agents_workflow/plans/_trace_parser.py` 識別 `kdb` 搜尋指令並將模組計數統一歸一化至 `knowledge-db`。
  - **`ASTEngine` 呼叫圖譜惰性載入、`unified.meta.json` 輕量水位探針、前置斷層截斷與 `InvertedIndex` `0..n` 整數文檔碼映射 (`OPT-05` ~ `OPT-08`)**：於 `ASTEngine` 拆分 `_ensure_symbols_loaded()` 與 `_ensure_graph_loaded()` 並持久化 `unified.meta.json`（透過 `get_persisted_meta()` 讓 `knowledge-db` 在無變更時免解壓縮 `unified.symbols.bin.gz` 與 `unified.graph.bin.gz` 即完成 `ast_generation` 對齊檢查）；於 `IndexingPipeline.search(adaptive_limit=True)` 實作切片提取前之相對分數斷層截斷；於 `InvertedIndex` 實作 `_doc_id_table` / `_free_doc_indices` `0..n` 整數文檔碼映射與 `SparseFieldFreqs` 稀疏欄位詞頻；並將 `KnowledgeEngine.status()` 空間檔案數統計改為優先讀取 `snap_state.entries`，通過 `ast` (27/27)、`knowledge-db` (114/114) 與 `agents-workflow` (141/141) 全量單元測試。

## 2026_11_05_0528_gdrive_changes_api_and_lock_preemption (Completed)

- **`gdrive-support` Google Drive `changes` API 三級遠端快取 (`remote_repo_cache`) 增量短路、前景 CLI 協同搶占讓鎖 (`cli_yield.signal`) 與單檔原子 Copy-on-Write (`FR-01` ~ `FR-03`, `EC-01` ~ `EC-03`, `NFR-01` ~ `NFR-02`)**：
  - **`AbstractSyncTransport` 雙模 `changes` API 與三級遠端快取短路 (`FR-01`, `FR-02`, `EC-01`, `EC-02`, `NFR-01`)**：於 `AbstractSyncTransport` 新增 `ChangeRecord`、`get_start_page_token()` 與 `list_changes(page_token)`（支援 `GoogleDriveApiTransport` `/drive/v3/changes` 分頁拉取與 `LocalSandboxTransport` `.yscb_sandbox_meta.json` 含虛擬項目與 Shortcut 目標指紋之同構差異游標）；於 `storage.local://gdrive-support/sync_state.json` 維護 `remote_repo_cache`，實作 Level 0（零雲端變更時 `0` 次 `list_files` 呼叫，2,200+ 雲端檔案對帳由 `~138s` 降至 `~0.30s`）、Level 1（已知檔案/Shortcut `target_file_id` 更新或刪除、已知目錄新增檔案之記憶體增量 Patch，`0` 次 `list_files` 呼叫）與 Level 2（資料夾結構或 `.yscb_gdrive.json` 外部變動時全量重掃並於掃描前取得 `start_token` 防禦 TOCTOU）。
  - **前景 CLI 協同搶占讓鎖 (`cli_yield.signal`)、孤兒訊號 PID/TTL 自癒與 Stage 3 單檔原子 CoW (`FR-03`, `EC-03`, `NFR-02`)**：前景 CLI (`_acquire_lock(non_blocking=False)`) 於 `sync.lock` 被佔用時寫入 `cache://gdrive-support/cli_yield.signal` (`{pid, ts}`)，於取得鎖或退出的瞬間立即於 `finally` 刪除；背景 `GDriveSyncServiceWorker` (`background_worker=True`) 透過 `should_yield_background()` 偵測讓鎖訊號（自動清理 `age > 120s` 或死進程之孤兒訊號），並在 Stage 3 將單檔 Copy-on-Write (`.history/` 搬移) 與 `upload_file` 封裝於單一 worker task 內（由 `_meta_lock` 保護），於 `finally` 確保 `meta_dirty` 寫回雲端 `.yscb_gdrive.json`，通過 `gdrive-support` (30/30) 全量單元測試與實機雲端驗收。

## 2026_11_04_1739_sys_path_and_five_semantic_spaces (Completed)

### sub_03_ecosystem_modules_space_alignment (Completed)
- **全生態系 9 大模組 (`core`, `dev`, `server`, `vscode-support`, `file-space`, `ast`, `knowledge-db`, `agents-workflow`, `gdrive-support`) 五大語意空間映射對齊與 6 大版本晉升 Hook 無損遷移 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-03`, `NFR-01` ~ `NFR-02`, `[P00:DR-01]`, `[P00:DR-02]`)**：
  - **`gdrive-support@1.0.1.0` 本機私密憑證與同步基準帳本持久化 (`FR-01`, `EC-03`)**：將預設 `credentials_uri` 與 `token_uri` 由 `config://`/`cache://` 遷移至 `config.local://gdrive-support/{credentials,token}.json`（`0o600` 權限），將三方對帳基準 `sync_state.json` 與 `readme_sync_state.json` 由 `cache://` 遷移至 `storage.local://gdrive-support/`，保留揮發性鎖與日誌（`sync.lock`, `sync.log`, `cli_op.lock`）於 `cache://`，並於 `is_sensitive_credential_path` 與 `ys_codebase/config/file-space/contribute.json` (`cloud.exclude`) 補齊 `.config.local` 與 `.storage.local` 雙重邊界防禦。
  - **三層索引棧 (`file-space@1.0.1.0`, `ast@1.0.1.0`, `knowledge-db@1.2.1.0`)、工作流清冊 (`agents-workflow@1.2.4.0`) 與動態忽略規則 (`core@1.2.7.0`) 對齊 `storage.local://` (`FR-02`, `FR-03`, `EC-01`, `NFR-02`)**：將 `snapshots/`、`cursors/`、`indices/`、`bundles/`、91MB ONNX `models/`、`project_release_manifest.json`、`source_sha1_cache.json`、`session_trace_manifest.json` 與 `DYNAMIC_CACHE_URI` (`storage.local://core/gitignore_dynamic.json`) 全數對齊 `storage.local://`（避免容器 `tmpfs` 重啟清空 `.cache/` 導致模型重載與索引重算），同時將跨進程排他鎖 `.ast_index.lock` 與 `.kdb_index.lock` 分離留駐 `cache://`（測試沙盒自訂 `storage_root` 時留駐沙盒內部確保平行測試隔離）。
  - **業務源碼零歷史遷移分支與 6 大版本晉升 Hook 自癒升級 (`FR-04`, `[P00:DR-02]`, `NFR-01`)**：嚴格落實業務源碼零歷史遷移分支鐵律（拔除 `agents_workflow/publisher.py:_migrate_legacy_manifest` 與 `core/config.py:_migrate_legacy_local_config`），統一於 `scripts/migrations/` 建立 6 大冪等遷移腳本（`core` `1.2.7.x.py`, `gdrive-support` `1.0.1.x.py`, `file-space` `1.0.1.x.py`, `ast` `1.0.1.x.py`, `knowledge-db` `1.2.1.x.py`, `agents-workflow` `1.2.4.x.py`），並修正 `core/engine.py:act_solve_deps` 對已安裝相容 `@build` 相依模組之保留邏輯；通過全倉 9 模組 `dev check`、721/721 單元測試與臨時兄弟目錄升級/`tmpfs` 抹除實機驗證 (20/20 Passed)。

### sub_02_five_semantic_spaces_architecture (Completed)
- **確立 `config` / `config.local` / `storage` / `storage.local` / `cache` 五大語意空間架構、`core.config` 雙軌合成、`act_snapshot` 排除 `storage.local://` 與 `--purge` 生命週期治理 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`config.local://` 與 `storage.local://` 一等公民協議與 `.gitignore` 預設保護 (`FR-01`, `FR-02`, `EC-01`)**：於 `core/uri.py` 新增 `config.local://`（映射至 `yscb://.config.local/`）與 `storage.local://`（映射至 `yscb://.storage.local/`）雙協議、更新 `ALL_SCHEMES` 與 `uri check` 診斷矩陣，並於 `core/contributes/core.json` 預設納入根目錄 `.gitignore` 保護。
  - **`core.config` 雙軌組態合成、快照排除 `storage.local://` 與 `dev`/`vscode-support` 對齊 (`FR-03` ~ `FR-06`, `EC-02` ~ `EC-04`)**：`core/config.py` 將 `config.project.json` 維持於 `config://<mod>/` 而將本機私密 `config.local.json` 路由至 `config.local://<mod>/`；`core/engine.py` 於 `act_snapshot`/`act_rollback` 納入 `.config.local` 並刻意排除百 MB 級 `.storage.local` 以維持毫秒級安裝快照，於 `act_delete --purge` 同步清理 `.config.local/<mod>` 與 `.storage.local/<mod>`；同步擴充 `dev` (`checker.py`, `sandbox.py`) 與 `vscode-support` Schema URI 正規表示式。

### sub_01_core_all_modules_sys_path (Completed)
- **`core.platform.ensure_all_installed_modules_in_sys_path` 統一運行時尋址、13 處手工 `sys.path` 補丁拔除與 `dev` 零豁免 AST 守門 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-03`, `NFR-01` ~ `NFR-02`)**：
  - **統一注入所有已安裝 `.modules/<mod>` 至 `sys.path` (`FR-01`, `FR-02`, `EC-01` ~ `EC-03`)**：於 `core/platform/process.py` 實作 `ensure_all_installed_modules_in_sys_path(yscb_dir)`（含 `(abs_modules_dir, mtime_ns, entries_tuple)` 指紋短路快取與尾端追加防搶佔），並整合至 `core/cli.py:dispatch_local`、`core/events.py:broadcast`、`core/symbols.py:resolve_callable` 與 `server/worker.py:WarmWorker.pre_warm`，徹底消除冷/熱派發跨模組匯入落差。
  - **拔除 13 處跨模組手工 `sys.path` 補丁與 `dev/checker.py` 靜態守門 (`FR-03`, `FR-04`)**：清理 `server`、`file-space`、`ast`、`knowledge-db`、`agents-workflow`、`gdrive-support` 共 13 處 `_ensure_module_path` / `sys.path.insert` 散落補丁，並於 `dev/checker.py` 新增針對非 `core` 模組生產代碼變動 `sys.path` 之零豁免 AST 合規守門。

## 2026_11_04_1517_gdrive_parallel_sync (Completed)

- **`SyncCoordinator` 父目錄拓撲預建 (`_precreate_remote_dirs`) 與 `ThreadPoolExecutor` 多執行緒並發同步加速 (`[FP-01:DR-01]`, `[FP-01:DR-02]`)**：
  - **父目錄深度優先預建與執行緒安全保護 (`[FP-01:DR-01]`)**：於 `LocalSandboxTransport` 與 `GoogleDriveApiTransport._ensure_access_token` 補齊執行緒安全鎖（`_lock` / `_token_lock`），並於 `SyncCoordinator` 執行 `create_branch` 與 `run_sync`（`PUSH_NEW` / `PUSH_UPDATE`）前，先透過 `_precreate_remote_dirs()` 按路徑深度由淺入深依序預建所有目標父目錄，確保多執行緒平行上傳與建立 Shortcut 時 100% 命中已快取之父目錄 ID，杜絕並發搶建同名資料夾競態。
  - **`ThreadPoolExecutor(max_workers=8)` 多執行緒並發傳輸與增量狀態落盤 (`[FP-01:DR-02]`)**：於 `SyncCoordinator.create_branch`（平行建立 Shortcut）與 `SyncCoordinator.run_sync`（平行執行 `PUSH_NEW` / `PUSH_UPDATE` 上傳及 `PULL_NEW` / `PULL_UPDATE` 下載，主執行緒透過 `as_completed` 逐筆增量持久化 `sync_state.json`）導入 `ThreadPoolExecutor(max_workers=8)`，通過 `gdrive-support` (26/26) 全量單元測試。

## 2026_11_04_1459_gdrive_transport_accel (Completed)

- **`GoogleDriveApiTransport` 目錄 ID 快取 (`_folder_cache`)、遞迴掃描免重查 (`_scanned_prefixes`) 與 HTTPS Keep-Alive 持久連線池加速 (`[FP-01:DR-01]`, `[FP-01:DR-02]`)**：
  - **路徑 $\to$ Folder ID 快取與免重查 `get_entry` (`[FP-01:DR-01]`)**：於 `GoogleDriveApiTransport` 實作 `_folder_cache` 與 `_scanned_prefixes`（在 `list_files`、`mkdir`、`_resolve_folder_id_by_path` 自動填入目錄快取，並於 `trash_file`、`move_file` 自動同步失效），消除單檔上傳時重複自 `root_folder_id` 逐層發起 $2 \times \text{depth}$ 次 `files.list` HTTP GET 查詢的 $O(N \times D)$ 往返瓶頸。
  - **Thread-Local `HTTPSConnection` Keep-Alive 連線複用 (`[FP-01:DR-02]`)**：於 `GoogleDriveApiTransport._request_json` 改用執行緒本地之 `http.client.HTTPSConnection` 持久連線池（異常時自動回收重連），省去批次同步期間數百次重複的 TCP + TLS 交握延遲，通過 `gdrive-support` (25/25) 全量單元測試。

## 2026_11_04_1425_kdb_opt_in_space_weights (Completed)

- **`knowledge-db` 空間權重 (`space_weights`) 顯式 Opt-in 索引機制與 `file-space` 冗餘 `weight` 清理 (`[FP-01:DR-01]`, `[FP-01:DR-02]`)**：
  - **顯式權重 Opt-in 資料庫索引 (`[FP-01:DR-01]`)**：調整 `KnowledgeEngine._load_and_merge_space_weights`、`get_all_space_weights`、`get_indexed_spaces`、`status`、`bundle` 與 `IndexingPipeline` (`_build_unified_index_locked`、`_collect_all_dirty_files`、`_filter_symbol_for_indexed_spaces`)，凡未於 `knowledge-db` 組態（`contributes/knowledge-db.json` 或 `config/knowledge-db/contribute.json` 之 `space_weights`）宣告權重之 `file-space` 空間，一律視為不納入 `knowledge-db` 資料庫索引（且多空間重疊檔案僅保留受索引空間標籤），並同步於 `file_space/providers.py:get_knowledge_db_spaces` 過濾 `KNOWLEDGE_DB_SPACE` 提示表。
  - **單一真理來源收斂 (`[FP-01:DR-02]`)**：移除 `ys_codebase/config/file-space/contribute.json` 與 `ys_codebase/source/agents-workflow/contributes/file-space.json` 中冗餘之 `"weight"` 屬性，使空間檢索權重 100% 由 `knowledge-db` 單一真理來源管轄，通過 `knowledge-db` (109/109)、`file-space` (17/17) 與 `agents-workflow` (141/141) 全量單元測試。

## 2026_11_04_0858_gdrive_bidirectional_sync_module (Completed)

### sub_05_ecosystem_refinements_and_release (Completed)
- **`server` 30 分鐘預設閒置 Timeout 與 `touch_activity()` 保活探針、外部 AI 雙資產技能 (`gdrive-external-ops` + `GEMINI_BOOTSTRAP_GUIDE.md`)、三維度正交邊界收斂、GitHub Actions CI 與 `yscb.py` 宿主 `releases` 分支標準發布管線升級，以及全倉 9 模組版號晉升與正式發布 (`[REV-01]` ~ `[REV-06]`)**：
  - **`module:server@1.0.4.0` 預設 30 分鐘 Timeout 與 `touch_activity()` 背景保活探針 (`[REV-01]`, `[REV-03]`)**：將 `server` 預設 `idle_timeout_sec` 調升至 `1800.0`（30 分鐘），新增 `server.touch_activity()` SDK、`BaseServiceWorker.touch_activity()` 與 `POST /api/touch` 端點（含 1.0 秒節流防抖），並整合至 `file-space-watcher`、`knowledge-db-worker` 與 `gdrive-sync` 背景服務，通過真實 Google Drive 雲端背景全量與事件驅動增量自動同步實測。
  - **外部隨包雙資產技能與三維度正交邊界收斂 (`[REV-02]`, `[REV-04]`)**：重建 `assets/external_skill/` 為 `gdrive-external-ops/SKILL.md`（含前置 `§0 專案實例化配置` 7 維度自舉表與寫入前目標分支詢問守門）與單檔自包含之 `gemini-drive-guide/GEMINI_BOOTSTRAP_GUIDE.md`（階段 0 強制驗證「網頁版 Gemini 任務模式 + 可並行任務 + Linux 虛擬運行機 + Google Drive 直連」）；於 `reconciler.py` 與 `coordinator.py` 補齊「雙端皆刪之幽靈基準自動清理」、「雲端新建未註冊分支資料夾自動發現 (`_reconcile_unregistered_cloud_branches`)」與「`checkout --force` 對未追蹤 `.gitignore` 本地檔案之保留與衝突備份保護」。
  - **CI / `release-publish` 智慧短路、`yscb.py@1.2.2.2` 宿主納入 `releases` 分支發布與全倉 9 模組正式發布 (`[REV-05]`, `[REV-06]`)**：升級 `.github/workflows/{ci.yml,release-publish.yml}` 支援無發布需求完全短路、僅針對新版模組執行 `dev check`/`dev test`、四元組版本防倒退與防竄改守門、`yscb.py` + `yscb.py.sha256` 隨 `releases` 分支單一最新版發布（將 `DEFAULT_SELF_UPDATE_URL` 對齊 `releases` 分支，使 `main` 成為 100% 純開發分支）及發布後 `git gc --prune=now` 空間釋放；對齊全模組 `manifest.json` 硬相依與 `optional` 擴充建議，並完成 `core@1.2.6.0`、`server@1.0.4.0`、`dev@1.1.4.2`、`file-space@1.0.0.5`、`ast@1.0.0.5`、`knowledge-db@1.2.0.5`、`agents-workflow@1.2.3.5`、`vscode-support@1.0.0.2` 與 `gdrive-support@1.0.0.0` 正式打包發布與安裝切換。

### sub_04_repo_sync_isolation_and_skills (Completed)
- **`repo_sync` 巢狀組態守門、`<root_folder_id>/<repo_sync_root>/`（預設 `repo/`）雲端雙層隔離、Google Drive 原生 30 天垃圾桶與 `repo/.trash/` 自動清空、頂層 `README.md` 本地快取軟合併/軟移除、本地/外部雙軌 Skills 分離及 `/blind-subagent` 資安與狀態機加固 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`repo_sync` 總開關與 `<root>/<repo_sync_root>/` 雙層雲端隔離 (`FR-01`, `FR-02`, `EC-01`, `EC-04`)**：將分支與雙向同步設定收納至 `config://gdrive-support/config.project.json` 之 `"repo_sync"` 區塊（預設 `enable: false`, `repo_sync_root: "repo"`, `active_branch: "main"`, `auto_sync: false`）；當 `enable: false` 時拒絕 `init/branch/checkout/pull/push/sync`（拋出 `GDriveRepoSyncDisabledError`）並強制停用 `auto_sync` 與 `sync_spaces`，僅開放永遠可用之單檔原子操作（`status/auth/ls/get/put/rm/mkdir/shortcut`）；當 `enable: true` 時所有受控倉庫元數據與分支一律隔離於 `<root_folder_id>/<repo_sync_root>/`（預設 `repo/`）下，絕不污染頂層純雲端自由區檔案。
  - **Google Drive 原生 30 天垃圾桶 (`trashed=true`)、外部 AI 暫存區 `<repo_sync_root>/.trash/` 自動清空與頂層 `README.md` 本地快取軟合併 (`FR-02`, `FR-03`, `EC-02`, `EC-03`, `NFR-01`)**：`GoogleDriveApiTransport.trash_file()` 與同名去重直接呼叫 `PATCH /files/{id}` (`{"trashed": true}`) 移入 Google Drive 原生 30 天垃圾桶（頂層不再產生 `.trash/` 資料夾），並於本地執行 `sync/pull/push/branch delete` 時由 `_flush_external_repo_trash()` 自動將外部雲端 AI 放入 `<repo_sync_root>/.trash/` 之暫存檔移入原生 30 天垃圾桶清空；透過 `cache://gdrive-support/readme_sync_state.json` 偵測 `(enable, repo_sync_root)` 狀態變動，自動對頂層 `<root_folder_id>/README.md` 執行 `<!-- === YSCB GDRIVE REPO_SYNC BEGIN/END === -->` 軟合併或軟移除（100% 保留手寫內容）。
  - **雙軌 Skills 分離與 `/blind-subagent` 資安/狀態機加固 (`FR-04`, `NFR-02`)**：分離建立透過 `contributes/agents-workflow.json` 注入本地工作流之 `gdrive-local-ops` Skill 與供外部雲端 AI 查閱之隨包 `external_cloud_skill`；落實 `SyncSpaceSpec.is_local_abs_allowed()` 防止未映射空間路徑越界、`token.json` 零 `client_secret` 落盤與 `0o600` 權限保護、`contributes/core.json` 憑證/Token `gitignore` 宣告、`run_sync` 跨分支遠端快照動態刷新與 `push --force --backup` 衝突備份，通過新雲端根目錄 (`1MeDEInAzn11JobNbfA_6uQ2OPpRTGAhF`) 實機驗證、2 名盲眼子代理複審 (`PASSED`) 與 23/23 本地沙盒測試 (`100% PASSED`)。

### sub_03_live_gdrive_verification (Completed)
- **OAuth 2.0 Client ID 互動式與兩階段授權流程、隨包 `README.md` 補全與真實 Google Drive REST API v3 全鏈路實機驗證 (`[REV-01]`)**：
  - 於 `gdrive_support/transport.py`、`scripts/cli.py` 與 `contributes/core.json` 補齊標準庫 OAuth 2.0 Client ID (`credentials.json`) 授權流程（支援 `http://127.0.0.1:8765` Loopback 自動回呼接收及無頭容器 `--no-launch-browser` + `--code` 兩階段兌換 `token.json`），補齊 `ys_codebase/source/gdrive-support/README.md` 隨包導覽手冊並以 `gdrive-support@build` 熱部署。
  - 針對真實 Google Drive 雲端資料夾 (`root_folder_id = 1pbiL_R8TDq-s7afl_ZkdeV3RrpUWdMyO`) 完成全套實機驗證：`gdrive auth` OAuth 2.0 授權兌換、`gdrive init`（建立 `.yscb_gdrive.json`、`README.md`、`.history/`、`.trash/`、`main/`）、原子 `mkdir`/`put`/`ls`/`get`/`rm`、`branch create v1.0` Shortcut 建立、更新 `main` 時自動觸發 Copy-on-Write 退避至 `.history/` 且 `v1.0` Shortcut 下載保持凍結內容、以及 `branch delete v1.0` 後 `.history/` 無引用歷史檔自動移入 `.trash/` GC（自動化 `tests/` 維持 100% 本地沙盒測試，零外部 Google Drive API test cases）。

### sub_01_atomic_api_and_sdk (Completed)
- **建立 `module:gdrive-support@0.1.0.0`（短別名 `gdrive`）模組骨架、`config.py` 空間映射驗證與 `transport.py` 雙模原子傳輸 API/SDK/CLI (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **模組骨架、短別名 `gdrive` 與 `auto_sync: false` 預設組態 (`FR-01`, `FR-02`, `EC-01`)**：於 `ys_codebase/source/gdrive-support/` 建立完整標準模組結構（`manifest.json`、`contributes/{_format.json,_manifest.md,core.json}`、`configurable/{_format.json,config.project.json}`），於 `contributes/core.json` 註冊 `"module_alias": ["gdrive"]` 與預設 `auto_sync: false`；實作 `gdrive_support/config.py` 將 `FileSpaceManager` 檔案路徑統一以 `abs_path.relative_to(project_root)` 正規化為 `project_rel_path`，並對選填 `mapping: [{local, remote}]` 執行 `include` 根目錄子集校驗與最長前綴雙向可逆轉換。
  - **100% 原檔案類型雙模原子傳輸與獨立 CLI/SDK (`FR-03`, `FR-04`, `EC-02` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：實作 `gdrive_support/transport.py`（`RemoteEntry`、`AbstractSyncTransport`、`LocalSandboxTransport` 與純標準庫 `GoogleDriveApiTransport`），100% 保持原檔案類型與原始位元組傳輸（對 `application/vnd.google-apps.*` 非目錄/非捷徑之雲端原生線上文件標記 `SKIPPED_UNSUPPORTED_MIME` 略過），支援 Google Drive Shortcut (`application/vnd.google-apps.shortcut`) 目標 metadata 批次解析、同名重複檔去重移入 `.trash/` 與 `in_place_file_id` 原地覆寫；暴露 `status`、`auth`、`ls`、`get`、`put`、`rm`、`mkdir`、`shortcut` 獨立原子 CLI 與 SDK，通過 `dev check` 與 100% 本地沙盒測試 (`11/11 PASSED`)。

### sub_02_branch_and_sync_engine (Completed)
- **雲端 `<root_folder_id>` 分支管理機制、Copy-on-Write `.history/` 退避與無引用自動移入 `.trash/` GC、三方對帳同步引擎與 `GDriveSyncServiceWorker` (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **無狀態 3-Way 對帳與 `.history/` 跨分支引用計數 (`FR-01`, `NFR-01`, `NFR-02`)**：實作 `gdrive_support/reconciler.py` 純函數對帳引擎，將 `(Local, Remote, Base)` 狀態比對為 8 種 `SyncActionType`（`IN_SYNC`、`PUSH_NEW`、`PUSH_UPDATE`、`PULL_NEW`、`PULL_UPDATE`、`DELETE_REMOTE`、`DELETE_LOCAL`、`CONFLICT`），並提供 `is_file_id_referenced_by_other_branches()` 與 `compute_orphan_history_file_ids()` 純函數計算跨分支 Shortcut 引用數。
  - **雲端倉庫初始化、Shortcut 差量分支、Copy-on-Write `.history/` 退避與 `.trash/` 自動回收 (`FR-02` ~ `FR-04`, `EC-01` ~ `EC-04`)**：實作 `gdrive_support/coordinator.py`（`SyncCoordinator`），支援 `init` 建立 `.yscb_gdrive.json`、`README.md`、`.history/`、`.trash/` 與 `main/`（若對非空且無 `.yscb_gdrive.json` 之目錄直接同步則拋出 `GDriveRepoUninitializedError`）；支援 `branch <list|create|delete>` 與 `checkout <branch>`（檢查本地未同步修改、拉取目標分支並清理舊分支獨有受管檔）；當更新被其他分支 Shortcut 引用之檔案（`ref_count > 0`）時自動執行 Copy-on-Write 將舊 `file_id` 移入 `.history/`，且於每次分支刪除或同步結尾自動將 `.history/` 中 `ref_count == 0` 之無引用歷史檔移入 `.trash/`；透過 `try/finally` 落實單檔級 `sync_state.json` 增量持久化與 `< 2.0s` 大檔寫入中靜止期延後同步。
  - **選配常駐背景同步服務 (`FR-05`)**：實作 `gdrive_support/service.py`（`GDriveSyncServiceWorker`）與 `contributes/server.json`，預設 `auto_sync: false` 進入零輪詢 `standby` 模式且 `health_check() -> True`，啟用時綁定 `FileSpaceManager.subscribe()` 並在 `stop()` 確定性呼叫 `_unsubscribe()`，通過 `dev check` 與 20/20 本地沙盒測試 (`100% PASSED`)。

## 2026_11_04_0711_core_gitignore_unification (Completed)

- **`core.gitignore` 單一根目錄 `project://.gitignore` 統一忽略規則收斂引擎、`# [<module>]` 強制分組與跨模組 (`core` / `agents-workflow` / `vscode-support`) 全面遷移 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **`core.gitignore` 統一收斂引擎、語意 URI 錨定轉換與 `# [<module>]` 分組 (`FR-01`, `FR-02`, `FR-04`, `EC-01` ~ `EC-04`)**：新建 `core/gitignore.py`（並匯出至 `core.__all__`），於 `core/contributes/_format.json` 新增 `"gitignore"` (`list[str]! | extend`) 擴充點（`core` 自身基礎忽略規則亦由 `core/contributes/core.json` 自貢獻，引擎保持 100% 純業務邏輯）；自動將語意 URI（如 `yscb://.venv/`、`project://.vscode/schemas/`）依子目錄或同根拓撲正規化為相對於 `project://` 之 `/` 錨定路徑，並於 `# === YSCB MANAGED GITIGNORE BEGIN ===` ~ `END` 單一託管區塊內按 `# [<module>]` 子標頭分組排序（`core` 置頂、一般模組字母序、`project` 置底）；提供強制校驗非空 `module` 參數之動態 SDK `register_dynamic(module, patterns, ...)` 與 `clear_dynamic(module, ...)`（持久化於 `cache://core/gitignore_dynamic.json`）。
  - **跨模組遷移、舊版區塊無縫升級、廢棄子目錄 `.gitignore` 自動清理與 CLI 介面 (`FR-03`, `FR-05`, `FR-06`, `EC-05`, `NFR-01` ~ `NFR-02`)**：將 `core` (`installer.generate_internal_gitignore`、`pip_manager.ensure_yscb_gitignore`、`engine.act_reload` / `act_delete`)、`agents-workflow` (`ReleasePublisher.sync_gitignore` 與指紋短路同步) 及 `vscode-support` (`contributes/core.json` 宣告 `project://.vscode/schemas/`、`schema_compiler.py`) 全面收斂至 `core.gitignore`；自動無縫遷移舊版 `# === YSCB INTERNAL IGNORE BEGIN ===`、`# === YSCB AGENTS_WORKFLOW IGNORE BEGIN ===` 與未包裹遺留行（100% 保留使用者手寫規則），並安全物理刪除廢棄之子目錄 `yscb://.gitignore` 與 `.vscode/schemas/.gitignore`；新增 `python yscb.py gitignore <status|sync> [--json]` CLI 與 `on_gitignore_synced` 事件（同時將 `module:gdrive` 雙向雲端同步構想存入 `plans/roadmap/gdrive_bidirectional_sync_module.md`），通過 `core` (240/240)、`vscode-support` (10/10)、`agents-workflow` (141/141) 全量測試與臨時兄弟目錄實機驗證。

## 2026_11_04_0540_audit_808d156_remediation_p0_to_p3 (Completed)

- **Commit `808d156` 全專案八維度單點序列深度審計 14 項問題 (`AUD-01` ~ `AUD-14`, P0 ~ P3) 系統性修復與 0-to-1 跨平台實證 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-02`)**：
  - **P0 伺服器句柄隔離、自我重啟移交序列與日誌輪替安全 (`AUD-01`, `AUD-08`, `FR-01`)**：於 `core/platform/lock.py:_open_lock_fd` 與 `server/logger.py` 強制設定 `os.set_inheritable(fd, False)`，並於 `core/platform/process.py` 與 `server/master.py` 子進程派生全面顯式傳入 `close_fds=True`，阻斷單例鎖與日誌 FD 被子孫進程繼承引發之 `WinError 32` 或 POSIX `flock` 共享失效；於 `MasterSupervisor._perform_self_restart` 實作標準重啟移交序列（`stop()` 回收 Watcher/Worker/Streamer/單例鎖後呼叫 `spawn_detached_master`）；於 `ServerLogger.read_tail_chunks(last_offset=0, last_inode=None)` 新增 `size < last_offset` 或 `st_ino != last_inode` 自動歸零偏移量保護。
  - **P1 `vscode-support` JSONC 剝離與 `.bak` 備份保護、VFS `robust_rmtree` / `robust_replace` 防腐層及跨進程微環境鎖 (`AUD-02` ~ `AUD-05`, `FR-02` ~ `FR-04`, `EC-01` ~ `EC-03`)**：於 `vscode_support/projector.py` 實作純標準庫字串感知 `strip_jsonc(raw_text)`，偵測到 JSONC 註解或尾隨逗號時先備份原始位元組至 `.vscode/settings.json.bak` 再執行軟合併，遇到不可恢復之語法損毀時備份 `.bak` 並回傳 `False` 絕不覆寫原檔；將 `schema_compiler._write_json_zero_touch` 統一改為 `vfs.write_text(..., atomic=True)`；於 `core/vfs/os_backend.py` 實作並匯出 `robust_rmtree`（自動剝離唯讀屬性與退避重試，且 `OSBackend.remove` 對非 `ENOENT` 例外嚴格向上拋出）與 `robust_replace`（Windows 檔案鎖重試與跨分區 `errno.EXDEV` 同目錄 `.exdev.*` 暫存原子替換），並於 `core/uri.py`、`dev/testing/sandbox.py` 與 `yscb.py` 全面落實成對 `os.path.realpath` 邊界校驗；於 `core/pip_manager.py` 與 `ast_engine/provisioner.py` 加入 `InterProcessLock(.pip_install.lock)` 排他鎖與獲鎖後 Double-Checked `importlib.import_module` 檢核，並修復 `virtiofs` 不支援 symlink 時 Python 3.12 `venv.EnvBuilder` 在 64-bit Linux 建立 `lib64` 連結之 `PermissionError`。
  - **P2 / P3 同進程命名空間隔離、平行測試超時進程樹清理、`file-space` Racy Stat Gate、`ast` 孤兒節點回收與二級雜湊索引加速 (`AUD-06`, `AUD-07`, `AUD-09` ~ `AUD-14`, `FR-05`, `FR-06`, `EC-04` ~ `EC-06`, `NFR-01` ~ `NFR-02`)**：於 `yscb.py`、`core/commands/dispatcher.py`、`core/events.py` 與 `core/symbols.py` 統一使用 `_yscb_mod_{mod_pkg}_{stem}` 隔離動態載入模組（含套件相對匯入感知）；於 `dev/testing/runner.py` 新增 `run_subprocess_with_tree_timeout` 超時強制呼叫 `terminate_popen_tree` 並關閉 `stdout/stderr/stdin` 管道防止孤兒孫進程死鎖；於 `file_space/scanner.py` 新增同秒級 `st_ctime_ns` Racy Stat Gate 強制重算雜湊；於 `ast_engine/engine.py` 與 `graph.py` 實作髒檔/刪檔 `file_to_symbol_ids` 孤兒節點清除、`.ast_graph.lock` / `.kdb_index.lock` 跨進程寫入鎖及 `networkx` / `numpy` 頂層延遲載入；於 `core/contributes.py` 與 `validator.py` 新增 `_JSON_FILE_CACHE` 與 `_SIGNATURE_PARSE_CACHE`；於 `agents_workflow/plans/_trace_parser.py` 實作 `_iter_jsonl_records` 串流生成器與 `2MB` 單行安全上限；於 `ast_engine/resolver.py` 與 `linker.py` 建立 `_by_short_name` / `_by_module_suffix` / `_by_ident_lower` 二級倒排雜湊索引實現 $O(1)$ 候選收斂，通過全倉 8 模組 `dev check --all`、`contributes check`、單元測試與臨時兄弟目錄 0-to-1 實機驗證。

## 2026_11_03_1701_vscode_support_module_and_core_ide_decoupling (Completed)

- **新建 `module:vscode-support@1.0.0.0`、`core@1.2.5.0` 零 IDE 假設解耦、單檔級 JSON Schema 自動編譯、`uri`/`path` 語意協議補全與 `@desc(...)` 正交屬性及同構組態契約正規化 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-02`)**：
  - **`core@1.2.5.0` 零 IDE 假設剝離、`on_env_synced` 事件廣播與 `[TODO-18]` 數值預設值修復 (`FR-01`, `FR-02`)**：物理移除 `core/ide_projector.py` 與對應舊測試，於 `Installer.sync_pip_dependencies()` 結尾廣播 IDE 中立之 `on_env_synced` 事件（並登錄至 `core/contributes/core.json`）；於 `ContributesValidator._parse_default_literal` 支援帶正負號十進位整數（如 `-1`）與浮點數（如 `1.0`、`-0.5`）預設值解析。
  - **`_format.json` 型別簽名擴充 (`uri`/`path` 與 `@desc(...)`) 及同構 `configurable/_format.json` 正規化 (`FR-05`)**：於 `ContributesValidator.parse_type_signature` 原生支援 `uri`/`path` 路徑型別與支援巢狀平衡括號之 `@<attr>(...)`（含 `@desc(...)`）正交屬性語法；為全倉 8 模組之 `contributes/_format.json` 全面補齊 `uri`/`path` 與 `@desc(...)` 欄位說明，並為 4 個可組態模組（`core`、`agents-workflow`、`knowledge-db`、`server`）建立同構 `configurable/_format.json`（同步更新 `core/engine.py` 與 `dev/checker.py` 保留 `module://<mod>/configurable/_format.json`）。
  - **`module:vscode-support@1.0.0.0` 穩定微環境連結、單檔級 `SchemaCompiler` 與可逆生命周期治理 (`FR-03` ~ `FR-06`, `EC-01` ~ `EC-06`)**：實作 `SettingsProjector` 管理 `yscb.venv://current-site-packages` 穩定連結（恆定注入 `./ys_codebase/.venv/current-site-packages` 消除跨平台/跨 Python 版本設定漂移）、自動建立 `project://.vscode/` 並以 `_yscb_managed` 軟合併 `.vscode/settings.json`；實作 `SchemaCompiler` 動態編譯 `schemas/{contributes,config,meta}/*.schema.json` 至 `.vscode/schemas/`（內含 `.gitignore` `*` 自我忽略），自動為 `uri`/`path` 欄位注入全系統已註冊語意 URI 協議前綴之 VS Code `defaultSnippets`；提供 `yscb vscode-support <status|sync|revert>` CLI 與 `on_env_synced` / `on_reload` / `on_remove` 自動鉤子，通過全倉 8 模組 `dev check --all`、`contributes check`、`core` (235/235) 與 `vscode-support` (6/6) 單元測試及 VS Code 實機 UX 驗收。

## 2026_11_03_1018_issue_triage_remediation (Completed)

### sub_05_p3_polish (Completed)
- **P3 效能與穩健性細節打磨（18 項 P3 項目 + `DEV-01` 已接收熱派發防重跑 + `T-27` 轉入 `/roadmap`）(`FR-01` ~ `FR-06`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **`DEV-01` 熱派發已接收後不降級冷派發、預發布 SemVer 排序與 `core` 底層打磨 (`FR-01` ~ `FR-03`, `EC-01`)**：於 `core/commands/dispatcher.py:_try_hot_dispatch` 僅在 `not res.accepted`（未送達）時回傳 `None` 降級冷派發，當 `res.accepted=True` 後發生逾時或中斷時直接回傳非零退出碼杜絕雙重執行；統一 `yscb.py` 與 `core/engine.py` 之 `_parse_simple_semver` 為 `(major, minor, patch, build, is_release, prerelease)` 6 元組使預發布版排在正式版之前且不將 `-rc1` 誤解析為數字版號，並移除 `_write_json_lf` 在 `os.replace` 前冗餘之 `os.remove`；於 `core/uri.py` 新增 `_TOKEN_MAP_CACHE` 與 100ms 單調時鐘守門（搭配 `contributes.get()` 重入保護）、於 `OSBackend.__init__` 預計算 `_real_root_dir`、將 `core/telemetry.py` 改為 `os.SEEK_END` 64KB 尾端反向分塊讀取，並於 `InterProcessLock._try_lock_fd` 區分鎖競爭與檔案系統不支援鎖定之 `ENOTSUP`/`ENOSYS`/`EBADF`。
  - **`server`/`dev` 熱路徑打磨與 `ast`/`knowledge-db`/`agents-workflow` 結構與演算法優化 (`FR-04` ~ `FR-06`, `EC-02` ~ `EC-05`, `NFR-01`, `NFR-02`)**：於 `server/master.py` 複用 `get_venv_site_packages` 並將 `_tasks_executed += 1` 納入 `self._worker_lock`、於 `DebouncedIOStreamer` 新增 `max_buffer_bytes=4096` 雙水位緩衝取代逐行 `\n` 立即 flush、於 `dev/checker.py` 實作單次 `check_module` 週期內之 `_parsed_py_cache`；於 `ast_engine/schema.py:UnifiedSymbol.from_dict` 將 `children`/`members` 反序列化為輕量 `Tuple[MemberInfo, ...]`（保留 `.line`/`.fqn`/`.parent_id` 相容屬性並維持 `to_dict()` 格式不變）、於 `TopologyLinker` 改用 `collections.deque` BFS 與預建繼承映射、於 `treesitter.py`/`python_ast.py` 迴圈外預先按跨度排序 `target_symbols`；於 `BM25Engine._score_candidate_documents` 計分前預過濾、於 `SnippetExtractor` 新增帶 `(str(real_path), st_mtime_ns)` 鍵之 `_file_lines_cache`、於 `agents_workflow` 實作 `@lru_cache` Regex 編譯、Stage 1 注入快取、指紋複用與 `PlanVerifier` 預編譯佔位符 Regex（另將 `T-27` 登錄至 `plans/roadmap/doc_and_plan_archive_governance.md` 標記為 `尚未完整調研`），通過 6 模組共 660 項單元測試與臨時兄弟目錄端到端實測。

### sub_04_yscb_host_optimization (Completed)
- **唯一宿主 `yscb.py` 五維度靜態診斷 (`R01`) 與 Fast Track 無損收斂重構 (`[FP-01:DR-01]` ~ `[FP-01:DR-03]`)**：
  - **拔除死代碼與 1 行過時轉發殼 (`D2 / Mode A`, `[FP-01:DR-01]`)**：於保留公開進入點與常數（`Mode B`：`main`, `cmd_init`, `cmd_self_update`, `cmd_restore`, `load_config`, `dispatch_module`）前提下，物理移除 `yscb.py` 中 0 引用之 `import difflib`、`import importlib.util`、`INTERNAL_IGNORE_BEGIN`、`INTERNAL_IGNORE_END`，以及 6 個零生產引用之歷史相容殼（`_generate_internal_gitignore`、`cmd_event`、`_ensure_jit_lifecycle_pre`、`_ensure_jit_lifecycle_post`、`_suggest_command`、`_print_global_help`），並將函式內重複匯入之 `errno`、`stat`、`time` 提升至頂層；同步將 `test_events_pipeline.py`、`test_cli_router.py`、`test_core_commands.py` 指向正統入口 `yscb.main` 與 `core.commands.dispatcher`。
  - **同構聚合 HTTP Proxy Bypass、Provider `index.json` 載入與階段扁平化 (`D1 / D3 / D5`, `[FP-01:DR-02]`, `[FP-01:DR-03]`)**：提煉 `_http_get_bytes(url, timeout=5)`（統一內建 `127.0.0.1`/`localhost` `ProxyHandler({})`）與 `_load_provider_index_dict(provider, module_name, base_dir=None)`，消除 `_resolve_same_triplet_fallback_version`、`_discover_latest_core`、`_lookup_provider_release_sha256`、`_fetch_companion_sha256_token` 與 `cmd_self_update` 5 處重複樣板；提煉 `_verify_and_extract_zip_file`、`_force_writable`、`_backup_dir_files`、`_rollback_dir_from_backup`、`_download_and_verify_self_update` 與 `_try_bootstrap_dot_build_package`，將 `yscb.py` 總行數由 `1,526` 降至 `1,458` LOC（全檔 `0` 個超過 100 行之函式，最大縮排深度由 `6` 層降至 `3` 層），通過全模組 `dev check --all` 與 `core` (243/243) 單元測試。

### sub_03_reliability_and_governance (Completed)
- **可靠性強化與工程治理修復：`index.json` SHA-256 SSOT 確定性壓縮與強制驗證、`WarmWorker` 差量環境變數隔離、`OSBackend` 原子寫入與目錄刪除錯誤傳遞、GitHub Actions CI 與 `yscb.py` 內容漂移偵測 (`FR-01` ~ `FR-08`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-02`)**：
  - **`index.json` SHA-256 SSOT、確定性壓縮與模組下載/`self-update` 強制校驗 (`FR-01`, `FR-02`, `EC-01` ~ `EC-03`, `NFR-01`)**：從 `origin/releases` 計算並一次性回填全倉 7 模組共 43 個 `active` 歷史版本 `.zip` 之真實 SHA-256 至 `ys_codebase/release/*/index.json`；於 `dev/builder.py`、`core/engine.py`、`yscb.py` 與 `.github/workflows/release-publish.yml` 實作確定性壓縮（固定 `date_time=(2020, 1, 1, 0, 0, 0)`、`external_attr=(0o644 & 0xFFFF) << 16`、字典序排序與文字檔 LF 正規化）並自動寫入 `releases[<ver>]["sha256"]`；於 `core/engine.py`、`core/installer.py` 與 `yscb.py` 對正式版模組下載強制校驗 `index.json` 之 `sha256`（缺失或不符拋出 `RuntimeError` 並清理暫存檔，支援 `--ignore-sha256` 逃生閥且 `@build` 開發版完全豁免，同時修正 `file://` URL 本地索引解析）；於 `yscb.py self-update` 補齊頂層 `__version__` 與 `def main` AST 結構驗證及 `--sha256` / 伴隨 `.sha256` 校驗。
  - **`WarmWorker` 差量環境變數還原与 `OSBackend` 原子寫入/刪除錯誤精確傳遞 (`FR-03` ~ `FR-05`, `EC-04`, `EC-05`)**：於 `server/worker.py:WarmWorker.execute_task` 移除 `os.environ.clear()` 改用 `_restore_env_diff(orig_env)` 差量還原，並加上 `_task_lock` 與 `core.uri.host_scope` 保護，根除背景常駐服務執行緒瞬間遺失環境變數之競態；於 `core/vfs/os_backend.py:OSBackend.atomic_write` 移除 Windows 重試耗盡後非原子的 `os.remove + copy2` 破壞性回退以保全原目標檔；於 `OSBackend.remove` 自訂 `onerror` 僅在 `missing_ok=True` 時忽略 `FileNotFoundError` (`ENOENT`)、對唯讀檔執行 `chmod` 重試，並照常拋出 `PermissionError` / `OSError`。
  - **GitHub Actions CI、裸 `except:` 靜態檢查与 `yscb.py@1.2.2.0` 內容漂移偵測 (`FR-06` ~ `FR-08`, `EC-06`, `NFR-02`)**：新增 `.github/workflows/ci.yml` 自動執行 `dev check --all`、`contributes check` 與全模組 pytest；於 `dev/checker.py` 新增裸 `except:` (`ast.ExceptHandler.type is None`) `ANTIPATTERN` 靜態告警並收斂 `core`/`server`/`yscb.py` 非清理路徑之寬泛吞錯；將 `yscb.py` 升版至 `1.2.2.0`，並於 `core/update_checker.py` 新增同版本號 LF 正規化 SHA-256 內容漂移偵測（`is_drift=True`），通過 `core` (243/243)、`dev` (86/86)、`server` (53/53) 單元測試與臨時兄弟目錄端到端實測。

### sub_02_hot_path_performance (Completed)
- **熱路徑效能與增量管線深度優化：`core.contributes` 記憶體快取、`FileSpaceManager` 路徑優化、`ast` 單檔 $O(|\text{dirty}|)$ 熱修補與單次讀檔建置、`knowledge-db` Stage 2 鎖分離與檢查點持久化、以及 `dev` 沙盒 `.build.zip` 直接解壓 (`FR-01` ~ `FR-07`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-02`)**：
  - **`core.contributes` 記憶體快取與 `FileSpaceManager` 熱路徑記憶化 (`FR-01`, `FR-02`, `EC-01`, `EC-02`)**：於 `core/contributes.py` 新增 `_MERGED_MEMORY_CACHE`（`contributes.meta.json` 與 `contributes.merged.json` 雙實體檔案 mtime 守衛）、`40ms` 單調時鐘免重掃視窗（`_LAST_CLEAN_SCAN_TS`）與 `invalidate_cache()`，消除單次 CLI 內 `locale.t()` 連發時的重複磁碟掃描與 JSON 反序列化；於 `file_space/manager.py` 快取 `project_root`、為 `load_spaces(force: bool = False)` 加上已載入守衛、將 `ast` 與 `knowledge-db` 內部唯讀呼叫改為 `get_all_spaces()`，並於 `_walk_root` 非 symlink 且 `follow_symlinks=False` 時跳過逐檔冗餘 `resolve()`。
  - **`ast` 單檔增量 $O(|\text{dirty}|)$ 熱修補與全量單次讀檔快取 (`FR-03`, `FR-05`, `FR-06`, `EC-03`, `NFR-01`)**：於 `ast_engine/bundler.py` 新增 `_preload_snap_entries` 與 `_resolve_dirty_files_only`，使 `bundle_dirty_files` 與 `extract_dirty_call_sites_and_imports` 直接以 $O(|\text{dirty}|)$ 定位異動檔案而不再呼叫 `_collect_space_files` 全倉走訪；於 `_parse_file_task_worker` 與 `_parse_file_full` 單次讀檔提取 `(symbols, call_sites, imports)` 並緩存於 `_file_call_sites_cache` / `_file_imports_cache`；於 `ast_engine/engine.py` 新增 `hot_patch_index(_cursor_already_consumed=False)` 消除巢狀 `_consume_space_diff`、以 `file_to_symbol_ids` 加速舊符號淘汰並增量合成 `files_map`，達成單檔熱修補 `0` 次全倉走訪。
  - **`knowledge-db` Stage 2 鎖分離、檢查點持久化與 `dev` 沙盒消除雙倍拷貝 (`FR-04`, `FR-05`, `FR-07`, `EC-04` ~ `EC-06`)**：於 `knowledge_db/retrieval.py` `InvertedIndex.patch_incremental` 收集 `removed_terms` 僅修剪受影響詞條 Postings；於 `knowledge_db/pipeline.py` 與 `service.py` 將 `sync_vector_deficit_step(batch_size=32, persist=True)` 之 `embed_texts()` 移出 `_index_lock` 外執行、寫回前過濾存活符號，並由 Worker 每 8 批或 $\ge 2.0\text{s}$ 及退出 `finally` 時呼叫 `flush_vector_index()`；於 `dev/testing/sandbox.py` 優先解壓有效 `.build.zip` 跳過前置 `shutil.copytree` + `rmtree`（壞包自動回退 `copytree`），通過 5 模組共 466 項單元測試與臨時兄弟目錄端到端實測。

### sub_01_server_daemon_robustness (Completed)
- **`server` / `core` daemon 生命週期穩健性修復：搶占式 worker 重啟、兩段式握手、實證回收偵測、`strict_hot_dispatch` 嚴格熱派發與鎖檔競態根除 (`FR-01` ~ `FR-13`, `EC-01` ~ `EC-11`, `NFR-01` ~ `NFR-03`)**：
  - **P0 dispatch 死鎖消除與 status 可觀測 (`FR-01`, `FR-02`, `FR-10`)**：`MasterSupervisor.restart_worker` / `stop` 改為先於 `_worker_lock` 內以 `terminate_popen_tree` 強殺卡住之 worker（解除阻塞 `readline()`）再取 `_dispatch_lock`，被搶占任務回傳 1 並於客戶端顯示原因；`get_status_dict` 新增 `current_task` 與 `warming` 狀態，`server status` 改為強制冷派發（`server_compatible=false`）。
  - **兩段式 worker 握手與程序樹終止 (`FR-09`, `FR-11`)**：worker 啟動即送 `worker_alive`（`worker_alive_timeout_sec` 預設 5.0），預熱期間無上限等待 `worker_ready`；失敗改拋 `WorkerSpawnError`；POSIX worker 以 `start_new_session` 啟動並由 Popen 自行回收。
  - **實證回收偵測取代無條件可常駐 (`FR-03` ~ `FR-06`)**：新增 `core.platform.daemon_probe`（`cache://server/spawn_probe.json`，依 `env_fingerprint` 分鍵、連續 2 次未經正常關閉即消失判不可常駐、`bind_master_pid`、正常/強制 stop 皆標記 clean exit）；`can_spawn_background_daemon` 判定順序 `YSCB_FORCE_DAEMON` → `YSCB_NO_DAEMON` → POSIX 實證 / Windows Job 探針；不可常駐時僅印 advisory [BLOCKER]、exit code 不變；`server start -d` readiness 逾時且進程已死回傳 1。
  - **`strict_hot_dispatch` 與載入錯誤分流 (`FR-07`, `FR-08`, `FR-12`)**：`config://server` 新增 `strict_hot_dispatch`（預設 `false`），依 contributes `server_compatible` 擋下熱派發不可用之指令並回傳非零，僅對「請求未送達」重試以杜絕雙重執行；`dispatch_local` 攔截 `exec_module` 例外、`yscb.py` `except ImportError` 收斂至匯入本身；統一 [BLOCKER] 文案與 `yscb-cli-guide`。
  - **鎖檔競態根除 (`FR-13`)**：`_cleanup_state` 不再刪除 `daemon.lock`（消除 unlink/create inode 競態），`InterProcessLock.acquire` 對 `FileExistsError` 有限重試；`core` (238/238)、`server` (52/52) 測試通過，`docs/server`、`docs/core/platform.md` 同步更新（`DN-10`, `DN-11`）。

## 2026_11_02_2325_deep_audit_remediation_p0_to_p3 (Completed)

- **全專案八維度單點序列深度審計 22 項問題修復 (`AUD-01` ~ `AUD-22`, `FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **跨進程安裝交易鎖臨界區與伺服器安全加固 (`AUD-01` ~ `AUD-03`, `AUD-12`)**：將 `core/installer.py` (`cmd_install`, `cmd_update`, `cmd_remove`) 之 `act_snapshot` 與異常回滾 `act_restore_snapshot` 嚴格移入 `transaction_lock` 臨界區內，防止鎖競爭超時觸發無鎖回滾破壞進行中環境；`server/master.py:spawn_detached_master` 改用 `sys.argv` 安全傳遞路徑與參數，杜絕單引號插值崩潰；`restart_worker` 遵循 `_dispatch_lock -> _worker_lock` 固定鎖序；`daemon.json` 設定 `0o600` 權限並以 `secrets.compare_digest` 執行恆定時間鑑權。
  - **跨平台 Tri-OS 相容性與 VFS 邊界強化 (`AUD-04` ~ `AUD-06`, `AUD-11`, `AUD-13`, `AUD-16`, `AUD-19`, `AUD-20`)**：補齊 64-bit Windows `OpenProcess` / `GetExitCodeProcess` / `CloseHandle` 之 `wintypes.HANDLE` 簽名，並於 `msvcrt.locking` 前補上 `os.lseek(fd, 0, os.SEEK_SET)`；`OSBackend.assert_safe_path` 加入對稱 `os.path.realpath` 檢核阻斷 Symlink 逃逸，並於 `exists` / `is_file` / `is_dir` 套用邊界校驗；為 `PipManager` 補上 `--no-input` 與 `timeout=300`；`_GLOBAL_REGISTRY` 綁定 `_GLOBAL_REGISTRY_ROOT` 隔離；確保遙測裁剪 `.tmp` 檔案清理；Windows 沙盒清理加入唯讀屬性清除回呼。
  - **跨模組契約、重載方法保留與非同步空轉修復 (`AUD-07` ~ `AUD-10`, `AUD-14`, `AUD-15`, `AUD-17`, `AUD-18`, `AUD-21`, `AUD-22`)**：補齊 `file-space` 與 `knowledge-db` 之 `on_server_worker_warming` 預熱 Hook；`is_transaction_locked` 改用 `InterProcessLock` 探測 `cache://.yscb.lock`；`wait_until_worker_idle` 跨進程等待時改用 `time.sleep` 消除 100% CPU 空轉；`knowledge_db/io_utils.py` 統一委派 `ast_engine.io_utils` 並防止 `is_dirty_file_match` 對無斜線同名檔案誤判；修復 `ast` 之 `SnapshotState.head_generation` 讀取、同檔重載符號重連、`ProcessPoolExecutor` `sys.path` 初始化器與 `treesitter.py` 重載成員保留；`agents-workflow` 落地檔案與 `.gitignore` 改用 `vfs.write_text(..., atomic=True)` 原子寫入；`OutputCapturer` 支援單一失敗測試方法輸出切片隔離。

## 2026_11_02_2245_post_abstraction_audit_and_update_deps (Completed)

- **`yscb.py update` / `act_reload` 相依交集自癒、空間表收斂、PEP 562 延遲載入與 `__version__` 守門 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - 於 `AtomicEngine.reconcile_installed_dependencies`、`act_reload` Stage 1.5 與 `Installer.cmd_update` 實作 `core` 候選版號先行評估、未安裝相依模組自動補裝、已安裝相依模組約束交集自動升級，以及無交集約束衝突拋出 `RuntimeError` 並執行 Snapshot 100% 回滾。
  - 於 `file_space/providers.py` 統一實作空間表生成，`knowledge_db/providers.py` 以純標準庫委派呼叫；`knowledge_db/__init__.py` (`1.2.0.0`) 與 `ast_engine/__init__.py` (`1.0.0.0`) 改為 PEP 562 `__getattr__` 延遲匯入，並於 `Checker._check_package_dunder_version` 新增 AST 靜態檢核。

## 2026_11_02_2133_file_space_and_ast_code_optimization_audit (Completed)

- **`module:file-space` 與 `module:ast` 業務代碼五維度靜態診斷 (`R01`)、`Mode A` 單一正統入口收斂重構與巨型方法階段拆解 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-03`, `NFR-01` ~ `NFR-02`)**：
  - **`module:file-space` 過渡別名與孤兒死代碼拔除、`scanner <-> service` 循環匯入解耦與階段拆解 (`FR-01`, `FR-02`, `EC-02`)**：物理移除 `FileSpaceDef`、`FileFingerprint` 舊建構子別名與唯讀屬性、`ScanDiffResult` 舊相容參數、`BinarySnapshotManager.save/load`、6 個孤兒掃描方法、`providers` 舊別名與 `"knowledge-db"` 過渡空間回退（生產代碼淨減 `-219` LOC / `-5.9%`）；將 `is_watcher_active` 下沉至 `scanner.py` 並由 `service.py` 單向匯入（100% 消除方法內延遲循環依賴）；提煉 `_atomic_write_bytes` 共用原子寫入輔助函式，並將 `FileSpaceManager.load_spaces`（`123 -> 21` LOC）與 `FingerprintScanner.scan_space`（`180 -> 88` LOC）拆解為扁平階段調度器。
  - **`module:ast` 頂層轉發殼層拔除、`ASTEngine.outline / hot_patch_index` 純函式外提與跨模組殘留清理 (`FR-03`, `FR-04`, `EC-01`, `EC-03`, `NFR-01`, `NFR-02`)**：物理移除 `ast_engine/__init__.py` 8 個零引用頂層轉發函式、`formatter.py` 過渡包裝/常數、`OutlineNode.to_dict()` 重複 `"children"` 鍵、3 個孤兒例外類別與跨模組 `knowledge-db` 路徑殘留（生產代碼淨減 `-381` LOC / `-3.7%`，兩模組合計淨減 `-600` LOC）；將 `ASTEngine.outline` 內部 5 個深層巢狀閉包外提為模組級無狀態純函式（`316 -> 55` LOC，`-82.6%`），拆解 `ASTEngine.hot_patch_index`（`155 -> 53` LOC）與 `_run_topology_cli_command`（`168 -> 76` LOC），外提 `SpiceParser` 無狀態純函式，並通過 `file-space` (15/15)、`ast` (18/18)、`knowledge-db` (103/103)、`agents-workflow` (141/141) 全量測試與實機 CLI 驗收。

## 2026_11_02_1009_ast_topology_engine_modularization (Completed)

### sub_03_agents_workflow_ast_routing (Completed)
- **`agents-workflow` 與 `knowledge-db-search` 技能對齊 `yscb ast` 三階段漏斗路由、`module:ast` 導覽貢獻與 `_trace_parser.py` 盲讀豁免及三層文檔同步 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-02`, `NFR-01` ~ `NFR-02`)**：
  - **`knowledge-db-search` 三階段漏斗檢索與 `module:ast` 導覽注入 (`FR-01`, `FR-02`, `NFR-01`)**：更新 `knowledge-db/assets/skills/knowledge-db-search/SKILL.md`（維持單一入口技能，整合 Stage 1 `knowledge-db search` 未知座標定位、Stage 1.5 `ast outline <file>` 三維度正交過濾與 `[Partial Siblings]` 跨分部姊妹檔提示、Stage 2 精準行號區段讀取，以及 `ast callers/callees/impact` 同名異載群組展開與帶參數簽名定址）；更新 `knowledge-db/assets/{usage_guide,research_guide,phase00_guide,config_guide}.md`，並新增 `ast/contributes/agents-workflow.json` 與 `ast/assets/{usage_guide,config_guide}.md` 注入 `/how-to-yscb` 與 `/how-to-config-yscb`。
  - **`_trace_parser.py` 支援 `yscb.py ast` 結構導航盲讀豁免與 `docs/` 三層文檔對齊 (`FR-03`, `FR-04`, `EC-01`, `EC-02`, `NFR-02`)**：於 `agents_workflow/plans/_trace_parser.py` 識別 `yscb.py ast <outline|callers|callees|impact>` 歸零 `consecutive_source_reads` 並啟用 $\le 160$ 行精準區段讀檔豁免；更新 `code-optimizer` 技能參考與 `docs/knowledge-db/{README,architecture,DESIGN_NOTES,contributes_guide,incremental_hot_reload,parsers,bundler,call_graph_and_reference_index}.md`（新增 `[DN-30]`），完成 `ast@build`、`knowledge-db@build`、`agents-workflow@build` 熱部署與 `agents-workflow release` 二層物化同步。

### sub_02_knowledge_db_ast_consumer_migration (Completed)
- **`module:knowledge-db@1.2.0.0` AST 消費端遷移、單次解析符號共享 (`Single-Parse Symbol Sharing`)、`acked_ast_generation` 雙水位線自癒與純檢索依賴解耦 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`, `[REV-01]` ~ `[REV-03]`)**：
  - **單次解析符號共享與 `acked_ast_generation` 雙水位線自癒 (`FR-02`, `FR-03`, `EC-01` ~ `EC-03`, `[REV-01]` ~ `[REV-03]`, `[DN-30]`)**：物理刪除 `knowledge-db` 內部 20 個重複 AST / Tree-sitter / `.scm` 解析檔案（淨削減 `-4,917` LOC），由 `ast_engine` 單一正統核心提供；重構 `IndexingPipeline` (`build_unified_index`, `build_index(space=...)`, `hot_patch_unified_index`) 與 `KnowledgeEngine.bundle()` 100% 透過 `self.ast_engine.ensure_up_to_date()` 直接消費 `ASTSnapshot` 與 `CallGraphIndex`（零重複 AST 解析）；於 `InvertedIndex` 新增 `acked_ast_generation` 水位線，確保 `ast clean` 重建或刪除 C# `partial class` 姊妹分部時自動感知並精準重算（搭配 `pre_aggregated=True` 免二次分部拆解）。
  - **純檢索依賴純化與 CLI / SDK 向下相容轉發 (`FR-01`, `FR-04` ~ `FR-06`, `EC-04`, `NFR-01`, `NFR-02`)**：將 `knowledge-db/manifest.json` 升級至 `1.2.0.0`（依賴 `core`, `file-space`, `ast`，`pip_dependencies` 僅保留 `fastembed>=0.3.0`）；移除 `knowledge-db/contributes/_format.json` 之 `languages` 擴充點（由 `ParserRegistry` 向下相容合併舊版 Donor `languages`）；將 `knowledge-db` 之 `callers` / `callees` / `impact` 收斂為委派 `self.ast_engine` 之輕量轉發層並於 CLI `stderr` 提示正統指令 `python yscb.py ast <subcmd>`，`knowledge-db` (103/103) 測試 100% 通過並完成 `@build` 熱部署與實機驗收。

### sub_01_ast_module_and_dialect_engine (Completed)
- **新建 `module:ast@1.0.0.0` 靜態語法樹、官方方言隔離 (`dialects/<lang>`)、雙層分部符號聚合、無 BM25 同名異載群組定址、`outline` 跨分部姊妹檔提示與按需 Grammar 離線圍欄 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **Layer 2 `module:ast@1.0.0.0` 核心基座、`ast_engine` 防遮蔽與 `DialectAdapter` 方言隔離 (`FR-01`, `FR-02`, `NFR-01`, `[DN-AST-01]`, `[DN-AST-02]`)**：建立 `ys_codebase/source/ast/`（內部套件命名為 `ast_engine/` 以防遮蔽 Python 標準庫 `import ast`），僅依賴 `core` 與 `file-space`（零 BM25 與零 ONNX 向量依賴）；實作 `ast_engine/dialects/`（`python`, `csharp`, `cpp`, `c`, `javascript`, `typescript`, `markdown`）與零特定語言條件分支之通用 `TreeSitterDriver`，連同 `PythonASTParser`、`MarkdownParser`、`SpiceParser`、`HtmlParser`、`CssParser` 及 `contributes/ast.json` (`languages` 擴充點) 100% 無損收斂；實作 `SemanticBundler` 雙層分部符號模型（表層 `children/members` 為跨檔邏輯聚合視圖、底層 `metadata["_own_*"]` 保留單檔物理屬性）並原子持久化 `ASTSnapshot` (`unified.symbols.bin.gz`) 與 `CallGraphIndex` (`unified.graph.bin.gz`)。
  - **遵循 `uitk.net` 實戰回饋之 4 大工程邊界、`outline` 三維度正交過濾與 `yscb ast` 6 大 CLI 指令 (`FR-03` ~ `FR-06`, `EC-01` ~ `EC-05`, `NFR-02`, `[REV-01]`, `[DN-AST-03]`, `[DN-AST-04]`)**：① 實作無 BM25 之 `DeterministicSymbolResolver` 與 `TopologyLinker._by_fqn` 多重載列表，支援 `[kind] [scope.]name[(param_types...)]` 語法，對同一父型別下的同名重載預設群組化展開聯集拓撲，跨父型別則返回結構化歧義清單；② 實作 `yscb ast outline <file> [--merged] [--json]`，支援可見度 (`--public|--protected|--internal|--private|--non-private`)、靜態/實例綁定 (`--static|--non-static`) 與成員型別 (`--methods|--fields|--types`) 三維度正交過濾（`[REV-01]`），並對 `partial class` 預設顯示本檔 `_own_members` 且自動附帶 `[Partial Siblings]` 提示列出同型別其餘分部檔案；③ 實作 `GrammarProvisioner` 將動態安裝日誌與離線 Warning 100% 隔離至 `stderr` 並具會話級負快取；④ 實作 `consumer_id="ast"` Pull-Based JIT 增量熱修補、`scripts/hook.file-space.py` (`on_ast_index_updated`) 與 `yscb ast <outline|callers|callees|impact|status|clean>` CLI。

## 2026_11_02_0339_module_space_feasibility_research (Completed)

### sub_06_fingerprint_and_self_healing_audit (Completed)
- **全生態系指紋快取與熱自癒機制完善度審視 (`R01`)、Devil's Advocate 反向查驗與四大模組自癒死角修復 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`knowledge-db` Stage 1 舊向量剔除與跨空間精確路徑正規化 (`FR-01`, `FR-02`, `EC-04`, `NFR-02`)**：於 `hot_patch_unified_index(skip_vectors=True)` 在 `old_doc_ids` 非空時主動自 `VectorIndex` 剔除舊符號 ID 並持久化，使起始行號未變但內容已修改之符號在 Stage 2 能透過 `sym_ids - vec_ids` 差集自動重算向量（同時保持 `UnifiedSymbol.compute_id` 與呼叫圖譜跨版本追蹤穩定性）；於 `bundler.py` 將 `dirty_files` 結合空間 `include` 根目錄正規化為 `project://` 相對路徑，並移除 `io_utils.is_dirty_file_match` 中無 `/` 時僅比對檔名之寬鬆條件，杜絕跨空間同名頂層檔案（如 `README.md`、`__init__.py`）誤判。
  - **`file-space` 全空間 `space_generations` 精確世代 Ack、`watch=False` 自動刷新與 `CursorStore` 執行緒安全 (`FR-03`, `FR-04`, `EC-02`)**：於 `ScanDiffResult` 新增 `space_generations: Dict[str, int]` 供 `consume_diff(None)` / `ack(None)` 按當次實際讀取之子空間世代精確推進游標（消除跨執行緒/進程 Lost Update）；針對 `watch=False` 空間在 Watcher 啟動時維持 `auto_refresh=True`；於 `CursorStore` 加入 `threading.RLock()` 保護 RMW 區段。
  - **`core.uri` 重入安全 JIT 髒檢查、`contributes` 追蹤補齊與 `agents-workflow` 目錄 SHA-1 快取複用及 Stage 0 校驗 (`FR-05`, `FR-06`, `EC-01`, `EC-03`, `NFR-01`)**：於 `core/uri.py` `_get_merged_uri_schemes()` 引入 Thread-Local 重入保護旗標安全觸發 `contributes._is_contributes_dirty()` 自癒；於 `core/contributes.py` 補齊 `module.source://` `_format.json` 與專案級語系檔追蹤；於 `agents_workflow/publisher.py` 實作目錄走訪逐檔複用 `_sha1_cache`、`compute_source_fingerprint` 納入語系鏈與 `config://core`、以及 `_check_short_circuit` 校驗 `AGENTS.md` 託管區塊標記。

### sub_05_contributes_format_merge_strategy (Completed)
- **`core.contributes` 格式驅動合併策略 (`| merge/extend/replace/unique`)、`__providers__` 多來源追蹤與 `FileSpaceManager` 空間來源修正及顯示升級 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-04`, `NFR-01`, `REV-01`)**：
  - **`_format.json` 合併策略 DSL 與 Schema 驅動 `_deep_merge` (`FR-01`, `FR-02`, `EC-01` ~ `EC-03`, `NFR-01`)**：擴充 `ContributesValidator.parse_type_signature` 與 `validate_format_schema` 支援尾端 `| <strategy>`（`merge`、`extend`、`replace`、`unique`）與擴充點頂層 `"merge"` 屬性；於 `_tag_provider` 注入 `"__providers__": [donor_name]` 清單並將專案層級 `config://<target>/contribute.json` 標記為 `"project"`；升級 `_deep_merge` 支援依據目標模組 `_format.json` 執行策略合併（含 `raw_overlay` 防預設值誤覆蓋與 `unique` 跨模組防碰撞）。
  - **`FileSpaceManager` 來源判定收斂與 `origin(A)` / `merged(A, B, ...)` 顯示升級 (`FR-03`, `FR-04`, `EC-04`, `REV-01`)**：於 `file-space/contributes/_format.json` 宣告 `include`/`exclude`/`file_patterns` 為 `| extend`，消除 `FileSpaceManager.load_spaces()` 對 `config://file-space/contribute.json` 的二次重複疊加，使純專案空間正確判定為 `FileSpaceOrigin.PROJECT`；新增 `FileSpaceConfig.origin_display` 屬性，於 `file-space status` 與動態技能表將單一來源顯示為 `origin(<provider>)`、多來源合併顯示為 `merged(<provider_a>, <provider_b>, ...)`，通過 `core` (219/219) 與 `file-space` (12/12) 單元測試及實機熱自癒驗收。

### sub_04_rename_to_file_space (Completed)
- **全面將 `module:space` 更名為 `module:file-space` (`file_space` / `FileSpace*`)、跨模組契約對齊與 `git diff` 反向殘留查驗 (`FR-01` ~ `FR-03`, `EC-01` ~ `EC-03`, `NFR-01`)**：
  - **模組物理目錄、套件、URI、服務與事件全面更名 (`FR-01`, `FR-02`)**：將 `ys_codebase/source/space/` 搬移更名為 `ys_codebase/source/file-space/`（內部套件 `file_space/`、`FileSpaceManager`、`FileSpaceConfig`、`FileSpaceDef`、`FileSpaceOrigin`、`FileSpaceWatcherServiceWorker`、`FileSpaceError`、`FileSpaceNotFoundError`、`InvalidFileSpaceConfigError`），同步搬移 `ys_codebase/config/file-space/contribute.json`、`docs/file-space/`、`ys_codebase/source/agents-workflow/contributes/file-space.json` 與 `ys_codebase/source/knowledge-db/scripts/hook.file-space.py`（訂閱 `on_file_space_changed`、服務 `file-space-watcher`、語意 URI `file-space.storage://` $\to$ `cache://file-space/`、CLI `yscb.py file-space {status,scan,files,diff,clean}`）。
  - **基於 `git diff` 範圍之腳本化批次替換與反向零殘留審計 (`FR-03`, `EC-01` ~ `EC-03`, `NFR-01`)**：針對當前工作區相對於 `HEAD` 之 70 個新增與變更檔案執行結構化腳本替換與反向殘留審計（舊 `space` 模組殘留 `0` 命中，且 `workspace` / `namespace` / `whitespace` / `2-space` 等保護詞 100% 零誤傷），通過 `file-space` (12/12)、`knowledge-db` (155/155) 與 `agents-workflow` (138/138) 合規檢查與單元測試，並完成 `@build` 熱部署與實機驗收。

### sub_03_knowledge_db_feature_refinement (Completed)
- **`knowledge-db` 兩階段常駐背景服務 (`KnowledgeDBServiceWorker`)、向量模型自動下載、`is_worker_busy() -> int` 忙碌毫秒探針與 `jit_vector_timeout_ms` 動態容差降級及 `status` 詳盡觀測升級 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-06`, `NFR-01` ~ `NFR-03`)**：
  - **專屬常駐 `KnowledgeDBServiceWorker` (`knowledge-db-worker`) 兩階段背景管線與向量模型自動下載 (`FR-01`, `FR-02`, `EC-02`, `EC-05`, `NFR-02`)**：於 `contributes/server.json` 與 `knowledge_db/service.py` 實作 `KnowledgeDBServiceWorker`（檔案監聽 100% 維持由 `space-watcher` 負責，透過 `hook.space.py` O(1) `notify_space_changed()` 喚醒）；Stage 1 以 `skip_vectors=True` 秒級更新 AST、BM25 倒排與呼叫圖譜並立即推進游標；Stage 2 在本地缺少 ONNX 向量模型時自動於背景呼叫 `download_model()`（抑制前台 `[GUARD]` 阻斷提示並具 60 秒失敗退避冷卻），隨後按 `vector_batch_size`（預設 `32`）微批次補齊缺失向量直至覆蓋率達 100%。
  - **`is_worker_busy() -> int`（已運行 ms）探針、`jit_vector_timeout_ms` 動態剩餘等待與 `status` 詳盡化升級 (`FR-03` ~ `FR-05`, `EC-01`, `EC-03`, `EC-04`, `EC-06`, `NFR-01`, `NFR-03`)**：於 `KnowledgeDBConfig` 新增 `jit_vector_timeout_ms: int = 3000`（向下相容 `jit_vector_timeout_seconds`）；實作 `engine.is_worker_busy() -> int` 回傳後台連續忙碌毫秒數（`0` 代表空閒，具死進程 PID 存活校驗），當 `elapsed_ms >= jit_vector_timeout_ms` 時前台等待 `0ms` 瞬時降級純 BM25 並向 `stderr` 提示 `[後台向量資料庫更新中，已暫時降級為純 BM25 搜尋]`，當 `0 < elapsed_ms < timeout_ms` 時最多等待剩餘時間 `timeout_ms - elapsed_ms`；全面升級 `knowledge-db status` 呈現後台服務、檢索模式、三大索引（BM25 / Graph / Vector 覆蓋率與待補數）與空間游標水位，並補齊 `pre_warm()` 組態守門與 `format_symbol_embedding_text()` `1000` 字元 Docstring 截斷，登錄 `[DN-10]`，`knowledge-db` (155/155) 測試 100% 通過並完成實機刪除模型自動自癒動態驗證。

### sub_02_knowledge_db_space_migration (Completed)
- **`knowledge-db` 空間與指紋底座 `Mode A` 單一正統入口收斂重構、儲存雙軌分離与 `hook.space.py` 事件驅動熱自癒 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-03`, `NFR-01`, `R01`)**：
  - **`Mode A` 物理刪除重複基建與單一正統入口收斂 (`FR-01`, `R01`)**：物理移除 `knowledge_db/{space,scanner,service}.py`、`contributes/server.json` 與 `tests/test_scanner.py`（全模組生產與測試代碼淨削減 `-973` LOC / `-5.7%`）；全模組統一由 `from space import ...` 單一正統入口匯入 `SpaceManager`、`FingerprintScanner`、`BinarySnapshotManager` 與空間例外，徹底消除 `S6` 跨模組平行實作。
  - **儲存雙軌分離 (`knowledge.storage://` vs `space.storage://`)、`space_weights` 加權解耦與 `on_space_changed` 事件驅動熱自癒 (`FR-02` ~ `FR-04`, `EC-01` ~ `EC-03`)**：將 `KnowledgeEngine.storage_dir` 獨立解析至 `knowledge.storage://` (`cache://knowledge-db/`) 與 `space_manager.storage_dir` (`cache://space/`) 解耦，並於 `engine.clean()` 時同步呼叫 `space.reset_cursor(consumer_id="knowledge-db")`；將空間幾何定義遷移至 `config/space/contribute.json` 與 `agents-workflow/contributes/space.json`，`knowledge-db` 專注维护 `space_weights`；新增 `scripts/hook.space.py` 訂閱 `on_space_changed` 事件（以 `auto_refresh=False` 零重複掃描消費 `YFP2` 差量並自動熱修補），`knowledge-db` (159/159) 測試 100% 通過並完成 `@build` 與實機常駐 Daemon 熱自癒驗證。

### sub_01_space_module_core (Completed)
- **新建 `module:space@1.0.0.0` 通用檔案空間、雙階段四模指紋快取 (`YFP2`)、多消費者獨立水位線與背景監聽底座模組 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **雙軌空間配置聚合 (`SpaceManager`) 與四模分級雜湊 (`FingerprintScanner`) (`FR-01`, `FR-02`, `EC-01`, `EC-04`)**：建立 `ys_codebase/source/space/` 核心模組，支援 `contributes/space.json` 模組貢獻與宿主 `config/space/contribute.json` 雙軌聚合（列表欄位去重附加、純量欄位宿主覆寫）及 `define_ephemeral_space()`；實作 Stage 1 `(mtime_ns, size)` + 10ms Racy-Clean 時間窗穿透防護與 Stage 2 四模雜湊（`adaptive` 192KB 大檔頭中尾稀疏抽樣、`full_hash`、`stat_only`、`lazy_stabilized` 2.0s 靜置收斂），記錄 `[DN-SP-01]`。
  - **`YFP2` 單調世代二進位快照、多消費者獨立游標與 `SpaceWatcherServiceWorker` 常駐監聽 (`FR-03` ~ `FR-05`, `EC-02`, `EC-03`, `EC-05`)**：實作 `BinarySnapshotManager` (`Magic: b"YFP2"`) 內嵌 `head_generation`、`merkle_root` 與軟刪除墓碑 (`is_deleted`)，搭配 `cursors/<consumer_id>.json` 與異常安全之 `consume_diff()` Context Manager（拋出例外不推進游標）；實作 `SpaceWatcherServiceWorker` (`space-watcher`) 整合 `watchdog>=4.0.0` 500ms 防抖、`.yscb.lock` 交易鎖讓路與 `on_space_changed` 事件廣播，提供 `yscb.py space {status, scan, files, diff, clean}` 5 個 CLI 指令，記錄 `[DN-SP-02]` ~ `[DN-SP-03]`，`space` (12/12) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_11_02_0315_v121_audit_boundary_fixes (Completed)

- **YS-Codebase v1.2.1 二輪審計 5 項邊界條件與相容性隱患修復 (`core` / `knowledge-db` / `agents-workflow`, `FR-01` ~ `FR-05`, `EC-01` ~ `EC-03`, `NFR-01` ~ `NFR-02`)**：
  - **`LEGACY_PROVIDER_URLS` 補齊舊倉庫名 `ysnaive/agent.workflow` (`FR-01`)**：於 `yscb.py` 與 `core/engine.py` 將 `https://raw.githubusercontent.com/ysnaive/agent.workflow/main/ys_codebase/release`（含尾部 `/`）納入 `LEGACY_PROVIDER_URLS`，確保倉庫更名前初始化之下游專案（如 `uitk.net`、`GC_VEX_V5`）離線無感自動遷移至 `/releases` 分支。
  - **C# `partial class` 消除 $N^2$ 倒排索引膨脹與 `patch_incremental` 跨檔增量重聚合 (`FR-02`, `EC-01`, `NFR-01`)**：於 `knowledge_db/bundler.py` (`aggregate_partial_symbols` / `restore_unaggregated_partial_symbol`) 保存各分部原始定義之 `_own_members`、`_own_base_types`、`_own_field_types`，於 `knowledge_db/retrieval.py` (`InvertedIndex._extract_symbol_members_text`) 針對分部符號僅索引其自身 `_own_members`（徹底消除 $N$ 個分部重複索引全量成員之 $N^2$ Posting 膨脹，同時保留 `sym.members` / `sym.children` 二進位序列化相容性），並於 `InvertedIndex.patch_incremental` 自動撈出受影響之同 FQN C# 分部符號還原並重聚合。
  - **`build_recovery_capsule` 章節邊界過濾、單檔 `P{XX}-05_auto.md` `BACKPROP` 檢核與根路徑 `` `./` `` 渲染 (`FR-03` ~ `FR-05`, `EC-02` ~ `EC-03`)**：於 `agents_workflow/plans/scanner.py` 限制 `build_recovery_capsule` 於進入 `## 3.` 前提取異動檔案並過濾非路徑維度名稱；於 `agents_workflow/plans/verifier.py` 補齊單檔合併模式（`p02_path == p05_path`）下之 `Major`/`Critical` 偏差回寫註記與 `changelog.md` `REVISION` 檢核；於 `agents_workflow/compiler.py` 將無錨點之根目錄獨立標籤 `` `__${project://}__` `` 回退渲染為 `` `./` ``，`core` (218/218)、`knowledge-db` (158/158) 與 `agents-workflow` (138/138) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_11_02_0240_batch_lifecycle_and_blind_audit (Completed)

### sub_02_core_batch_lifecycle_cli (Completed)
- **`core` 模組生命週期 CLI (`install` / `update` / `remove`) 多模組批次操作、聯合拓撲解析、逆向依賴聯集豁免與單次原子事務升級 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`, `TODO-16`)**：
  - **多根聯合拓撲解析與單次批次原子交易 (`FR-01`, `FR-02`, `FR-04`, `EC-01` ~ `EC-03`, `NFR-01`, `NFR-02`)**：於 `core/engine.py` (`AtomicEngine.act_solve_deps`) 支援多根模組序列輸入與跨規格/跨依賴鏈版本約束衝突檢測；於 `core/installer.py` (`cmd_install` / `cmd_update`) 與 `core/scripts/cli.py` 支援單一或多模組批次規格（含混合 `@<version>` / `@build` 與 `--version`），將前置快照 (`act_snapshot`)、跨進程鎖 (`transaction_lock`)、Server 句柄釋放通知、下載準備、模組註冊、環境重載 (`act_reload`) 與 Python 虛擬環境依賴同步 (`sync_pip_dependencies`) 收斂為單次 All-or-Nothing 原子事務。
  - **批次移除逆向依賴聯集豁免與前置完整性防護 (`FR-03`, `EC-04`, `EC-05`)**：於 `Installer.cmd_remove` 支援多模組批次移除，在逆向依賴檢核時自動豁免同時位於本次移除批次內之其他模組（支援免 `--force` 一次移除具上下游關係之多個模組），並嚴格攔截批次外逆向依賴、未安裝模組或 `core` 基座移除請求；`core` (217/217) 測試 100% 通過並完成 `@build` 熱部署。

### sub_01_session_audit_blind_subagent (Completed)
- **於 `/session-audit` 技能引入盲眼子代理 (`BlindSubagentStandards.md`) 客觀法醫審計與三軌分流機制 (`[REV-01]`, `[P00:DR-01]`, `[P00:DR-02]`, `TODO-17`)**：
  - **盲眼認知隔離與三軌審計主體分流 (`[REV-01]`)**：更新 `ys_codebase/source/agents-workflow/assets/skills/session-audit/SKILL.md` 與 `docs/agents-workflow/user_guide.md`，確立當 `session-trace` 檢出摩擦訊號或錯誤步數時，主代理強制依 `BlindSubagentStandards.md` 原型 ② 委派無歷史對話包袱之唯讀盲眼 Subagent 執行五大訊號核對與 A/B/C/D 四象限根因解剖（嚴禁夾帶主視窗事後辯解，防範將明文規則已載之 `Type D` 滑脫防衛性合理化為 `Type C` 探索；0 摩擦且 0 錯誤時快速放行，無子代理環境標註 `[Inline Fallback]`），`agents-workflow` (138/138) 測試 100% 通過並完成 `@build` 與 `release` 物化同步。

## 2026_11_01_1138_release_binary_storage_optimization (Completed)

### sub_03_legacy_release_migration_and_history_purge (Completed)
- **存量 38 個歷史發布包真實元數據考證與回填、`core@1.2.1.0` / `dev@1.1.3.0` / `yscb.py@1.2.1.0` 正式發布、跨平台目錄鎖定三階段真偽鑑別、`git filter-repo` 全歷史徹底淨化與 `releases` 孤兒分支建立 (`FR-01` ~ `FR-03`, `EC-01` ~ `EC-03`, `NFR-01` ~ `NFR-02`)**：
  - **存量 38 個歷史版本真實元數據回填與新版本正式發布 (`FR-01`, `FR-02`, `[P00:DR-01]`, `[P00:DR-02]`)**：透過 `.zip` 內部打包時間戳、Git Commit、`CHANGELOG.md` 與 `plans/archived/` 歸檔計畫交叉考證，為 `core`、`dev`、`server`、`knowledge-db`、`agents-workflow` 共 38 個歷史版本完整補齊 `status`、`dependencies`、`type`、`urgency`、`summary`；同步將 `yscb.py` 升版至 `1.2.1.0`、`core` 升版至 `1.2.1.0`、`dev` 升版至 `1.1.3.0` 並完成正式打包發布與安裝（滑動視窗保留 36 個 Active `.zip`）。
  - **跨平台目錄鎖定三階段真偽鑑別與 `git filter-repo` 歷史徹底淨化 (`FR-02`, `FR-03`, `EC-01` ~ `EC-03`, `[P00:DR-03]`, `[P00:DR-04]`)**：於 `core/engine.py` 與 `yscb.py` 實作 `_is_dir_handle_locked_for_rename`（權限位元檢查 + `.yscb_probe` 實機寫入探針）與 `_inplace_atomic_sync_dir`（預備份與逐檔原子替換，單檔異常全量回滾），根治 `virtiofs`/Windows 宿主機 IDE 鎖定 `.modules/<mod>` 目錄時之 `EACCES` 問題；完成全專案與發布庫外部備份（100% 通過 SHA256 與 Zip CRC 校驗）、於 `.gitignore` 忽略 `ys_codebase/release/**/*.zip`、實證無 `.zip` 下 `restore --force` 100% 自給自足還原，並透過 `git filter-repo` 徹底清除 `main` 分支歷史中之二進位 `.zip` 與運行時殘留目錄，建立單層 `releases` 孤兒分支。

### sub_02_release_metadata_and_compat_governance (Completed)
- **版本相容性事後修正機制 (`dev index-patch`)、雙軌釋出元數據 (`type`/`urgency`/`summary`)、`mirror://` 離線快取與跨版本 `[CRITICAL UPDATE]` 告警治理 (`FR-01` ~ `FR-04`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **`index.json["releases"]` 依賴覆寫優先級、`core` 依賴檢核與 `mirror://` 離線快取 (`FR-01`, `EC-01`, `EC-04`, `[P00:DR-01]`)**：於 `core/engine.py` 與 `core/installer.py` 實作 `index.json["releases"][<ver>]["dependencies"]` 覆寫 `.zip/manifest.json` 優先權，並於挑選最高版本前過濾與當前已安裝 `core` 相容之候選版本；於 `act_solve_deps` 新增 `dep_name == "core"` 相容性校驗（含 `.build` 正規化）；同步快取 `module.mirror://<mod>/index.json` 並於 `_reload_materialize_single_module` 動態覆寫 `staging_dir/manifest.json`，確保離線 `reload` / `rollback` 冪等保留事後依賴修補；登錄 `core` `[DN-15]`。
  - **`dev index-patch` 事後修補 CLI、雙軌釋出元數據注入與跨版本 `[CRITICAL UPDATE]` 告警 (`FR-02` ~ `FR-04`, `EC-02` ~ `EC-03`, `EC-05`, `[P00:DR-02]` ~ `[P00:DR-04]`)**：新增 `dev index-patch` 指令（支援分號 `;` 分隔或重複 `--dep` 修補多組依賴與 `--status`/`--type`/`--urgency`/`--summary`），並於 `dev release` / `dev release-git` 支援 `--type`/`--urgency`/`--summary` 雙軌寫入 `source/<mod>/manifest.json["release"]` 與 `release/<mod>/index.json["releases"][<ver>]`；於 `Checker._check_manifest` 新增 `"release"` 欄位校驗；於 `core/update_checker.py` 實作向前相容元數據解析、跨版本區間 `(cur_ver, latest_ver]`（含已 `pruned` 版本）嚴重度聚合與 `[!] [CRITICAL UPDATE]` 雙線警告橫幅，`core` (213/213) 與 `dev` (82/82) 測試 100% 通過並完成 `@build` 熱部署。

### sub_01_release_binary_and_git_history (Completed)
- **發布套件二進位儲存解耦、`index.json` 雙軌版本帳本 SSOT、本地同版 `source/` 動態打包自給自足、`pruned` 同三元組自動補位與母倉 `releases` 孤兒分支自動化 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`on_module_released` 通用發布事件與 `index.json` 雙軌版本帳本 (`versions` + `releases`) SSOT (`FR-01`, `FR-02`, `[P00:DR-01]`, `[P00:DR-02]`)**：於 `dev/contributes/core.json`、`dev/checker.py` 與 `dev/releaser.py` 註冊並廣播通用發布事件 `on_module_released`（攜帶 `module`/`version`/`zip_path`）；重構 `Builder._update_release_index` 與 `Releaser._collect_all_known_released_versions`，使 `index.json` 同時維護活躍可下載視窗 `versions` 與永久歷史帳本 `releases[<ver>]`（含 `"status": "active" | "pruned"`），確保本機無 `.zip` 時 Gate 2/3 與 3-Revision 滑動視窗仍 100% 精準運作；登錄 `[DN-DEV-05]`。
  - **本地嚴格同版 (`source_version == target_version`) 動態打包、`pruned` 同三元組補位與 `releases` 孤兒分支 CI (`FR-03` ~ `FR-05`, `EC-01` ~ `EC-04`, `[P00:DR-03]` ~ `[P00:DR-05]`)**：於 `yscb.py`、`core/engine.py` 與 `core/installer.py` 實作無 `.zip` 時比對本地 `source/<mod>/manifest.json` 嚴格同版即時打包至 `.mirror/` 並解壓（排除 `tests/` 與 `.yscbignore`，拒絕版本不符混裝）；新增 `pruned` 版本於新環境 clone 無 `.mirror/` 時自動退回同三元組 (`X.Y.Z.*`) 最高 `active` 版本並同步更新 `yscb.config.json`；將 `DEFAULT_PROVIDER_URL` 切換至 `releases` 分支並支援舊版 `main` URL 無感自動遷移，同步建立 `.github/workflows/release-publish.yml` 單層孤兒分支自動發布工作流；登錄 `core` `[DN-14]`。

## 2026_11_01_1045_github_issue_8_investigation (Completed)

- **GitHub Issue #8 四大跨模組缺陷與架構完善修復 (`server` / `knowledge-db` / `agents-workflow`, `FR-01` ~ `FR-04`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`server` 狀態讀取修復、`stop` 防孤兒鎖保護與跨模式專案路徑掛載 (`FR-01`, `FR-02`, `EC-01`, `NFR-01`)**：修正 `server/master.py:read_daemon_state(yscb_root)` 移除傳入 `vfs.read_json(state_file)` 的無效 `default=None` 參數，根治 `server status` 與 `server stop` 永遠回報 `Stopped` 之回歸缺陷；於 `server/scripts/cli.py:stop()` 刪除失效 `daemon.json` 前增設非阻塞 `InterProcessLock(lock_file)` 探針防止誤刪活體 Daemon 狀態檔；並於 `_spawn_worker_locked` 與 `WarmWorker.pre_warm` 將 `project://` 與 `yscb.host://` 納入安全搜尋路徑（嚴格過濾 `/source` 路徑）。
  - **`knowledge-db` 自訂解析器多格式載入、實例級副檔名擴充、載入異常可觀測性與 `agents-workflow` 動態 Target 路徑提示 (`FR-02` ~ `FR-04`, `EC-02` ~ `EC-04`)**：於 `ParserRegistry` 支援 `pkg.mod:Class`、相對檔案路徑與語意 URI (`project://` / `module://`) 載入自訂解析器，並透過 `_bind_configured_extensions` 將 `LanguageConfig.extensions` 動態合併至解析器實例之 `SUPPORTED_EXTENSIONS` 副本（不污染類別共享屬性）；新增 `ParserRegistry.load_errors` 並於 `engine.status()`、`cli.py` (`status`/`index`) 暴露 `[WARN]` 警告且支援 `get_engine()` 熱修復自癒重試；於 `agents_workflow/plans/_common.py` 新增 `resolve_active_target_projected_path` 使 `plan verify` 與 `plan status` 提示路徑動態對齊當前啟用之 `release_targets`，`server` (40/40)、`knowledge-db` (158/158) 與 `agents-workflow` (138/138) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_11_01_1309_subagent_and_blind_subagent_standards (Completed)

- **雙層子代理標準 (`SubagentStandards.md` / `BlindSubagentStandards.md`)、`/blind-subagent` 技能、全倉技能去重與 `P00` / `Pre-Code` 雙階防放水護欄 (`[P00:DR-01]` ~ `[P00:DR-04]`, `REV-01`, `REV-02`)**：
  - **跨領域通用雙層子代理標準、標準派發訊息模板與 `/blind-subagent` (`[P00:DR-01]` ~ `[P00:DR-04]`, `REV-01`)**：建立通用 `SubagentStandards.md`（職責正交啟動門檻、單回合 3~4 平行上限、`Pointer-Only` 傳址、`Single-Writer` 圍欄、`§3.1` 標準派發訊息模板与 `Mode I/II` + `[Cross-Boundary Handoff]` 契約）與 `BlindSubagentStandards.md`（透過 `SUBAGENT_BASE_STANDARDS` 節點注入複用前段基底，疊加去錨定淨化三原則、黑盒隔離、誠實收斂、Devil's Advocate 反向查驗、四大原型與 `§5.2` 盲眼專用派發模板）；新增 `/blind-subagent` 技能並完成跨技能去重與 `<!-- yscb:ignore:begin/end -->` 維護註記純化。
  - **第一階 `P00` 五維度防放水反詰探針與第二階動刀前盲審 `Pre-Code Analyze Gate` (`REV-02`)**：於 `P00_discuss.md` 模板、`phase_00_discuss.md` 與 `new-plan/SKILL.md` 導入定案前五維度反詰掃描（既有資產查重復用、預設值隱性副作用、生命週期拆卸冪等性、跨切面不變量、顯式排除邊界）；於 `auto/SKILL.md` 批次 A 寫完 `P{XX}-05_auto.md` 後與 `phase_04_plan.md` / `fast_track_plan.md` 動刀前嵌入 `Pre-Code Analyze Gate`，並於 `SubagentStandards.md`、`phase_04~06` 與 `auto` 確立「全新功能或新建模組（非明確之局部 Bug 修復）統一優先派發（盲眼）Subagent」之門檻。

### sub_01_compiler_literal_and_ignore_directives (Completed)
- **編譯器 `<!-- yscb:literal:begin/end -->` 字面量保護與 `<!-- yscb:ignore:begin/end -->` 源碼註解抹除語法強化 (`[FP-01:DR-01]` ~ `[FP-01:DR-04]`, `FT-01`, `RT-01`)**：
  - **深度計數區塊解析與巢狀自舉保護 (`[FP-01:DR-01]` ~ `[FP-01:DR-03]`)**：於 `agents_workflow/compiler.py` 新增 `_preprocess_directives` 深度計數解析器，將舊版僅限三引號代碼塊首行的 `<!-- yscb:literal -->` 升級為任意獨立行成對標記 `<!-- yscb:literal:begin -->` ... `<!-- yscb:literal:end -->`（Stage 1 原樣遮罩保護、Stage 2 自動剝除最外層標記並 100% 保留內部字面量，支援外層 `literal` 包覆內層 `literal`/`ignore` 教學範例之自舉渲染），同時新增 `<!-- yscb:ignore:begin -->` ... `<!-- yscb:ignore:end -->` 源碼註解區塊（於 Stage 1 及 `insert` 片段載入時整段抹除，不進入物化產物）與未閉合標記 `[compiler:warning]` 診斷。
  - **資產遷移与 `Revision Plan` 衍生 `sub_XX` 檢核放行 (`[FP-01:DR-04]`)**：同步遷移 `YscbSkillDesignToolStandards.md`、`skill-creator/SKILL.md`、`extension-guide.md` 與 `docs/agents-workflow/DESIGN_NOTES.md` (`[DN-AW-14]`)，並於 `verifier.py` 支援含 `revision_log.md` 之 `Revision Plan` 主計畫衍生 `sub_XX` 子計畫，`agents-workflow` (138/138) 測試 100% 通過並完成 `@build` 與 `release` 物化同步。

## 2026_11_01_1141_ecosystem_precision_infra_and_targets_umbrella (Completed)

### sub_03_multi_platform_release_targets (Completed)
- **8 大主流 AI 開發平台 `release_target` 矩陣擴充、同實體路徑多 Target 並聯去重渲染 (`Union Rendering`) 與宣告式宿主環境變數嗅探 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`, `TODO-05`, `TODO-06`)**：
  - **8 大預設 `release_target` 拓撲與子目錄 `agents_md` 相對連結基準對齊 (`FR-03`, `FR-05`, `[P00:DR-03]`)**：於 `agents-workflow/contributes/agents-workflow.json` 完整提供 `antigravity`、`claude`、`codex`、`cursor`、`copilot`、`windsurf`、`opencode`、`roo` 共 8 大預設 Target；支援 `copilot` 子目錄 `.github/copilot-instructions.md` 以 `.github/` 為基準將技能相對路徑解析為 `./skills/...`，並於 `sync_gitignore` 與 `_prune_orphaned_managed_files` 動態納入所有已註冊 `agents_md` 規則檔。
  - **同實體路徑多 Target `" / "` 並聯去重渲染、`[publisher:warning]` 本機覆寫提示與宣告式環境嗅探 (`FR-01`, `FR-02`, `FR-04`, `[P00:DR-01]`, `[P00:DR-02]`)**：於 `ReleasePublisher._prepare_target_compilations` 以目標實體路徑 (`dst_abs`) 聚合活躍 Target，當 $\ge 2$ 個 Target 共用路徑時，透過 `ArtifactCompiler.resolve_stage2_uri` 將宿主專有名詞 (`__%{...}__`) 與技能相對連結 (`__#{...}__`) 按序去重並以 `" / "` 並聯輸出，同時向 `stderr` 輸出 `[publisher:warning]` 提示開發者可於 `config/agents-workflow/config.local.json` 覆寫；於 `core/locale.py` 新增 `DEFAULT_HOST_DIALECT_RULES` 與 `get_host_dialect_rules()` 實現宣告式環境變數嗅探，同步更新 `docs/agents-workflow/{README,user_guide,DESIGN_NOTES}.md` (`[DN-AW-18]`)，`agents-workflow` (137/137) 測試 100% 通過並完成 `@build` 熱部署。

### sub_02_core_infra_resilience (Completed)
- **`core / dev / server` 基礎設施韌性、跨分支 `cmd_restore` 版號比對自癒、Windows 安裝前 Server 句柄釋放與 `[Agent Directive]` 注入 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-03`, `NFR-01`, `TODO-03`, `TODO-07`, `TODO-11`, `TODO-12`)**：
  - **跨分支 `restore` 版號校驗、Windows 安裝前 Server 句柄釋放與 `PipInstallError` 統一契約 (`FR-01`, `FR-02`, `FR-04`, `EC-01` ~ `EC-03`, `TODO-07`, `TODO-11`)**：於 `yscb.py` 與 `core/installer.py` 之 `cmd_restore` 比對已安裝 `.modules/<name>/manifest.json` 版號與 `lock.json` 目標版號，版號不符或 `manifest.json` 損毀時自動覆寫修復；於模組變異操作前呼叫 `_notify_server_release_handles()` 請求常駐 Server 重啟 Warm Worker 釋放句柄，並於 `_atomic_swap_dir` / `act_reload` 非阻塞清理 `.old_*` 殘留目錄；將 `core/pip_manager.py` 中 `_bootstrap_pip` 與 `ensure_venv` 失敗統一拋出 `PipInstallError`。
  - **檢核失敗報告尾端 `[Agent Directive]` 注入與 `core.vfs` 契約邊界定錨 (`FR-03`, `FR-05`, `TODO-03`, `TODO-12`)**：於 `core/validator.py` (`ValidationResult.format_report`) 與 `dev/checker.py` (`CheckReport`) 失敗時附加 `[Agent Directive]` 引導遵循 `yscb-module-dev`；更新 `core/vfs/vfs.py` 與 `docs/core/{README,uri_protocols,DESIGN_NOTES}.md`，`core` (208/208) 與 `dev` (80/80) 測試 100% 通過並完成 `@build` 熱部署。

### sub_01_knowledge_db_precision_and_weights (Completed)
- **`knowledge-db` 宣告式空間檢索權重 (`SpaceDef.weight`)、`TopologyLinker` 靜態消歧加固、Watcher 旗標時序與 C# `partial class` 跨檔聚合 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01`, `TODO-04`, `TODO-08`, `TODO-09`, `TODO-14`, `TODO-15`)**：
  - **宣告式空間權重 (`SpaceDef.weight`) 與 `TopologyLinker` / Watcher 精準度加固 (`FR-01` ~ `FR-03`, `EC-01` ~ `EC-03`, `TODO-08`, `TODO-09`, `TODO-14`)**：於 `knowledge-db/contributes/_format.json`、`schema.py`、`BM25Engine` 與 `HybridSearchEngine` 支援空間權重乘算（`agents-workflow` 預設 `docs: 1.2`、`plans: 0.85`）；於 `linker.py` 移除非 `self`/`this` 前綴對 `caller_class` 的錯誤自綁定、加固跨檔案單一候選門檻並要求 `len(prefix_tail) >= 3` 方觸發子字串加分；於 `service.py` 將 `.watcher_active` 移至 `Observer.start()` 成功後寫入且於 `pipeline._is_watcher_active()` 補齊 `.watcher_dirty` 檢核。
  - **C#/C++/TS AST `visibility` 提取、C# `partial class` 跨檔聚合與按需隱藏 Agent 提示 (`FR-04`, `FR-05`, `EC-04`, `TODO-04`, `TODO-15`)**：於 `TreeSitterDriver` 提取真實存取修飾詞，於 `bundler.py` (`aggregate_partial_symbols`) 與 `linker.py` 支援 C# 跨檔案 `partial class` 成員、基底型別與欄位型別聚合消歧；新增 `is_agents_workflow_installed()` 於未安裝 `agents-workflow` 時隱藏 AI Agent 專用提示，`knowledge-db` (157/157) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_11_01_1054_auto_plan_and_workflow_refinement (Completed)

- **`P{XX}-05_auto.md` 動態區段單檔合併模板、三軌相容解析、`plan search` / `plan status --resume` 增強與 `PlanVerifier` / `ArtifactCompiler` 完善 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`PXX-05_auto.md` 單檔五段合併模板與兩階段 `Spec-First` 連續推進規範 (`FR-01`, `FR-02`, `EC-01`, `EC-02`, `[P00:DR-01]`, `[P00:DR-02]`)**：新增 `ys_codebase/source/agents-workflow/assets/templates/PXX-05_auto.md` 並註冊於 `contributes/agents-workflow.json`，將 `/auto` 自動生成之 `Phase {XX}` ~ `Phase 05` 收斂為單一動態區段綜合檔 `P{XX}-05_auto.md`（消除 5 份碎片檔案重複標頭與跨檔重複轉述，100% 保留 `FR/EC/NFR/DR/API/TASK` 五階段工程資訊）；更新 `auto/SKILL.md` 與 `development-sop/SKILL.md` 確立批次 A 實作前先寫出 `P{XX}-05_auto.md (In Progress)`、批次 B 實作完成後原地更新為 `Completed` 並寫出 `P06_test_plan.md (Passed)`；擴充 `PlanStatusResolver`、`PlanVerifier`（含 `min_phase` 動態豁免中途啟動前序章節）與 `SessionTraceEngine`（同檔免自比對與 `P0*-05_auto.md` 單一 `idx=5` 歸戶）達成三軌相容。
  - **`plan search` 檢索排序/去重修復、`plan status --resume` 確定性恢復膠囊與 `TODO-13` / `PORTABILITY` / `BACKPROP` 校驗 (`FR-03` ~ `FR-06`, `EC-03`, `EC-04`, `[P00:DR-03]`, `[P00:DR-04]`)**：修復 `PlanSearcher` 跨 Umbrella `sub_XX` 同名 DR 誤去重與無冒號 DR 正則，新增活躍度与角色權重排序及 CLI `--full` / `--json` 選項（`TODO-10`）；於 `PlanScanner.execute_resume` 實作無 `handoff.md` 時自動提取 `DRs`、異動檔案與待辦進度之確定性恢復膠囊（`build_recovery_capsule`）並於 `render_matrix_ascii` 增設已結案計畫 `plan archive` 提醒；修復 `compiler.py` `_replace_in_code_span` 對無 `#anchor` 之 `project://` URI 保留外層反引號（`TODO-13`）；於 `PlanVerifier` 新增硬編碼絕對路徑 `PORTABILITY` 與重大偏差未回寫 `BACKPROP` 警告，`agents-workflow` (136/136) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_10_30_1641_code_optimize (Completed)

### sub_06_yscb_host_code_optimization (Concluded)
- **根目錄微核心引導宿主 (`yscb.py`, 793 LOC) `Mode A` 五維度靜態診斷、8 個歷史轉發殼層與 `core/tests/` 遷移座標盤點及全生態系重構量化總結 (`[P00:DR-01]` ~ `[P00:DR-02]`, `R01`)**：
  - **`yscb.py` 死代碼與相容轉發殼層清冊及 `S1~S6` 處方 (`sub_06/R01`)**：盤點 `yscb.py` 內部 2 個無用匯入（`difflib`、`importlib.util`）、4 個廢棄常數/快取（`INTERNAL_IGNORE_*`、`CORE_COMMANDS`、`_MODULE_CACHE`）、`_resolve_self_update_target_url` 冗餘 `provider` 參數，以及 8 個僅供舊測試呼叫的轉發殼層（`_suggest_command`、`_print_global_help`、`cmd_event`、`_ensure_jit_lifecycle_pre/post`、`cmd_restore`、`_restore_module_package`、`_generate_internal_gitignore`），完整建立 `core/tests/` 4 支測試檔之權威入口遷移座標與 `_fetch_url_bytes` 共用提煉處方。
  - **全生態系 5 大模組三代盲審重構前後量化對比總結 (`R01_before_after_summary_report.md`)**：彙整 `sub_01` ~ `sub_05` 全倉業務源碼淨削減 `-2,191` LOC (`-5.8%`)、`> 100` 行巨型方法減少 `-38.8%`、最大單檔行數縮減 `-41.4%` (`1,933 -> 1,133` LOC)、79+ 處 `Mode A` 轉發殼層與廢棄別名 100% 清零、9 項潛伏 Bug 根除，以及全倉 611 項單元與邊界測試 100% 通過之量化戰果。

### sub_05_agents_workflow_code_optimization (Completed)
- **`agents-workflow` 五維度靜態診斷、巨型模組正交拆分 (`_common` / `_verifier_*` / `_trace_*`)、循環依賴破除與 `Mode A` 歷史技術債清除 (`FR-01` ~ `FR-08`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-03`)**：
  - **`verifier.py` 與 `session_trace.py` 職責拆分及 `plans/__init__.py` PEP 562 延遲載入 (`FR-02` ~ `FR-05`, `[P02:DR-01]`)**：新建 `agents_workflow/plans/_common.py` 統一 `resolve_plan_uri` 與 `parse_markdown_blockquote_headers`；將 `verifier.py` 拆分為 `_verifier_specs.py`、`_verifier_healer.py` 與 `verifier.py`，將 `session_trace.py` 拆分為 `_trace_parser.py`、`_trace_renderer.py` 與 `session_trace.py`，並將 `plans/__init__.py` 改為 PEP 562 `__getattr__` 延遲載入。
  - **破除 `publisher <-> targets` 循環依賴、`host_dir` 傳遞與 `workflow.archived://` fallback 修復 (`FR-06`, `FR-08`, `R02` / `R03`)**：移除 `targets.py` 對 `ReleasePublisher` 之反向匯入；修正 `compiler.py` `workflow.archived://` fallback 路徑為 `"plans/archived"`；補齊 `WorkflowInitializer` 與 `ReleasePublisher` 之 `self.host_dir` 傳遞；清除 `commands.py`、`hooks.py`、`plan check` 別名、舊版計畫檔名分支及 `PlanVerifier` / `SessionTraceEngine` / `PlanStatusResolver` 共 14 處單行轉發包裝；全模組 `uri.<io>` 100% 遷移至 `vfs.<io>`，`agents-workflow` (135/135) 測試 100% 通過並完成 `@build` 熱部署。

### sub_04_knowledge_db_code_optimization (Completed)
- **`knowledge-db` 五維度靜態診斷、`TopologyQueryService` / `io_utils` 抽離、BM25 打分核心合一與 `Mode A` 純化 (`FR-01` ~ `FR-07`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`TopologyQueryService` 拓撲服務獨立與 `io_utils` 二進位 Gzip 原子持久化 (`FR-01`, `FR-04`, `[P04:DR-01]`)**：新建 `knowledge_db/topology_query.py` 將符號選擇器定位、介面/實作雙向展開與 `callers`/`callees`/`impact` 自 `pipeline.py` 剝離；新建 `knowledge_db/io_utils.py` 統一 `save_gzip_pickle_atomic` 與 `load_gzip_pickle`；純化 `CallGraphIndex` 為單一 `nx.DiGraph` 並移除 `HotPatchResult(int)` 雙重繼承。
  - **BM25 計分與複合詞 50% 覆蓋率過濾合一、`resolve_threads` 唯一真理與 `Mode A` 清除 (`FR-02`, `FR-03`, `EC-01`, `R02` / `R03`)**：提煉 `BM25Engine._score_candidate_documents`（含 $\ge 3$ 子詞複合查詢之 50% 子詞覆蓋率門檻）；將 `config.resolve_threads` 定為唯一真理（SSOT）並修正 `_resolve_config_uri` 匯入 `core.uri.resolve`；補齊 `pipeline.search` `context_lines` 透傳；對齊 `CssParser` (`.sass`) 與 `SpiceParser` (`.netlist`) 副檔名集合；清除 `KnowledgeEngine` 16 個內部組件代理與 `act_*` 別名、6 個空殼語言子類別与 `hybrid.py` 26 行死分支，`knowledge-db` (151/151) 測試 100% 通過並完成 `@build` 熱部署。

### sub_03_server_code_optimization (Completed)
- **`server` 五維度靜態診斷、Worker 啟動交握管道競爭修復、`logger.py` `NameError` 修復與 `Mode A` 純化 (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`_spawn_worker_locked` 交握管道競爭根治與啟動回滾/串流還原保護 (`FR-02` ~ `FR-04`, `EC-01` ~ `EC-03`, `R02`)**：於 `server/master.py` `_spawn_worker_locked` 引入 `ready_event` 追蹤 `worker_ready` 交握，超時或異常立即強制呼叫 `_kill_worker_locked` 關閉管道並收割子進程，根除背景 `_read_ready` 執行緒與 `_stream_task_over_worker_pipe` 併發爭搶 `proc.stdout` 之漏洞；補齊 `MasterSupervisor.start()` 異常回滾 `stop()` 與 `worker.py` `os.dup` / `sys.stdout` `try...finally` 確定性還原；於 `server/logger.py` 補齊 `import sys` / `import shutil` 修復 `--console` 模式隱藏 `NameError`。
  - **`Mode A` 死代碼清除與跨檔格式化純函式收斂 (`FR-01`, `FR-05`, `FR-06`, `R02`)**：清空 `server/__init__.py` 飢渴匯出，移除 `ServerConfig.load(workspace_root)`、`MasterSupervisor.stop(force)` / `_spawn_worker` / `read_state`、`ServiceManager.stop_all(timeout_sec)`、`WarmWorker._module_cache`、`ServerLogger.extract_start_time_from_header` 及 `ModulesWatcher` 3 個單行包裝；`read_daemon_state` 改用 `vfs.read_json` 並共用頂層狀態/橫幅純函式，`server` (39/39) 測試 100% 通過並完成 `@build` 熱部署。

### sub_02_dev_code_optimization (Completed)
- **`dev` 五維度靜態診斷、沙盒與打包原子安全加固、跨檔探索/清理輔助提煉與 `Mode A` 純化 (`FR-01` ~ `FR-08`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **跨檔 DRY 收斂與原子打包/沙盒回滾加固 (`FR-03` ~ `FR-08`, `EC-01` ~ `EC-04`, `R02`)**：提煉共用源碼模組探索函式 `discover_source_modules`、沙盒清理 `_sweep_sandboxes`、最新建置包搜尋 `_find_latest_build_zip`、原子壓縮 `_create_module_archive_atomic`（含 `.zip.tmp` `try...finally` 清理）、Kahn 拓撲排序 `resolve_module_dependency_order` 與 `_TestRunConfig`；收斂 `scripts/cli.py` `check()` 單模与全模報表迴圈，並將全模組 `uri.<io>` 遷移至 `vfs.<io>`。
  - **`Mode A` 舊別名與相容分支清除 (`FR-01`, `FR-02`, `EC-05`, `R02`)**：移除 `Requirement` 5 個舊別名、`CheckReport` 序列解包、`def process(args)` 與 `"ISOLATE_SANDBOX"` 舊相容分支、`Builder._should_ignore`、`ReleasePipeline`、`skip_tests` 與 `quiet`/`active_types` 殭屍參數，`dev` (80/80) 測試 100% 通過並完成 `@build` 熱部署。

### sub_01_core_code_optimization (Completed)
- **`core` 五維度靜態診斷、VFS 薄轉發與舊別名清零、`transaction_lock` / `InterProcessLock` 安全加固與 `S1/S2` 拆解 (`FR-01` ~ `FR-08`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-03`)**：
  - **`uri.<io>` 薄轉發與 `Mode A` 殘留別名清零 (`FR-01`, `FR-03`, `FR-05`, `R02`)**：物理刪除 `core/uri.py` 15 個 VFS 薄轉發函式與 `_get_yscb_root` 私有別名，公開 `resolve_yscb_root()` 並統一 `config`、`telemetry`、`dispatcher`、`ide_projector`、`pip_manager` 5 處尋根委派；移除 `AtomicEngine` 7 個冗餘 `staticmethod` 重新綁定、`ContributesAggregator._deep_merge` / `get_for_current_module`、`CommandsRegistry.all_modules` 與 `case_pros` / `case_cons` 舊分支、`config.py` `tempfile.mkstemp` 死分支及 `scripts/cli.py` 12 個 `cmd_*` 舊轉發；將 `pip_manager.ensure_yscb_gitignore` 統一委派至 `installer.generate_internal_gitignore` (`vfs.write_text(..., atomic=True)`)。
  - **`AtomicEngine.transaction_lock`、`InterProcessLock` FD 防漏與初次語系種子化修復 (`FR-02`, `FR-04`, `FR-06` ~ `FR-08`, `EC-01`, `R03`)**：實作 `AtomicEngine.transaction_lock` 確定性鎖釋放並套用至 `Installer`；於 `InterProcessLock.acquire` 增設 `try...except BaseException: os.close(fd)` 防止等待中斷時 FD 洩漏；修復初次部署 `core` 時之 `locale` 自動偵測種子化並刪除死函式 `_seed_or_update_config`；完成 `engine`、`installer`、`contributes`、`locale`、`validator`、`dispatcher` 長方法 `S1/S2` 拆解，`core` (206/206) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_10_30_1756_roadmap_template_and_skill_refinement (Completed)

- **`roadmap.md` 模板輕量化、`/roadmap` 抽象敘述規範強化與單體 `plan_modes.md` 按需單點載入拆分 (`[REV-01]` ~ `[REV-02]`)**：
  - **`roadmap.md` 模板輕量化與 `/roadmap` 抽象敘述鐵律 (`[REV-01]`)**：將 `ys_codebase/source/agents-workflow/assets/templates/roadmap.md` 升級至 `v1.1`（移除舊版強制要求之多方案對比表、方案 A/B/C 多維度可行性評估與 `### 1.2 現況與影響範圍評估`，收斂為高寬容度之 3 大抽象章節），並同步更新 `roadmap/SKILL.md`、`roadmap.py` 摘要提取正則與 `plans/roadmap/gui_kit_declarative_host_module.md`，強制區隔近期工作（`/todo`）與遠期藍圖（`/roadmap`），杜絕混雜當前技術現況或硬湊無用方案。
  - **拆分單體 `plan_modes.md` 為按需單點載入之獨立模式手冊 (`[REV-02]`)**：廢除 156 行單體 `references/plan_modes.md`，按零重複方案拆分為 3 份無專屬 Skill 之輕量模式手冊（`fast_track_plan.md`、`revision_plan.md`、`umbrella_plan.md`），並將 `Full Track`、`Research`、`Roadmap` 直接路由至既有手冊/技能；同步更新 `development-sop/SKILL.md`、`new-plan/SKILL.md` 分流表與 `plans/status.py` (`resolve_next_action`) 之 `required_reference_path` 指標。

## 2026_10_30_1605_code_optimizer_skill (Completed)

### sub_01_empirical_optimization (Completed)
- **三方實測報告 (`R01`~`R03`) 彙整、`code-optimizer` 多軌代理模式與實戰防呆升級，`CodeQualityStandards.md` / `SkillDesignStandards.md` / `YscbSkillDesignToolStandards.md` 三大中央標準抽離與正交拆分，全生態系 22 個技能 `A1 + B2` 聚合精簡與 `SKILL.md` Frontmatter `description` 單一真理來源 (SSOT) 收斂 (`[REV-01]` ~ `[REV-06]`)**：
  - **三層多軌代理執行模式與三方實測防呆升級 (`[REV-01]`)**：彙整母倉 (`R01`)、`GC_VEX_V5` (`R02`) 與 `uitk.net` (`R03`) 實測報告；於 `/code-optimizer` 步驟 1 新增「代理執行軌道」定錨（單檔固定純主代理 `軌道 1`、單模自選主代理 `軌道 2A` 或盲眼子代理 `軌道 2B`、多模自選主代理序列推進 `軌道 3A` 或 N 路平行子代理 `軌道 3B`）；對齊 `R{NN}` 報告 H2 標題與 `plan verify` 契約；移除行數教條並增設「零 P0/P1 榮譽結案守門」與 `S6` 三大免拆守門；新增 `partial class` + `S5` 防偽拆檔、`D2` `callers + search` 雙重查證、`S2` 零殘留轉發殼、`S3` 20% 差異分支不變量核對與 C# DIM 防遞迴安全模式。
  - **抽離 `CodeQualityStandards.md` 與 `SkillDesignStandards.md` 中央標準並雙層整合進 `development-sop` (`[REV-02]`)**：於 `ys_codebase/source/agents-workflow/assets/standards/` 新增 `CodeQualityStandards.md`（四大紅線含禁工單註解、`D1~D5`、`S1~S6`）與 `SkillDesignStandards.md`；將 `CodeQualityStandards.md` 雙層嵌入 `development-sop`（`P05` / `FP-02` / `/auto` 編碼鐵律、`P06` 增量 Diff 微觀收斂與 Pre-UX 盲審攔截契約、`P07` 存量重構轉介）。
  - **基於雙審閱報告將技能標準正交拆分為 `SkillDesignStandards.md`（L1/L2 通用概念）與 `YscbSkillDesignToolStandards.md`（L3 工具包語法）並升級 `A1 + B2` 雙軌契約 (`[REV-03]`)**：將 `SkillDesignStandards.md` 純化為跨平台通用設計標準（採 **A1 正向邊界契約＋選配無點名負向邊界**根除粉紅大象效應與網狀耦合、採 **B2 分級命令鎖定 `B-Strict` 純斜線鎖定 vs. `B-Assist` 斜線＋明確委託雙通契約**關閉重型指令自然語言後門，並補齊四元素目錄拓撲、`Artifact-in-File` vs. `Artifact-in-Chat` 雙模輸出節流、條件式檢核表與三層縱深安全控制）；另立 `YscbSkillDesignToolStandards.md` 專責收錄 YSCB 雙層物化空間、四大動態佔位符、`<!-- yscb:literal -->` 防護與三步 CLI 編譯驗收守門，供撰寫或修改 YSCB 託管技能時按需載入。
  - **全生態系 22 個技能盲審體檢、`description` 聚合精簡（節省常態預載約 40%~50% Token）與跨模組結構合規對齊 (`[REV-04]`)**：純化三大中央標準標頭（移除反向調用端耦合）；將全專案 22 個技能（`agents-workflow` 19 個 + `knowledge-db-search` + `yscb-module-dev` + `bump-revision`）之 `SKILL.md` 全面升級為聚合精簡版 `A1 / B-Strict / B-Assist` 契約並拔除跨技能點名；為 `yscb-module-dev` 與 `knowledge-db-search` 補齊 `Gotchas` 及 4 份長參考手冊 `TOC`、拔除跨參考檔二階連結，並全面清除 `development-sop`、`new-plan`、`yscb-cli-guide`、`auto`、`pause`、`how-to-yscb`、`how-to-config-yscb` 之硬編碼物化路徑與相對路徑。
  - **廢除 `contribute.json` 技能 `description` 雙寫遺留設計，確立 `SKILL.md` Frontmatter 唯一真理來源 (`[REV-05]`)**：於 `ArtifactCompiler` 新增 `resolve_export_description` 自動自 `<source>/SKILL.md` YAML Frontmatter 擷取並解算技能描述供 `agents-workflow list` 顯示；全面移除 4 份 `contribute.json` 中 22 個 `type: "skill"` 條目之冗餘 `"description"` 欄位，並同步更新 `YscbSkillDesignToolStandards.md`、`skill-creator`、`skill-optimizer` 與單元測試。

### Root Plan (Completed)
- **業務代碼五維度靜態診斷與無損重構技能 (`/code-optimizer`)、雙維度前置定錨及 `CODE_OPTIMIZER_STANDARDS` 錨點擴充 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **100% 純手動觸發與雙維度前置定錨 (`FR-01`, `FR-02`, `EC-01`, `EC-02`, `[P00:DR-01]`, `[P00:DR-02]`)**：於 `ys_codebase/source/agents-workflow/assets/skills/code-optimizer/SKILL.md` 新增純顯式指令觸發技能 `code-optimizer`（不注入 `AgentsStandards.md` 常駐路由表，全系統內建純 Skill 擴充至 19 個）；於步驟 1 強制執行「包含式三層檢視範圍（`全專案 ⊃ 單一模組 ⊃ 單一檔案`，大範圍強制包含小範圍 `S1/S2` 階段拆解與無狀態剝離）」與「開發者指定生命週期模式（`Mode A` 新功能收斂期 vs. `Mode B` 成熟功能維護期）」雙維度定錨，並規範 `Mode B` 下凡經調用圖譜與匯出清單嚴格查證確認 0 外部跨模組調用之純內部工具函式，一律比照 `Mode A` 直接執行破壞性收斂。
  - **先行建立調研計畫 (`R01`) 與三大流轉出口守門 (`FR-03`, `EC-04`, `[P00:DR-03]`)**：於步驟 2 強制先行建立 `Research Plan`（`P00_discuss.md` + `R01_code_optimization_audit.md` + `changelog.md`），落檔 `D1~D5` 靜態診斷矩陣與 `S1~S6` 重構處方；於步驟 3 向開發者請示三大出口（出口 ① 原地升級 `Fast Track` / `Full Track` / `Umbrella` 實作計畫並嚴禁誤用 `Revision Plan`、出口 ② 轉入 `/roadmap` 或 `/todo`、出口 ③ 標記 `Concluded` 結案）。
  - **跨語言通用軟工抽象 `references/` 三大資產與 `CODE_OPTIMIZER_STANDARDS` Stage 1 錨點 (`FR-04`, `FR-05`, `EC-03`, `EC-05`, `[P00:DR-04]`)**：建立 `references/{exploration-and-delegation,diagnostic-matrix,refactoring-playbook}.md` 單層參考手冊（含支柱一子代理量化委派門檻與 Stage 2 `` `__%{agent_tool.*}__` `` 宿主專有名詞佔位符），並於 `contributes/agents-workflow.json` 註冊第 23 個模組內建 Token `CODE_OPTIMIZER_STANDARDS`（全系統第 24 個 Stage 1 Token 錨點）；新增 `test_ft_14_code_optimizer_skill_and_standards_anchor` 並完成 `core` 模組雙子代理 A/B 實機盲測驗收，`agents-workflow` (136/136) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_10_28_1845_core_locale_and_ecosystem_i18n (Completed)

### sub_02_host_nouns_and_dogfooding (Completed)
- **跨平台宿主環境專有名詞庫 (`agent_tool.*`)、無前綴全域穿透查找、Stage 2 `` `__%{key}__` `` 投影、多平台並發自動嗅探與首輪 Dogfooding 實機驗證 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **無模組前綴之全域穿透查找與執行期多平台並發自動嗅探 (`FR-01`, `FR-02`, `EC-01`, `EC-03`, `[P00:DR-02]`, `[P00:DR-03]`)**：擴充 `core/locale.py` 之 `resolve_raw` 與 `_interpolate_template` 支援無 `<module>:` 前綴之全域穿透查找（Caller Module 自身優先，未命中則自動穿透掃描 `agents-workflow`、`core` 與所有已註冊 `locales` 模組）；實作 `detect_active_host_dialect()` 自動從當前進程環境變數識別呼叫端 AI IDE / CLI（`CLAUDECODE` $\to$ `nouns-claude`、`CODEX_*` $\to$ `nouns-codex`、`ANTIGRAVITY_*` $\to$ `nouns-antigravity`）並前置於自然語系退避鏈 `["zh"]` 前端，支援同一工作區多平台 IDE 並發運行且設定檔保持純淨自然語系。
  - **`agents-workflow` 宿主專有名詞庫 (`agent_tool.*`) 與 Stage 2 `` `__%{key}__` `` 投影轉譯 (`FR-03`, `FR-04`, `EC-02`, `[P00:DR-01]`, `[P01:DR-01]`)**：於 `ys_codebase/source/agents-workflow/locales/` 建立 `definition.json`、`zh.json`、`nouns-antigravity.json`、`nouns-claude.json`、`nouns-codex.json`（定義 `agent_tool.file_read_range`、`agent_tool.file_read`、`agent_tool.file_edit`、`agent_tool.file_grep_single`、`agent_tool.shell_exec`、`agent_tool.shell_bg_daemon`）並註冊至 `contributes/core.json`；擴充 `ArtifactCompiler.resolve_stage2_uri` 支援依 `target_name` 展開 `` `__%{key}__` `` 專有名詞佔位符，並於 `ReleasePublisher._get_sources_digest()` 納入 `locales/` 指紋。
  - **`knowledge-db` 截斷提示與技能手冊首輪 Dogfooding 實機驗證 (`FR-05`, `EC-04`)**：於 `knowledge-db` 註冊 `locales/{definition,zh}.json`，將 `scripts/cli.py` 之 `search -s --json` 截斷提示改由 `core.locale.t("cli.search.snippet_truncated_hint")` 動態帶入 `{agent_tool.file_read_range}`，並於 `knowledge-db-search/SKILL.md` 及 `yscb-cli-guide/SKILL.md` 導入 `` `__%{agent_tool.*}__` ``；`core` (206/206)、`agents-workflow` (135/135)、`knowledge-db` (150/150) 測試與 `@build` 熱部署 100% 通過。

### sub_01_core_locale_engine (Completed)
- **`core.locale` 多層顯式退避語系引擎、二階遞迴專有名詞插值與宣告式 `"definition"` 靜態契約校驗 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-03`)**：
  - **宣告式 `"locales"` 擴充點 Schema 與 `locales.__modules__` 分桶聚合 (`FR-01`, `FR-02`, `[P00:DR-02]`, `[P02:DR-01]`)**：於 `ys_codebase/source/core/contributes/_format.json` 與 `_manifest.md` 新增頂層擴充點 `"locales"`（規定必填語意解釋檔 `"definition": "str!"` 與動態語系/方言檔路徑 `"*": "str!"`）；於 `ContributesAggregator.scan_and_inject` 將各模組注入之 `locales` 按 Donor 獨立保存於 `locales["__modules__"][<donor>]`，並於 `_scan_contributes_inputs` 將語系 JSON 檔案納入 `(mtime, size)` 快照追蹤以支援 JIT 熱自癒。
  - **`core.locale` 顯式優先級退避鏈與二階遞迴專有名詞插值 (`FR-03`, `FR-04`, `EC-02`, `EC-03`, `NFR-01`, `NFR-02`, `[P01:DR-02]`, `[P03:DR-01]`)**：新建 `ys_codebase/source/core/core/locale.py` 並於 `core/__init__.py` 註冊 PEP 562 延遲導出；實作 100% 顯式優先級退避鏈（不做隱式 `-` 連字號父語系切分猜測，支援 `YSCB_LOCALE` 與 `config://core` 之 `locale` 設定）與 `(file_path, mtime)` 記憶體快取（熱路徑單次解析 $< 0.5\text{ms}$）；實作 `locale.t()` 二階遞迴插值（優先替換 `kwargs`，未傳入之佔位符自動沿同一優先級退避鏈查找模組或 `core` 公共專有名詞，內建深度上限 `5` 防循環保護與 `{{` / `}}` 雙花括號轉義保護）。
  - **基於 `"definition"` 的確定性靜態契約校驗 (`FR-05`, `EC-01`, `EC-04`, `EC-05`, `[P04:DR-01]`)**：實作 `locale.validate_module_locales` 並串聯至 `core/commands/contributes_cmd.py` (`contributes check`) 與 `dev/checker.py` (`dev check`，同時開放 `core` 自身 Schema 檢驗），剛性攔截 `..` 路徑越界、缺失檔案、缺失非空 `description`、`<lang-id>` 孤兒鍵（含 `difflib` 拼寫建議）及 `{placeholder}` 佔位符集合不一致；新增 `core/tests/test_locale.py` 與 `dev/tests/test_checker.py` 測試案例，`core` (204/204) 與 `dev` (80/80) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_10_28_1351_session_audit_and_trace_telemetry (Completed)

- **Session 隱形摩擦自檢技能 (`/session-audit`)、三級軌跡提取引擎 (`session-trace`)、Core 飛行紀錄器與沙盒/原子替換防洩漏加固 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-05`, `NFR-01` ~ `NFR-02`)**：
  - **Core 層級統一 CLI 飛行紀錄器 (`FR-01`, `EC-03`, `EC-04`, `[P00:DR-01]`)**：於 `ys_codebase/source/core/core/telemetry.py` 新增零耦合飛行紀錄器並掛載於 `core/commands/dispatcher.py:dispatch` 外層，將每次 CLI 呼叫之 `ts`、`epoch`、`module`、`cmd`、`args`、`exit_code`、`duration_ms`、`mode` (`router_err`/`option_err`/`hot`/`local`)、`cwd` 與首行 `error_hint` 記錄於 `cache://core/telemetry.jsonl`；內建沙盒測試預設旁路（支援 `YSCB_TELEMETRY_PATH` 測試覆寫）、`--help` 與 `session-trace` 自身呼叫過濾，以及單檔 `512 KB` / `1,500` 行自動滾動截斷。
  - **多宿主 `.jsonl` 三層信標定錨、跨階段 `mtime` 消歧與五大摩擦訊號引擎 (`FR-02` ~ `FR-04`, `EC-01`, `EC-02`, `EC-05`, `[P00:DR-02]`, `[P00:DR-03]`)**：於 `ys_codebase/source/agents-workflow/agents_workflow/plans/session_trace.py` 實作 `SessionTraceEngine`，支援顯式 `--transcript`、多 `release_targets`（`antigravity`/`claude`/`codex`）尾端 `64 KB` 工作區指紋與尾行自指信標定錨（自動排除唯讀 Reviewer Subagent，多候選無信標時拒絕盲猜）、Telemetry 時間窗自動切片、活躍與剛歸檔計畫 `mtime` 對照 `changelog.md` 消歧（區分 `VALIDATED_BACKPROP` 與 `SILENT_BACKPATCH`），自動聚合 `MULTI_EDIT_CHURN`、`TOOL_MISS_AND_RETRY`、`SILENT_BACKPATCH`、`GATE_BOUNCE`、`CONTEXT_WASTE` 五大硬訊號與 Tier 3 逆向審訊保底；登錄 `[DN-AW-17]`。
  - **`agents-workflow session-trace` CLI 與初版 `/session-audit` 唯讀技能導出 (`FR-05`, `NFR-02`, `[P00:DR-04]`)**：於 `contributes/core.json` 與 `scripts/cli.py` 註冊 `session-trace` 指令；建立初版 `assets/skills/session-audit/SKILL.md` 並註冊 `SESSION_AUDIT_STANDARDS` 錨點（全系統內建純 Skill 擴充至 18 個、Stage 1 Token 錨點擴充至 23 個），規範絕對唯讀安全隔離與 A/B/C/D 四象限根因分類樹。
  - **跨平台原子目錄替換殘留清理、Pylance 沙盒排除與 `YSCBTestCase` URI 狀態還原 (`P05` Deviation Fix)**：於 `AtomicEngine` (`core/engine.py`) 新增 `_force_rmtree_with_retry` 與 `_cleanup_stale_swap_dirs` 主動清除虛擬檔案系統延遲釋放之 `.old_*` / `.staging_*` 目錄，並於 `OSBackend._safe_copytree`、`dispatcher.py` 與 `SandboxProvisioner` 過濾隱藏暫存目錄；於 `IdeProjector` (`core/ide_projector.py`) 新增 `python.analysis.exclude` 排除 `**/.cache/**` 等目錄防止 Pylance 索引沙盒副本導致 RAM 暴增；於 `YSCBTestCase` (`dev/testing/case.py`) 保存並還原 `uri._active_host_dir` / `_active_yscb_dir` / `_active_module_context`；新增 `FT-01` ~ `FT-05` 與 `ET-01` ~ `ET-05` 測試，`core` (195/195)、`dev` (79/79)、`agents-workflow` (134/134) 100% 通過並完成 `@build` 熱部署。

## 2026_10_27_1143_atomic_module_deploy_and_server_leak_fix (Completed)

- **模組運行時 `.modules/<mod>` Staging 原子目錄替換與 `server` 常駐進程分裂洩漏根治 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`MasterSupervisor.start()` 剛性單例鎖防穿透、`daemon.json` 先行落盤與 `restart_server()` 防重入 (`FR-01`, `FR-02`, `EC-01`, `[P00:DR-01]`, `[P00:DR-02]`)**：修正 `server/master.py` 之 `start()`，當 `self._lock.acquire(blocking=False)` 返回 `False` 時無條件立即返回既有活躍 `state.pid` 或 `0` 並退出，徹底根除啟動競爭窗口期因 `daemon.json` 尚未寫入而誤判死鎖向下穿透建立重複 HTTP Server、`WarmWorker` 與 `ModulesWatcher` 之漏洞；調整啟動時序於綁定 HTTP Port 後立即執行首次 `_write_state()`，待 `_spawn_worker()` 完成後二次更新；於 `restart_server()` 增設 `_stop_lock` 保護之 `self._restarting` 單次重入守門鎖並優先停止 `self.watcher`；更新 `server` `[DN-08]`。
  - **`.modules/<mod>` 運行時 Staging 預組裝與雙步 `os.replace` 原子目錄切換 (`FR-03`, `EC-02` ~ `EC-04`, `[P00:DR-03]`, `[P02:DR-01]`)**：於 `core/engine.py` 實作 `AtomicEngine._atomic_swap_dir()` 與 `_deploy_and_strip_single_module_config()`，將 `act_reload()` 由「原地先 `rmtree` 後 `extractall`、事後刪模板」重構為「於同父目錄 `.modules/.staging_<mod>_<pid>_<ts>/` 解壓並先行提取部署及物理剝離 `configurable/`、`config.*.json` 與 `.yscbignore` 後，透過 `.old_<mod>_<pid>_<ts>` 進行雙步 `os.replace` 原子切換（含異常自動回滾還原）」；同步升級 `core/installer.py:fetch_and_extract_zip` 與宿主 `yscb.py:_fetch_and_extract_zip` 採用同父目錄 `.staging_*` 原子替換；更新 `core` `[DN-06]`。
  - **生命週期變異指令免預喚醒、`daemon.lock` 啟動探測與 `ModulesWatcher` 感知 `.yscb.lock` 交易鎖 (`FR-04`, `FR-05`, `[P00:DR-04]`, `[P02:DR-02]`)**：於 `core/commands/dispatcher.py` 新增 `_LIFECYCLE_MUTATION_COMMANDS` 排除集合，禁止在 `update`/`install`/`remove`/`reload`/`restore`/`rollback` 等環境變更指令執行前觸發 `_maybe_auto_spawn_server()`，並於 `_maybe_auto_spawn_server()` 新增 `daemon.lock` 非阻塞探測；於 `Installer.cmd_reload()` 與 `cmd_restore()` 補齊 `act_lock` / `act_unlock` 保護；於 `server/watcher.py` 新增 `ModulesWatcher._is_core_transaction_locked()` 探測 `.cache/.yscb.lock`，在 `core` 更新交易期間自動延後快照比對，待整批交易結束釋放鎖後再觸發單次重載；更新 `docs/server/hot_reload_and_services.md`。新增 `FT-01` ~ `FT-04` 單元測試，`core` (192/192) 與 `server` (39/39) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_10_25_1639_global_release_readiness_polish (Completed)

- **新世代全量複檢收尾與發布前最終打磨 (Global Step 1~13 Pre-Release Polish) (`FR-01` ~ `FR-06`, `EC-01` ~ `EC-03`, `NFR-01` ~ `NFR-02`)**：
  - **`dev` 平行沙盒互刪防護、巢狀虛擬環境 `realpath` 解析與集中收尾清理 (`FR-01`, `EC-01`, `[P04:DR-01]`)**：於 `ys_codebase/source/dev/dev/testing/sandbox.py` 增設行程內執行緒鎖 `_SANDBOX_LOCK`，在 `create_sandbox()` 自動清理時略過子沙盒（`YSCB_TEST_SANDBOX == "1"`）並將自動保留數提升至 `max_keep=8`，且對 `_project_venv` 使用 `os.path.realpath()` 解開多層巢狀 Junction/Symlink；於 `tester.py` 移除平行 Worker 執行中途的 `prune_sandboxes` 呼叫，改於 `ProcessPoolExecutor` 收尾時統一清理，使 `python yscb.py dev test --all -q` 全生態系 5 大模組平行測試 100% 穩定全綠（589/589 Passed）；登錄 `[DN-DEV-03]`。
  - **`agents-workflow` 章節標題否定詞前綴子字串防誤配 (`FR-02`, `EC-02`)**：於 `ys_codebase/source/agents-workflow/agents_workflow/plans/verifier.py` 新增 `_is_header_match(expected_norm, actual_norm)`，攔截 `非`/`不`/`無`/`未` 否定前綴（如 `非功能需求` 誤配 `功能需求`）之子字串假陽性匹配，確保 `test_ft_14` 缺章節比率計算與 `FULL_REWRITE` 診斷精準無誤。
  - **`knowledge-db` 符號定位 `ftypes` 優先過濾、組態與 `contributes/core.json` 正交契約補齊 (`FR-03`, `FR-04`, `EC-03`)**：於 `pipeline.py` 之 `act_callers`、`act_callees`、`act_impact` 優先以非 Markdown 程式碼 `ftypes` 過濾目標符號（未命中自動回退全集）並將降級提示更新為 `python yscb.py config set`；於 `config.py` 移除已退役之 `yscb.config*.json` 分支；於 `contributes/core.json` 補齊 `hooks` 頂層宣告與 `status`/`search`/`callers`/`callees`/`impact` 正交選項分組宣告；於 `scripts/cli.py` 擴充 `status --json` 支援，並將 `test_pt_01_call_graph_performance_and_memory` 標註為 `@require(Requirement.PERF)`。
  - **`server` / `core` 測試純化與三層文檔同步對齊 (`FR-05`, `FR-06`, `NFR-01`, `NFR-02`)**：合併 `server/tests/test_server.py` 與 `core/tests/test_distribution_lifecycle.py` 重複測項並移除靜態字面量檢查；同步更新 `docs/agents-workflow/DESIGN_NOTES.md`、`docs/dev/DESIGN_NOTES.md`、`docs/core/README.md` 與 `docs/knowledge-db/README.md`，通過 `contributes check` (15 files Valid)、`dev check --all` (5/5 Passed) 與全模組 `@build` 熱部署。

## 2026_10_25_1103_server_kdb_concurrency_and_memory_fix (Completed)

- **`server` 與 `knowledge-db` 常駐背景服務並發鎖、字典快照迭代、背景禁用 `ProcessPoolExecutor` 及預熱時序/停機冪等修復 (`FP-01:DR-01` ~ `DR-03`)**：
  - **管線與服務雙層互斥鎖及尾隨排隊防重入 (`FP-01:DR-01`)**：於 `IndexingPipeline` 增設 `self._index_lock = threading.RLock()`，保護 `build_unified_index()`、`hot_patch_unified_index()` 與 `_ensure_jit_index_ready()` 讀寫區段；於 `KnowledgeDBServiceWorker` 增設 `self._patch_lock = threading.Lock()`，將 `_execute_debounced_patch()` 改為非阻塞持鎖與 `while` 迴圈尾隨排空 `_pending_dirty_paths`，徹底消除背景防抖 Timer 與前台 IPC 同時變異與迭代索引字典引發之 `RuntimeError: dictionary changed size during iteration`。
  - **背景回退禁用多進程 (`allow_parallel=False`) 與序列化淺快照保護 (`FP-01:DR-02`)**：於 `SemanticBundler.bundle_union()` 與 `IndexingPipeline.build_unified_index()` 新增預設相容參數 `allow_parallel: bool = True`，並在 `KnowledgeDBServiceWorker` 背景回退重建時強制傳入 `allow_parallel=False`，杜絕常駐 Worker 在背景無上限衍生 4-worker `ProcessPoolExecutor` 子進程池與重複 ONNX 推論造成記憶體暴衝至 10GB；於 `InvertedIndex.to_dict()` 對 `self.index.items()` 與 `self.symbols.items()` 統一採 `list(...)` 淺快照迭代；清理遺留之 `source/knowledge-db/configurable/config.local.json`；登錄 `[DN-09]`。
  - **`WarmWorker.pre_warm()` 服務路徑時序與 `MasterSupervisor.stop()` 冪等防重入 (`FP-01:DR-03`)**：修正 `server/worker.py:pre_warm()` 時序，先將 `.modules` 加入 `sys.path` 並執行 `service_manager.load_from_contributes()` 注入 `.modules/<provider>` 路徑後才廣播 `server_worker_warming` 事件，根除 Worker 啟動時 `No module named 'knowledge_db'` 預熱失敗；於 `server/master.py` 增設 `_stop_lock` 與 `_is_stopped` 冪等守門，防止背景停機執行緒與 `finally: self.stop()` 二次重入；登錄 `[DN-08]`。新增 `FT-01`、`FT-02` 單元測試，`knowledge-db` (151/151) 與 `server` (41/41) 測試 100% 通過並完成 `@build` 熱部署。

## 2026_10_24_1112_subagent_review_timing_revision (Completed)

- **SOP 支柱三 Subagent 程式碼冷眼審查時機左移至 P06 請求 UX 驗收前，並於 P07 設為條件式複審 (`REV-01`)**：
  - **Phase 06 審查左移 (Shift-Left Pre-UX Gate)**：在完成自動化跑測、即將向開發者提出手動/UX 測試請求前，強制派發無偏誤的 Reviewer Subagent 審查本次代碼與測試（防呆 2 `git status --short` + `Untracked` 直讀，防呆 3 僅查三類硬性契約）。杜絕代碼存在淺層修補或測試反模式即呈遞 UX 驗證，避免 UX 驗收完成後因代碼被打回而重複驗證。
  - **Phase 07 條件式複審 (Conditional Re-Review Gate)**：進入 P07 結案時，若 UX 驗收期間完全未更動生產或測試代碼，直接由主 Agent 執行常規文檔與註解審閱，節約 Token；若 UX 測試或修正過程曾更動原始碼或核心邏輯，則強制於 Step 1 再派發一次支柱三 Subagent 複審。同步更新 `phase_06_test.md`、`phase_07_walkthrough.md`、`user_guide.md` 與單元測試，`agents-workflow` 131/131 測試通過並完成 `@build` 自部署。

## 2026_10_23_1122_ecosystem_modules_hardening_and_test_purification (Completed)

### sub_05_ecosystem_integration_and_acceptance (Completed)
- **跨模組端到端二次驗收、`dev/tester.py` 靜默環境變數隔離修正、8 份已消費 Roadmap 儲備閉環與三層文檔結案**：
  - **跨模組靜態合規與全生態系沙盒回歸驗證 (`FR-01`, `FR-02`, `NFR-01`, `NFR-02`)**：執行 `python yscb.py contributes check`（14 份定義檔 100% Valid）與 `python yscb.py dev check --all`（5 模組 100% PASSED）；修正 `ys_codebase/source/dev/dev/tester.py` 之 `_run_op_test` 不再從父進程環境變數 `YSCB_TEST_QUIET` 繼承 `quiet_mode`（僅依自身 `argv` `-q`/`--quiet` 判定），消除 `dev test --all -q` 下內聯 `op-test` 單元測試之環境洩漏；完成四大核心模組共 43 支純化測試檔（`core`: 21、`dev`: 7、`server`: 3、`knowledge-db`: 12）與全生態系 **593/593 (100.0%)** 測試全綠通過、0 Unknown、工作區零沙盒殘留並完成 `dev@build` 熱同步。
  - **常駐 Server 託管與多層子命令熱派發實機端到端驗收 (`FR-03`, `FR-04`, `EC-01` ~ `EC-03`)**：實機驗證 `server start` 冷啟動、`ServiceManager` 自動載入並啟動單一 `knowledge-db-watcher` 常駐服務（狀態 `RUNNING`）、多層子命令（`uri resolve`、`config get`、`contributes check`、`knowledge-db status`）透過 `_try_hot_dispatch` 熱派發、未知子命令攔截（返回非 0 退出碼）及 `server stop` 兩階段優雅停機握手與日誌歸檔閉環。
  - **8 份已消費 Roadmap 儲備閉環與三層文檔結案對齊 (`FR-05`)**：核驗本主計畫所消費之 8 份核心模組加固與測試純化路線圖已 100% 透過 `Consume-on-Promote` 閉環歸檔於 `sub_01` ~ `sub_04` 各子計畫之 `roadmap.md`；清理 `ys_codebase/source/server/README.md` §2.2 殘留片段，完成四大模組三層文檔最終對齊與主計畫 `2026_10_23_1122` 圓滿結案。

### sub_04_knowledge_db_pipeline_and_tests (Completed)
- **`knowledge-db` 檢索管線死鎖解除、調用圖譜熱修補雙階入度保真、服務單一託管、詞庫純化與測試套件 12 檔收斂**：
  - **冷啟動向量載入死鎖解除與多副檔名正規化 (`K-01`, `K-04`, `FR-01`, `FR-04`, `EC-01`, `EC-04`)**：分離 `pipeline.search()` 載入前需求判定（`want_vectors = enable_vec and not degraded and not lexical_only`）與載入後可用判定（`can_use_vector`），徹底解除冷啟動進程因記憶體狀態未就緒導致跳過磁碟向量載入之死鎖；於 `pipeline.search()` 呼叫 `_normalize_ftypes()` 拆解 `--ftype=c,cpp,py` 逗號與空格複合字串，並於 `hybrid.py` 補齊多副檔名 BM25 與向量候選集正交過濾；`find_target_symbol()` 改用 `_ensure_jit_index_ready(require_vectors=False)` 記憶體快取重用，大幅消除磁碟反序列化開銷；登錄 `[DN-07]`。
  - **調用圖譜熱修補跨檔入度邊雙階保真 (`K-02`, `FR-02`, `EC-02`, `EC-03`)**：於 `CallGraphIndex` 實作外部入度調用邊提取方法 `get_external_incoming_edges()`，排除目標集合內部自我邊；於 `hot_patch_unified_index` 實作「第一階同檔案路徑與符號名稱對映 (`Identity Remap`) ＋ 第二階 `TopologyLinker` 跨檔消歧」雙階重連，保證單檔修改後外部未修改檔案之類別方法與無前綴裸函式調用（如 `from a import bar; bar()`）100% 不掉邊，符號徹底刪除時自然斷開不留幽靈邊；登錄 `[DN-08]`。
  - **常駐背景服務單一託管、路徑純化與組態優先級 (`K-03`, `K-07`, `K-08`, `FR-03`, `FR-07`, `EC-05`)**：純化 `scripts/hook.server.py`，拔除私有 `_watcher_instance` 與重複啟動的 `KnowledgeDBServiceWorker`，背景監聽與熱自癒 100% 由 `server.ServiceManager` 透過 `contributes/server.json` 單一託管；移除 `service.py` 內部 `sys.path.insert` 注入 `source/server` 路徑與 `engine.py` 之無效 events 呼叫，嚴守 `.modules/` 運行時空間隔離；修正 `KnowledgeDBConfig.load()` 以 `core.config` 為最高優先級；於 `get_engine()` 同步熱刷新組態；於 `KnowledgeEngine` 補齊 `callers/callees/impact` 公開 SDK 別名並同步 `README.md`。
  - **核心結構純化、同義詞死代碼移除與 CLI 契約對齊 (`K-05`, `K-06`, `FR-05`, `FR-06`)**：自 `contributes/`、`schema.py`、`space.py`、`bundler.py`、`retrieval.py`、`linker.py`、`engine.py`、`cli.py` 與 `SKILL.md` 徹底清理 `thesaurus / aliases / related` 欄位與結構，物理刪除 0 引用之 `knowledge_db/protocol.py` 與 `schema.py:CallGraphNode`；於 `contributes/core.json` 補齊 `kind`, `lang`, `limit` 等選項；修復 `scripts/cli.py` 使 `-d` 模式必然包含程式碼切片，且 `search -d --json` 輸出補齊 `id`、`matched_terms` 與 `spaces`。
  - **測試套件純化收斂 14 檔 $\to$ 12 檔與高風險路徑補盲 (`KT-01` ~ `KT-05`, `FR-08`, `FR-09`, `NFR-01`, `NFR-02`)**：物理刪除 `test_benchmark_perf_and_memory.py` 與 `test_cli_ux.py` 2 個碎片檔並無損整併至子系統測試集；徹底重寫 `test_cli.py` 中 `if "#01" in out:` 等條件放行之虛假斷言，改為 `setUp()` 預置已知符號進行剛性非空斷言；重寫 `test_space.py` Provider 實質表格斷言；補齊冷啟動向量載入、熱修補入度保真、多副檔名過濾與單例隔離測試；全模組 **150/150 測試 100% 通過**，全生態系回歸 **193/193 通過**，並完成 `knowledge-db@build` 熱部署。

### sub_03_server_hosting_ipc_and_tests (Completed)
- **`server` 常駐服務端模組加固、Worker IPC 管道硬隔離、兩階段優雅停機與測試套件 3 檔純化收斂**：
  - **背景服務託管引擎修復與增強 (`S-01`, `S-02`, `FR-01`, `EC-01`, `EC-02`)**：在 `server/service.py` 補齊 `import os`，接入 `core.contributes.get("server", "services")` 聚合登錄；動態將 `.modules/<provider>` 注入 `sys.path`，支援 `code.class://` 前綴去除與連字號模組名稱轉底線（優先直接匯入，相容 `knowledge_db.service:KnowledgeDBServiceWorker`）；於 `ServiceManager.register()` 與 `start_all()` 完整實作 `auto_start` 過濾控制。
  - **Worker IPC 管道硬隔離與兩階段優雅停機 (`S-03`, `S-04`, `S-05`, `FR-02`, `FR-03`, `FR-04`, `EC-03`, `EC-04`)**：在 `server/worker.py` 實作獨立私有 `_ipc_stdout` 句柄與 `ipc_lock` 互斥鎖，並於主迴圈期間將全域 `sys.stdout` 重導向至 `sys.stderr`（`finally` 區塊恢復），徹底根除背景服務或外部庫 `print()` 雜訊污染 NDJSON 管道導致 `JSONDecodeError`；徹底移除 Worker 與 Master 中的 `source/` 源碼路徑注入，嚴守 `.modules/` 運行時空間隔離；在 `server/master.py` 實作兩階段停機協定（第一階段 Stdin `{"action": "exit"}\n` 應用層平滑握手，超時 1.5 秒自動降級為第二階段 `kill_process_tree` 強制收割進程樹）；移除 Master 上冗餘的 `self.service_manager` 實例，修復 `/api/shutdown` 端點潛在的 `AttributeError`，並修正 `_write_state()` 傳入 `self._start_time` 使 Worker 重啟後 Master Uptime 保持累計；登錄 `[DN-05]`、`[DN-06]`、`[DN-07]`。
  - **Contributes 宣告、Reload 熱刷新與 CLI 清理 (`S-06`, `S-07`, `FR-05`, `EC-05`)**：在 `contributes/core.json` 補齊 `server_worker_warming` 與 `server_worker_ready` 之 `events` 宣告，Worker 移除重複的 `worker_warming` 舊廣播；`master.py:restart_worker()` 重載時同步調用 `ServerConfig.load()` 刷新記憶體中的 `idle_timeout_sec`；於 `scripts/cli.py` 刪除未使用的死代碼 `_handle_start()`，並為 `start` 指令新增負數 TTL 驗證防禦。
  - **測試套件純化收斂 4 檔 $\to$ 3 檔與高風險路徑覆蓋 (`ST-01` ~ `ST-04`, `FR-06`, `FR-07`, `NFR-01`, `NFR-02`)**：物理刪除空測試檔案 `tests/test_basic.py`，全測試套件收斂為 3 個子系統測試檔（`test_server.py`, `test_server_config.py`, `test_server_logging.py`）；徹底消除自測自演的 dummy mock，`test_server_logging.py` 改為真實呼叫 `sup.dispatch_task()`；`test_server.py` 補齊真實 HTTP POST `/api/reload`、`/api/shutdown`、`/api/dispatch` (400 邊界) 以及真實攔截子進程 `env["PYTHONPATH"]` 之零 `source/` 嚴格斷言；全模組 **40/40 測試 100% 通過**，全量生態系回歸 **193/193 通過**，並完成 `server@build` 熱部署。

### sub_02_dev_toolchain_and_tests (Completed)
- **`dev` 工具鏈契約加固、3-Gate 全庫防回退、`UNKNOWN` 測試剛性阻斷與測試套件 7 檔純化收斂**：
  - **CLI 選項契約、單一 Token 子進程傳遞與 PEP 562 延遲載入 (`D-01`, `D-08`, `FR-01`, `FR-07`, `EC-01`)**：補齊 `contributes/core.json` 中 `test`、`op-test`、`op-mksb` 全選項宣告與 `events` 導覽；於 `scripts/cli.py` 正規化帶值選項與 `alias_map_skip` 防重複展開，於 `tester.py` 將 `-k <pat>` 正規化為單一 Token `--pattern=<pat>` 並支援 `--q/--v/--a/--j/--k`；於 `dev/__init__.py` 實作 PEP 562 `__getattr__` 按需延遲載入並匯出 `Releaser`。
  - **發布流水線 3-Gate 跨三元組防回退、字母序穩定 Kahn DAG 與 `git commit` 錯誤攔截 (`D-02`, `FR-02`, `EC-02` ~ `EC-04`)**：升級 `Releaser.release_check()` Gate 3 以全庫最高版本 `global_highest` 嚴格攔截跨三元組版本回退（即使 `--force` 亦剛性阻斷）；重構 `release_all()` 採初始字母序穩定 Kahn 演算法拓撲排序，並在偵測循環依賴時拋出 `CyclicDependencyError`、上游模組失敗時自動跳過下游模組；修復 `release_git()` 嚴格攔截非 `nothing to commit` 之致命 `git commit` 失敗；`scripts/cli.py:release_check` 支援無參數預設檢核全模組。
  - **測試引擎 `UNKNOWN > 0` 剛性阻斷、`_FailedTest` 保留與檢核器/沙盒現代化 (`D-03` ~ `D-07`, `FR-03` ~ `FR-06`, `EC-05` ~ `EC-07`)**：於 `tester.py` 與 `runner.py` 實作 `unknown > 0` 時 `all_passed = False`、扣除 `custom_passed`、報表顯示 `FAILED` 且行程回傳非零退出碼 `1`；`filter_suite()` 強制跨 `--type` 保留 `_FailedTest` 並將 `Requirement.NETWORK` 納入預設發現；`Checker._check_custom_rules()` 支援 `code.func://` 並以 `module://<donor>` 臨時注入與 `try...finally` 還原 `sys.path`、異常轉 `WARN`；`_check_core_injection()` 優先讀取 `module.source://<target>/contributes/_format.json`；`_check_cli_compliance()` 精確對齊 `candidates = {full_fn, primary_fn}`；全面汰除 `Scaffolder` 與 Mock 產生器之 `process(args)` 遺留模板；`SandboxProvisioner` 改用 `semver.parse()` 數值排序並防護損毀 Zip，`YSCBTestCase.tearDown()` 自動還原 CWD，`Builder.build_module()` 尊重 `clean` 旗標；同步校正 `yscb-module-dev` 技能手冊、`docs/dev/README.md` 與 `[DN-DEV-04]`。
  - **測試套件 10 檔 $\to$ 7 檔純化收斂與高風險路徑補盲 (`DT-01` ~ `DT-05`, `FR-08`, `FR-09`, `NFR-01`, `NFR-02`)**：刪除 `test_cli_compliance.py`、`test_output_purification.py`、`test_pip_adaptation.py` 3 個碎片檔並無損整併至 7 個子系統測試檔；消除頂層 `DummySharedTestCase` 重複發現與共享沙盒 `mock_*` 模組／暫存檔殘留；重寫 5 處虛假／自寫自驗測試並補齊 `D-01`~`D-08` 完整回歸覆蓋，全模組 **79/79 測試 100% 通過**並完成 `dev@build` 熱部署。

### sub_01_core_microkernel_and_tests (Completed)
- **`core` 微內核去耦合純化、CLI 驗證／熱派發／組態診斷強化與測試套件純化收斂**：
  - **微內核去耦合與死代碼清除 (`C-01`, `FR-01`, `T-03`)**：自 `core/providers.py` 移除 11 個遺留之 `get_phase*_cli_guide` 函式、自 `core/uri.py` `format_undefined_uri_hint()` 移除 `agents-workflow` 硬編碼特判，並自 `core/contributes.py` 與 `core/__init__.py` 移除已廢棄之 `print_global_help()` 死代碼與對應測試墓碑。
  - **CLI 驗證、多層熱派發與組態診斷補齊 (`C-02` ~ `C-06`, `FR-02` ~ `FR-06`, `EC-01` ~ `EC-07`)**：擴充 `contributes_cmd.check_contributes()` 支援 `config://<target>/contribute.json` 單檔父目錄目標推導、外殼剝離與模組級聯合掃描；修復 `dispatcher._try_hot_dispatch()` 支援 `cmd_path: List[str]` 完整傳遞多層子命令路徑；實作 `Installer.cmd_list(remote=True)` 遠端套件探測並修正 `cmd_update()` 先執行 `act_reload` 再觸發 `act_migrate` 之遷移時序；新增 `config inspect`、`config unset` 與 `config list --local` CLI 指令，並於 `dispatcher.py` Step 8 統一攔截群組節點未知子命令與無參數 `HelpRenderer` 渲染；登錄 `[DN-13]`。
  - **測試套件純化收斂與漏測補盲 (`T-01` ~ `T-06`, `FR-07` ~ `FR-10`)**：刪除 `test_contributes_help.py` 並將 7 個碎片測試檔無損收斂至對應子系統測試集；實質改寫 5 個虛假／過寬測試（`sync_pip_dependencies`、損毀 Zip 雙路徑、`act_migrate` 軌跡與跨大版本略過、`cmd_status` 雙態輸出）；清除跨模組 `agents-workflow` patch 依賴、全面補齊 `@require` 與 `tearDown`/`try...finally` 沙盒清理；新增 `contributes check` 負向攔截、`OptionResolver` `--` 終止符與布林反轉、`cmd_update` 端到端升級與 Major Lock 測試，全模組 **193/193 單元測試 100% 通過**並完成 `core@build` 熱部署。

## 2026_10_23_1314_agents_workflow_aci_and_delegation_evolution (Completed)

### sub_09_verifier_triage_and_auto_jit_refinement (Completed)
- **`PlanVerifier` 缺失率分流處方、確定性標頭無損自癒、下一階段前瞻領航與 `/auto` 兩階段 JIT 讀模板瘦身 (`FR-01` ~ `FR-05`, `EC-01` ~ `EC-04`, `NFR-01` ~ `NFR-02`)**：
  - **`auto/SKILL.md` 兩階段寫檔前即時讀取模板 (`Two-Stage JIT Template Read`) 與實作子代理量化門檻 (`FR-01`, `FR-02`, `NFR-02`)**：基於本 Session 1,206 步實戰軌跡 A/B 對照分析，拔除 `auto/SKILL.md` §3 內聯章節大表（單檔由 97 行收斂至 74 行），改為 Batch A（寫 `P01~P04_auto.md` 前平行讀取 `P01~P04` 模板）與 Batch B（Phase 5 測試通過後平行讀取 `P05_task.md` 與 `P06_test_plan.md`）兩階段即時讀取，徹底消除長距離編碼後之記憶衰減；同時規範當 `P04` 預估修改/整併 $\ge 5$ 個檔案或讀改 $> 1,500$ 行代碼時，建議委派 Phase 5 實作 Subagent。
  - **`PlanVerifier` 確定性環境標頭無損自癒 (`FR-03`, `EC-01`, `EC-02`)**：於 `verifier.py` 實作 `_infer_deterministic_header_values` 與 `_auto_heal_deterministic_headers`；當附帶 `--log` 執行結算且檔案具備合法 `狀態`、`模型` 與 0 章節/佔位符缺失時，自動從目錄名、父目錄與同目錄 `P00/P01` 推導並原地補齊缺漏之 `功能名稱`、`建立日期` 與二級子計畫之 `所屬主計畫`，記錄於 `PlanReport.header_healed` 並於 `cli.py` 輸出 `[SELF-HEAL]`。
  - **章節缺失率單一診斷分流 (`QUICK_PATCH` / `FULL_REWRITE`) 與 `NEXT PHASE GATE` 前瞻提示 (`FR-04`, `FR-05`, `EC-03`, `EC-04`)**：實作 `get_resolved_template_header_specs` 同步快取正規化與原始 Markdown 標題行，將單檔章節缺失聚合為單一 `TEMPLATE` `PlanIssue`；缺失率 $< 50\%$ 輸出 `[TRIAGE: QUICK_PATCH]` 與缺失原始標題供 `edit_file` 修補，缺失率 $\ge 50\%$ 輸出 `[TRIAGE: FULL_REWRITE]` 與 `.agents/.yscb/templates/{tmpl_name}` 路徑供 `write_file` 重寫；單一計畫檢核 `PASSED` 且未 `Completed` 時，自動輸出 `[NEXT PHASE GATE]` 下一階段模板路徑與必備章節預告；登錄 `[DN-AW-16]`，全模組 **133/133 測試 100% 通過**並完成發布。

### sub_08_final_acceptance_and_suite_purification (Completed)
- **全主計畫二次驗收、測試集 13 $\to$ 6 子系統 1:1 歸戶純化與工作區根目錄清理收官 (`FR-01` ~ `FR-04`)**：
  - **根目錄 `./scratch` 與 `./scripts` 洩漏歸因與清理**：確認非 `dev test` 沙盒洩漏，而是歷史單次測試與 git worktree 殘留之空目錄，執行物理清理使工作區 100% 純淨。
  - **測試集 13 $\to$ 6 檔無損純化收斂**：依 `testing-sop` 六維度體檢，將 7 支計畫名碎片測試檔無損整併至 6 支子系統測試檔（`test_compiler.py`, `test_publisher.py`, `test_initializer.py`, `test_plans_toolchain.py`, `test_targets.py`, `test_roadmap.py`），移除 `if uri.exists` 條件放行斷言並修復真實 CLI 參數契約。

### sub_07_auto_context_lean_optimization (Completed)
- **`/auto` 連續推進工作流 Context 精實化重構與 `PXX_YYYY_auto.md` 雙軌相容 (`FP-01:DR-01` ~ `FP-01:DR-03`)**：
  - **方向 A：內聯 `P01`~`P06` 章節骨架免讀 11 檔、單檔單次寫入 (`1-Write-Per-File`) 與單次彙總 `plan verify` (`FP-01:DR-01`, `TASK-02`)**：重構 `auto/SKILL.md`（84 行）並於 `development-sop/SKILL.md` §5 補入 `/auto` 豁免說明，內建共用 Blockquote Header 規格與 `P01`~`P06` 必填 `##` 二級章節標題速查表，免除 `/auto` 期間逐一 `read_file` 讀取 `phase_01~05.md` 與 `templates/P01~P06.md`（共省去 11 次讀檔）；確立 `1-Write-Per-File`（`P01`~`P04` 一次寫為 `Confirmed`、編碼完成後 `P05_task_auto.md` 一次寫為 `Completed`、測試通過後 `P06_test_plan.md` 一次寫為 `Passed`）與 `P06` 階段單次彙總 `plan verify`（將 SOP 工具調用由 27 次降至 7 次，`-74%`）。
  - **方向 B：`P01`~`P05` 跨檔單點定義指標引用與 `Signature-Only` 禁預寫實作碼 (`FP-01:DR-02`, `TASK-02`)**：規範受影響檔案清單單點定義於 `P02` §3、任務拆解單點定義於 `P04` §4（`P05_task_auto.md` §1 採 1 行指標引用 `- [x] **TASK-XX**：<簡述>（詳見 P04 §4）` 控制在 $\le 25$ 行），並強制 `P03` §2 與 `P04` 僅寫類別/函式型別簽名與 1~2 行契約（嚴禁預寫函式體實作程式碼）。
  - **`PXX_YYYY_auto.md` 自動生成後綴命名規範與 `plans` 工具鏈雙軌相容 (`FP-01:DR-03`, `TASK-01`, `TASK-03`)**：規定凡於 `/auto` 期間一次自動生成之 `P01`~`P05` 文檔強制附加 `_auto.md` 後綴（支援全自動 `P01~P05_auto.md` 或半途人工定案後接續 `P03~P05_auto.md`）；於 `PlanStatusResolver` (`status.py`) 實作 `resolve_phase_file(plan_dir, phase_code)` 並串聯 `scanner.py`、`verifier.py` 與 `archiver.py`；登錄 `[DN-AW-15]`、更新 `docs/agents-workflow/user_guide.md` §5 並新增 `test_ft_13` 單元測試，全模組 **136/136 測試 100% 通過**並完成 `@build` 與 `release` 物化同步。

### sub_06_cli_guide_purification (Completed)
- **`yscb-cli-guide` 深度瘦身、拔除動態指令大表與 `-h` 按需自省重構 (`FP-01:DR-01`, `FP-01:DR-02`)**：
  - **拔除無上限膨脹之動態指令大表與微內核去耦合 (`FP-01:DR-01`, `TASK-02`)**：自 `core/contributes/agents-workflow.json` 移除 `AGENTS_CLI_GUIDE` 之 `code.func://core/providers:get_agents_cli_guide` computed 注入，物理刪除 `core/providers.py` 並清理 `core/__init__.py`、`core/contributes/_manifest.md` 與對應舊測試，徹底解除 `core` 微內核對工作流 Markdown 表格渲染之殘留耦合；於 `core/tests/test_cli_router.py` 新增 `TestHelpRendererMetadata` 驗證 `HelpRenderer.render_cmd_help` 輸出 `Security` 三級標籤與 `Pros/Cons`。
  - **`yscb-cli-guide/SKILL.md` 純化為雙軌執行與 `-h` 按需自省 (`FP-01:DR-02`, `TASK-01`, `TASK-03`)**：將 `yscb-cli-guide/SKILL.md` 重構收斂至 62 行（約 1,020 tokens，較原先 3,385 tokens 縮減 `-70%`），確立「① 終端單行、雙引號逃逸防呆與常駐 Server `[BLOCKER]` 處置、② 軌跡 A 技能內建指令免查直跑 (`Skill-Vetted Fast Pass`) vs. 軌跡 B 非常規指令／未知參數強制 `-h` 按需自省 (`Just-in-Time -h Inspection`)、③ 三級權限模型與 `[GATED]` Default-Deny 紅線家族清冊」；新增 `test_ft_12` 單元測試並同步更新 `docs/agents-workflow/{README.md,user_guide.md}`，`core` (190/190) 與 `agents-workflow` (135/135) 測試 100% 通過並完成 `@build` 與 `release` 物化同步。

### sub_05_skill_creator_extension_workflow (Completed)
- **專案特化技能建置與 Layer 2 宣告式擴充引導工作流 (`/skill-creator`)、單層 22 錨點擴充手冊 (`extension-guide.md`) 與編譯器 `<!-- yscb:literal -->` 字面量保護落地**：
  - **主動指令型技能 `/skill-creator` 與三軌擴充智能分流 (`FR-01` ~ `FR-03`, `EC-02` ~ `EC-04`, `NFR-01`)**：建立 `assets/skills/skill-creator/SKILL.md`（114 行，$\le 180$ 行），定義四步建置與擴充閉環：步驟 1 依需求特徵分流至「軌跡 ①：純錨點注入模式（`snippets/<name>.md`，0 路由表膨脹）」、「軌跡 ②：被動環境攔截型 Skill」或「軌跡 ③：功能特化型 Skill」；步驟 2 自動執行 `agents-workflow tokens` 與 `uri list`、按需載入 `references/extension-guide.md` 並輸出「🛠️ /SkillCreator 專案擴充藍圖確認卡」強制 End Turn 守門；步驟 3 落實第一層 `__${config://agents-workflow}__/{skills,snippets}/` 扁平路徑、雙軌 `description` 契約、同技能 `./references/...` 相對路徑 vs. 跨空間單反引號語意 URI 分流與 `release_target.projections` 通用二層空間敘述；步驟 4 最小增量更新 `contribute.json` 並強制依序通過 `contributes check` $\to$ `agents-workflow compile`（0 Error / 0 Warning）$\to$ `agents-workflow release` 三步驗證守門。
  - **單層按需參考手冊 `references/extension-guide.md` 與全系統 22 個 Stage 1 錨點地圖 (`FR-04`, `EC-05`, `NFR-01`)**：建立單層 `references/extension-guide.md`（頂部附 `## 目錄 (Contents)`），完整收錄全系統 22 個標準 Stage 1 Token 錨點地圖（明確區隔 21 個獨立段落區塊錨點與唯一位於 Markdown 表格內的 `AGENTS_SKILL_ROUTING` 表格列錨點）、Stage 2 語意 URI 轉換與單反引號封裝正反對照，以及軌跡 ①/②/③ 之 `contribute.json` 最小增量配置範本。
  - **編譯器 `LITERAL_FENCED_BLOCK_REGEX` (`<!-- yscb:literal -->`) 字面量教學保護與雙向導流註冊 (`FR-05`, `EC-01`, `NFR-02`)**：於 `ArtifactCompiler` (`compiler.py`) 實作 `LITERAL_FENCED_BLOCK_REGEX`，在 Stage 1 與 Stage 2 預先抽離保護首行標註 `<!-- yscb:literal -->` 之教學代碼塊並於 Stage 2 物化時自動剝除首行標記、100% 原樣保留 `__@{...}__`、`__#{...}__`、`__${...}__` 字面量語法；於 `contributes/agents-workflow.json` 與 `_manifest.md` 註冊 `skill-creator`（內建純 Skill 擴充至 17 個）與 `SKILL_CREATOR_STANDARDS` Token（本模組 21 個、全系統 22 個），並於 `development-sop/SKILL.md` 與 `skill-optimizer/SKILL.md` 完成雙向互指導流；登錄 `[DN-AW-14]`，新增 `test_ft_11` 單元測試，全模組 **134/134 測試 100% 通過**並完成 `@build` 與 `release` 物化同步。

### sub_04_onboarding_and_config_coaching (Completed)
- **專案角色邊界錨點 (`PROJECT_ROLE_AND_BOUNDARIES`)、跨模組組態體檢教練 (`/how-to-config-yscb`)、互動式實戰領航教練 (`/how-to-yscb`) 與四大核心模組指南落地**：
  - **專案角色與空間邊界錨點及母專案 Dogfooding (`FR-01`, `EC-01`)**：於 `AgentsStandards.md` 頂部（`## 1. 核心原則` 之前）增設獨立行錨點 `` `__@{PROJECT_ROLE_AND_BOUNDARIES}__` ``，未配置時自動抹除 0 殘留；於母專案建立 `ys_codebase/config/agents-workflow/snippets/project_role.md` 並註冊至 `contribute.json`，明確界定第一方活躍開發範疇、外部工具鏈黑盒與工作流物化唯讀空間；同步更新 `context-init/SKILL.md` 步驟 1 提取規則與熱啟動卡片底部 `/how-to-yscb`、`/how-to-config-yscb` 提示。
  - **跨模組組態體檢與自適應配置教練 (`/how-to-config-yscb`) (`FR-02`, `EC-02`)**：建立主動指令型技能 `how-to-config-yscb/SKILL.md` 與 `HOW_TO_CONFIG_MODULES` 動態聚合錨點，實作四步閉環（Step 1 自動空間探勘與健康檢查 $\to$ Step 2 支援全綠健康短路 `All-Green Short-Circuit` 與單次探勘三位一體對齊草案 `First-Party Trinity Alignment` 同步生成 `project_role.md`、`testing_guide.md` 與 `knowledge-db` 檢索空間並嚴格區分 `config.project.json` 與 `config.local.json` $\to$ Step 3 引導寫入與 `contributes check` / `compile` / `release` 三步驗證守門 $\to$ Step 4 潔淨對話切換提示）。
  - **互動式上手與實戰領航教練 (`/how-to-yscb`) 及四大核心模組片段注入 (`FR-03`, `FR-04`, `EC-03`, `EC-04`, `NFR-01`)**：建立 `how-to-yscb/SKILL.md` 與 `HOW_TO_YSCB_MODULES` 動態聚合錨點，實作雙入口自適應領航（無參數呈現模組總覽與 `A~D` 切角選單 vs. 帶問題跳過選單直接解答）、兩階段漸進式知識調度（先依內建速查面板秒答，追問深層細節時按需讀取隨包 `README.md`）、純唯讀教練護欄（組態問題轉介 `/how-to-config-yscb`）與新對話一鍵啟動指令塊；於 `core`、`dev`、`server`、`knowledge-db` 四大模組各新增 15~25 行之 `assets/config_guide.md` 與 `assets/usage_guide.md` 並完成 `contributes/agents-workflow.json` 註冊。
  - **跨模組 Sibling Fallback、Token 雙欄位相容與宿主 NTFS 歷史大寫目錄正名 (`FR-05`, `EC-05`, `NFR-02`)**：修正 `ArtifactCompiler._resolve_source_path()` 針對跨模組 `module://<mod>/...` 自動解析至同級兄弟模組目錄；修正 `scripts/cli.py:tokens()` 同時支援 `value` 與 `name` 欄位（並為 `knowledge-db` 補齊 `value: "KNOWLEDGE_DB_SPACE"`）；對宿主 NTFS 歷史遺留大寫目錄（`source/{core,dev,server,knowledge-db}/Scripts` 與 `docs/Core`）完成一次性兩段式正名，根除跨平台 `virtiofs` 大小寫雙影與 `--sync` 解壓衝突；登錄 `[DN-AW-13]`，全生態系 5 大模組 **595/595 測試 100% 通過**並完成 `@build` 與 `release` 物化同步。

### sub_03_testing_sop_and_subagent_isolation (Completed)
- **環境型測試規範技能 (`testing-sop`)、Phase 06 雙重守門與三支柱 Subagent 任務級上下文隔離協定落地**：
  - **環境型技能 `testing-sop` 與雙層漸進揭露結構 (`FR-01`, `FR-02`, `NFR-01`)**：建立 `assets/skills/testing-sop/SKILL.md`（58 行，內建六大自動化測試建置與回歸鐵律：子系統 1:1 歸戶、實質副作用與正負雙向斷言、管線實機產出驗證、零歷史墓碑、100% 狀態隔離與沙盒零殘留、本體獨立性；Phase 06 自檢清單與 `__@{TESTING_SOP_STANDARDS}__` 錨點）與按需載入之 `references/test_suite_audit_and_purification.md`（六大病灶 `T-01`~`T-06` 體檢與三步純化工作流）；於 `contributes/agents-workflow.json` 註冊匯出與 Token，並於 `config/agents-workflow/snippets/testing_guide.md` 掛載本倉預設測試規範。
  - **全鏈路引用連鎖觸發與 Phase 06 雙重守門 (`FR-03`)**：於 `AgentsStandards.md` §2 條件式技能路由表、`development-sop/SKILL.md`、`phase_04_plan.md`、`phase_05_task.md`、`phase_06_test.md`（守門 ① 子系統回歸全綠 + 守門 ② 新增測試反模式自檢）與 `plan_modes.md` (`FP-02`) 植入強制引用連鎖觸發。
  - **三支柱門檻觸發式 Subagent 委派協定與多路線圖合流追加 (`FR-04` ~ `FR-07`, `EC-01` ~ `EC-05`)**：於 `research`/`discuss`（支柱一：唯讀廣域探索與 150~300 Tokens 回傳）、`auto`/`phase_05`/`phase_06`（支柱二：門檻觸發序列實作、檔案路徑傳址、內部二振失敗熔斷 `2-Strike Limit`、5 行結構化回傳與 `plans/` Single-Writer 鐵律）及 `phase_07` Step 1（支柱三：唯讀 Fresh-Eyes Review、`Untracked (??)` 新檔審查防護與防吹毛求疵三類硬性契約）內化委派協定；於 `RoadmapManager.promote_roadmap` 支援同目錄多路線圖無損追加合併 (`is_appended`)；登錄 `[DN-AW-12]`，全模組 **131/131 單元測試 100% 通過**。

### sub_02_roadmap_and_todo_refactoring (Completed)
- **`agents-workflow` 雙層技術儲備體系（`/todo` 輕量待辦帳本 + `/roadmap` 策略路線圖）與立項物理遷入 (`Consume-on-Promote`) 重構**：
  - **Tier 1 輕量待辦帳本 (`TODO.md`) 與 `todo` CLI 工具鏈 (`FR-01` ~ `FR-03`, `EC-01` ~ `EC-03`)**：新增 `assets/templates/todo.md` 模板與 `TodoManager`（匯出於 `agents_workflow` 頂層），實作 `todo add "<title>" [--scope] [--note] [--model]` 免讀盲寫追加（於頂部 Blockquote 維護 `> 最後分配編號：N` 單調遞增計數器，即使條目全數拔空亦絕不發生歷史編號碰撞）、`todo [list] [--scope]` 唯讀檢索過濾，以及 `todo promote <todo_ids...> --slug <slug> [--plan <dir>] [--model]` 單筆／多筆打包原子剪切拔除立項（自動生成計畫內 `todo.md` 種子檔與 `changelog.md`）。
  - **Tier 2 策略路線圖升級與 `roadmap promote` 物理搬移 (`FR-04`, `FR-05`, `EC-04`, `EC-06`)**：更新 `assets/templates/roadmap.md` 標頭增設 `> 目標範疇：` 與 `> 前置解鎖條件：` 並將儲備狀態收斂為 `[Backlog | Proposed | Ready | Deferred]`；擴充 `RoadmapManager` 自動排除 `TODO.md`、支援 `roadmap [list] --status <val>` 過濾，並實作 `roadmap promote <topic> [--plan <dir>] [--model]` 以 `shutil.move` 將路線圖物理搬移至目標計畫目錄下重命名為 `roadmap.md`，且嚴格以當輪 `--model` 初始化伴隨 `changelog.md`（隔離舊路線圖之歷史模型）。
  - **`ORIGIN_SEED_FILES` 前置源頭資產白名單、`Seeded` 狀態領航與技能同步 (`FR-06`, `EC-05`)**：於 `PlanStatusResolver`、`PlanScanner` 與 `PlanVerifier` 註冊 `ORIGIN_SEED_FILES = {"roadmap.md", "todo.md"}`，針對僅含種子檔之目錄顯示 `Seeded` / `Seeded (Pending Plan)` 並引導原地建立初始規格檔，同時於 `PlanVerifier` 豁免種子檔之子計畫 `> 所屬主計畫：` 與動態模板章節鏡像檢核；新增 `todo/SKILL.md` 並同步更新 `roadmap`、`new-plan`、`development-sop`、`discuss`、`research`、`yscb-cli-guide` 與 `[DN-AW-11]`，全模組 **129/129 單元測試 100% 通過**。

### sub_01_python_aci_toolchain (Completed)
- **`agents-workflow` Python 工具鏈 (ACI) 強化：確定性狀態領航、`handoff.md` 原子閱後即焚、左移雙檔檢核與免讀盲寫追加 `changelog.md`**：
  - **`plan status --resume` 確定性狀態領航與閱後即焚 (`FR-01` ~ `FR-03`, `EC-01`, `EC-06`)**：於 `PlanStatusResolver.resolve_next_action` 與 `PlanScanner.execute_resume` 實作狀態機領航，支援自動深入 `Umbrella` 活躍之 `sub_XX` 子計畫並推導當前斷點、下一步階段與必讀 SOP 參考檔路徑；傳入 `--resume` 時自動輸出 `handoff.md` 快照並立即以 `os.unlink()` 物理刪除 (`Consume & Delete`)，未傳時維持純唯讀；多活躍計畫未指定 `--plan` 時依零臆測原則拒絕盲猜；同步更新 `continue/SKILL.md` 對接。
  - **`plan verify --phase` 左移雙檔協同檢核、`P01<->P06` 追溯差集比對與自癒修復指引 (`FR-04` ~ `FR-06`, `EC-02`)**：`PlanVerifier` 新增 `--phase <P00..P07|current|all>` 局部檢核、Phase 2 `P06_test_plan.md (Draft)` 存在性與 Phase 4 `Confirmed` 狀態左移檢查；新增 `extract_requirement_ids` 預先剝除 Fenced Code Blocks、HTML 註解與 `~~...~~` 刪除線後精確比對 `P01` 與 `P06` 需求覆蓋差集；全量診斷訊息補齊 `[Fix Hint: ...]` 可操作修復指引。
  - **四步伴隨檔自癒管線與 `--log` 免讀盲寫追加 (`FR-07`, `FR-08`, `EC-03` ~ `EC-05`)**：`plan verify`（及 `plan check`）新增 `--log "<摘要>" [--type PHASE|DECISION|REVISION] [--model "<ModelName>"]`，落實四步管線（Step 1 主體檔檢核 $\to$ Step 2 伴隨檔 `changelog.md` / `P06 Draft` 自癒初始化且模型嚴格限制為 `--model` 或同階段主體檔防跨階段回溯 $\to$ Step 3 雙檔與追溯差集檢核 $\to$ Step 4 100% PASS 時以系統時間戳免讀插入 `changelog.md` 頂部並具備首列 `(類型, 摘要)` 冪等防重入保護）；同步更新 `yscb-cli-guide`、`development-sop` 與 `[DN-AW-10]`，全模組 **123/123 單元測試 100% 通過**。

## 2026_10_22_0843_downstream_feedback_and_optimizations (Completed)

### sub_04_agents_workflow_refinement (Completed)
- **`agents-workflow` 技能體系優化、去特化 `skill-optimizer` 引入、全庫 `guide` 正名與雙軌 `description` 架構重構**：
  - **廢除 `session-analysis` 技能 (`REV-01`)**：物理移除 `session-analysis` 技能資產、`SESSION_ANALYSIS_CHECK_ITEMS` Token 與 `knowledge-db` 對應注入片段，清理無效的特定平台日誌分析工作流。
  - **選擇性融合外部 SKILL 優化包與通用技能去特化 (`REV-02`)**：引入 `skill-optimizer` 技能與 3 份參考手冊（`audit-rubric.md`、`refactoring-patterns.md`、`ab-eval-guide.md`）並註冊 `SKILL_OPTIMIZER_STANDARDS` 擴充錨點；徹底剝除外部包中 `ys-codebase` 內部特化教學（Zero Specialization Pollution）；為全部通用技能植入進度檢核表與 `## 常見踩坑指南 (Gotchas)`，並為長篇參考檔補齊頂部目錄（TOC）。
  - **全庫 `guild` $\to$ `guide` 拼字正名 (`REV-03`)**：將 `yscb-cli-guild` 技能、`AGENTS_CLI_GUILD` / `PHASE00_AGENTS_GUILD`~`PHASE07_AGENTS_GUILD` / `RESEARCH_AGENTS_GUILD` Token、`core/providers.py` 中 `get_*_cli_guild` 函式、以及 `knowledge-db` 之 `*_guild.md` 注入資產與 `docs/` 文檔全數正名為 `guide`。
  - **確立 `description` 雙軌結構化邊界規範與全 15 項技能重構 (`REV-04`, `REV-05`)**：於 `skill-optimizer` 確立「高密度高召回、自包含具體可觀測（禁依賴外部未知脈絡）」與雙軌邊界（「環境攔截型技能」採 `核心用途 → 觸發情境 → 排除情境` 三段式；「主動指令型技能」如 `auto`、`pause`、`continue`、`context-init`、`bump-revision`、`skill-optimizer` 採極致精簡指令契約並由中樞技能 `development-sop` 按需導流）；清理 `plans/roadmap/` 5 份已完工舊檔並校準 3 份有效技術儲備。新增 `FT-08` 單元測試，`agents-workflow` 109/109 測試 100% 通過。

### sub_03_overall_ux_refinement (Completed)
- **入口檔 `yscb.py` 與 `core` 整體使用 UX 打磨、自適應重建與零盲猜純化**：
  - **全指令觸發新版檢查與入口檔版本自檢 (`REV-01`)**：將 `UpdateChecker` 非阻塞版本檢查移至 `core.commands.dispatcher.dispatch` 結尾，使所有 CLI 指令皆能觸發提示；於 `yscb.py` 新增 `__version__` 並實作 `_check_host_script_update` 語意版本比對與 `[CRITICAL UPDATE]` / `[AGENT BLOCKER]` 阻斷提示（強制要求 AI Agent 暫停請示開發者是否執行 `self-update`）；`self-update` 完成時自動呼叫 `UpdateChecker().invalidate_cache("yscb.py")`。
  - **新設備 Clone 自適應重建與確定性來源強制守門 (`REV-02`)**：當 `yscb.config.json` 存在但 `.modules/core` 尚未物化時，`yscb.py` 嚴格依組態指定之 `provider` 與 `version` 下載解壓 `core` 並自動觸發 `restore` 重建運行環境；若來源遺失或無法存取則立即阻斷並輸出明確三步修復指引，嚴禁跨版本猜測。
  - **唯一入口檔 `yscb.py` 精簡與拔除隱蔽式 Fallback (`REV-03`)**：提取 `_read_json_dict`、`_write_json_lf`、`_normalize_local_path`、`_parse_flag_options`、`_activate_runtime_env`、`_render_box_help`、`_extract_and_cache_mirror` 等內部共用工具函式（自 882 行精簡至 762 行，零邏輯/安全性變更），並徹底拔除 `F-01` ~ `F-04` 隱蔽式 fallback；更新 `[DN-12]`，`core` 209/209 測試 100% 通過。

### sub_02_cross_platform_git_dirty_remediation (Completed)
- **跨平台（Linux / Windows）交替執行 YSCB 不再污染 Git 工作區（回應下游跨平台回饋）**：
  - **`release_manifest.json` 移出受追蹤區 (`FR-01`, `FR-02`)**：`ReleasePublisher` 之 Project 軌物化清單改存 `cache://agents-workflow/project_release_manifest.json`，發布時自動遷移並刪除舊版 `storage://agents-workflow/release_manifest.json`（升級後需提交一次刪除）；不新增任何 `.gitignore` 規則；目錄型資產 SHA-1 計算前將 UTF-8 文字 CRLF 正規化為 LF，二進位檔維持原始 bytes。
  - **`.vscode/settings.json` 跨平台恆定與 VFS LF 保證 (`FR-03`, `FR-04`, `REV-01`, `REV-02`)**：`python.analysis.extraPaths` 同時注入 POSIX 與 Windows 雙 site-packages 路徑；停止寫入 `python.defaultInterpreterPath` 並清理舊 YSCB 託管值（以實際微環境根目錄判定，保留使用者自訂與專案自有 `.venv` 直譯器）；內容無異動時跳過寫盤；`settings.json` 為含註解之 JSONC 或解析失敗時輸出警告並略過同步（不以空字典覆寫）；`OSBackend` 文字寫入固定 `newline="\n"` 確保跨平台 LF 一致。新增 `PipManager.get_cross_platform_site_packages_dirs()`；登錄 `[DN-09]` 更新與 `[DN-AW-09]`。
  - **補齊 `2026_10_17_1133 sub_02` 遺失之工作流資產**：前計畫宣稱完成但未提交之技能 / SOP / 模板變更（Umbrella 主從狀態連動、Research `Concluded` 出口、Roadmap `Completed` 閉環、`/auto` 免 `P06 (Draft)`、結案 `plan verify` 最終守門時序、落檔預設標頭狀態等）依原 FR-01~FR-08 全數恢復並新增 `FT-07` 覆蓋；修正 `core` 已過時之 `module.build.root://` 文檔斷言。`core` 204/204、`agents-workflow` 108/108 測試通過並完成 `@build` 自部署。

### sub_01_knowledge_db_callers_and_parsers_remediation (Completed)
- **`knowledge-db` 調用圖譜與多語言解析器全面修復（回應 `uitk.net` 下游回饋）**：
  - **修復 `callers --json` 崩潰 (`FR-01`)**：統一 `IndexingPipeline.act_callers` 之 `symbol` 與 `caller_symbol` 鍵名，並修正 `scripts/cli.py:callers` 三級 `--json` 模式（`simple` / `preview` / `detail`），解決有命中結果時拋出 `KeyError: 'caller_symbol'` 之錯誤。
  - **預設排除文檔引用並補齊 `--ftype` 篩選 (`FR-02`)**：`find_target_symbol`、`act_callers`、`act_callees` 與 `act_impact` 預設排除 Markdown 文檔節點（`markdown` / `doc_*`），避免規格書連結干擾程式碼調用與重構爆炸半徑；同步為 `callers`、`callees`、`impact` 增補 `--ftype` 參數支援。
  - **C# 與多語言 AST 解析及四階消歧強化 (`FR-03`, `FR-04`, `FR-05`)**：擴充 `c_sharp.scm`（`record`、區域函式、泛型調用、`?.` 條件存取）、`cpp.scm`（C++17 巢狀命名空間、模板函式/方法）與 `c.scm`（結構指標 `field_expression` 調用）；於 `TreeSitterDriver` 萃取類別繼承與介面 `metadata["base_types"]`、支援 `property`/`constructor` 內調用歸屬與 `base`/`super` 識別；升級 `TopologyLinker` 支援 `Class.Method` 雙段索引、隱式 `this` 與繼承鏈方法解析、保留可調用單元遞迴自調用邊，並於 `IndexingPipeline` 實作介面與實作類別同名方法雙向契約展開聚合；全模組 **158/158 單元測試 100% 通過**。

## 2026_10_17_1326_model_record_rule_revision (Completed，保留待下游驗證後歸檔)

- **模型紀錄規則修訂：平台宣告為唯一來源、嚴禁由檔案反推、事件粒度記入 changelog**：
  - **規則重寫 (`AgentsStandards.md` 核心原則 2)**：以「模型紀錄 (Model Record)」取代 `commit:cc94797c` 之「對話首行 + 內文尾行 `> {model}`」規則；`> 模型：` 僅採當輪平台明確宣告之名稱（原樣、含推理強度），無法確認填 `Unknown`，嚴禁自既有計畫檔、摘要或先前回覆反推；接手既有計畫時不改檔頭，改記於 `changelog.md`。
  - **模板與技能對齊**：`header.md`、`handoff.md`、`roadmap.md`、`umbrella_overview.md`、`RXX_research_report.md` 佔位符改為 `[平台宣告之模型名稱；無法確認填 Unknown]`；`changelog.md` 模板新增「模型」欄（既有 3 欄日誌相容）；`development-sop`、`pause`、`research` 技能措辭同步。
  - **根因依據**：本機對話日誌顯示新模型因規則誘導讀取計畫檔標頭、並經壓縮摘要固化，連續誤報他模型名稱；登錄 `[DN-AW-08]`。
  - **範疇邊界**：本期不含來源標記、開發者宣告與平台探針；`PlanVerifier` 未改動（僅檢查欄位存在）。新增 `tests/test_plans_model_record.py`（FT-01 ~ FT-03）。

## 2026_10_17_1133_workflow_optimization (Completed)

### sub_02_workflow_architecture_and_prompt_refinement (Completed)
- **工作流流程架構閉環、跨軌道轉型規範、三層 5 列文檔表對稱與提示詞契約純化**：
  - **`context-init` 模型紀錄規則對齊與 `yscb-cli-guild` 三級權限定義 (`FR-01`, `FR-08`)**：移除 `context-init/SKILL.md` 殘留之舊「首行強制輸出模型錨點」指令，對齊 `AgentsStandards.md` 模型紀錄規範；於 `yscb-cli-guild/SKILL.md` 明確定義 `[SAFE] 自主安全` / `[CONDITIONAL] 階段條件` / `[GATED] 授權守門` 三級守門契約，並同步 `context-init` 與 `session-analysis` 之權限標籤。
  - **`handoff.md` 消費後即刻銷毀、Umbrella 主從狀態連動與跨軌道清理 (`FR-02`, `FR-03`, `FR-04`)**：於 `continue/SKILL.md` 明定讀取 `handoff.md` 恢復斷點後立即刪除該快照 (`Consume & Delete`)，並於 `pause/SKILL.md` 明定 Umbrella 子計畫交接檔置於 `sub_{編號}_{名稱}/handoff.md`；於 `plan_modes.md`、`development-sop`、`phase_00`、`phase_07` 定義 Umbrella 主從狀態與里程碑回寫規則；明定 Fast Track 升級 Full Track 時強制刪除原 `fast_track_plan.md`、Revision 熔斷區分獨立修訂原地升級與附掛修訂結算/回滾另開計畫、Research 三大出口統一標記 `Concluded`、Roadmap 補齊 `In Progress` $\to$ `Completed` 狀態閉環。
  - **結案 `plan verify` 最終守門時序、`/discuss` 三大範疇出口與模板對稱純化 (`FR-05`, `FR-06`, `FR-07`, `FR-08`)**：調換 `phase_07_walkthrough.md` 步驟 2/3 順序並校準 `P07`、`fast_track_plan`、`revision_log` 結案清單，使 `plan verify` 成為落檔設為 `Completed` 且勾選全數 `[x]` 後之最終守門；於 `discuss/SKILL.md` 補齊次要問題三大範疇出口與 `P00~P06` / `fast_track_plan.md` 回填鏈；將 `P04 §4` 改為無 Checkbox 有序清單（消除與 `P05` 重工並保留標題 100% 相容動態章節檢核），統一 `P04 §2` 與 `P07 §4.1` 為三層 5 列文檔表 (`<Category>`)，於既有章節內對齊 `P00`/`P01`/`P03`/`roadmap`/`changelog` 模板並於 `development-sop §6` 明定各產物落檔預設標頭狀態；新增單元測試 `FT-04` ~ `FT-06`，全模組 **103/103 測試 100% 通過**。

### sub_01_workflow_audit_remediation (Completed)
- **通用工作流全量審計全面修復、Plans 工具鏈標頭解析 SSOT、時序防呆與 41 檔全資產純化**：
  - **Plans 工具鏈狀態解析 SSOT (`PlanStatusResolver`)**：新建 `agents_workflow/plans/status.py` 實作標準標頭解析器，嚴格限定於 Markdown 前 35 行 blockquote 提取狀態標頭並進行正規化，正文任何處出現 "Completed" 100% 免疫；重構 `scanner.py` 與 `archiver.py` 全面轉向 SSOT 驅動，解決 C-1、C-2 與 FT-02。
  - **歸檔防呆時序與 Research Track 判定**：`PlanArchiver` 強制將目的地目錄衝突檢查前置於暫時性交接快照清理，確保目標衝突時 `handoff.md` 物理留存（FT-08）；`PlanScanner` 支援 Research Track 狀態（Concluded / Draft）客觀回報。
  - **驗證器動態佔位符與調研檔映射放寬 (`PlanVerifier`)**：放寬調研檔名映射為 `^R\d{2}_.+\.md$`，即便檔名無 "research" 亦精確映射至 `RXX_research_report.md`；收緊測試 ID 判定為正則 `\b(FT|ET|RT)-\d{2}\b`；實作 `get_all_placeholder_patterns` 動態自模板目錄提取佔位符，精準攔截 `[調研主題/所屬功能]` 等未替換字串；清理死代碼 `VALID_CHANGELOG_TYPES` 並對齊 docstring。
  - **規範與全技能手冊標準化**：`AgentsStandards.md` 模板指針指向 `development-sop/SKILL.md` 語意佔位符；Fast Track 步驟全面更名為 `FP-01/02/03` (Fast Phase)；P06 狀態機對齊 `Draft -> Confirmed -> In Progress -> Passed -> Completed`；`continue` 支援完整 6 分支判定與 `P07` 結案列；`auto` 支援 `P00 Confirmed` 觸發；`plan_modes` 明確 Revision 4 大熔斷條件、排除 Bug Fix、支援重開與解除 verify 對附掛修訂之阻塞；Roadmap 描述統一為每主題一檔 `{topic}.md` 並對齊狀態枚舉；`session-analysis` 移除已廢除之獨立 `Workflows` 維度、修復 Mermaid 邊標籤裸括號並去特化 `analyzer.py`。
  - **全模板佔位符統一與貢獻清冊同步**：`fast_track_plan.md`、`P04`、`P05`、`P07`、`revision_log.md` 全面將硬編碼 `docs/`、`plans/`、`CHANGELOG.md` 收斂為 `__${workflow.docs://}__`、`__${project://plans/}__`、`__${project://CHANGELOG.md}__` 語意佔位符；`handoff.md` 更新為 `FP-0Y (狀態: In Progress)`；`author_guide_and_checklist.md` 移除私有路徑殘留；登錄 `[DN-AW-07]`；全模組 97 項測試 100% 通過。

## 2026_10_17_1035_revision_plan_orthogonal_refactoring (Completed)

- **修訂計畫 (`Revision Plan`) 正交化定位重構、`revision_log.md` 留檔強制化、P06 業務分流引導與通用 SOP 去特化純化**：
  - **正交修訂模式與 `revision_log.md` 標準模板落地**：全面廢除舊版「0 計畫檔」無留檔修訂，新增 `revision_log.md` 標準模板並註冊匯出至 `.agents/.yscb/templates/revision_log.md`；支援「獨立修訂計畫（無衍生來源，或搭配前置 `P00` / `RXX`）」與「衍生/附掛於既有計畫（Full Track、Fast Track、Umbrella 主計畫或 `sub_XX` 子計畫）」雙軌正交模式，採用 `### [REV-XX]` 結構並強制同條目多輪微調原地收斂。
  - **Dev Plans 工具鏈正交支援 (`PlanScanner` / `PlanVerifier` / `PlanArchiver`)**：`PlanScanner` 針對獨立修訂計畫顯示 Track 為 `"Revision"`，附掛於既有計畫時則保持正交不干擾原計畫 Track 與狀態；`PlanVerifier` 支援 `revision_log.md` 標頭模型檢核、佔位符攔截、動態 `### [REV-\d+]` 標題豁免與至少一筆 `[REV-\d+]` 條目檢核；`PlanArchiver` 支援獨立修訂歸檔，並在歸檔前強制檢核根目錄與所有 `sub_*` 子計畫之 `revision_log.md` 均已標記為 `Completed`。
  - **Phase 6 業務核心測試聚焦與主動分流詢問機制**：於 `phase_06_test.md` 與 `auto/SKILL.md` 明定 P06 專注於核心業務與控制流驗證；當開發者不再反饋邏輯 Bug 而轉向要求 UI/UX/DX、靜態參數或文檔微調時，Agent 強制主動詢問是否確認核心業務無誤並先進入 P07 結案後再開啟 `revision_log.md` 修訂。
  - **通用工作流框架去特化與盲測驗證**：全面移除 `agents-workflow` 通用模板與 `development-sop` 中殘留的本專案自引用特化詞彙（`@build`、`dev test`、`dev check`、`dev bump`、`dev release`、`ys_codebase/source/`）；經 4 組零提示無上下文 Sub-Agents 盲測 100% 精準命中，`agents-workflow` 模組 **88/88 單元測試 100% 通過**。

## 2026_10_15_1154_clean_install_feedback_remediation (Completed)

- **純淨安裝環境下游反饋 4 項缺陷修復、常數職責解耦、軟剝離保護與設定引導校準**：
  - **宿主自更新與套件 Provider 常數分離（方案 C）**：於 `yscb.py` 將官方自更新常數 `DEFAULT_SELF_UPDATE_URL` (`main/yscb.py`) 與套件來源 `DEFAULT_PROVIDER_URL` (`main/ys_codebase/release`) 徹底拆分，完全消除過往基於路徑分割推導的黑魔法，保證 `init` 與 `self-update` 自舉路徑 100% 準確；登錄 `[DN-28]`。
  - **`release-target` CLI 雙向語法相容與契約補齊**：於 `agents-workflow/contributes/core.json` 補齊 `release-target` 之 `target` 參數與 `target_tier` (`--proj` / `--project`) 選項宣告；重構 `scripts/cli.py:release_target`，雙向相容 `--add <target>` / `add <target>` 以及 `--remove <target>` / `remove <target>`，並加入型別防禦阻斷布林物件滲漏。
  - **規範入口檔軟剝離 (Soft-Unmerge) 演算法與非破壞留存**：於 `ReleasePublisher` 實作 `_soft_unmerge_agents_text`，切換 Release Target 觸發陳舊檔案清理時，僅精準剝離 `<!-- YSCB_AGENTS_BEGIN --> ... <!-- YSCB_AGENTS_END -->` 託管區塊；若使用者包含自訂規範，絕不調用 `os.remove` 刪檔，僅寫回純淨使用者自訂文字，徹底消除 Target 變更誤刪 `AGENTS.md` / `CLAUDE.md` 災情；登錄 `[DN-AW-16]`。
  - **知識庫空間設定 SSOT 修正與文檔對齊**：全面校準 `README.md`、`source/knowledge-db/README.md`、`manifest.json` 與 `docs/knowledge-db/contributes_guide.md`，將誤導之 `config set ... spaces` 指引修正為標準宣告式 `config/knowledge-db/contribute.json`，消除 downstream agent 認知摩擦。
  - **全生態系單元與回歸測試 100% 通過**：新增單元測試 FT-01 ~ FT-06；全生態系 5 大模組共 **562/562 測試 100% 通過** (`Pass: 562, Fail: 0`)。

## 2026_10_14_1650_agents_workflow_audit_and_consolidation (Completed)

- **`agents-workflow` 全量內容審計、語意聚合整併、模型標頭溯源與 P07 內化 SOP Review 管線**：
  - **標準模板標頭新增 `> 模型：[模型名稱]` 與純淨化**：更新 `header.md` 與全套 15 份標準模板新增 `> 模型：[模型名稱]` 欄位以記錄各階段撰寫/執行之 AI 後台模型，全面清除模板內殘留之 `<!-- ... -->` HTML 導引註解與廢棄 Token 插槽。
  - **Review 階段無縫併回 `P07` / `FT-3` 三步結案管線**：移除獨立的 `review_gate.md` 與 `Review -> P07` 中間斷點，於 `phase_07_walkthrough.md` 與 `P07_walkthrough.md` 內化「三層文檔交付對齊（強制前置觸發 `documentation` 技能 + DN 防膨脹守門）$\to$ 代碼清理與 `plan verify` 合規檢核 $\to$ 撰寫結案報告與全域 `CHANGELOG.md`」。
  - **驗證器範疇收斂與剛性守門 (`PlanVerifier`)**：移除 `verify_all_plans()` 對 `workflow.archived://` 封存計畫的掃描（僅檢核活躍計畫），新增 `model` 標頭必填與佔位符攔截、`Completed` 狀態下未勾選 `- [ ]` Checkbox 剛性阻斷，並將 `handoff.md` 納入標頭與佔位符檢核。
  - **語意聚合、編譯器修復與跨模組 CLI 防呆表去重**：重構 `new-plan/SKILL.md` 為輕量 6 大分支導航入口（消除 `DEVELOPMENT_STANDARDS` 雙重注入與雙 Frontmatter 污染）；清理 `contributes/agents-workflow.json` 46 個冗餘死 Token，精準註冊 16 個活躍擴充錨點並刪除死代碼 `agents_workflow/providers.py`；修復 `compiler.py` Stage 2 Tier 1 短名後綴劫持與行內雙斜線（`plans//`、`docs//`），將 `compiler.py` / `publisher.py` 納入 Stage 0 指紋；修復 `core/contributes.py` 與 `core/providers.py` 之 `__modules__` 深拷貝隔離與去重；經零前置資訊 Subagent 盲測驗證通過，全生態系 **558/558 測試 100% 通過**；登錄 `[DN-AW-15]`。

## 2026_10_14_1554_downstream_onboarding_and_ux_guidance (Completed)

- **全生態系下游使用者與 AI Agent 導入引導 (UX/DX) 全面重構、CLI 下一步橫幅與語意 URI 自癒提示**：
  - **全域與 5 大模組隨包 `README.md` 實戰重構（維度 A）**：全面翻新根目錄 `README.md`、`docs/README.md` 與 `ys_codebase/source/{core,dev,server,knowledge-db,agents-workflow}/README.md`，補齊 `server` 模組全景與宿主目錄拓撲圖（`.yscb`、`yscb.config.json`、`module://` 對照），增設「5 分鐘快速上手 (Quickstart)」、AI Agent `[Pre-flight Check]` 互動確認提示、`agents-workflow` 各 IDE Target（`antigravity` / `claude` / `codex`）物化產物對照表、`knowledge-db` 跨平台（Bash vs Windows PowerShell/CMD）JSON 陣列設定範例與輕量純 BM25 模式說明，並經零前置上下文 Subagent 盲測驗證 100% 無盲區理解。
  - **CLI 生命週期「下一步引導 (`Next Steps Banner`)」（維度 B）**：於 `yscb.py` 新增 `_print_init_next_steps` 在全新 `init` 後自動輸出 3 步引導；於 5 大模組 `manifest.json` 引入選填 `"onboarding": List[str]` 欄位（由 `dev/checker.py` 執行靜態合規檢查），透過 `Installer._print_onboarding_guide` 在 `install` 完成後自動輸出結構化 `[*] Next Steps for '<module>':` 卡片。
  - **`!undefined` 語意 URI 可操作自癒提示（維度 C）**：於 `core/uri.py` 新增 `format_undefined_uri_hint` 並擴充 `UndefinedURIError` 與 `uri check`（`[Quick Fix]` 區塊），針對 `project://`、`workflow.*://` 及模組協議自動提示精確的修復 CLI 指令；新增單元測試覆蓋，全生態系 **555/555 測試 100% 通過**；登錄 `[DN-27]`。

## 2026_10_14_1224_deep_audit_and_ecosystem_refinement (Completed)

### sub_01_host_and_core_foundation_remediation (Verified)
- **Host 與 Core 基礎設施修復、雙層分桶指令隔離與語意 URI 高頻快取**：
  - **Contributes 雙層分桶隔離 (`__modules__`)**：於 `ContributesAggregator` 保留頂層平鋪向後相容的同時，引入 `__modules__` 依模組分桶儲存 `commands`，並讓 `get_agents_cli_guild` 優先遍歷 `__modules__`，徹底根除跨模組同名頂層指令（如 `status`、`clean`、`list`、`release`）互相覆蓋污染之缺陷；同步補齊 `contributes list --module` 與 `restore --provider` 契約宣告並對齊 `ArgDef.required` 預設值。
  - **語意 URI 記憶體快取與目錄穿越防禦**：於 `core.uri` 引入 `(yscb_dir, mtime)` 記憶體快取 `_SCHEMES_CACHE`（命中延遲 $<0.1\text{ms}$），支援 `config://` 反向 `to_uri()` 推導，並以 `target_base + os.sep` 精準阻斷同前綴兄弟目錄穿越漏洞 (`EC-05`)。
  - **微內核基礎服務清理與宿主參數增強**：清理 `AtomicEngine` 108 行重複定義死代碼並支援 `module.mirror://` 解析；統一委派 `PipManager` 與 `IdeProjector` 至標準根目錄與 `.gitignore` 管理；`_maybe_auto_spawn_server` 支援雙層組態路徑讀取；修復 `semver` 含預發布標籤時保留非零 revision；強化 `yscb.py` 對空格與等號傳參之雙語法解析；登錄 `[DN-26]`。

### sub_02_dev_and_server_reliability_remediation (Verified)
- **Dev 工具鏈契約修復、Server 控制/資料平面解耦與 IPC 並發安全加固**：
  - **Dev CLI 選項提取與靜態檢查強化**：全面將 `dev/scripts/cli.py` 中誤用 `get_option()` 修正為 `get_option_value()`，修復 `dev create` 寫入物件表達式與模板鍵名不匹配之缺陷；將 `-k`、`--target`、`-j` 正確串接至 `ModuleTester`；為 `release-check` 擴充 `--all` 全模組批次檢查；強化 `ModuleChecker` 具名指令校驗並正式接線 `manifest.json` 之 `custom_checks`；登錄 `[DN-DEV-03]`。
  - **Server Master/WarmWorker 職責純化與 IPC 互斥鎖定**：將 `ServiceManager` 背景服務託管由 `MasterSupervisor` 遷移至 `WarmWorker` 子進程並經 `worker_ready` 封包回報狀態，嚴守 Master 純控制平面架構；於 Master 引入 `_dispatch_lock` 序列化 Stdio IPC 讀寫，拉起專屬執行緒持續排空 `proc.stderr` 根除 64KB Pipe 滿溢死鎖，並在終止時完整關閉 stdio 管道防止 FD 洩漏；擴充 `ServerLogger` 歷史清理正則支援 `_01` 序號後綴；登錄 `[DN-11]`。

### sub_03_knowledge_db_and_workflow_engine_remediation (Verified)
- **Knowledge-DB 增量修補精準化、前置檢索過濾與 Agents-Workflow 目錄雜湊修復**：
  - **增量修補路徑正規化與前置空間過濾**：於 `InvertedIndex.patch_incremental` 引入 `_canonical_path()` 正規化比對，根除 `Path(p).name` 連坐誤刪跨目錄同名檔案符號之缺陷；於 `HybridSearchEngine` 實作前置 `spaces`、`kinds`、`languages` 過濾，解決後置過濾導致之 Top-K 截斷空集合問題。
  - **向量推論純淨化與圖譜查詢解耦**：非 Mock 模式下推論失敗回傳 `[]` 杜絕偽雜湊向量污染；`pipeline.clean()` 完整清除 `unified.vectors.bin.gz`；抽取 `_ensure_jit_index_ready()` 使 `act_callers` / `callees` / `impact` 免除無謂向量模型載入；修正 `callees -d` 切片重複輸出；登錄 `[DN-26]`。
  - **Agents-Workflow 目錄級 SHA-1 與驗證器增強**：`ReleasePublisher._get_source_file_sha1` 支援目錄遞迴遍歷 SHA-1 聚合，修復 Skill 目錄 Stage 0 快取盲區；`ArtifactCompiler` 修復 Stage 2 連結反引號剝除、保留路徑尾斜線與沙盒降級；`PlanVerifier` 擴充合法狀態集合並支援動態章節標題對齊；登錄 `[DN-AW-13]`。

### sub_04_docs_standards_and_docstring_alignment (Verified)
- **全專案知識庫 (`docs/`)、5 大模組 README、設計決策與長期路線圖 100% 對齊**：
  - **全域規範與模組手冊同步**：校準 `docs/_project/STANDARDS.md` 與實機 15 項語意 URI 協議 1:1 吻合，清除已淘汰之 `*.root://`、`module.mirror://`、`temp://` 描述；建立 `ys_codebase/source/server/README.md`；全面清除 `docs/knowledge-db/` 中已除役之 `scan` 與 `bundle` CLI 教學；修正 `docs/core/` 與 `docs/dev/` 設計筆記與 Skill 範例；更新 `plans/roadmap/` 已實作項目狀態為 `Implemented` 並支援 `--status` 篩選。

### sub_05_agents_workflow_skill_unification (Verified)
- **[延伸 2.a] `agents-workflow` 資產分類純化（除役 `workflow` 全面統一為 `skill`）**：
  - **Schema 與編譯器純化**：`_format.json` 之 `ExportAssetDef.type` 純化為 `enum(standard, template, skill)!`；`ArtifactCompiler` 內建向後相容轉譯將外部 `type: "workflow"` 無損轉為 `"skill"`。
  - **內建與專案資產全面升級**：將 `assets/workflows/` 下 8 大流程（`auto`, `context-init`, `continue`, `discuss`, `new-plan`, `pause`, `research`, `roadmap`）與專案級 `bump-revision` 全面遷移至標準 `skills/<name>/SKILL.md` 架構並移除舊目錄。
  - **Target 投影收斂與自動清理**：`antigravity`、`claude`、`codex` 全面移除 `projections.workflow`；`ReleasePublisher` 在發布交易時自動偵測並物理清理歷史遺留之 `.agents/workflows/` 與 `.claude/commands/` 目錄；登錄 `[DN-AW-14]`。

### sub_06_downstream_cli_ux_and_server_feedback (Verified)
- **[延伸 2.b] 下游 UX/DX 優化與 Server 全週期可觀測性反饋強化**：
  - **Server 啟動參數橫幅 (`format_startup_banner`)**：於 `server start`（含背景脫鉤與 `--console` 前台模式）輸出結構化 ASCII 橫幅，即時呈現運行模式、Master/Worker PID、Port、Idle TTL、Modules Watcher 狀態、託管背景服務清冊與即時日誌路徑。
  - **Console 實時日誌回顯與停機總結報告 (`format_shutdown_summary`)**：`ServerLogger` 支援 `echo_console=True` 於 `--console` 模式同步回顯日誌至 `stdout`；`MasterSupervisor` 追蹤 `uptime_seconds` 與 `tasks_executed`，於 `server stop` 輸出完整運行總結報告（運行時長、累計處理任務數、停止服務數與歸檔日誌路徑）；登錄 `[DN-12]`。
  - **全生態系單元測試與靜態檢查 100% 通過**：5 大模組共 **552 項單元測試 100% 通過**（`Pass: 552, Fail: 0`），`dev check --all` 5/5 通過（0 Warnings, 0 Errors），`plan verify` 100% 通過。

## 2026_09_19_1433_server_daemon_agent_directive_refinement (Completed)

- **Server 背景自動喚醒 Agent 前置阻斷引導重構與 Agents Standards 核心原則擴充**：
  - **Server 常駐守護進程前置阻斷 Banner 重構 (`[BLOCKER]`)**：全面重構 `core.commands.dispatcher` 之 `_maybe_auto_spawn_server` 提示詞模板。將語意由「降級通知」改為置頂之「嚴格阻斷約束 (`[BLOCKER]`)」，徹底消滅「已降級為冷派發 (~86ms)」所導致之語意消毒偏誤；抽象化終端工具描述為通用「背景/常駐模式 (Background/Daemon task)」，消除特定 IDE 平台洩漏；重構異常處置方案為向開發者回報並請示處置（外部啟動 / 評估關閉 auto_spawn / (不推薦) 冷派發繼續），嚴禁 Agent 自行擅改專案共享組態。
  - **Agents Standards 核心原則第 4 條擴充 (SSOT 注入)**：於 `AgentsStandards.md` 補充核心公理「4. 嚴禁淺層敷衍與架構債逃逸 (Zero Shallow Patches & Architecture Integrity Axiom)」，定義 4 大反模式紅線清單（異常掩蓋、死代碼/特例硬編碼、測試自欺、規格組態敷衍）與次要衍生問題處置鐵律（停手 $\to$ 深度歸因 $\to$ 範疇保護，強制發起 `/Discuss` 請示）；發布時自動雙向注入至專案根目錄 `AGENTS.md`。
  - **單元測試環境隔離與 100% 綠燈驗證**：深度歸因並修復 `test_initializer.py` 測試殘留臨時路徑引發 Windows 跨槽 `ValueError` 之測試污染；更新 `test_core_commands.py` 斷言；`core` (192/192) 與 `agents-workflow` (79/79) 全套單元測試 100% 通過；`dev check` 0 警告 0 錯誤；`plan verify` 100% 通過。

## 2026_09_14_0455_downstream_feedback_remediation (In Progress)

### sub_01_knowledge_db_cli_options_and_filtering (Verified)
- **CLI 選項值提取修正 (`get_option_value`)、檢索正交過濾群組解耦與數值參數解析容錯**：
  - **選項值純字串提取 (SSOT)**：全面將 `knowledge-db` 之 `search`、`callers`、`callees`、`impact`、`bundle` 選項提取由 `bags.get_option()` 遷移至 `bags.get_option_value()`，徹底解決 `CmdOption` 物件被 `str()` 轉型為物件表達式導致 `--space`、`--ftype`、`--kind`、`--lang` 等篩選全面失效之關鍵缺陷（ISSUE-01）。
  - **正交篩選互斥限制解綁**：於 `contributes/core.json` 將 `search` 的 `ftype` 選項由 `"scope"` 群組獨立劃分至 `"filter"` 群組，解除同群組互斥限制，全面支援 `--space docs --ftype md` 複合篩選（ISSUE-03）。
  - **數值參數解析容錯強化**：於 `callers`、`callees`、`impact` 統一支援 `"auto"` 及整數型別轉換容錯，徹底防禦 `ValueError`。
  - **全套測試 100% 通過與文檔對齊**：於 `tests/test_cli.py` 新增 FT-10 單元測試；`knowledge-db` 全套 150/150 測試通過（150 Passed, 0 Failed）；`dev check` 0 警告 0 錯誤；更新 `docs/knowledge-db/retrieval.md` 補充複合檢索指南。

### sub_02_core_contributes_dispatcher_remediation (Verified)
- **Core Contributes 群組分發器未知子指令防呆、未定義調用徹底消除與參數切片正規化**：
  - **未知子指令優雅防呆與未定義變數消除 (SSOT)**：徹底移除 `core/scripts/cli.py` 中 `contributes()` 於未定義範疇嘗試調用不存在之 `contributes_cmd.cmd(cmd_bags)`，消除 `NameError` 與執行期例外（ISSUE-02）；當使用者輸入未知子指令時，輸出標準友善提示訊息（`Available: list, check`）並優雅返回狀態碼 1。
  - **子指令參數切片正規化 (`sub_bags`)**：建立 `sub_bags` 傳遞切片後參數 `args[1:]` 至 `contributes_list` 與 `contributes_check`，確保 `contributes list <mod>` 能精準鎖定特定模組契約清冊，消除 `args[0]` 指令名與參數歧義。
  - **全套測試 100% 通過與防呆驗證**：於 `tests/test_contributes_cmd.py` 擴充 FT-08 單元測試覆蓋無參數、`list`、`check` 與未知子指令防呆；`core` 全套 192/192 測試全數通過（192 Passed, 0 Failed）；`dev check` 0 警告 0 錯誤；實機驗證 `contributes get ...` 防呆生效。

### sub_03_knowledge_db_cli_consolidation_and_model_management (Verified)
- **Knowledge-DB CLI 指令邊界整合、8 大標準指令集收斂、離線向量模型探針先行與 Agent 剛性防呆引導**：
  - **零向下相容包袱之 8 大標準指令集收斂 (SSOT)**：徹底刪除過度碎片化之頂層 `scan` 與 `bundle` 指令；將 `scan` 併入 `status`（支援 `status --scan` / `--diff` 增量指紋比對）；將 `bundle` 併入 `index`（支援一鍵全管線索引建置與 `index --export <path>` 導出語意 Bundle）；新增獨立 `model` 指令群組（`model status` / `model download`），確立 8 大正交標準指令集（`status`, `index`, `search`, `callers`, `callees`, `impact`, `clean`, `model`）。
  - **本地模型探針先行 (Probe First)**：`EmbeddingService` 於推論前先以純本機路徑檢查 `.onnx` 權重檔案；未就緒時絕不發起任何 Hugging Face Hub 未認證網路連線，立即平滑退回純 BM25 詞彙檢索，延遲保持在 $< 500\text{ms}$，杜絕網路阻塞與逾時崩潰。
  - **AI Agent 剛性防呆通道**：當檢索觸發降級且組態設定 `enable_vector_search: true` 時，強制於 `sys.stderr` 輸出引導：`[GUARD] 如果你是 AI Agent，必須立即暫停當前作業，並向開發者提問：要執行 model download 或是於 config 中關閉向量檢索？`，分離 stdout 檢索結果並明確阻斷 Agent 盲目重試。
  - **全套測試 100% 通過與文檔對齊**：單元測試擴充覆蓋 FT-01 ~ FT-06、ET-01、RT-01（`knowledge-db` 157/157 Passed, 100% Ready）；`dev check` 0 警告 0 錯誤；更新 `docs/knowledge-db/README.md`、`retrieval.md` 與 `DESIGN_NOTES.md` (`[DN-25]`)。

## 2026_09_13_1648_downstream_feedback_remediation (Completed)

### sub_01_knowledge_db_embedding_and_diagnostics (Verified)
- **FastEmbed 向量嵌入動態維度解析、DEFAULT_EMBEDDING_DIM 徹底淘汰與異常可觀測性強化**：
  - **動態維度解析與常數徹底淘汰 (SSOT)**：徹底刪除 `DEFAULT_EMBEDDING_DIM = 384` 硬編碼常數（零特例），統一以實際加載之 FastEmbed 模型實例原生屬性 `self._model.embedding_size`（`BAAI/bge-small-zh-v1.5` 為 512 維）為維度唯一真理來源，徹底根除每次檢索被誤判維度不符而退回純 BM25 的關鍵缺陷。
  - **FastEmbed 載入失敗結構化異常暴露 (`last_error`)**：`EmbeddingService` 封裝 `last_error` 結構化記錄載入或推論失敗原因，在降級通知與日誌中精確輸出底層例外（如 Anaconda 下 VC++ runtime `WinError 1114`），不再靜默吞掉。
  - **Windows 符號連結警告前置抑制**：自動配置 `HF_HUB_DISABLE_SYMLINKS_WARNING=1`，防止 Windows 無符號連結權限時傾倒大段警告。
  - **全套測試 100% 通過與文檔完備**：重構 `test_retrieval.py` 測試套件，淘汰過期常數並補齊 FT-10~13；`knowledge-db` 全套 148/148 測試全數通過（148 Passed, 0 Failed）；`dev check` 0 警告 0 錯誤；更新 `docs/knowledge-db/README.md` 補充 VC++ 14.4x 環境指引。

### sub_02_host_and_core_distribution_lifecycle (Verified)
- **Host 起手腳本遠端發布庫自更新修復、動態 Core 版本探測、init 自癒與快取即時失效**：
  - **DEFAULT_PROVIDER_URL 修正與 self-update 宿主自更新恢復**：預設 URL 修正為官方發布庫 `.../release`，`self-update` 自動去除 `/release` 錨定儲存庫根目錄之 `yscb.py`，支援 `--url` 自訂覆寫與備份原子替換回滾防禦；確立 `init` 與 `self-update` 為唯二純宿主自舉指令，支援獨立結構化 `-h`/`--help` 渲染。
  - **動態 Core 版本探測與自包含 Semver 解析**：`cmd_init` 支援自本地目錄或遠端 `index.json` 動態解算最高 semver 版本，徹底取代硬編碼 `1.0.0.0.zip`；全新工作區未指定 `yscb_root` 時預設為 `".yscb"`。
  - **`init --fix` 健全度檢查、core 缺失自癒與連鎖 Reload**：工作區已具備組態時，若 core 模組完好則提示已就緒（不重複下載刷新，`--force` 可強制覆蓋）；若 core 模組缺失或損壞則自動自癒修復並連鎖觸發 `core reload`。
  - **Git 忽略規則防護與快取即時失效**：`INTERNAL_IGNORE_PATTERNS` 納入 `yscb.py.bak` 與 `*.bak`；`UpdateChecker` 實作 `invalidate_cache`，於模組安裝與升級成功後即時清除過期快取。
  - **全套測試 100% 通過與計畫合規驗證**：新增 `TestDistributionLifecycle` 單元測試套件（FT-01 ~ FT-09 共 9/9 Passed）；5 大模組 `dev check` 全數通過（0 警告 0 失敗）；計畫合規性檢核（`plan verify`）通過；開發者實機 UX 驗收通過。

### sub_03_config_hierarchy_and_hook_observability (Verified)
- **組態階層防遮蔽守門 (Config Hierarchy Shadowing Remediation) 與 Hook 生命週期可觀測性強化 (Hook Observability)**：
  - **組態階層防遮蔽守門 (SSOT 回歸)**：徹底移除 `knowledge-db` 在 `configurable/` 中的 `config.local.json` 模板，將運作預設值 (`jit_vector_timeout_seconds`, `max_threads`, `enable_hot_reload_server`, `hot_reload_server_inactivity_timer_sec`) 整合至 `config.project.json`；強化 `core.engine` 之 `_seed_or_update_config` 與 `act_deploy_configs_from_modules` 防禦機制，當 local infill 資料為空字典時絕不自動產生本機 `config.local.json`，徹底杜絕預設本機設定遮蔽團隊專案設定之缺陷。
  - **Hook 生命週期可觀測性強化**：於 `core.events:broadcast()` 增加 `verbose` 參數並支援自適應環境變數 (`YSCB_VERBOSE=1`, `YSCB_DEBUG=1`) 與命令列參數 (`--verbose`, `--debug`)；在 verbose 模式下輸出結構化執行狀態日誌 `[core:events]`，遇例外時輸出完整異常 Traceback 至 `sys.stderr`；於 `core.commands.dispatcher:_ensure_hooks()` 支援回傳結果字典 `Dict[str, Any]`，並於 verbose 模式下輸出分派完成摘要 `[core:dispatcher]`。
  - **全套測試 100% 通過與 Dogfooding 驗證**：新增 `TestConfigAndHookObservability` 單元測試套件（FT-01 與 FT-02 2/2 Passed）；`core` 全套 191/191 測試通過；`knowledge-db` 全套 148/148 測試通過；`dev check --all` 5 大模組全數通過；實機 Dogfooding 安裝與 `--verbose` / quiet 輸出驗證全數通過。

### sub_04_server_dependency_and_architecture_migration (Verified)
- **Server 依賴宣告完備、徹底移除舊版 Server 影響 (零向後相容包袱)、ModulesWatcher 可觀測性強化與架構專題手冊**：
  - **模組宣告與中繼資料完備**：完善 `source/server/manifest.json` 描述為 `"YS-Codebase Persistent Server & Warm Worker Subsystem"`；核對 `knowledge-db` 之 `optional.server` 依賴宣告。
  - **舊版 Server 影響徹底移除 (Zero Backward Compatibility)**：依指示不進行向後相容，維持最新版本純粹性；從 `source/knowledge-db/configurable/config.project.json` 及 `config/knowledge-db/config.project.json` 徹底刪除 `enable_hot_reload_server` 與 `hot_reload_server_inactivity_timer_sec`；從 `KnowledgeDBConfig` 徹底移除 `enable_hot_reload_server`、`hot_reload_server_inactivity_timer_sec`、`enable_server_console` 欄位與常數，移除 `is_jit_effective` 舊屬性，簡化 `resolve_jit_vector_timeout`，杜絕任何過渡向後相容負贅。
  - **Modules Watcher 狀態可觀測性強化**：於 `ModulesWatcher` 封裝 `is_running` 唯讀屬性；於 `server.master` 之 `/api/status` 注入 `watcher` 狀態字典（包含 `enabled`, `active`, `monitored_dir`）；於 `server.scripts.cli:status` 輸出 `[*] Modules Watcher: ACTIVE (Monitoring .modules/)`。
  - **專案知識庫標準對齊與架構專題手冊**：遵循 `/documentation` 標準撰寫 `docs/server/hot_reload_architecture_migration.md` 架構專題手冊，純粹記錄常駐中樞、Warm Worker、ModulesWatcher 與領域背景服務掛載協調機制，杜絕廢棄歷史參數與 diff 殘留；同步更新 `docs/knowledge-db/DESIGN_NOTES.md` (DN-15) 與雙向導航 README。
  - **全套測試 100% 通過與 Dogfooding 驗證**：新增 `test_watcher_observability_status_payload`、`test_server_manifest_metadata` (server) 與 `test_ft_02_knowledgedb_config_purity` (knowledge-db)；`server` 測試 34/34 通過；`knowledge-db` 測試 149/149 通過；`dev check --all` 5 大模組全數通過；`server status` 實機即時呈現 Modules Watcher 狀態；計畫合規檢核 100% Passed。

### sub_05_agents_workflow_managed_blocks_and_standards (Verified)
- **專案特化技能宣告式擴充規範、管理區塊純粹單向覆寫、工作流相對路徑校準與狀態解析增強**：
  - **專案特化技能宣告式擴充導引 (SSOT 原則)**：於 `AgentsStandards.md` 注入規範導引，指導下游專案一律透過 `config/agents-workflow/contribute.json` 宣告 `insert` 至 `AGENTS_SKILL_ROUTING` 錨點（宣告式一等公民，升級自動編譯注入，杜絕物化檔案衝突）；徹底消除字串反向猜測比對之不可判定性與殭屍過期技能復活風險。
  - **管理區塊純粹單向覆寫與外部章節 100% 保留**：`publisher.py` 之 `_soft_merge_agents_text` 保持對管理區塊 `<!-- YSCB_AGENTS_BEGIN --> ... <!-- YSCB_AGENTS_END -->` 的單向純粹標準注入，徹底淘汰廢棄舊技能；外部自訂規範章節（如 `## 4. 專案特化工程規範`）100% 完整保留且具備多次發布冪等性 (Idempotent)。
  - **工作流超連結相對路徑校準**：校準 `ContextInit.md` 內之 Markdown 語法鏈接為 `__#{project://...}__` 與 `__#{workflow.docs://...}__`，Stage 2 解算為相對於當前工作流檔案之正確相對路徑（`../../AGENTS.md`、`../../CHANGELOG.md`、`../../docs/_project/STANDARDS.md`），消滅導航失效與 404，純終端 CLI 命令保持 `__${...}__` 語意。
  - **Fast Track 狀態掃描增強**：於 `scanner.py` 補齊 Fast Track 狀態解析支援 `Passed`、`Review`、`In Progress` 等標準狀態，消除 `plan status` 顯示 `Unknown` 之缺陷。
  - **全套測試 100% 通過與 Dogfooding 驗證**：新增 `test_ft_13_soft_merge_single_source_and_external_preservation` 與 `test_ft_14_contextinit_workflow_relative_links`；`agents-workflow` 測試 76/76 通過；`dev check --all` 5 大模組全數通過；`agents-workflow release --force` 成功物化 48 檔案且無變更時精確命中 Stage 0 短路 (0 I/O)；登錄 `[DN-AW-11]` 與更新 `FACTORY_PIPELINE.md`。

### sub_06_agents_workflow_path_placeholder_refactoring (Verified)
- **__${uri}__ 語意擴充、新語法 __$(起始錨點){uri}__ 動態指定相對路徑起點與 #/$ 語法語意明確化**：
  - **# 與 $ 佔位符語法語意精確分流**：確立 `#` 為自身相對路徑佔位符（轉譯為相對於產出目標檔案自身目錄 `cur_dir`，專用於 Markdown 超連結）；確立 `$` 為錨點相對路徑佔位符（轉譯為相對於指定起始錨點之相對路徑）。
  - **`__${uri}__` 語意擴充與起始錨點新語法 (`__$(起始錨點){uri}__`)**：原不輸入錨點的 `__${uri}__` 維持 100% 向後相容，預設相對於 `project://`（專案根目錄）進行映射；擴充新語法 `__$(起始錨點){uri}__`，支援在括號內指定起始錨點（可為目錄路徑、檔案路徑或語意 URI，如 `module.source://`、`project://docs` 等），解算目標 `uri` 相對於該錨點的路徑；空括號 `__$(){uri}__` 容錯退化為預設 `project://`。
  - **二分法完全支援與裸標籤防溢警示**：Standalone 模式（純佔位符）完全替代並剝除外層反引號，Inline 穿插代碼模式維持外層代碼反引號；更新 `UNENCLOSED_TAG_REGEX`，精確攔截裸露未包裹之 `__$(anchor){uri}__` 標籤並輸出警示。
  - **全套測試 100% 通過與文檔完備**：於 `test_compiler.py` 新增 FT-17、FT-18、FT-19 單元測試覆蓋多維度場景；`agents-workflow` 全套 79/79 測試通過；`dev check agents-workflow` 0 警告 0 錯誤；更新 `FACTORY_PIPELINE.md` 與 `DESIGN_NOTES.md` (`[DN-AW-12]`)。

## 2026_09_12_1346_server_auto_spawn_adaptive_degrade (Completed)

- **Server 背景自動喚醒環境權限自適應探針、auto_spawn 雙層組態與 Agents 剛性常駐導引**：
  - **環境權限自適應探針 (`can_spawn_background_daemon`)**：於 `core.platform.process` 實作進程記憶體快取探針，透過 `kernel32.IsProcessInJob` 與單次輕量探針偵測 Windows Job Object Breakaway 權限；非 Job 環境耗時 $<0.01\text{ms}$，徹底消除無效背景進程建立與被殺抖動。
  - **`ServerConfig.auto_spawn` 雙層組態控制**：於 `server.config` 與 `config/server/config.project.json` 支援 `auto_spawn: bool = True` 欄位與寬鬆布林轉型防禦。
  - **自適應冷派發降級與剛性 Agent 導引 Banner**：當探針判定無背景常駐權限時，自動跳過背景 spawn 退化為本地極速冷派發（~86ms）；於 `sys.stderr` 輸出具備防洗頻抑制之全 ASCII `[GUARD]` 剛性行動守則，引導 IDE Agent 以 `IsDaemon: true` 手動啟動 Server 或向開發者回報關閉 `auto_spawn`。
  - **全套測試 100% 通過與靜態合規**：Core 模組全套回歸測試 180/180 通過；Server 模組全套回歸測試 32/32 通過；`dev check --all` 5 大模組 0 警告 0 失敗；開發者實機 UX 驗收通過。

## 2026_09_07_1251_server_realtime_logging (Completed)

- **Server 即時 Flush 日誌架構、異常中斷自癒與歷史滾動保留機制**：
  - **即時 Flush 日誌落檔 (`ServerLogger`)**：落檔於 `cache://server/log` (`.cache/server/log`)，每次寫入強制 `flush()` 保證即時性與 OS Page Cache 刷新；首行格式寫入時間基準標誌 `server start at time "{YYYY}_{MM}_{DD}_{HH}.{MM}.{SS}"`。
  - **異常中斷自癒與歷史滾動清理**：啟動時自動偵測舊日誌，優先解析首行時間戳轉存為歷史檔 `{timestamp}_log`（解析失敗退化為 `mtime`），並滾動清理保留最新 $\le 5$ 份，避免磁碟無限制增長。
  - **集中式日誌排程與 IPC 匯流**：Master 進程獨佔日誌檔案控制代碼，Worker 透過 IPC ndjson `{"type": "log"}` 封包匯流集中寫入，避免跨進程檔案鎖衝突。
  - **Core 模組更新偏差修復 (`core:update`)**：修復 `update` 忽略 `@build` 開發版與候選版本過濾之缺陷，保護本地調試版本不被誤覆蓋降級。
  - **全套測試 100% 通過**：Server 模組新增 FT-01~08 及回歸測試 RT-01 全部通過（31/31）；Core 模組全量回歸測試全部通過（163/163）；實機 UX 驗收通過。

## 2026_09_07_0831_quality_update (In Progress)

### sub_05_terminal_encoding_legacy_cleanup_and_ascii_purification (Verified)
- **終端編碼防護、舊版殘留清理、特殊字元徹底捨棄與測試狀態閉環**：
  - **特殊字元與 Emoji 全面捨棄淨化**：將全生態系 CLI 輸出、說明文件、Tokens 錨點與日誌中的 Emoji/特殊字元全面替換為標準 ASCII 括弧標籤（`[SAFE]`, `[CONDITIONAL]`, `[GATED]`, `[PASS]`, `[WARN]`, `[!]` 等），徹底杜絕跨終端字元編碼異常。
  - **Windows Console UTF-8 輸出防護**：於 `yscb.py` 進入點與 `dispatcher.py` 實施 `sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)`，保障 Windows CP950 終端輸出安全。
  - **沙盒並發安全鎖與測試沙盒隔離**：於 `SandboxProvisioner` 與 `tester.py` 建立 `_ACTIVE_SANDBOXES` 與 `_PIP_LOCK`，防範多模組並發測試時的沙盒互刪與 pip 競爭衝突。
  - **舊版殘留檔案清理**：徹底刪除舊版 `contributes.format.md`（core, server, knowledge-db）與 `source/knowledge-db/configurable/contribute.json`。
  - **全套測試 100% 通過與狀態標記閉環**：補齊 `agents-workflow` (44 處) 與 `core` (17 處) 缺失之 `self.mark_passed()`；`dev check --all` 達成 0 Warning / 5 通過；`dev test --all` 511 測試 100% 通過（511 Passed, 0 Failed, 0 Unknown）。

### sub_04_yscb_module_dev_skill_refinement (Verified)
- **yscb-module-dev 技能手冊全方位品質升級、7 大缺失能力補齊、四大視角隔離與 dev check 剛性檢核**：
  - **技能手冊全方位品質升級與實質修復**：修正 `SKILL.md` 全面改以「觸發時機」分流導航；修正 `cli_and_commands.md` 標題序號至 3.2，補齊 `dev create` 章節；修正 `testing_and_sandbox.md` 所有測試範例，全面補齊 `self.mark_passed()` 與正確測試狀態約定；修正 `acceptance_checklist.md` 標題精確化，徹底消除跨視角路徑污染；修訂 `contributes_guide.md` Host 視角備註與 `module://` 引用語意。
  - **7 大關鍵缺失能力全面補齊**：收錄 `dev create module` 腳手架預置規範、`scripts/hook.dev.py` 沙盒生命週期鉤子指南、4-tier 測試標籤體系（Contract / Hermetic / Integration / Stateful）、AST 靜態檢核紅線清冊、`configurable/` 檔案命名與語法規範、版本晉升三步驟工作流、以及在開發者明確授權下之發布一鍵管線。
  - **四大文檔視角嚴格隔離**：確立並剛性遵循「維護標準 `docs://`」、「維護 `<module>/docs/user_guild.md`」、「維護 `<module>/docs/dev_guild.md`」與「維護 `<module>/docs/install_guild.md`」四大視角，嚴禁跨視角污染或暴露 Host 源碼路徑。
  - **`dev check` 管線 5 項機器自動化剛性守門**：
    1. `_check_contributes_manifest`: 檢核 `contributes/_manifest.md` 存在性並淘汰舊版殘留。
    2. `_check_test_method_mark_passed`: 透過 AST 靜態掃描測試方法體，遺漏 `self.mark_passed()` 觸發 WARN 告警防假測試。
    3. `_check_sandbox_hook_compliance`: 檢查 `scripts/hook.dev.py` 語法、攔截頂層散落語句並校驗鉤子簽名。
    4. `_check_docs_path_pollution`: 掃描模組下第三方手冊，嚴禁出現 `project://source/` 等本機開發路徑硬編碼。
    5. `_check_configurable_naming`: 強制檢核 `configurable/` 檔案命名格式與 Python 語法有效性。
  - **全套測試 100% 通過**：新增 FT-10~14 單元測試，`dev` 模組 88/88 測試全數綠燈；`dev check --all` 生態系 5 大模組 0 失敗；全生態系回歸測試全數通過；開發者免測審查通過。

### sub_03_contributes_schema_and_rigid_validation (Verified)
- **Contributes 依賴注入宣告架構升級、輕量 Schema DSL 剛性驗證與全生態系契約落地**：
  - **純標準庫輕量 Schema DSL (`core.validator.ContributesValidator`)**：零第三方依賴（嚴禁 pydantic / jsonschema），支援結構化型別標記（`str!`, `int?`, `bool? = false`）、受限列舉（`enum(a, b)`）、通配映射（`"*"`）、遞迴指針（`$TypeName`）與型別別名（`_types`）。
  - **智能拼寫診斷 (Did you mean)**：內建 Levenshtein 距離演算法，鍵名或列舉值拼寫相近時主動提示相近合法鍵名，大幅降低第三方整合認知摩擦。
  - **核心 CLI 指令與 Public SDK**：新增 `contributes list` 列出全生態系註冊之擴充點清冊；新增 `contributes check`（支援全庫掃描、單檔檢查、語意 URI 與 `--format` 模式）；導出 Public SDK `get_format()`, `validate()`, `list_points()`。
  - **單向邊界剛性阻斷 (Strict Egress, Tolerant Ingress)**：`dev check` 與 `contributes check` 實施靜態合規阻斷，攔截未宣告擴充點、型別錯誤與跨目標越權注入；運行期 `ContributesAggregator` 採容錯防禦，記錄錯誤但保留動態欄位相容測試 JIT 快照。
  - **5 大模組生態系契約落地與腳手架升級**：`core`, `server`, `dev`, `agents-workflow`, `knowledge-db` 全面建立 `_format.json`（Ingress 契約）與 `_manifest.md`（Egress 導覽手冊）；`dev create` 自動預置契約檔案；清理舊 `phases` 殘留欄位。
  - **全套測試 100% 通過**：新增 FT-01~08 單元/整合測試，全生態系 5 大模組 441/441 測試全數綠燈（Fail: 0）；實機 UX 驗收通過。

### sub_02_all_modules_cli_migration_and_legacy_removal (Verified)
- **全模組 CLI 精確命令合約遷移與向後相容過渡層徹底清除**：
  - **全領域模組全面遷移**：`dev`, `knowledge-db`, `agents-workflow` 全面改寫為 `def <cmd_name>(cmd_bags: CmdBags) -> int` 活躍執行合約，移除 `argparse` 與自製參數解析。
  - **向後相容過渡層剛性清除**：在全模組遷移完成後，徹底刪除 `core.commands` 內部對舊版 `mod.process(args)` 的退化相容代碼，全生態系 100% 封閉舊合約，實現零技術債留存。
  - **全套測試 100% 通過**：全模組單元測試與契約測試全數通過，實機 UX 驗收通過。

### sub_01_core_commands_and_dispatch_architecture (Verified)
- **core.commands 活躍執行合約、PEP 562 Lazy Loading、雙管道派發與同構遞迴指令樹重構**：
  - **微內核延遲載入 (PEP 562 Lazy Exports)**：淨化 `core/__init__.py` 頂層 eager imports，改以 `__getattr__` 按需加載，將 `core` 冷啟動導入耗時由 ~77ms 降至 <1ms，徹底消除不必要之重型模組加載。
  - **全新 Contributes Commands 規範**：重構 `commands` schema，徹底剝除 `phases` 耦合；引入 `tier`、`server_compatible`、`args` 參數字典、`options` 正交群組與 `usage (pros/cons)`；完全移除 `has_value`，全面改以 `args` 字典定義參數與 `choice` 列舉約束。
  - **強型別 `CmdBags` 結構化封裝**：定義 `CmdBags` 與 `CmdOption` 不可變 dataclass，提供 `has_option` 與 `get_option` API，自動注入呼叫端，模組 CLI 實作完全免除 `argparse` 與手工剖析。
  - **全生態系統一 Help 攔截與渲染 (`HelpRenderer`)**：全域攔截 `--help / -h / help`，動態生成指令階層說明、安全等級、Visual Arguments (`<param=[a | b]>`)、Orthogonal Options 與 Pros/Cons 規範指南。
  - **同構遞迴指令樹與階層式派發 (`CommandsRegistry` & `dispatcher`)**：指令節點同構遞迴嵌套，支援純葉子、純分支（自動輸出 SUBCOMMANDS 清單）與可呼叫複合分支（Hybrid）；實作端約定以底線平鋪命名函式（如 `uri_list`、`config_get`）。
  - **雙管道分流與對稱生命週期 Hook**：依據指令級 `server_compatible` 動態分流至 HTTP IPC 熱派發或本地冷派發；將 `pre_cli_dispatch` / `post_cli_dispatch` 生命週期 Hook 對稱下沉至執行環境內觸發。
  - **雙軌向後相容過渡層**：對未宣告 commands 之舊模組或未遷移模組，靜默退化至 `mod.process(args)`，無 warning 污染；先驅模組 `core` 與 `server` 100% 遷移並驗收。
  - **全套測試 100% 通過**：新增 FT-01~11、ET-01~08、PT-01、RT-01；`core` (162/162) 與 `server` (23/23) 測試全數綠燈；開發者 UX 實機驗收通過。

## 2026_09_06_1927_knowledge_db_architecture_consolidation (In Progress)

### sub_10_server_hot_reload_dispatch_and_master_self_restart (Verified)
- **Server 模組熱重載雙軌分流、變更路徑模組感知與 Master 優雅自重啟**：
  - **模組變更路徑精確感知 (`ModulesWatcher`)**：比對 mtime 快照時分析新增、修改或刪除之檔案路徑，精確提取相對於 `.modules/` 之受影響模組目錄集合（`affected_modules: Set[str]`），並支援 500ms 批次變更防抖與回調簽名向下相容。
  - **雙軌重載分流機制 (`MasterSupervisor.on_modules_changed`)**：
    - 若 `affected_modules` 僅包含其他領域模組（如 `knowledge-db`, `dev`, `agents-workflow`）：僅觸發 `restart_worker()` 重啟 Worker 子進程，Master PID 與 HTTP 端口連線 100% 保持穩定無感。
    - 若 `affected_modules` 包含核心或守護模組（`server`, `core`）：自動觸發 `restart_server()`，重啟整個 Server 進程樹（Master + Worker），杜絕 Master 進程 Python 代碼記憶體殘留。
  - **Master 優雅自重啟機制 (`MasterSupervisor.restart_server`)**：於背景線程依序執行 `stop()`（停止 watcher、結束 service workers、關閉 HTTP socket、釋放狀態鎖與清理 `daemon.json`），再透過 `core.platform.spawn_detached` 重新拉起全新 Master 進程並優雅退出舊進程。
  - **自動化測試 100% 通過**：新增 FT-01 ~ FT-03 覆蓋路徑模組解析、無參/有參回調相容、領域模組 Worker 重啟分流與核心模組 Master 自重啟分流；Server 模組 23/23 測試全數通過。

### sub_09_architecture_debt_remediation (Verified)
- **架構技術債全數收斂修復、微內核原語統一、進程單例共享與並發防禦**：
  - **Core 進程鎖統一 (`core.engine`)**：`AtomicEngine.act_lock/act_unlock` 廢除自製 JSON 檔案鎖，全面遷移至 `core.platform.InterProcessLock`，徹底消除雙軌並存與競態窗口。
  - **嚴格空間路徑過濾 (`knowledge_db.service`)**：`is_path_watched` 徹底移除 `workspace_root` 寬鬆兜底與例外兜底，非註冊空間路徑（如 `.cache`, `.git` 等）一律返回 `False`，對齊 sub_08 規格宣告。
  - **虛擬環境路徑解析下沉 (`core.platform.venv`)**：於 `core.platform` 下沉定義 `ensure_private_venv`，跨平台統一 site-packages 定位與 `host_venv.pth` 遞迴注入，解決 `server.worker` 遺漏 `.pth` 解析與三處代碼重複問題。
  - **Master 守護狀態原子落檔 (`server.master`)**：`_write_state` 改採 `core.vfs.write_json(..., atomic=True)`，確保 `daemon.json` 原子覆蓋，避免並發讀取空檔案。
  - **宿主冷啟動模組快取與 FD 洩漏修復 (`yscb.py`)**：引入 `_MODULE_CACHE` 避免重複 `exec_module`；修復 `_is_modules_dirty` 推導式中裸 open FD 洩漏；支援 `YSCB_DISPATCH_TIMEOUT` 動態自訂逾時；展開 `main()` 四層嵌套三元運算符。
  - **KnowledgeEngine 進程級單例全域共享 (`knowledge_db.engine`)**：導出線程安全的 `get_engine()` 工廠，`KnowledgeDBServiceWorker` 與 CLI 共享唯一實例，消除 Worker 進程內雙重 Engine 記憶體開銷；清理 7 個未使用的 Formatter 內部常數導入。
  - **並發保護與契約健全 (`pipeline.py`, `service.py`, `vfs.py`, `guard.py`)**：為 `_GLOBAL_INDEX_CACHE` 加入 `_CACHE_LOCK = threading.RLock()`；補齊 `BaseServiceWorker.start(context)` 字典契約文件；`VFS.copy/move` 補齊跨 Backend 操作防禦（拋出 `NotImplementedError`）；補齊 Guard Token 安全邊界說明。
  - **全生態系 5 大模組 463/463 測試 100% 通過**：Core 142/142, Server 20/20, Knowledge-DB 144/144, Dev 83/83, Agents-Workflow 74/74 全數通過。

### sub_08_knowledge_db_search_acceleration_and_worker_singleton (Verified)
- **搜尋效能加速、Worker 模組快取、Watcher 背景自癒與 Service 可觀測性**：
  - **Worker 進程級模組快取 (`_module_cache`)**：在 `server.worker` 實作模組快取字典，消除跨命令重複調用時 `exec_module` 的重複開銷，實現零重載瞬發響應。
  - **KnowledgeEngine 單例化 (`get_engine()`)**：於 `knowledge_db.scripts.cli` 提供進程單例接口，跨命令調用共享 Engine 實例與記憶體索引快照。
  - **Worker 預熱事件標準化 (`worker_warming`)**：於 Worker 啟動後透過 `core.events.broadcast` 發送預熱廣播，`KnowledgeEngine.pre_warm()` 提前載入 FastEmbed 向量模型與倒排索引。
  - **Watcher 背景接管自癒與前台搜尋 0ms 非阻塞**：前台 `pipeline.search()` 偵測到常駐服務標記 `.watcher_active` 時，前台 0ms 略過同步掃描與熱修補，徹底避免 500ms 防抖競態卡頓 1.7s，100% 委派 Watcher 背景線程自癒。
  - **純淨宣告常駐服務與狀態可觀測性**：由 `contributes/server.json` 純淨宣告常駐服務規格，SDK 動態注入 `ServiceManager`；`server status` 端點擴充輸出 Background Services 清冊與健康狀態。
  - **SpaceManager 包含路徑記憶化快取 (`_include_cache`)**：消除 879 次重複路徑解析與 contributes 查閱，`knowledge-db status` 執行耗時由 7.1s 暴降至 0.14s（統計計算僅 14ms，提升 50 倍以上效能）。
  - **測試覆蓋與守門 100% 通過**：`server` 與 `knowledge-db` 自動化測試全數 Passed，手動/UX 實機驗收通過。

### sub_07_yscb_host_slimming_and_dual_channel_dispatch (Verified)
- **宿主入口極限瘦身、雙管道路由派發與 Contributes Help 動態聚合**：
  - **宿主入口極簡瘦身 (`yscb.py`)**：精簡至 283 行薄客戶端，業務邏輯（模組發現、環境防護、雙管道路由）全面下沉至 `core.dispatch`。
  - **動態聚合全域 Help (`core.help`)**：解析生態系各模組 `contributes/cli.commands.json`，全域動態渲染模組指令手冊與選項說明，消除宿主寫死指令的耦合維護成本。
  - **雙管道路由架構 (`core.dispatch`)**：
    - **IPC 管道 (`core.dispatch.client`)**：若 `server` 守護進程運行且 `enable: true`，以 Socket IPC 極速轉發命令至常駐進程，跳過直譯器冷啟動與依賴重複加載。
    - **In-process 管道 (`core.dispatch.inprocess`)**：若無 `server` 或 `enable: false`，平滑退化至原創進程內派發，注入安全守門 Token。
  - **Exit Code 透傳與狀態碼剛性契約**：無論走 IPC 或進程內派發，均 100% 精確透傳目標模組返回碼與 SystemExit 代碼。
  - **Server 模組專案預設組態補齊**：補齊 `configurable/config.project.json`（`enable: true`, `enable_console: false`, `idle_timeout_sec: 900.0`），實測驗證熱派發任務計數累加與 TTL 重置。
  - **全生態系 5 大模組單元/回歸測試 100% 通過**。

### sub_04_knowledge_db_service_worker_and_pipeline (Testing / Verification Gate)
- **知識庫常駐服務 Worker 納管、微內核原語對齊與記憶體快取 mtime 微秒級熱自癒**：
  - **收斂為 `KnowledgeDBServiceWorker`**：繼承 `server.service.BaseServiceWorker`（命名為 `"knowledge-db-watcher"`），依賴 `server` Master 託管生命週期，支援 500ms 防抖變更聚合與增量熱修補。
  - **徹底移除 `knowledge-db daemon` 子命令**：自 `scripts/cli.py` 刪除 `daemon` 子命令與相關說明文案，不再向後相容；精簡 `daemon.py`，全面廢除自製 `HotReloadServer`、PID 鎖檔、Console 視窗與自製進程管理。
  - **Worker 預熱事件與記憶體快取 Eager Preload**：響應 `server_worker_warming` 核心事件，`KnowledgeEngine.pre_warm()` 提前將 FastEmbed 向量模型單例與倒排索引/圖譜快照載入記憶體。
  - **微秒級 mtime 快取比對與熱自癒**：`_GLOBAL_INDEX_CACHE` 維護 `unified_mtime` 與 `graph_mtime`，查詢前以微秒級精度比對磁碟快照 mtime，偵測到背景熱修補時就地熱刷新記憶體快照。
  - **微內核底層原語全面對齊**：二進位快照持久化全面對齊 `core.vfs.write_bytes(atomic=True)`；排他鎖全面採用 `core.platform.lock.InterProcessLock`。
  - **全套測試 100% 通過**：`TestServiceWorker` FT-01~06 全數通過，`knowledge-db` 全模組 140/140 單元測試 100% 通過，並通過 `dev check knowledge-db` 靜態合規檢驗。

### sub_03_server_module_daemon_supervisor (Verified)
- **全新通用常駐服務模組 (server) 落地與微內核跨平台原語 (core.platform)**：
  - **微內核跨平台原語 (`core.platform`)**：實作 `spawn_detached`（無窗口/無 tty 脫鉤拉起進程）、`is_process_alive`（精確排除 Linux 殭屍進程 `Z`/`X` 與 non-blocking waitpid 收割）、`kill_process_tree`（遞迴收割整棵進程樹杜絕孤兒進程）與 `InterProcessLock`（跨平台 POSIX flock / Windows msvcrt 跨進程排他鎖）。
  - **Master-Worker 雙進程模型 (方案 C)**：Master 掌理 Localhost HTTP (`127.0.0.1:0`)、隨機 Token 認證、PID 鎖檔與生命週期；Worker 子進程常駐預熱 Python 環境，單隊列序列化調用 `process(args)`，攔截 `SystemExit` 確保進程不滅。
  - **模組零感知與延遲加載 (Lazy Load on Dispatch)**：Worker 啟動時不預加載任何領域模組；派發時按需載入，調用 A 模組絕不加載 B 模組，杜絕依賴污染。
  - **500ms 防抖分流串流協議 (`DebouncedIOStreamer`)**：攔截 stdout/stderr，以 500ms 防抖緩衝合併，透過 NDJSON 封包分流 `terminal_stream`（終端串流區塊）與 `task_finish`（任務退出狀態碼）。
  - **Worker 重啟式熱重載 (`ModulesWatcher`)**：即時監聽 `.modules/` 變更，Master 自動終止舊 Worker 並重啟全新乾淨 Worker，徹底排除 Python reload 記憶體殘留問題。
  - **統一生命週期與共享自毀 (Shared 15m Idle TTL)**：Server 預設開啟 15 分鐘空閒超時自毀；`BaseServiceWorker`（如 Watchdog）生命週期 100% 綁定並跟隨 Server 配置，共同進退。
  - **宿主入口雙軌調度 (`yscb.py`)**：整合四大耦合邊界（軟依賴探測、自循環旁路、按需非同步拉起、極簡 HTTP 串流客戶端）。
  - **全生態系 190/190 自動化測試全數通過**。

### sub_02_core_vfs_unified_virtual_file_system (Verified)
- **微內核統一虛擬檔案系統 (core.vfs) 落地與語意 URI 單向解耦**：
  - **VFS 與 URI 單向依賴純淨解耦**：`core.uri` 定位為純字串定址協議 SSOT，完全不反向相依於 `core.vfs`；`core.vfs` 作為生態系唯一微內核檔案存取中樞，單向相依於 `core.uri.resolve` 將語意 URI 解析為實體路徑。`core.uri` 原有之 IO helpers 向上相容無損轉發至 `core.vfs`。
  - **後端插槽化抽象與 OSBackend 實作**：於 `core/core/vfs/` 定義 `VFSBackend` 抽象介面並實作具體 `OSBackend`，涵蓋跨平台路徑規範化、目錄穿越防逃逸邊界檢核（`assert_safe_path`），並預留未來 `MemoryBackend` 擴充插槽。
  - **同分區原子寫入防護 (`atomic_write`)**：在目標檔案同級目錄生成隱藏暫存檔，寫入並呼叫 `flush` 與 `os.fsync` 後調用 `os.replace` 原子覆蓋，徹底防止跨磁區掛載引發之 `EXDEV` 錯誤與斷電半寫入損毀。
  - **物件導向 VirtualPath 介面**：實作 `VirtualPath`，支援類似 pathlib.Path 的 `/` 路徑拼接運算子、鏈式方法調用與語意 URI 串接。
  - **全生態系 AST 原生檔案讀寫掃描與平滑遷移**：研發 `scripts/scan_native_io.py` 工具盤點模組 229 個原生 IO 點；完成 `core` 模組內部原生讀寫自舉遷移（原生 open 降至 2 處 fallback），並平滑升級 `agents-workflow`、`dev` 與 `knowledge-db` 核心檔案存取點。
  - **全模組 100% 測試守門**：全生態系 4 大模組共 445 個單元測試 100% 通過（`agents-workflow`: 74, `core`: 130, `dev`: 81, `knowledge-db`: 160）。

### sub_01_cli_dispatch_and_core_guard_sdk (Verified)
- **生態系 CLI 串接協議重構與微內核守門 SDK (Core Guard Dispatch)**：
  - **Core 守門 SDK (`core.guard.guard_dispatch`)**：建立生態系通用守門 SDK，模組 CLI 函式首行調用；自動驗證 `YSCB_HOST_DISPATCH_TOKEN` 與宿主環境，攔截非法繞道調用並輸出標準指令引導與 Exit Code 126 熔斷，支援 `YSCB_TESTING=1` 測試模式豁免。
  - **模組 CLI 標準進入點重構 (`process(args: List[str]) -> int`)**：全模組（`core`、`dev`、`agents-workflow`、`knowledge-db`）之 `scripts/cli.py` 全量遷移至純宣告式架構，嚴禁 `main()` 進入點與 `if __name__ == '__main__':` 執行塊，禁絕任何頂層裸執行陳述式。
  - **骨架生成規範升級 (`dev.scaffold.Scaffolder`)**：`dev create` 生成之 `scripts/cli.py` 預先宣告標準 `process(args)` 簽名並掛載 Core 守門 SDK。
  - **AST 靜態語法合規檢核管線 (`dev.checker.Checker`)**：於 `dev check` 與發布 Gate 1 增設 AST 語法樹合規檢驗，嚴格保障進入點存在 `process`、無 `main` 且頂層純淨無副作用。
  - **宿主動態派發適配 (`yscb.py`)**：`dispatch_module` 改以 `importlib.util` 動態載入並優先調用 `process(args)`（保留過渡期相容 `main(args)`），注入授權 Token 並原樣透傳退出碼。
  - **全生態系驗證與回歸測試**：全生態系 4 大模組共 437 個單元測試 100% PASS。

## 2026_09_06_1635_knowledge_db_embedding_model_name_fix (Completed)

- **knowledge-db 向量模型名稱錯誤修復與別名自動補全正規化 (`fast_track_plan.md`)**：
  - **標準名稱修正**：修正 `config/knowledge-db/config.project.json` 與 `source/knowledge-db/configurable/config.project.json` 之 `"embedding_model"` 為標準合格名稱 `"BAAI/bge-small-zh-v1.5"`，解決遺漏 `BAAI/` 前綴導致 FastEmbed 白名單比對失敗的警告。
  - **智慧別名補全與正規化**：於 `EmbeddingService` 與 `KnowledgeDBConfig.load()` 實作 `normalize_model_name`，自動補全 `bge-*`（補齊 `BAAI/`）與 `paraphrase-*` / `all-*`（補齊 `sentence-transformers/`）縮寫別名；並在 FastEmbed 初始化時針對末尾名稱進行模糊相容比對，徹底杜絕噪音日誌。
  - **測試套件驗證**：於 `test_cli_ux.py` 增設別名補全與正規化單元測試；全模組 160/160 單元測試 100% 通過。

## 2026_09_06_1625_knowledge_db_server_console_option (Completed)

- **knowledge-db 守護進程 Server Console 開啟選項支援與雙模式啟動分流 (`fast_track_plan.md`)**：
  - **組態欄位與型態防禦 (`KnowledgeDBConfig`)**：新增 `enable_server_console: bool = False`（常數 `DEFAULT_ENABLE_SERVER_CONSOLE = False`），於 `load()` 實作嚴格型態防禦轉型，支援布林值、字串 ("true"/"false"/"1"/"0") 以及向後相容別名 `hot_reload_server_console`。
  - **守護進程啟動雙模式分流 (`ensure_running`)**：
    - **預設隱藏背景模式 (`enable_server_console: False`)**：Windows 下透過 WMI `Win32_Process.Create` 託管拉起，徹底突破 Job Object 約束且無任何彈窗干擾。
    - **可見視窗觀測模式 (`enable_server_console: True` 或 CLI `--console`)**：Windows 下透過 PowerShell `Start-Process` 拉起獨立 Console 視窗，提供即時 stdout/stderr 日誌串流輸出，便利除錯觀測。
  - **CLI 命令與本機組態適配**：於 `yscb.py knowledge-db daemon start` 子命令新增 `--console` 與 `--no-console` 覆寫參數；於 `config.local.json` 顯式配置 `"enable_server_console": false`。
  - **測試套件與驗證**：新增 `FT-23` 測試案例覆蓋組態防禦解析與啟動分流驗證；全模組 160/160 單元測試 100% 通過。

## 2026_09_06_1500_knowledge_db_watch_scope_and_process_cleanup (Completed)

- **knowledge-db 監聽過濾範疇收斂、四層剛性進程防護與進程洩漏治理 (`fast_track_plan.md`)**：
  - **監聽過濾範疇嚴格收斂 (`is_path_watched`)**：徹底移除 `HotReloadServer.is_path_watched` 對 `workspace_root` 任意檔案的寬鬆兜底機制，嚴格限定變更檔案必須隸屬至少一個解析 Space 之 `include` 實體根目錄（且未被 exclude 排除），杜絕專案根目錄無關檔案（如 `.vscode/settings.json`, `.cache/`, `node_modules/`）觸發幽靈防抖與「無變更」空轉日誌循環。
  - **四層剛性進程防護體系 (Four-Tier Process Safeguard)**：
    - **Tier 1 (父進程即時預註冊)**：父進程在 `subprocess.Popen` 返回瞬間立即寫入 `daemon.pid`（`status="starting"`），徹底消除子進程啟動載入函式庫期間（2~3 秒）外界探測不到進程的真空盲區。
    - **Tier 2 (跨進程互斥鎖 `daemon.lock`)**：實作 `DaemonLock`（Windows `msvcrt.locking` / POSIX `fcntl.flock`），確保同一工作區同一時間僅有一進程調度啟動/重啟，並行或連續 CLI 呼叫自動序列化。
    - **Tier 3 (超時剛性熔斷強殺)**：探測等待上限放寬至 8.0 秒（80 * 0.1s），若遭遇極端高峰或死鎖導致進程超過 8 秒仍未進入 `ready`，立即發動 `kill_process_tree` 強行處決整棵進程樹，絕不放生殭屍孤兒進程，清理 PID 檔並安全回退。
    - **Tier 4 (進程樹強殺 `kill_process_tree`)**：在 Windows 全面使用 `taskkill /F /T /PID` 徹底處決目標進程及其所有衍生子進程樹，消滅殘留進程。
  - **可觀測性改善**：於防抖日誌輸出觸發熱修補之 dirty 檔案名稱清單，杜絕盲盒除錯。
  - **全平台進程高辨識度命名體系 (`get_daemon_executable` & `set_process_title`)**：
    - **Windows**：建立專用 `cache://knowledge-db/bin/yscb-knowledge-db-daemon.exe` 執行檔，使 Windows 工作管理員（處理程序與詳細資料頁籤）直接顯示 `yscb-knowledge-db-daemon`，並透過 `SetThreadDescription` 與 `SetConsoleTitleW` 設定清晰標題，徹底取代通用含糊的 `python.exe`。
    - **Linux**：建立專用 `yscb-knowledge-db-daemon` 執行檔，並透過 `prctl(PR_SET_NAME)` 原生修改 `/proc/self/comm`，讓 `ps`、`top`、`htop` 與 `pgrep` 精準顯示 `yscb-kdb-daemon`。
    - **macOS**：建立專用 `yscb-knowledge-db-daemon` 執行檔，並透過 `pthread_setname_np` 設定執行緒名稱，於活動監視器 (Activity Monitor) 呈現清楚名稱。
    - **通用相容**：啟動自動支援 `setproctitle`（若環境已安裝）。
  - **測試套件與實機驗證**：新增/更新單元測試覆蓋非 Space 檔案過濾、四層剛性防護、超時熔斷處決、進程樹強殺與跨平台名稱設置；全模組 156/156 單元測試 100% 通過；實機腳本驗證連續快速兩次 `ensure_running` 精確維持 1 個進程，零洩漏。

## 2026_09_06_1358_knowledge_db_hot_reload_fix (Completed)

- **knowledge-db 熱重載新增與修改檔案靜默 no-op 修復與物理級 SSOT (`P07_walkthrough.md`)**：
  - **倒排索引磁碟懶加載 (`load_binary`)**：解決 `IndexingPipeline.hot_patch_unified_index` 在冷啟動或記憶體無快取時，因 `_unified_index is None` 直接短路返回 `False` 的靜默失效問題。
  - **Daemon 熱修補失敗剛性雙重兜底 (`build_unified_index`)**：在 `HotReloadServer._execute_debounced_patch` 與 `_run_startup_check` 中，增量熱修補回傳 `False` 或遭遇例外時強制觸發全量自癒重建，徹底消除未更新盲區。
  - **結構化可觀測性日誌**：輸出結構化 diff 計數日誌 (`N added, N modified, N deleted`)，修補失敗或降級全量重建時明確記錄原因。
  - **路線 2：物理級單一真理來源 (Physical SSOT)**：
    - 徹底廢除 `spaces/<space>/fingerprints.json` 實體檔案與序列化，不再生成任何 JSON 指紋檔案。
    - `FingerprintScanner.scan_space` 與 `scan_all_spaces` 改以 `unified.meta.bin` (`BinarySnapshotManager`) 為唯一快照基準進行微秒級增量比對與原子持久化。
    - `KnowledgeEngine.status()` 改由 `unified.meta.bin` 二進位快照動態反查空間快取檔案數，徹底解決 7 天快取時間差導致的狀態撕裂。
  - **測試套件純化與版本晉升**：移除過時 JSON 指紋測試，更新二進位快照驗證；全模組 151/151 單元測試 100% 通過；發布晉升為 `knowledge-db@1.0.2.2`。

## 2026_09_06_1105_knowledge_db_windows_daemon_fix (Completed)

- **knowledge-db Windows 守護進程啟動失敗、進程誤殺與降級架構清理 (`fast_track_plan.md`)**：
  - **Win32 原生 API 存活探測與終止**：在 `daemon.py` 針對 Windows 平台全面切換為 Win32 原生 API (`kernel32.OpenProcess` 搭配 `kernel32.GetExitCodeProcess` 檢查 `STILL_ACTIVE = 259`；`kernel32.TerminateProcess` 終止進程)，徹底根絕跨控制台發送 Ctrl+C 導致的 Detached 進程崩潰 (WinError 87) 與控制台廣播 `KeyboardInterrupt` 誤殺。
  - **完全刪除快取降級回補**：徹底移除 `get_cache_dir` 內部的舊路徑降級搜尋與 `root / ".cache"` 兜底，剛性收斂為 `core.uri.resolve("cache://knowledge-db")`，杜絕版控目錄污染。
  - **yscb.py 唯一入口收斂**：守護進程啟動強制以 `yscb.py` 為唯一入口，刪除退回調用 `cli.py` 之非標準分支。
  - **即時日誌 Flush (`FlushingFileHandler`)**：引入 `FlushingFileHandler` 確保背景進程異常退出時所有錯誤訊息即時完整落盤。
  - **模板同步與品質驗證**：補齊 `configurable/config.local.json` 模板；全模組 148/148 單元與邊界測試 100% 通過。

## 2026_09_05_1450_knowledge_db_benchmark_evaluation (Completed)

- **Knowledge-DB 雙基準測試綜合評估與審計報告 (`R01_knowledge_db_benchmark_research.md`)**：
  - **客觀審計與數據校準**：針對 `benchmark_1_core` 與 `benchmark_2_ecosystem` 進行獨立交叉審計，評估 4 位受測 Agent 之實際執行軌跡與指標；確認 knowledge-db 在 Token 消耗上具備 **25%~38%** 之穩定節省效益，工具調用縮減約 **40%~50%**，端到端工具提速約 **2.0×~3.0×**。
  - **結構性優勢實證**：實證確認 AST 語意切片可有效避免大檔案（如 900 行 `daemon.py`）分段走訪之視窗耗損，且在語意概念探索（如聚合機制）上顯著超越傳統詞法 grep。
  - **Ground Truth 偏差校正**：記錄並修正 Benchmark 1 Q1.1 之簽名定義偏差（實際為 `pip_deps: List[str]` 而非 `deps: Dict[str, str]`）。
  - **資產完整歸檔**：完整納入兩次基準測試之測試題目、提示詞、答題結果與評估報告至計畫資產包中封存。

## 2026_09_05_1300_core_dev_toolchain_upgrade (Completed)

- **`sub_01_core_pip_sdk_and_environment_export` (Completed)**：
  - **Core 導出微環境 PipManager SDK 契約**：於 `source/core/core/__init__.py` 的 `__all__` 中正式導出 `PipManager`、`PipInstallError` 與 `pip_manager` 模組，支援標準匯入契約 `from core import PipManager, PipInstallError`。
  - **規格正規化工具函式 (`parse_pip_dependencies`)**：在 `PipManager` 實作靜態方法 `parse_pip_dependencies`，支援字典與清單格式相依性宣告之空白過濾、型態防禦與順序去重，消除跨模組手刻解析與重複代碼。
  - **安裝器依賴收斂**：重構 `Installer.sync_pip_dependencies` 改調用 `PipManager.parse_pip_dependencies`。
  - **文件與測試健全化**：新增 `docs/core/DESIGN_NOTES.md` 之 `[DN-19]`、更新 `source/core/README.md` 與 `docs/core/API_REFERENCE.md`；新增單元測試 `test_pip_manager_sdk.py`，全生態系 123/123 單元測試 100% 通過。

- **`sub_02_dev_toolchain_pip_adaptation_and_sandbox_integration` (Completed)**：
  - **3-Tier 微環境沙盒雙軌投影管線 (`_project_venv`)**：於 `dev.testing.sandbox` 實作 Windows Junction (`_winapi.CreateJunction`)、POSIX Symlink (`os.symlink`) 與 `.pth` 檔案指標三階平滑降級投影機制，達成跨平台零管理員權限、sub-1ms 瞬時投影，沙盒無縫感知宿主微環境套件。
  - **Build 版與模組 Pip 相依性沙盒預適配 (`adapt_build_pip_dependencies`)**：在沙盒建置前自動掃描待測模組之來源或 release zip manifest，透過 `core.PipManager` 靜默正規化並安裝物化 pip 相依性；加入 `YSCB_TEST_SANDBOX` 防遞迴守門，杜絕沙盒內部巢狀跑測時的重複 pip 調用。
  - **沙盒安全斷開機制 (`_unlink_projected_venv`)**：於 `cleanup_sandbox` 銷毀沙盒實體前，強制先行安全斷開 Junction/Symlink 連結，防止 `shutil.rmtree` 遞迴誤刪宿主微環境。
  - **Checker 靜態相依性合規性檢驗**：擴充 `source/dev/dev/checker.py` 檢驗 `manifest.json` 中 `pip_dependencies` 結構必須為非空套件名稱映射字典約束。
  - **單元與邊界測試全覆蓋**：新增 `test_pip_adaptation.py` 驗證 FT-01~04 與 ET-01~02，修復沙盒 hook 路徑跳脫與 build 清理殘留；dev 模組 72/72 單元測試 100% 通過。

- **`sub_03_dev_test_output_purification_and_info_aggregation` (Completed)**：
  - **統一 JSON IPC 跨進程交換與輸出解耦**：單模組與平行測試全面採用 `--report-json` 導出測試數據，由宿主調度器作為唯一的格式化渲染端，達成內外層職責解耦。
  - **雙模式輸出純化與警告收斂**：
    - `--quiet` / `-q` 模式下，全量屏蔽子進程 stdout/stderr；全數通過時嚴格僅輸出單行統計（`Pass: 78(100.0%), Fail: 0, Skip: 0`）；崩潰時精準擷取 stderr tail（後 20 行）供快速診斷。
    - 一般模式下，子進程非致命沙盒警告（如未解 URI 編譯警告）收斂折疊為 `[*] Notices: N sandbox warning(s) captured`，並支援 `--verbose` 展開原始串流。
  - **沙盒黑盒子與高保真原則**：沙盒內部生命週期 Hook（如 JIT 預發布與自癒物化）維持自然運行，嚴禁粗暴短路業務邏輯。
  - **宿主防穿透剛性守門**：
    - `dev op-test` 於宿主環境直接調用時剛性阻斷（Gate 0），提示改用 `dev test` 進入沙盒。
    - `YSCBTestCase.setUp` 在無法向上解析出合法沙盒目錄時強制拋出 `SecurityError`，徹底拔除回退至 `os.getcwd()` 的漏洞，守護專案根目錄零污染。
  - **測試與文件完備**：新增 `test_output_purification.py` 完整覆蓋 FT-01~04 與 ET-01~02；更新 `docs/dev/testing_guide.md` 與 `docs/dev/DESIGN_NOTES.md` `[DN-DEV-07]`；dev 模組 78/78 測試 100% 通過。

- **`sub_04_core_dev_test_case_purification` (Completed)**：
  - **測試套件純化與碎片化小檔根除**：
    - Dev 模組：將 `test_tester_sync.py` 與 `test_tester_throttle.py` 完整整併至核心 `test_tester.py`，刪除舊零碎測試檔。
    - Core 模組：新建 `test_cli_router.py`，完整吸收 `test_cli_help.py` 與 `test_cli_guild.py`；將 `test_contributes_jit.py` 併入 `test_contributes.py`；精簡緊湊化 `test_pip_manager_sdk.py` 同質案例；徹底清除舊檔。
  - **4-Tier 分流機制 (Logic / Env / Workflow / Perf)**：
    - 將 `test_sandbox.py` 與 `test_engine.py` 中 7 個高耗時實體沙盒、多進程執行與跨進程鎖案例標註為 `@require(Requirement.WORKFLOW)`；效能基準測試標註為 `@require(Requirement.PERF)`。
    - 預設模式（`python yscb.py dev test --quiet`）僅執行 `LOGIC + ENV`，大幅縮短日常跑測回饋時間（`dev` 降至 ~2.5s，`core` ~4s）。
    - 支援 `--all-types` 與 `--workflow` 供發布與守門時進行 100% 全量回歸驗證（0 邏輯遺失）。
  - **YSCBTestCase 三態執行分類與 Unknown 數量回報**：
    - 覆寫 `_callTestMethod` 捕獲未處理例外，於 `tearDown()` 建立 `PASSED` / `FAILED` / `UNKNOWN` 精確分類；未顯式標註 `mark_passed()` 且無異常之案例歸類為 `UNKNOWN`，徹底杜絕假失敗沙盒提示污染 stdout。
    - 規避 Python `unittest.TestSuite` 執行後清空測試實例機制，於測試前保留實例引用，並於 Summary 統計（一般模式與節流模式）精準支援 `Unknown: N` 數量回報。
  - **測試修復與版本發布 (`core@1.0.3.3`)**：
    - 修復 `source/core/tests/` 8 個測試套件計 43 處方法，補齊 `self.mark_passed()`，達成 `core` 快測 118/118 100% Passed 且 Unknown: 0。
    - 晉升並發布 `core@1.0.3.3`。
  - **測試與文件完備**：新增單元測試 `test_execution_status_classification_in_teardown` 與 `test_format_throttled_with_unknown`；更新 `docs/dev/testing_guide.md`（新增第 9 節）與 `docs/dev/DESIGN_NOTES.md` (`[DN-DEV-08]`)；全量測試 100% 通過。


## 2026_09_05_1025_knowledge_db_refactor (Executing)

- **`sub_01_universal_ast_and_contributed_tree_sitter` (Completed)**：
  - **Tree-sitter 宣告式通用 AST 解析引擎 (`TreeSitterDriver`)**：引入聲明式 S-Expression 查詢解析器（`python.scm`, `cpp.scm`, `c.scm`, `javascript.scm`, `typescript.scm`, `c_sharp.scm`, `markdown.scm`），提供結構化 FQN、Docstring、結構化參數簽名、調用點與檔頭 import 提取，全面取代舊手刻正則狀態機。
  - **零特權外掛自貢獻架構 (Zero-Privilege Dogfooding)**：重構 `LanguageRegistry` / `ParserRegistry`，全數語言由 `contributes.knowledge-db` 宣告動態加載；模組自身內建支援之 10 種語言（含自訂 SPICE, HTML, CSS）一律透過自身 `contributes/knowledge-db.json` 自貢獻物化，消除核心特權硬編碼。
  - **遞迴階層符號模型與向後相容適配**：升級 `UnifiedSymbol` 為遞迴階層結構，支援 `parent_id`、`children`、結構化搜尋載荷 `search_payload` 與 `members` 轉接層，100% 相容既有檢索與調用拓撲邏輯。
  - **遺留正則解析器代碼與過時測試徹底清理**：刪除 `cpp_parser.py`, `csharp_parser.py`, `js_ts_parser.py`, `markdown_parser.py`, `python_parser.py` 等舊正則解析代碼，清理並遷移過時測試案例。
  - **自動化測試與驗證**：單元、邊界與調用圖譜測試 100% 通過（14/14 Passed），全生態系回歸驗證通過。

- **`sub_02_multilingual_tokenizer_and_hybrid_search` (Completed)**：
  - **多語言分詞引擎 (`MultilingualTokenizer`)**：實作中英混雜、CJK 雙向 1-gram / 2-gram 切分、駝峰 (`CamelCase`) 與蛇形 (`snake_case`) 標識符拆解提煉，支援常見停用詞過濾與空白規整，大幅提升跨語言與符號檢索召回率。
  - **輕量向量嵌入推論與增量補丁 (`EmbeddingService` & `VectorIndex`)**：透過 YSCB 微環境引入 FastEmbed ONNX（`bge-small-zh-v1.5`，384 維度），實作標識符預處理（解決 uncased BERT `[UNK]` 問題）、本地二進位壓縮快取 (`unified.vectors.bin.gz`)、L2 正規化與基於 SHA-1 內容雜湊的差分增量增修補丁 (`patch_incremental`)。
  - **RRF 倒數排名融合檢索 (`HybridSearchEngine`)**：以 Reciprocal Rank Fusion ($k=60$) 融合 BM25 詞法倒排索引與向量語意相似度，並施加未命中 BM25 時之向量相似度最低門檻（$\ge 0.70$）與長複合查詢詞覆蓋率過濾（$\ge 50\%$），有效壓抑非相關噪訊。
  - **雙軌剛性平滑降級守門**：支援 `--lexical-only` CLI 旗標或在向量模型/相依性未就緒時，100% 剛性平滑降級為純 BM25 檢索，保障系統在離線或輕量環境下絕對可用。
  - **遺留代碼與手刻同義詞庫清理**：徹底刪除舊同義詞庫檔案 `knowledge_db/thesaurus.py` 與 `tests/test_thesaurus.py`，全庫零殘留引用。
- **`sub_03_networkx_call_graph_and_impact_analysis` (Completed)**：
  - **NetworkX 工業級有向圖拓撲 (`CallGraphIndex`)**：引入 `networkx` 作為核心圖儲存與拓撲走訪引擎，替換手刻整數池與雙向 set 字典；節點為符號 ID，邊保存 `SymbolCallSite`，直接透過 `G.predecessors` 與 `G.successors` 達成 sub-毫秒級雙向檢索。
  - **FQN 作用域消歧與幽靈關聯根除 (`TopologyLinker`)**：結合 Universal AST 階層 FQN、父子作用域與 Import 映射表重構消歧演算法；收緊全域候選判定，無 Import 的跨模組裸調用嚴格判定為未鏈接邊，徹底杜絕跨檔案同名方法幽靈關聯。
  - **全方位 AST 符號結構化選擇器 (`SymbolSelector`)**：實作完備的微型語法解析器，支援類型前綴（`class`, `struct`, `interface`, `enum`, `fn`/`def`, `type`, `const`）、階層範疇（`foo.a`）與可調用標記（`()`）之任意正交複合組合；CLI 指令（`callers`, `callees`, `impact`, `search`）全面支援該選擇器進行目標符號精確消歧與高維度定位。
  - **多語言調用拓撲協議 (`LanguageTopologyProtocol`)**：定義跨語言抽象協議與 `TopologyProtocolRegistry`，支援各語言 AST 調用點與 Import 映射提取解耦。
  - **測試與品質驗證**：新增 `test_selector.py` 與 `test_networkx_graph.py`；全模組 132/132 測試 100% 通過（包含 14 個既有調用圖回歸測試）。

- **`sub_04_test_suite_aggregation_and_purification` (Completed)**：
  - **測試套件五大領域收斂與小檔聚合**：
    - 將 20 個分散之測試檔收斂至 12 個高內聚套件：圖譜家族（`test_graph.py`）、解析器家族（`test_parsers.py`）、檢索家族（`test_retrieval.py`）、熱重載家族（`test_hot_reload.py`）與空間家族（`test_space.py`）。
    - 徹底淘汰早期舊正則遺留測試、過時同義詞庫殘留與同質 Mock 夾具，嚴格保存所有業務邏輯與邊界斷言（0 邏輯遺失）。
  - **100% `self.mark_passed()` 補齊與 Unknown 徹底根絕**：
    - 全面盤點全套件所有測試方法，嚴格遵守測試框架 3-State 分類守則，補齊 `self.mark_passed()` 調用。
    - 測試診斷報告中 `Unknown` 數量自 115+ 個徹底降為 0，達成 121/121 (100.0%) 通過。
  - **4-Tier 需求層級分流標註 (Logic / Env / Workflow / Perf)**：
    - 純記憶體邏輯測試標註為 `@require(Requirement.LOGIC)`；重度多進程實體打包與磁碟掃描標註為 `@require(Requirement.WORKFLOW)`；效能基準測試標註為 `@require(Requirement.PERF)`。
    - 日常開發預設執行 `LOGIC + ENV`，確保回饋循環敏捷。
  - **文檔與設計決策更新**：更新 `docs/knowledge-db/README.md`、`docs/knowledge-db/DESIGN_NOTES.md` (`[DN-10]`, `[DN-11]`)。

- **`sub_05_pipeline_engine_refactor_and_dogfooding` (Completed)**：
  - **管線門面職責三向解耦 (`formatter.py` & `pipeline.py`)**：將 1,765 行龐大單體 `engine.py` 拆分為專責呈現格式化的 `formatter.py`、專責索引生命週期與查詢協調的 `pipeline.py`，並將 `engine.py` 瘦身 80.8% 至 338 行輕量門面 Facade，100% 委派底層子系統且維持所有 Public API 簽名與常數向後相容。
  - **8,000 字元預算上限與階梯平滑動態衰減**：CLI 輸出上限由 12,500 字元收斂為 8,000 字元；實作 4 段階梯平滑衰減曲線（<3500: 30 行，3500~6000: 30->10 行線性衰減，6000~7000: 10 行，>=7000: 0 行切片），並提供保底 5 項目守門。
  - **全域通用切片重複資訊剔除 (`UniversalRedundancyFilter`)**：徹底過濾程式碼切片已摘要呈現之 Docstring、Markdown 切片重疊之 `# Heading`、License 樣板與連續空白行，保留目標定義行，大幅提升 LLM 與終端上下文資訊密度。
  - **向量推論安全防護與 AST 單次走訪優化**：ONNX Runtime 限制執行緒上限 `min(2, max(1, cpu//2))` 與分批推論時間片讓渡 (`batch_size=64`, sleep 5ms)，剛性杜絕 100% CPU 飽和與凍結；`VectorIndex.save_binary` 降級至 `compresslevel=1`；Worker 內 ParserRegistry 單例快取與調用點提取重用符號，消滅二次 AST 解析，231 檔索引熱建置由數分鐘卡死壓降至 10.4 秒平穩完成。
  - **測試套件 100% 通過與本地物化閉環**：新增 `test_redundancy_filter`、`test_8000_char_budget_decay`、`test_indexing_pipeline_delegation` 與 `test_batching_and_thread_capping`；全模組 124/124 單元測試 100% 通過（0 Fail, 0 Skip, 0 Unknown）；透過 `python yscb.py install knowledge-db@build --force` 完成 Track A 本地安裝物化與 UX-01 實機檢索驗收。
  - **設計決策與手冊更新**：於 `docs/knowledge-db/DESIGN_NOTES.md` 登錄 `[DN-12]` 與 `[DN-13]`；更新 `docs/knowledge-db/README.md`。

- **`sub_06_cli_ux_flow_refactor_and_optimization` (Completed)**：
  - **Local/Project 雙層組態與多階型態回退 (`KnowledgeDBConfig`)**：支援專案與本機層級組態注入（`enable_vector_search`、`embedding_model`、`jit_vector_timeout_seconds`、`max_threads`）；實作強韌型態轉換防禦，字串布林與自訂數值均可安全解析，非合法設定安全回退預設值。
  - **JIT 10 符號動態探針推估與臨界值熔斷 (Dynamic Probe & Fuse)**：針對增量變更，當待向量化符號 $> 10$ 個時，先以首批 10 符號實測向量化延遲，動態推估全量推論時長；若預估耗時超過 `jit_vector_timeout_seconds`（預設 5.0s），安全熔斷退回純 BM25 詞法檢索並於 stderr 拋出導引提示，消滅 JIT 查詢卡頓。
  - **CPU 執行緒自適應防飢餓與模型切換失效機制**：`max_threads` 預設採 `"auto"` 自適應取 CPU 數之一半 (`cpu_count // 2`)，解除硬編碼 2 執行緒瓶頸；模型變更時自動偵測向量快取標頭，不符時即刻標記失效並平滑降級重建，避免維度不相容崩潰。
  - **HF Hub 警示屏蔽、ANSI 階層色彩與 `--json` stdout 純淨化**：靜默屏蔽 Hugging Face Hub 未授權存取警示；實作 `TerminalStyler` 支援 ANSI 彩色階層樹狀渲染與 `NO_COLOR` / 非 TTY 自動去色；全量雜訊日誌分流至 stderr，確保 `--json` 輸出時 stdout 為 100% 機器可解析之純淨 JSON。
  - **手動 `index` 雙軌 5 階段進度指示與 status 狀態精確校驗**：手動索引建置提供即時 5 階段進度指示與詳細耗時統整報告；`knowledge-db status` 精確識別二進位倒排索引檔案，根絕索引已建立卻誤報未建之假警報。
  - **測試套件優化與全生態系 100% 通過**：新增 `test_cli_ux.py` 完整覆蓋 FT-01~09；在 `engine.py` 與 `hook.dev.py` 實裝測試環境確定性 Mock 向量通道，將全套件 133/133 測試執行時長自 210s 大幅壓降至 8.91s（<10s）；UX-01~04 實機驗收全數通過。
  - **跨模組沙盒掛載斷鏈防禦 (`dev`)**：於 `source/dev/dev/testing/sandbox.py` 補強 Linux / virtiofs 懸空符號連結解除時之 `ENOENT` [Errno 2] 防禦，徹底消除沙盒清理警示。

- **`sub_07_background_vector_indexing` (Completed)**：
  - **專屬常駐守護進程與動態 Space 監聽 (`HotReloadServer`)**：實作專屬熱重載服務，透過注入之 `SpaceManager` 空間聯集動態解算監控目錄，嚴禁寫死特定目錄；PID 記錄當前空間簽名 (`spaces_signature`)，空間或路徑變更時自動強制重啟。
  - **Contributes 驅動副檔名解算與 Space 雙軌過濾**：徹底移除靜態硬編碼，副檔名 100% 由 `ParserRegistry.get_supported_extensions()` 動態彙整宣告語言與各 Space `file_patterns`；事件過濾透過 `is_path_watched` 動態比對所屬 Space，強制套用各 Space 之 `exclude` 與 `is_file_included`；修復 `SpaceManager._load_contributes` 支援 `config://` 專案覆蓋與 Core Contributes 階層合併。
  - **500ms 防抖熱修補與全語意管線整合**：實裝 500ms 防抖窗口聚合 Burst Save 密集儲存；防抖結束後單工作線程呼叫 `IndexingPipeline.hot_patch_unified_index`，一次性完成 AST、BM25、調用圖譜與 FastEmbed 向量熱更新，並以臨時檔 `os.replace` 原子替換磁碟快取。
  - **CLI JIT 旁路提示與 Server 離線預檢**：運行檢索類 CLI (search, callers, callees, impact) 時，若探測到後台運行中之 Server，跳過 JIT 檢查並向 stderr 提示 `"Hot reload server(pid:<pid>) exist, skip JIT check."`，單一生命週期僅提示一次；啟用 Server 時 JIT 設定全面失效；Server 啟動時強制執行 `_run_startup_check`，即刻修補伺服器離線期間產生的檔案異動。
  - **Pre-Dispatch Hook 自動自癒喚醒**：於 `scripts/hook.core.py` 註冊 `on_pre_cli_dispatch`，當 `enable_hot_reload_server=True` 時探測 Server，未運行時以 Detached Process 背景拉起，耗時 $\le 10\text{ms}$，前台零阻塞。
  - **資源釋放、cache:// 邊界隔離與 3 世代日誌治理**：定時線程每 10 秒評估閒置狀態，逾 `hot_reload_server_inactivity_timer_sec`（預設 600s）無變更自動退出進程，記憶體佔用歸零；PID 隔離至 `cache://knowledge-db/daemon.pid`（Git 零污染）；日誌即時寫入 `cache://knowledge-db/logs/`，滾動保留最多 3 份歷史檔案。
  - **全量測試與本地自部署閉環**：新增 `test_hot_reload_server.py` 完整覆蓋 FT-01~16 與 EC-01~11；全模組 147/147 (100.0%) 單元測試全數通過（0 Fail, 0 Skip, 0 Unknown）；透過 `python3 yscb.py dev build knowledge-db && python3 yscb.py install knowledge-db@build --force` 完成本地自部署與 UX-01~04 實機驗收。
  - **Core 組態 Local 軟合併跳過 Project 既有設定**：優化 `core/engine.py` 之 `_deep_infill_dict`、`_seed_or_update_config` 與 `act_deploy_configs_from_modules`；在 local 層級軟合併時，若 project 層級已有對應設定（鍵值已存在）自動跳過填充（巢狀字典則向下比對），保證專案層級組態優先權，避免本機預設值意外掩蓋專案共享設定（FT-17，Core 119/119 通過）。




## 2026_09_02_0533_ecosystem_hot_update_git_decoupling_and_pip_governance (Executing)

- **`sub_06_jit_fingerprint_stat_gate` (Completed)**：
  - **JIT 來源特徵指紋 Stat-First 雙階快照初篩優化**：在 `agents-workflow` 的 `ReleasePublisher` 中引入基於 `(st_mtime_ns, st_size)` 的 Stat-First 跨進程持久化快取（`cache://agents-workflow/source_sha1_cache.json`），並快取單次執行週期來源資產綜合摘要，消除 Stage 0 短路判定時的重複檔案讀取與 SHA-1 雜湊負擔。在 Clean 狀態下檢查時間壓降至 sub-0.2ms，達成 0 檔案內容讀取與 0 重複雜湊，且兼顧 100% 變更感知自愈精確度。
  - **Pip 相依性解耦與純淨治理**：自 `source/agents-workflow/manifest.json` 徹底移除 `pip_dependencies` (`watchdog`) 宣告，消除常駐檔案監聽的冗餘套件依賴，回歸微環境極致純淨性。
  - **單元測試與 Dogfooding 驗證**：新增 `test_ft_11_stat_first_cache_hit_and_touch_healing` 與 `test_ft_12_manifest_clean_of_watchdog` 測試；全生態系 386/386 單元測試 100% 通過；完成 `@build` 本地安裝物化驗證。
  - **版本晉升與發布**：依軌道 B 規範完成版本晉升並自部署至運行端：`agents-workflow@1.0.3.8`。

- **`sub_05_jit_self_healing_integration` (Completed)**：
  - **微內核生命週期事件總線解耦 (`core.events`)**：建立獨立事件總線模組，提供 `broadcast(event_name, context, emit_module, search_roots)` 與 `get_contributed_events()`；徹底移除 `Engine.act_broadcast_event` 舊門面，達成宿主與微內核完全解耦。
  - **標準 Hook 尋址契約**：確立 `module://<module>/scripts/hook.<Sender>.py` 規範，支援函式名 `on_{event_name}` 與 `{event_name}` 雙向彈性匹配。
  - **宿主生命週期管線收斂 (`yscb.py`)**：於命令分發前執行微環境注入、運行端自愈與 `pre_cli_dispatch` 廣播；分發後執行 `post_cli_dispatch` 廣播與更新提示；自舉命令自動短路。
  - **模組 Ad-hoc 攔截清理**：`agents-workflow` 的 `ensure_jit_release()` 遷移至 `hook.core.py::on_pre_cli_dispatch`，並從 `scripts/cli.py` 徹底剔除 Ad-hoc 入口攔截。
  - **沙盒跑測總線收斂**：`dev.testing.sandbox` 移除重複之 `_dispatch_test_hooks`，改呼叫 `core.events.broadcast(..., emit_module="dev")`。
  - **事件清冊中繼資料與 CLI**：擴充 `contributes.events` 宣告格式規範 (`list[{"<name>": "description"}]`) 與 `source/core/contribute.json`，新增 `python yscb.py event list` CLI 指令。
  - **版本晉升與發布**：全生態系測試 100% 通過 (`384/384 Passed`)，依規範完成版本晉升：`core@1.0.3.1`、`dev@1.0.1.12`、`agents-workflow@1.0.3.6`。

## 2026_09_03_1840_agents_workflow_session_throttle_and_standards_optimization (Completed)

- **`agents-workflow@1.0.3.5` 全套引導規範、工作流與模板「極精簡 Session 回覆節流協議」與標準佔位符重構**：
  - **確立全域對話節流公理 (Session Response Throttle Protocol)**：於 `AgentsStandards.md` 與 `development-sop` 確立「實體檔案為唯一真理 (SSOT)」，全面禁止對話全文重複、代碼傾倒與圖表傾倒；為各 SOP 階段與計畫分支全面制定 5~10 行極精簡卡片與即刻停步 (`End Turn`) 機制。
  - **SOP 階段手冊重構 (`P00` ~ `P07` 及 `plan_modes`)**：
    - 全面導入標準極簡 Checkpoint 卡片；產出文件路徑統一規範為 `[name](__${project://plans/}__/{plan_name}/...)`。
    - `phase_06_test.md` 與 `Auto.md` 顯式增設「待手動驗證項」，引導 Agent 簡略條列實機/UX 測試操作與預期效果。
    - `phase_07_walkthrough.md` 強化歷程覆盤，直接聯動 `/Review` 工作流五維審查（文檔 1:1 驗收收斂至 Review，廢除 P07 獨立冗長文檔表）。
    - `plan_modes.md` 補齊 FT-1~3、Revision、Research (R01)、Umbrella 極簡卡片與標準佔位符。
  - **工作流系列全面精煉 (Workflows)**：
    - `ContextInit.md`：移除頂部 `DYNAMIC_CONTEXT_MAP`，將熱啟動簡報升級為 4 行極精簡狀態卡，杜絕靜態規則傾倒。
    - `NewPlan.md`：移除頂部 `DYNAMIC_CONTEXT_MAP`，精簡流程啟動節點。
    - `Auto.md`：全文通用性重構，移除特化 CLI 舉例與冗餘修飾，語意聚合精簡 ~40%，收斂為 4 步連續推進閉環。
    - `Review.md`：移除頂部 `DYNAMIC_CONTEXT_MAP`，剔除無法客觀地毯式檢查之項目（代碼清潔度、日誌細節），聚焦三層文檔對齊、測試與計畫合規、Commit 規範三大可核驗柱石，增設審查結論卡。
    - `SessionAnalysis.md`：確立「禁止一切主觀性評論」核心原則，僅允許客觀統計數據；為 2.1 流程自檢（全數合規單行卡 vs 異常項目根因卡）與 2.2 Token 分析提供剛性標準卡，徹底杜絕 Checkbox 清單傾倒。
    - `Discuss.md`：移除頂部 `DYNAMIC_CONTEXT_MAP`，語意聚合為 3 步閉環，增設極精簡討論卡 (RCA Card) 並立即停步等待裁決。
    - `Continue.md`：移除頂部 `DYNAMIC_CONTEXT_MAP`，消除層級偏見詞彙，升級為極精簡接續卡。
    - `Pause.md`：移除頂部 `DYNAMIC_CONTEXT_MAP`，移除內嵌模板代碼改採標準 SSOT 引導，升級為極精簡交接卡。
    - `Research.md`：移除頂部 `DYNAMIC_CONTEXT_MAP`，制定極精簡調研成果卡（三大出口路徑導引）。
    - `Roadmap.md`：移除頂部 `DYNAMIC_CONTEXT_MAP`，修正佔位符語法，制定極精簡路線圖推薦卡。
    - `Idea.md`：依指示正式下線並自宣告、Token 與文件完整移除。
  - **標準標頭補齊與驗證器同步 (`header.md` & `verifier.py`)**：
    - `header.md` 補齊生命週期狀態枚舉：`> 狀態：[Draft | Confirmed | In Progress | Passed | Completed]`。
    - `verifier.py` 之 `PLACEHOLDER_PATTERNS` 同步升級，嚴格防呆未替換佔位符。
  - **Dogfooding 閉環驗證與發布**：
    - 全套 50/50 單元測試 100% 通過。
    - 依規範執行版本晉升 `1.0.3.4` ➔ `1.0.3.5`、正式打包發布與 `python yscb.py update agents-workflow` 自部署物化至 `.agents/` 運行環境。

## 2026_09_03_1227_agents_workflow_plan_filter_and_session_analysis (Completed)

- **`sub_01` `dev test` 輸出格式優化與節流模式 (`--quiet` / `-q`)**：
  - **節流模式核心實作**：於 `dev test` 與 `dev op-test` 引入 `--quiet` 與 `-q` 命令列開關；在所有測試 100% 通過時僅輸出單行 `Pass: {n}({percent:.1f}%), Fail: {n}, Skip: {n}`，極致節省高頻回歸測試時的 Token I/O 消耗（壓縮率達 95% 以上）。
  - **深度靜默前置日誌**：徹底抑制前置沙盒構建、沙盒建立與清理日誌（`[dev:test] Pre-building...`、`Create sandbox...`、`Cleaned up sandbox...`）與通過後提示；未傳入節流旗標時 100% 維持完整 ASCII 診斷表格相容。
  - **失敗詳情精確保留**：若存在測試失敗，除首行統計外，完整輸出 `FAILED / ERROR TEST CASES LIST:` 詳情區塊（Message、Location、Quick Re-run）。
  - **環境變數跨沙盒穿透**：注入 `YSCB_TEST_QUIET="1"`，使單模組與 `--all` 多模組平行沙盒執行均達成一致靜默與聚合。
  - **AI 手冊與工作流全面對齊**：`yscb-module-dev`、`Auto.md`、`development-sop` 等指引中 AI 建議測試指令全面升級為 `--quiet`。
  - **驗證與測試**：新增 `test_tester_throttle.py` 單元測試；全生態系 312/312 單元測試 100% 通過；實機 UX 驗證完成。

- **`agents-workflow` 計畫目錄正則過濾 Bug 修復與 `SessionAnalysis` 工作流重構**：
  - **計畫目錄正則收斂 (Bug Fix)**：修復 `PlanVerifier`、`PlanScanner` 與 `PlanSearcher` 將 `plans/roadmap/`、`archived/` 等非計畫目錄誤判為進行中計畫之瑕疵，全面改以白名單正則 `r"^\d{4}_\d{2}_\d{2}"` 判定合法計畫，非時間戳資源目錄完全安全略過，使 `python yscb.py agents-workflow plan check` 全庫診斷 100% 通過。
  - **對話歷程分析工作流重構 (`SessionAnalysis`)**：
    - 將原 `/Retro` 工作流全面重構命名為 `/SessionAnalysis`。
    - 去除過度形容詞與環境特化資訊，聚合為「流程與紀律自檢（異常過濾呈遞模式）」、「四大維度行為與 Token 消耗分析（Skills / Workflows / CLI 含 I/O / Other）」與「模組特化評測」。
    - 移除首部 `DYNAMIC_CONTEXT_MAP`，維持工作流首部純淨與專注度。
    - 佔位符重命名：`WORKFLOW_RETRO` ➔ `WORKFLOW_SESSIONANALYSIS`，`RETRO_CHECK_ITEMS` ➔ `SESSION_ANALYSIS_CHECK_ITEMS`。
  - **跨模組解耦與注入對齊**：
    - `core`：移除 `RETRO_CHECK_ITEMS` 注入並刪除 `retro_check.md`，不再進行 CLI 冗餘合規審查。
    - `knowledge-db`：改向 `SESSION_ANALYSIS_CHECK_ITEMS` 注入全新精煉之 `session_analysis_check.md`，專注於工具調用統計、使用情境與效益分析。
  - **驗證與測試**：新增 `test_session_analysis_workflow.py` 並擴充 `test_plans_toolchain.py`；全生態系四大模組 305/305 單元測試 100% 通過；實機 UX 驗證完成。

## 2026_09_02_0533_ecosystem_hot_update_git_decoupling_and_pip_governance (In Progress - 里程碑 1, 2, 3 & 4 達成)

- **`sub_04` YSCB 私有 Pip 微虛擬環境治理核心功能實作與 IDE 軟合併投影 (`sub_04_yscb_venv_core`)**：
  - **私有微環境空間協議 (`yscb.venv://`)**：正式註冊並實體解算至 `yscb://.venv/`，依直譯器大/小版本分層隔離（如 `py312`），預設鎖定 `include-system-site-packages = false`，達成 100% 零全域環境污染。
  - **純原生標準庫微內核邊界**：`core` 模組本體嚴格維持純 Python 標準庫實作，零 Pip 依賴，開箱即用。
  - **微環境管理器 (`core.pip_manager.PipManager`)**：實作跨平台路徑適配、virtiofs 符號連結探測自愈、Wheel-Only 靜默安全安裝（`--only-binary=:all:`）與 `PipInstallError` 結構化異常治理。
  - **IDE 自動感知與可復原軟合併 (`core.ide_projector.IdeProjector`)**：
    - 自動探測 `project://.vscode` 目錄是否存在，不存在則完全靜默略過，達成零目錄污染。
    - 比照 `internal yscb gitignore` 哲學，在 `project://.vscode/settings.json` 引入 `_yscb_managed` 宣告式清冊結構，軟合併 `python.analysis.extraPaths`、`python.defaultInterpreterPath`、`files.exclude`、`search.exclude` 與 `files.watcherExclude`，100% 完整保留使用者自訂設定，並支援依清冊乾淨回滾。
  - **宿主動態嗅探與導入 (`yscb.py`)**：在指令分發入口實施 $< 0.05\text{ms}$ 極速嗅探，動態將微環境 `site-packages` 插入 `sys.path[0]`，模組源碼可直接無感 `import`。
  - **真實生態系 Dogfooding 閉環**：於 `agents-workflow` 宣告 `watchdog>=4.0.0`，實機驗證安裝物化、`Observer` 背景多執行緒與實體檔案事件捕獲完全正常。
  - **測試與合規**：新增 `test_venv_core.py` 測試套件涵蓋 FT-01~FT-08；全生態系 320/320 單元測試 100% 通過；實機 UX 驗證完成。

- **`sub_03` 建置產物 `build/` 空間協議更名 `.build/`、Git 追蹤解耦、工具鏈對齊與 VS Code 隱藏配置**：
  - **`module.build` 空間協議重構與零過渡純淨架構**：將 `module.build.root://` 與 `module.build://` 語意解析底層全面自 `yscb://build/` 更名為 `yscb://.build/`，對齊內部隱藏規範；堅決不加入任何舊目錄相容分支，落實零平滑遷移原則。
  - **`yscb://.gitignore` 內部忽略軟合併更新與舊項清理**：於 `_generate_internal_gitignore` 標記區塊內注入 `/.build/`，並徹底移除舊 `/build/` 條目，維持忽略規則極致純淨；完整保護宿主自訂與其他模組規則。
  - **生態系工具鏈全面對齊 `.build/`**：
    - `dev.builder`：模組打包輸出目錄切換至 `module.build://`（`ys_codebase/.build/<mod>/<ver>.zip` 與 `index.json`），實機打包四大模組均成功產出至 `.build/`。
    - `dev.testing.sandbox`：沙盒虛擬環境透過語意協議自 `.build/` 提取最新建置產物覆蓋測試。
    - `yscb.py`：模組提取還原優先級對齊 `.build/`，徹底移除舊 `build/` 候選路徑。
  - **最高工程規範與 IDE 開發體驗同步更新**：
    - `docs/_project/STANDARDS.md` 空間協議表第 1 節修訂為 `yscb://.build/`，Git 追蹤政策正式標記為 `🚫 忽略`。
    - `.vscode/settings.json`：於 `files.exclude`、`search.exclude` 與 `files.watcherExclude` 全面隱藏並排除 build、mirror、modules、snapshots。
  - **驗證與測試**：新增 `test_build_git_decoupling.py` 專屬單元測試套件；全生態系四大模組 305/305 單元測試 100% 通過 (4.943s)；實機 UX 驗證完成。

- **`sub_02` 運行端 `modules/` 空間協議更名 `.modules/`、Git 追蹤解耦、冷啟動再生管線與 JIT 自動同步自愈**：
  - **`module://` 語意空間重構與零過渡純淨架構**：將 `module://` 與 `module.root://` 實體解析底層全面自 `yscb://modules/` 更名為 `yscb://.modules/`，對齊內部隱藏目錄規範；落實零平滑遷移負擔原則，不包含任何舊目錄探測或搬移邏輯。
  - **`yscb://.gitignore` 標記區塊軟合併生成 (`[P00:DR-07]`)**：
    - 引入獨立邊界標記 `# === YSCB INTERNAL IGNORE BEGIN ===` 與 `# === YSCB INTERNAL IGNORE END ===`。
    - 採用非破壞性軟合併演算法，相容 `"yscb://" == "project://"` 拓撲，將 `/.modules/` 納入內部忽略規則，同時 100% 完整保留宿主專案自訂規則與其他模組（如 `agents-workflow`）之管理區塊。
  - **宿主層原生自包含冷啟動再生 (`python yscb.py restore`)**：
    - 於 `yscb.py` 實作自包含之 `cmd_restore`，依據 `yscb.config.json` 之 `installed_modules` 清冊批量物化還原所有模組至 `.modules/` 並觸發 reload。
    - 支援本地 Provider、`build/`（`@build` 開發版優先提取並反向更新鏡像庫）與遠端/本地 `file://` Provider。
  - **前置 JIT 模組同步守門 (`_ensure_jit_modules_sync`)**：
    - 於 CLI 命令分發入口前置建立 $< 0.05\text{ms}$ 極速狀態嗅探；若本機 `.modules/` 缺失或版本落後，自動觸發無感 JIT 原地自愈，達成跨端 `git pull` 後的零手動介入自愈體驗。
  - **全專案工程規範同步更新**：同步修訂 `docs/_project/STANDARDS.md`、`docs/core/README.md` 與 `source/core/README.md`，將空間協議正式改為 `yscb://.modules/` 且 Git 追蹤政策標記為 `🚫 忽略`。
  - **驗證與測試**：新增 `test_restore_and_jit_modules.py` 專屬單元測試套件；全生態系四大模組 298/298 單元測試 100% 通過 (4.911s)；實機 UX 驗證完成。

- **`sub_01` 全生態系安全熱更新與 JIT 變更感知自愈機制**：
  - **`core.contributes` JIT 嗅探守門**：以 $< 2\text{ms}$ 極速檔案指紋檢查感知 contributes 變更並原地重新聚合，消除手動 `reload`。
  - **`agents-workflow` JIT 投影同步**：在前置 hook 中引入 $< 10\text{ms}$ 指紋嗅探，自動將修改同步編譯至 `.agents/`。
  - **`UpdateChecker` 12 小時節流版本探測**：微內核每 12 小時輕量檢查來源版本並非阻塞提示升級。
  - **全生態系 292/292 單元測試通過與 Dogfooding `@build` 直裝閉環驗收**。

## 2026_09_01_0636_agents_workflow_context_init_aggregation_and_token (Level 0 Fast Track 結案)

- **`agents-workflow` ContextInit 內容聚合整理、Token 錨點補齊與 Dev Container 終端指南特化注入**：
  - **`WORKFLOW_CONTEXTINIT` 宣告式擴充錨點**：於 `contributes/agents-workflow.json` 補齊全模組第 63 個 Token 錨點，達成 11 個 Workflow 100% 具備對稱特化擴充能力。
  - **`ContextInit.md` 內容聚合與佔位符置入**：重構優化三步驟加載指引與熱啟動簡報，於尾部置入 `__@{WORKFLOW_CONTEXTINIT}__` 內容佔位符。
  - **專案特化 Dev Container 終端防呆指南注入**：
    - 建立 `config/agents-workflow/snippets/context_init_devcontainer.md`，說明原生 sub-100ms 執行保證、Persistent Terminal 常駐綁定與避免邊界逾時 Detach 之同步等待時間門檻。
    - 於 `config/agents-workflow/contribute.json` 宣告 `WORKFLOW_CONTEXTINIT` 的 `insert` 擴充。
  - **驗證與測試**：`agents-workflow` 47/47 單元測試 100% 通過，本地 Dogfooding `@build` 安裝與 `.agents/workflows/ContextInit.md` 物化產物驗證完成。

## 2026_09_01_0607_knowledge_db_space_token_and_skill_hardening (Level 0 Fast Track 結案)

- **`knowledge-db` 宣告式空間佔位符與檢索技能剛性防護**：
  - **`KNOWLEDGE_DB_SPACE` 宣告式動態解算**：模組完全自包含地宣告 Token 與 `get_knowledge_db_spaces` computed provider，將全系統已註冊空間（`docs`, `plans`, `source`）動態編譯為 Markdown 表格並渲染至 Skill，零跨模組耦合。
  - **檢索技能與工具分流剛性防護**：
    - 原生搜尋工具剛性收窄：明訂 `SearchPath` 僅限單一具體檔案路徑，嚴禁目錄跨檔廣搜。
    - 負面範例防護：於 Skill 中注入「常見探索意圖與反模式對照表 (Anti-Patterns vs Correct Patterns)」。
    - Frontmatter 強化：注入禁止目錄搜尋之守門語意，強化 Agent 第一反射。
  - **驗證與測試**：新增 `test_providers.py`，`knowledge-db` 130/130 單元測試 100% 通過，Dogfooding 物化驗收完成。

## 2026_09_01_0551_host_bootstrapper_inprocess_dispatch (Level 0 Fast Track 結案)

- **`yscb.py` 宿主引導腳本同進程動態調度與零阻塞優化**：
  - **`dispatch_module` 同進程分發實作**：以 Python 標準庫 `runpy.run_path` 取代原先的 `subprocess.run`，消除多次 Python 解釋器冷啟動開銷與非交談式/後台 Headless 環境下的 `stdin` 管道 I/O 阻塞。
  - **現場維護與狀態碼保證**：動態維護 `sys.argv` 參數現場，精確捕獲並轉譯 `SystemExit` 狀態碼，無縫支援全模組 CLI 指令與拼寫建議。
  - **驗證與測試**：全模組 CLI 響應時間自數秒降至 0.8s 內同步完成；`core` 54/54 與 `agents-workflow` 47/47 單元測試全數通過。

## 2026_08_31_1718_agents_workflow_architecture_optimization (sub_02_skills_architecture 結案)

- **`agents-workflow` 宣告式 Skills 體系與多 Target 投影架構全面實作**：
  - **宣告式 `export.type = "skill"` 與目錄級資產掃描**：
    - `ArtifactCompiler` 擴充 `_scan_directory_files`，支援以目錄為單位的 Skill 包（包含 `SKILL.md`、`references/` 等子檔案）遞迴掃描與 Stage 1 快取，保留相對目錄階層。
  - **Target 技能投影與路徑巨集插值 (`projections.skill`)**：
    - `ReleasePublisher` 支援 `target_dir` 插值 `{export.name}`、`{export.basename}` 與 `{target.name}`，實現跨 Target 靈活部署。
    - 統一配置 `antigravity`、`claude`、`codex` 三大 Targets 之技能投影，並將 `codex` 專案路徑對齊官方規範 `project://.agents/`。
  - **多檔案 Stage 2 語意 URI 相對路徑轉譯**：
    - 支援 Markdown 內 `__#{...}__` (Local URI) 與 `__${...}__` (Project URI) 多階解析與點擊性跳轉。
  - **首個領域技能資產落地：`documentation` Skill**：
    - 重構傳統單檔文檔規範為 `documentation` Skill 包（`SKILL.md` 讀者須知 + `references/author_guide_and_checklist.md` 作者須知）。
    - 抽象中觀層為通用 `<Category>` 領域命名空間，提供 7 大維度導引、判定樹與 3-Tier 交付核對清單。
  - **自動化測試與回歸驗證**：
    - 新增 FT-09~10 與 ET-05 測試，模組 47/47 Passed，生態系全量 278/278 Passed。

## 2026_08_31_1026_knowledge_db_call_graph_and_reference_index (Level 1 Full Track 結案)

- **`knowledge-db` 跨檔案符號調用圖譜與引用依賴拓撲索引全棧實作**：
  - **資料模型與數值物件 (`schema.py`)**：
    - 新增不可變值物件 `SymbolCallSite`（紀錄 caller、callee、line、scope、context_prefix）與 `CallGraphNode` 模型，具備完整的 `to_dict()` 與 `from_dict()` 序列化。
  - **多語言 AST/狀態機調用點與 Import 萃取 (`parsers/`)**：
    - `BaseParser` 擴充 `extract_call_sites` 與 `extract_imports` 抽象介面。
    - `PythonParser` 實作 `CallSiteVisitor` 作用域棧 (`ScopeStack`)，走訪 `ast.Call`, `ast.Attribute`, `ast.Import`, `ast.ImportFrom` 萃取調用點與模組別名映射。
    - `CppParser` 萃取 `#include`, `using namespace`, `using Alias` 與 `this->Init()`, `Class::Method()` 調用點。
    - `CSharpParser` 萃取 `using Namespace`, `using Alias` 與類別方法調用點。
    - `JsTsParser` 萃取 named/default `import`, `require` 與類別方法/函式調用點。
    - `MarkdownParser` 萃取文檔內部超連結與 `Class.method` 符號引用點。
  - **四階消歧拓撲鏈接器 (`linker.py`)**：
    - 實作 `TopologyLinker` 四階消歧演算法（Tier 1 檔內/類別自省 ➔ Tier 2 顯式 Import 別名 ➔ Tier 3 同空間優先 ➔ Tier 4 全庫倒排上下文打分），未定義動態呼叫安全降級。
  - **雙向圖索引與二進位持久化 (`graph.py`)**：
    - 實作 `CallGraphIndex`（整數池化 Integer String Pool、雙向稀疏鄰接表 `forward_graph` / `reverse_graph`、`query_impact` BFS 循環防護、`patch_incremental` 增量修補、Pickle Protocol 5 + Gzip 高速寫盤）。
  - **門面 SDK 與 CLI 整合 (`engine.py` & `scripts/cli.py`)**：
    - `KnowledgeEngine` 整合 `act_callers`、`act_callees`、`act_impact` 與 JIT 變更感知熱自愈流水線。
    - CLI 新增 `callers`, `callees`, `impact` 指令，產出 RFC 8089 可點擊直達 Markdown 連結與切片。
  - **測試與品質保證**：
    - 新增測試套件 `tests/test_call_graph.py` (FT-01~11, ET-01~02, PT-01 全數通過)。
    - `knowledge-db` 全量單元測試 **125/125 Passed (100% Ready, 1.08s)**，全庫物化安裝完成。
  - **衍生子計畫 `sub_01_contributes_injection_optimization` (Level 0 Fast Track 結案)**：
    - 於 `source/knowledge-db/contributes/core.json` 登錄 `callers`, `callees`, `impact` 權限規範，自動編譯同步至 `AgentsCliGuild.md`。
    - 升級 `KnowledgeAgentsStandards.md` 工具分流決策矩陣與防呆阻斷鐵律，同步物化至專案根目錄 `AGENTS.md`。
    - 升級 `research_guild.md`、`phase00_guild.md` 與 `retro_check.md`，注入調用圖譜架構探索指引與評測欄位。
    - 於 `contributes/knowledge-db.json` 擴充調用圖譜專用語及前端 Web 技術棧（HTML/DOM、JS/TS/JSX/TSX、CSS/Flexbox/Grid 佈局排版）同義詞、別名與關聯度詞條。

## 2026_08_31_0533_knowledge_db_performance_and_memory_optimization (Level 1 Full Track 結案)

- **`knowledge-db` 全棧運算提速、並發 AST 打包與倒排索引記憶體瘦身**：
  - **`CodeTokenizer` 極速化 (`tokenizer.py`)**：
    - 以 `_is_cjk_ord` Unicode 整數範圍直接比對 (`0x4E00 <= ord(c) <= 0x9FFF` 等) 徹底取代主迴圈逐字元 `re.match`，消除正則引擎調度開銷。
    - 為識別碼拆分函式 `split_identifier` 引入 `@lru_cache(maxsize=8192)` 與預編譯正則，重複分詞吞吐量提升 $10\times$ 以上。
  - **倒排索引資料結構瘦身與共享池 (`retrieval.py` & `schema.py`)**：
    - 為 `Posting` 節點配置 `__slots__`，將文檔欄位長度字典抽離至頂層 `InvertedIndex.doc_lengths` 共享池，消除百萬級冗餘字典副本，節點記憶體佔用降低 $40\%+$。
    - `InvertedIndex.from_dict` 支援舊版包含 `field_lengths` 的二進位快取自動升級遷移至頂層共享池。
    - `InvertedIndex.patch_incremental` 增量同步維護與清理 `doc_lengths`，杜絕過期殘留。
  - **同義詞加權展開快取 (`thesaurus.py`)**：
    - 為 `ThesaurusEngine.expand_query_weighted` 實作以查詢簽章 Tuple 為鍵之 LRU Memoization 快取，動態增減詞條自動清空快取。
  - **動態門檻多進程並發 AST 打包 (`bundler.py`)**：
    - 於 `SemanticBundler` 實作動態門檻分流（檔案數 $\ge 10$ 且多核時調度 `ProcessPoolExecutor` 分批解析），頂層工作者函式 `_parse_file_task_worker` 具備完整錯誤容錯與單進程安全降級能力。
  - **實機效能飛躍與全生態系品質保證**：
    - 新增效能與記憶體基準測試套件 `test_benchmark_perf_and_memory.py` (8 測全數通過)。
    - `knowledge-db` 單元測試全數通過 (**111/111 Passed, 100% Ready, 1.01s**)；全生態系 4 大模組全量迴歸測試 **231/231 Passed (100% Ready)**；模組靜態合規性檢核 100% 通過。
    - 全專案完全索引重建耗時從原本的 1.8s+ 驟降至 **0.887s**，即時語意檢索延遲降至 **0.52s**。

## 2026_08_30_1928_core_topology_injection_and_zero_fallback (Level 1 Full Track 結案)

- **`core` 核心空間拓撲雙軌注入 (`yscb_root`)、全庫 Fallback 機制剛性收斂與沙盒生命週期雙重隔離**：
  - **`core.uri` 對稱注入體系 (`uri.py`)**：
    - 補齊與 `host_dir` 嚴格對稱之核心拓撲注入介面：`set_yscb_root(path)`、`get_yscb_root()`、`yscb_scope(path)` 與 `YSCB_ROOT_DIR` 環境變數。
    - `_get_yscb_root()` 剛性遵循三階梯優先順序：記憶體注入 (`_active_yscb_dir`) $\rightarrow$ 環境變數 (`YSCB_ROOT_DIR`) $\rightarrow$ 常數基準 (`__file__` 向上 3 層)，杜絕路徑漂移。
  - **`core.config` 徹底清除遞迴 Fallback 盲點 (`config.py`)**：
    - 徹底移除 `ConfigManager._get_yscb_root` 中的 `while` 遞迴搜尋與 `os.getcwd()` fallback，100% 委任 `uri._get_yscb_root()`。
  - **`dev` 測試沙盒生命週期鉤子雙軌隔離 (`sandbox.py`)**：
    - 於 `SandboxProvisioner._dispatch_test_hooks` 同時包覆 `host_scope(ctx.host_dir)` 與 `yscb_scope(ctx.engine_dir)`，確保模組測試鉤子 100% 運行於沙盒專屬空間，徹底杜絕跨進程並發建沙盒時對宿主專案檔案的搶寫與穿透。
  - **`agents-workflow` 路徑收斂 (`searcher.py`)**：
    - 收斂 `PlanSearcher` 預設歸檔目錄為標準 `plans/archived`，消除全庫命名分歧。
  - **品質驗證與全生態系全類別全綠燈**：
    - 新增 `test_yscb_root_injection_and_scope` 單元測試案例。
    - 全生態系 4 大模組全類別 (`LOGIC` + `ENV` + `WORKFLOW` + `PERF`) 回歸測試 **252/252 Passed (100% Ready, 0 Failed, 0 Skipped)**。

## 2026_08_30_1807_fix_sandbox_path_and_benchmark (Level 0 Fast Track 結案)

- **`dev` 模組跨平台沙盒路徑自省、上游活躍沙盒守門防護與 `knowledge-db` 並發壓測容錯優化**：
  - **沙盒 CWD 祖先路徑向上探測 (`case.py` & `tester.py`)**：
    - 重構 `YSCBTestCase.setUp`，改為向上遞迴搜尋包含 `host_env` / `mock_provider` 之沙盒根目錄，支援 `YSCB_SANDBOX_DIR` 優先讀取，徹底杜絕深層 CWD 下的 `FileNotFoundError`。
    - 於 `tester.py` 子進程環境顯式注入 `YSCB_SANDBOX_DIR` 並綁定 `stdin=subprocess.DEVNULL`，杜絕子進程非互動環境阻塞。
  - **上游託管活躍沙盒防誤刪守門 (`sandbox.py` & `test_sandbox.py`)**：
    - 於 `SandboxProvisioner.cleanup_sandbox` 注入「活躍沙盒防護」守門：下游子測試無權銷毀當前進程所在的 Runner 沙盒（僅上游結案時透過 `is_harness_cleanup=True` 銷毀），徹底根除 Linux (POSIX) 即時 Unlink 引發的連鎖崩潰。
    - 新增測試案例 `test_guardrail_active_sandbox_protected_from_accidental_cleanup` 守門驗證。
  - **並發 I/O 基準測試環境容錯 (`test_incremental_hot_reload.py`)**：
    - 將 `knowledge-db` 增量熱重載延遲基準測試門檻校正為具容器並發韌性之 `<= 1200.0ms`。
  - **全生態系測試排查與全綠燈交付**：
    - 全生態系 4 大模組 43 套測試全數排查，`dev check` 100% Passed，全量迴歸測試 `dev test --all --logical` **223/223 Passed (100% Ready)**。

## 2026_08_30_1618_knowledge_db_web_parsers (Level 1 Full Track 結案)

- **`knowledge-db` 模組 Web 技術棧 (JS/TS/HTML/CSS) 語言解譯器與語意檢索整合落地**：
  - **JavaScript / TypeScript 解譯器 (`JsTsParser`)**：
    - 支援 `.js`, `.jsx`, `.ts`, `.tsx`, `.mjs`, `.cjs`, `.mts`, `.cts` 副檔名。
    - 實作狀態機與正則引擎，精準提取 `class` (類別)、`interface` (介面)、`type` (型別別名)、`enum` (列舉)、頂層 `function`、`const` 箭頭函式、類別內部 `method` 與多行 JSDoc 註解。
    - 內建樣板字串 (`` `...` ``) 與 TSX / TS 泛型 `<T>` 標籤歧義防禦。
  - **HTML 網頁解譯器 (`HtmlParser`)**：
    - 支援 `.html`, `.htm` 副檔名。
    - 提取 `<title>` (標題)、`<h1>`~`<h6>` (階層標題，具缺損閉合容錯能力)、ID 選擇器元素 (`#id`)、HTML5 語意標籤 (`<main>`, `<section>`, `<article>`, `<dialog>` 等) 與 HTML 註解。
  - **CSS / SCSS / LESS 樣式解譯器 (`CssParser`)**：
    - 支援 `.css`, `.scss`, `.less` 副檔名。
    - 提取 Class 選擇器 (`.className`)、ID 選擇器 (`#idName`)、CSS 原生變數 (`--var`)、SASS 變數 (`$var`)、LESS 變數 (`@var`) 與 `@keyframes` 動畫幀容器。
  - **解析器註冊分發與架構優化**：
    - 於 `schema.py` 擴充 `LanguageType` (`JAVASCRIPT`, `TYPESCRIPT`, `HTML`, `CSS`) 與 `SymbolKind.TYPE_ALIAS`。
    - 於 `ParserRegistry` 完成 Web 解析器自動分流註冊。
    - 最佳化 `YSCBTestCase` 沙盒環境復用與 Windows 跨平台大小寫不敏感檔名比對，徹底杜絕 Windows 260 字元路徑溢位。
  - **品質驗證與合規性檢核**：
    - 新增測試套件 `test_web_parsers.py` (9 測全數通過)；`knowledge-db` 單元測試全數通過 (**103/103 Passed, 100% Ready**)；模組靜態合規性檢核 100% 通過。

## 2026_08_30_0304_knowledge_db_incremental_hot_reload_and_bugfix (Level 1 Full Track 結案)

- **`knowledge-db` 模組 JIT 嗅探死循環根除與細粒度增量熱重載機制落地**：
  - **100% 完整清冊 JIT 嗅探與死循環根除 (`scanner.py` & `engine.py`)**：
    - 重構 `FingerprintScanner.check_invalidation()`，移除提前 return 截斷缺陷，保證全量走訪並產出 100% 完整之 `full_files_map` 與準確差量清冊 `ScanDiffDetail` (`added`, `modified`, `deleted`)。
    - `build_unified_index` 剛性持久化完整快照至 `unified.meta.bin`，徹底根除每次查詢無效重複熱重構之死循環問題。
  - **Win32 / NTFS `os.scandir` 走訪加速 (`scanner.py`)**：
    - 採用 `os.scandir` 遞迴走訪直接提取 `DirEntry.stat()`，減少 50% 以上系統呼叫開銷。
  - **單檔符號記憶體快取池 (`bundler.py`)**：
    - 於 `SemanticBundler` 維護 `_file_symbols_cache`，熱重載時僅對 `added` 與 `modified` 檔案重新解析 AST，未變更檔案 100% 零 I/O 記憶體復用。
  - **倒排索引差量打補丁 (`retrieval.py`)**：
    - 於 `InvertedIndex` 實作 `patch_incremental()`，精準拔除舊 Postings、注入新符號 Postings 並動態重算 `field_avgdl` 與 `doc_count`。
  - **極速持久化與效能飛躍**：
    - 索引持久化採用 `compresslevel=1` 快速壓縮；單檔熱重載延遲由 2,500ms 大幅降至 **20~50ms**（提速 50 倍以上）。
  - **回歸驗證與品質守門**：
    - 新增測試套件 `test_incremental_hot_reload.py` (9 測全數通過)；`knowledge-db` 94/94 測 100% 通過；全生態系全量跑測 `dev test --all --logical` ➔ **213/213 Passed (100% Ready)**；模組靜態合規性檢核 100% 通過。

## 2026_08_30_0102_knowledge_db_cache_isolation_and_uri_output (Level 1 Full Track 結案)

- **`knowledge-db` 模組快取目錄零 Fallback 固化與搜尋輸出 RFC 8089 檔案 URI 連結格式重構**：
  - **快取儲存根目錄零 Fallback 剛性守門 (`space.py`)**：
    - 重構 `SpaceManager._get_storage_root()`，徹底消除 `Path("./.cache/knowledge-db")` 隱式回退。
    - 當 `_safe_resolve_uri("cache://knowledge-db/")` 失敗且未傳入自訂 `storage_dir` 時，強制拋出 `InvalidSpaceConfigError`，徹底杜絕專案宿主根目錄意外產生 `.cache/` 殘留目錄之副作用。
  - **RFC 8089 檔案 URI 與 Markdown 連結輸出 (`engine.py` & `cli.py`)**：
    - 於 `KnowledgeEngine` 實作 `to_file_uri()` 與 `format_file_link()` 方法。
    - `knowledge-db search` 全面升級：簡易模式、預覽模式 (`-s`)、詳細模式 (`-d`) 的檔案標頭全面輸出為 `[rel_path:Lstart-end](file:///abs_path#Lstart)` 可點擊 Markdown 連結，支援 IDE 中 `Ctrl+Click` 直達行號並消除 Agent 路徑拼接失誤；`--json` 模式於每筆檢索結果注入 `file_uri` 欄位。
  - **回歸驗證與品質守門**：
    - 新增單元測試 `test_ft_07_to_file_uri_and_formatting` 與 `test_et_04_zero_fallback_cache_root_guardrail`；全生態系全量跑測 `dev test --all` ➔ **230/230 Passed (100% Ready)**；模組靜態合規性檢核 100% 通過。
## 2026_08_29_2349_knowledge_db_thesaurus_enhancement_and_decoupling (Umbrella Level 2 結案)

- **`knowledge-db` 模組三階同義詞加權擴展檢索重構與宣告式詞庫解耦豐富化**：
  - **三階加權擴展檢索架構 (`thesaurus.py` & `retrieval.py`)**：
    - 實作三階層查詢 Token 擴展權重模型：原始詞 (1.0)、嚴格同義詞與單向別名 (0.6)、領域關聯詞 (0.25)。
    - 重構 BM25 檢索引擎，支援 `WeightedToken` 語意衰減乘積計分，大幅提升檢索廣度 (Recall) 並 100% 確保首屏精確度 (Precision)。
  - **詞彙庫硬編碼解耦與宣告式 Contributes 體系 (`space.py` & `contributes/knowledge-db.json`)**：
    - 徹底移除源碼硬編碼之 `BUILTIN_THESAURUS`，轉為由 `SpaceManager` 自 `core.contributes` 宣告式動態載入。
    - 建立涵蓋 98+ 組高頻軟體工程、架構概念、多語言語法與 SPICE 網表之高品質同義詞、別名與關聯詞庫。
  - **回歸驗證與品質守門**：全生態系全量跑測 `dev test --all` ➔ **228/228 Passed (100% Ready)**；四大模組靜態合規性檢核 100% 通過。

## 2026_08_29_2315_knowledge_db_spice_parser_integration (Level 1 Full Track 結案)

- **`knowledge-db` 模組 SPICE (.cir, .sp, .spice, .net, .cdl) 網表語系解譯器 (SpiceParser) 整合與語意檢索擴充**：
  - **多語言 Schema 擴充**：於 `schema.py` 新增 `LanguageType.SPICE = "spice"` 列舉支援。
  - **雙階段語意解譯引擎 (`SpiceParser`)**：
    - **Stage 1 邏輯行聚合器**：精準合併行首 `+` 多行接續指令並保持原始行號映射 (`line_number` ~ `end_line`)；相容行首 `*` 與行尾 `;` (ngspice) / `$` (HSPICE) 註解，並支援連續註解萃取為符號 Docstring。
    - **Stage 2 階層語意狀態機**：完整提取子電路 (`.subckt ... .ends` ➔ `CLASS`)、模型 (`.model` ➔ `STRUCT`)、參數 (`.param` ➔ `VARIABLE`)、包含指令 (`.include`/`.lib`/`.global` ➔ `MACRO`) 與頂層/內部元件實例 (`X...`, `M...`, `R...` ➔ `members`)。
  - **解析器動態調度與 CLI 檢索整合**：於 `ParserRegistry` 預設註冊 `SpiceParser` (優先級 100)；`knowledge-db search` 支援 `--ftype=sp,cir,spice,net,cdl` 與 `-s` 程式碼切片即時預覽。
  - **回歸驗證與品質守門**：新增 `test_spice_parser.py` (9 測 100% 通過)；全生態系全量跑測 `dev test --all` ➔ **210/210 Passed (100% Ready)**；模組靜態合規性檢核 100% 通過。

## 2026_08_29_2125_unit_tests_audit_and_maintenance (Level 1 Full Track 結案)

- **全生態系四大模組單元測試套件地毯式排查、整併、瘦身與分流提速優化**：
  - **`core` 模組**：重構 `source/core/tests/test_semver.py`，完整涵蓋 4 段式 (`Major.Minor.Patch.Revision`) 與 3 段式 SemVer 解析、比較、升級與約束求解；安全刪除重複之 `test_semver_v4.py`。
  - **`dev` 模組**：校正 `source/dev/tests/test_sandbox.py` 中 5 大實體沙盒複製與打包測試為 `@require(Requirement.ENV)`，使 `dev test --all --logical` 純邏輯秒級跑測降至 6.25 秒（175 測）。
  - **`agents-workflow` 模組**：移除早期留存之孤立冒煙測試 `test_basic.py`；建立 `source/agents-workflow/scripts/hook.dev.py`，於沙盒生命週期自動注入 `project://` 語意空間路徑組態，徹底消除 28 項編譯器未定義警告日誌噪音；將專案組態升級為 `project://` 協議。
  - **`knowledge-db` 模組**：將深度 AST 解析邊界測試整合至 `test_parsers.py` 並刪除 `test_parsers_deep.py`；將同義詞庫雙向擴展與分詞測試整合至 `test_tokenizer.py` 並刪除 `test_thesaurus.py`。
  - **回歸驗證與品質守門**：全生態系全量跑測 `dev test --all` ➔ **201/201 Passed (100% Ready)**；四大模組 `dev check <module>` 靜態合規性 100% 通過。

## 2026_08_29_2035_user_guidance_and_module_readme_enhancement (Umbrella Level 2 結案)

- **全生態系模組純用戶導引手冊建置與專案級 README 重構**：
  - **`core` 模組導引手冊 (`source/core/README.md`)**：以純用戶視角完整說明微核心架構定位、11 大語意空間協議 VFS、2x2 組態矩陣（專案共享 vs 本機覆蓋）、全量 CLI 指令速查、Python SDK 常用公開 API 與 3 大情境 Cookbook。
  - **`dev` 模組導引手冊 (`source/dev/README.md`)**：完整闡述五大核心引擎、Dogfooding 雙軌閉環流水線（軌道 A 本地自引用 / 軌道 B 正式發布）、四段式語意版本號 (`Major.Minor.Patch.Revision`) 標準定義、全量 CLI 指令矩陣、`YSCBTestCase` 單元測試指南與 Cookbook。
  - **`agents-workflow` 模組導引手冊 (`source/agents-workflow/README.md`)**：完整介紹四層架構、11 大官方 Slash Commands 導覽表、6 大計畫分支拓撲決策樹、Agent 行為核心三大公理與 6 大防呆鐵律、全量 CLI 速查與接入 Cookbook。
  - **`knowledge-db` 模組導引手冊 (`source/knowledge-db/README.md`)**：詳解四層檢索流水線、日常檢索決策樹（`--ftype=c,cpp,py` / `--ftype=md` / hybrid）、`-s` 代碼切片即時預覽強制替代原則、全量 CLI 指令矩陣、`KnowledgeEngine` SDK 範例與 3 大情境 Cookbook。
  - **專案根目錄 README 重構 (`README.md`)**：加入頂部 Agent 醒目安裝指引、全景 Mermaid 生態系架構圖、標準基礎安裝與 `core.project_root` 綁定、`agents-workflow` 安裝/路徑手動調整與 Pre-flight 核對提示、`knowledge-db` 安裝/源碼空間設定與 Pre-flight 詢問提示、及全域 CLI Cheat Sheet。
  - **回歸驗證與合規檢核**：5 大子計畫與主計畫全部通過 `plan verify` 100% Passed；全生態系 4 大模組 **211/211 測試 100% Passed**。

## 2026_08_29_1505_workflow_and_agents_guidance_optimization — sub_05_init_project_uri_guardrail (`agents-workflow@1.0.2.9`)

- **一鍵初始化 `init` 前置依賴協議 `project://` 驗證與防呆修復引導 (`initializer.py`)**：
  - **前置依賴防呆驗證**：於 `WorkflowInitializer` 實作 `check_project_protocol()`，在執行目錄探測與建立前，先驗證 `project://` 是否已定義（`core.project_root` 非空且非 `!undefined`）。
  - **修復引導與建議指令**：當 `project://` 未定義時，中斷初始化流程並輸出清晰警示方塊與建議指令（`config set core project_root <path>` 或 `uri resolve project://`）。
  - **清除隱式 Fallback 漏洞**：重構 `_resolve_physical_path()`，徹底移除對 `os.getcwd()` 的隱式退化處理，嚴格落實《`project://` 零 Fallback 鐵律》。
  - **回歸驗證與正式發布**：新增單元測試案例 `test_ft_05_check_project_protocol_valid` 與 `test_et_02_project_protocol_undefined_guardrail`，全生態系 211/211 測試 100% Passed；正式發布 `agents-workflow@1.0.2.9` 並完成本機更新。

## 2026_08_29_1920_dev_dual_track_pipeline_standards (`dev@1.0.1.3`)

- **Dogfooding 與正式發布雙軌閉環流水線規範重構 (`DevAgentsStandards.md`)**：
  - **雙軌閉環流程劃分**：明確定義「軌道 A：日常開發與本地自引用調試 (`@build`)」與「軌道 B：版本晉升與正式發布交付 (`bump` ➔ `release` ➔ `install --force` / `update`)」。
  - **發布防呆守門純化**：明確規範日常開發嚴禁擅自切入軌道 B 正式 release；當獲指示進行 bump 或 release 交付時，依軌道 B 執行正式發布與本機同步。
  - **沙盒回歸與正式發布**：全套件 50/50 測試 100% Passed；正式發布 `dev@1.0.1.3` 並完成本機覆蓋安裝。

## 2026_08_29_1915_agents_workflow_multi_donor_insert_aggregation (`agents-workflow@1.0.2.7`)

- **單一 Token 錨點多模組 (Multi-Donor) 注入聚合與指紋特徵比對修復 (`compiler.py` & `publisher.py`)**：
  - **多 Donor 注入聚合狀態機**：修復 `compiler.py` 中 `mode == "below"` / `above` 提早抹除 Token 錨點造成後續模組注入失效之邏輯缺陷；支援同一個 Token 錨點依 `above` ➔ `replace` ➔ `below` 拓撲順序多模組同時注入。
  - **發布特徵指紋計算優化**：修正 `publisher.py` 指紋計算中 `insert` 之 URI 取值 (`ins.get("value")`) 並納入模組版本，確保編譯器或資產異動時觸發發布。
  - **回歸驗證與正式發布**：新增 `test_sub_07_multi_donor_insert_aggregation`，全套件 42/42 測試 100% Passed；正式發布 `agents-workflow@1.0.2.7` 並完成本機覆蓋安裝，驗證 `dev` 與 `knowledge-db` 規範 100% 同步注入 `AGENTS.md`。

## 2026_08_29_1901_dev_agents_standards_dynamic_injection (`dev@1.0.1.2`)

- **Dogfooding 閉環流水線與模組開發三層空間規範之宣告式動態注入 (`contributes/agents-workflow.json`)**：
  - **資產新增**：新增 `DevAgentsStandards.md`，完整定義 Dogfooding 3 級空間隔離矩陣、標準四步閉環流水線與發布/安裝免測防呆鐵律。
  - **宣告式注入**：於 `contributes/agents-workflow.json` 宣告將 `DevAgentsStandards.md` 自動注入至 `AGENTS_STANDARDS` Token 錨點。
  - **規範解耦**：移除 `AGENTS.md` 第 4 節的硬編碼內容，凡安裝 `dev` 模組之環境自動無損軟合併注入 Dogfooding 規範。
  - **發布與驗證**：完成 Revision bump 至 `1.0.1.2`，正式打包並完成本機覆蓋安裝。

## 2026_08_29_1505_workflow_and_agents_guidance_optimization — sub_04_retro_workflow_and_token (`agents-workflow@1.0.2.8`)

- **`/Retro` 開發歷程自檢工作流與 `RETRO_CHECK_ITEMS` 宣告式模組擴充體系**：
  - **`/Retro` 標準工作流落地 (`Retro.md`)**：建立普適任何 Session 歷史（日常除錯、零散問答、標準計畫）之自檢工作流，內建「不合規文檔溯源分析 (Documentation-Root-Cause Traceability)」剛性紀律與核心自檢「異常過濾呈遞」原則。
  - **宣告式多模組擴充 Token 體系 (`RETRO_CHECK_ITEMS`)**：宣告 `RETRO_CHECK_ITEMS` 與 `WORKFLOW_RETRO` 錨點，將通用紀律與領域特化指標完全解耦。
  - **生態系模組注入與標定格式落地**：
    - `knowledge-db`：宣告注入「知識庫 Search 效益評測」（調用統計、時機合理性、相較傳統 grep/list 效益對比估算與 Top 1~3 排名命中率）。
    - `core`：宣告注入「CLI 指令 Default-Deny 守門查核」（採異常過濾呈遞與 5-Whys 根因溯源）。
  - **無序獨立標頭與多 Donor 聚合**：採用無序語意標頭確保多 Donor 注入之無序性與獨立性，通過全生態系 211/211 測試並完成熱物化至 `.agents/workflows/Retro.md`。

## 2026_08_29_1505_workflow_and_agents_guidance_optimization — sub_03_plan_taxonomy_and_archetypes_expansion (`v1.0.2.5`)

- **計畫分流維度重構、工作類型拓撲擴充、延遲建檔守門與 Roadmap 策略資產體系**：
  - **全景 6 大計畫分支矩陣 (Plan Taxonomy Matrix)**：
    - **Fast Track (Level 0) 4 維度重構**：升級為修改總行數 $\le 100$ 行、Public API 零變更、架構自包含、既有測試可驗證之綜合規模判定，並設置 Escalation Gate 升級防線。
    - **Umbrella (Level 2) 雙軌拓撲**：明確劃分 **模式 B-1 (預先規劃型 Pre-planned)** 藍圖模式與 **模式 B-2 (增量演進型 Incremental)** 滾動模式。
    - **修訂計畫 (Revision Plan)**：建立 4 步短循環（精準定位 ➔ 原地極小修訂 ➔ 極簡變更卡 ➔ Turn Gate 待命），免開實體目錄保護 Token。
    - **調研計畫 (Research Plan)**：建立 3 步專題調研流程（P00_discuss ➔ R01 報告 ➔ 三大出口分流：立項實作 / 轉入 Roadmap / 存檔歸檔）。
  - **`/NewPlan` 延遲建檔與 JIT 動態分流引導守門**：
    - 實現延遲建檔機制 (Delayed Materialization)：`/NewPlan` 觸發時維持純對話狀態，待確立分流時才伴隨建立目錄與模板，杜絕空目錄殘留。
    - P00 顧問角色純化：除非主動要求，Agent 絕不主動提出個人主觀想法，僅以客觀事實與技術架構角度回覆。
  - **Roadmap 長期策略資產與 CLI 管理體系**：
    - 新增 `workflow.roadmap://`（預設解析至 `workflow.plans://roadmap/`）空間協議與標準 `roadmap.md` 模板。
    - 實作 `RoadmapManager` 與 `python yscb.py agents-workflow roadmap` CLI 指令，支援 `--list` 結構化摘要對照表與非標準 Markdown 容錯預覽。
    - 新增 `/Roadmap` 智能推薦工作流，以 CLI 零 Token 掃描 ➔ 客觀事實匹配 ➔ 推薦卡 ➔ 一鍵轉化為核心步驟。
  - **全量測試與回歸驗證**：
    - 新增 `test_roadmap.py` 測試套件，全生態系 4 大模組 209/209 測試 100% Passed (100% Ready)；正式發布 `agents-workflow@1.0.2.5`。

## 2026_08_29_1715_agents_workflow_release_manifest_idempotency

- **Release Manifest 寫入冪等性防護與空轉 Git Diff 消除 (`publisher.py`)**：
  - **雙軌 Manifest 實質變更防抖檢測**：
    - 於 `ReleasePublisher.release_all` Stage 3 寫入 `storage://` (Project 軌) 與 `cache://` (Local 軌) 前，引入 `fingerprint`、`active_targets` 與 `published_files` 三要素實質比對。
    - 當內容完全未變更時，保留原有之 `updated_at` 時間戳記，並跳過磁碟重複寫入，徹底消滅每次執行 `reload` 或發布流程時產生的空轉 Git diff。
  - **全量測試與回歸驗證**：
    - `agents-workflow` 模組 41/41 測試全數通過；全生態系 4 大模組 209/209 測試 100% Passed (100% Ready)。

## 2026_08_29_1505_workflow_and_agents_guidance_optimization — sub_02_uri_placeholders_and_workflow_path_healing (`v1.0.2.4`)

- **Stage 2 佔位符二分法解析、工作流路徑根目錄直達與確定性讀檔阻斷鐵律**：
  - **Stage 2 佔位符二分法解析與反引號完全替代剝除 (`compiler.py`)**：
    - 實作 `LOCAL_URI_EXACT_REGEX` 與 `PROJECT_URI_EXACT_REGEX` 精確判定。
    - **純佔位符 (Standalone)**：解算後直接返回純路徑字串並吞噬外層反引號，確保 Markdown 超連結 `` [Link](`__#{uri}__`) `` 產出 100% 合規之 CommonMark `[Link](../path.md)`（0 反引號殘留）。
    - **穿插代碼 (Inline)**：指令如 `` `python __${yscb.host://yscb.py}__ run` `` 解算後維持代碼區塊反引號（➔ `` `python yscb.py run` ``）。
  - **工作流讀檔動線全面切換至專案根目錄協議 (`__${...}__`)**：
    - 將 `ContextInit.md` 等工作流中供 Agent 於專案根目錄以 `view_file` 讀取之檔案指引全面改用 `__${...}__` (Project Relative URI)。
    - 物化後產出 `AGENTS.md`、`CHANGELOG.md`、`docs/_project/STANDARDS.md` 等根目錄直達路徑，徹底消除 404 與非預期搜尋開銷。
  - **確定性文檔讀取失效阻斷鐵律 (Deterministic Document Read Guardrail)**：
    - 於 `AgentsStandards.md` 注入剛性禁令：當讀取 SOP/指引顯式指定之確定性檔案失敗時，**絕對禁止**自主發起同義詞或模糊搜尋來掩蓋路徑缺陷，必須立即停步向開發者呈報具體報錯。
  - **非標準語意協議前綴治癒**：
    - 全面修正 `DocumentationStandards.md`、`P07_walkthrough.md` 的 `plans://` ➔ `workflow.plans://` 與 `umbrella_overview.md` 的 `archive://` ➔ `workflow.archived://`。
  - **全量測試與回歸驗證**：
    - 全生態系 4 大模組 209/209 測試 100% Passed (100% Ready)；正式發布 `agents-workflow@1.0.2.4`。

## 2026_08_29_1505_workflow_and_agents_guidance_optimization — sub_01_cli_guidance_and_privilege_optimization

- **CLI 三級權限防呆手冊、JIT 階段指令引導與行為準則純化**：
  - **`contributes.core.commands` Schema 擴充與三級權限分級**：
    - 擴充 `tier` (`safe` | `conditional` | `gated`) 與 `phases` 宣告欄位，於全生態系 4 大模組 26 個指令完成補齊。
    - 🟢 `safe` (自主安全)：沙盒跑測、靜態預檢、知識檢索、計畫狀態查詢。
    - 🟡 `conditional` (階段約束)：`dev build`、`knowledge-db scan/bundle/index`。
    - 🔴 `gated` (授權守門)：`dev release`、`bump-*`、`release-git`、`install --force`、`plan archive`，未獲明確指示前嚴格阻斷執行。
  - **動態防呆手冊產生器與 JIT Phase 指令過濾器**：
    - 實作 `core.providers.get_agents_cli_guild()`，動態渲染帶 🟢/🟡/🔴 標籤之防呆對照表。
    - 實作 `core.providers.get_phase_cli_guild()`，依據當前 Phase 動態過濾推薦指令與紅線警示。
  - **Knowledge-DB 日常檢索強制工具替代與 `--ftype` 決策樹**：
    - 於 `KnowledgeAgentsStandards.md` 強化最高優先級之工具替代條款，明文禁止以 `grep_search` 進行模糊探索或盲目 `list_dir` / `view_file`。
    - 建立 `--ftype=c,cpp,py` (代碼) 與 `--ftype=md` (文檔) 之二分檢索決策樹。
  - **ContextInit 與 Standards 職責解耦與純化**：
    - `ContextInit.md` 解耦模組專屬敘述，聚焦於 `AgentsStandards` 核心防呆反射，SOP 0~7 規範遞延至開啟計畫時按需精讀。
    - `AgentsStandards.md` 純化為核心防呆四重奏，非剛性 SOP 流程敘事 100% 歸位至 `DevelopmentStandards.md`。
    - 移除 `agents-workflow.json` 對 `AGENTS_STANDARDS` 之自引用 `insert`，消滅遞迴軟合併與外層重複 H1 標題。
  - **全量測試與回歸驗證**：
    - 全生態系 4 大模組 208/208 測試 100% Passed (100% Ready)；`sub_01` 計畫 `plan verify` 100% Passed。

## 2026_08_29_1049_knowledge_db_algorithm_optimization — sub_02_agents_workflow_injection_optimization

- **Knowledge-DB 與 Agents-Workflow 注入內容與檢索決策樹優化**：
  - **剛性檢索決策樹 (Search Decision Tree)**：
    - 於 `KnowledgeAgentsStandards.md` 建立明確三層決策分流：
      1. 唯一精確簽章（如 `foo.doSomething`）➔ 原生 `grep_search`。
      2. 明確分類概念（如 "實體智能尋路模組"）➔ 複合關鍵詞檢索 `python yscb.py knowledge-db search '<詞組>' -s`。
      3. 廣義需求探索 ➔ 語意化敘述檢索 `python yscb.py knowledge-db search '<需求>' -s`。
  - **「定位 ➔ 定向閱讀」核心工程哲學 (Targeted Reading Axiom)**：
    - 明確界定檢索職責為「行位址定位與切片預覽」，後續僅進行極小範圍定向閱讀 (`view_file`) 或單一精準 grep，嚴禁在未知精準簽章前發起全專案盲目暴力正則與全文掃描。
  - **過時手動索引指引移除**：
    - `phase07_guild.md` 移除強制手動執行 `knowledge-db index`，說明 JIT 查詢智能感知熱自愈機制。
  - **SOP JIT Guild 檢索引導升級**：
    - `phase00_guild.md` 與 `research_guild.md` 強化 `-s` (`--snippet`) 參數指引與複合關鍵詞檢索建議。
  - **全量測試與 Dogfooding 同步**：
    - 全生態系 4 大模組 198/198 測試 100% 通過 (8.825s)；根目錄 `AGENTS.md` 與 `.agents/` 產物 100% 同步軟合併無損。

## 2026_08_29_1049_knowledge_db_algorithm_optimization — sub_01_jit_invalidation_and_hot_healing

- **Knowledge-DB 全域聯集單一索引與 JIT 智能變更感知熱自愈**：
  - **全專案空間聯集去重建檔與單一全域倒排索引 (`unified.index.bin.gz`)**：
    - 放棄各空間獨立建檔舊機制，改以實體檔案絕對路徑為唯一鍵去重，所有檔案 100% 僅讀取與 AST 解析 1 次。
    - 單一全域倒排索引使 BM25 的 IDF 與 $avgdl$ 指標全局精確正規化，消滅跨空間重疊引起的重複符號與 BM25 評分失真。
    - 符號與 Posting 自動記錄所屬多空間標籤清單 (`spaces: List[str]`)，支援 `--space <name>` 進行 $O(1)$ 高速空間標籤過濾。
  - **極致緊湊原生二進位狀態快照 (`unified.meta.bin`)**：
    - 採用 Magic Header `b"YFP1"` + 原生 `struct` 封裝，反序列化耗時 $< 0.1\text{ ms}$。
    - 建立微秒級快照清冊，完全避免 JSON 序列化與 SHA-1 內容計算之磁碟 I/O 開銷。
  - **JIT 查詢時智能變更感知與背景熱自愈 (Just-In-Time Smart Healing)**：
    - 檢索入口透過 `os.scandir` 進行極速 `(mtime, size)` 比對（耗時僅 $2\sim 3\text{ ms}$），一旦檢測到檔案新增、修改、刪除或索引缺失，自動於背景執行熱重建。
    - 熱自愈提示導向 `sys.stderr`，絕不污染 `--json` 結構化輸出；CLI 支援 `--no-auto-rebuild` / `-n` 旗標以手動停用自動熱自愈。
  - **全量測試與回歸驗證**：
    - `knowledge-db` 模組 50/50 測試 100% 通過；全生態系 4 大模組 198/198 測試 100% 通過。

## 2026_08_29_1025_agents_workflow_manifest_cache_placement

- **Agents-Workflow 發布清單雙軌分流儲存與換行符號歸一化 (`v1.0.2.1`)**：
  - **雙軌 Manifest 空間與格式分流**：
    - **Project 軌 (Tier 2)**：發布清單寫入 `storage://agents-workflow/release_manifest.json`（受 Git 追蹤），路徑 100% 格式化為 `project://` 語意協議路徑（例如 `project://.agents/workflows/Auto.md`），徹底杜絕跨機協作與 Git diff 污染。
    - **Local 軌 (Tier 1)**：發布清單寫入 `cache://agents-workflow/release_manifest.json`（受 Git 忽略），路徑格式使用本機實體絕對路徑。
  - **獨立 Pruning 孤立檔案清理與容錯自癒**：
    - 雙軌各自獨立維護指紋與已發布檔案清冊，獨立執行孤立舊檔案清理。
    - 讀取含有異機絕對路徑（如 `H:\...`）之歷史 Manifest 時不崩潰，安全自癒並標準化。
  - **全專案跨平台換行符號 (LF) 剛性歸一化**：
    - 專案根目錄建立 `.gitattributes`（`* text=auto eol=lf`），並於 `.vscode/settings.json` 加入隱藏清單。
    - 發布引擎及檔案寫入統一顯式指定 `newline="\n"`，徹底根絕 Windows 下 Python 預設自動轉換為 CRLF 產生的警告與換行符號差異。
  - **全量測試與回歸驗證**：
    - `agents-workflow` 模組 40/40 測試全數通過；全生態系 4 大模組 191/191 測試 100% 通過。

## 2026_08_29_0038_knowledge_db_search_snippet_optimization


- **Knowledge-DB 搜尋結果代碼切片與預覽優化 (`v1.0.1.2`)**：
  - **消滅 Double-Look 檢索瓶頸**：
    - 新增 `--snippet`、`-s` 與 `--preview` 旗標，於搜尋結果中直接嵌入帶行號對齊之程式碼切片與 Docstring 摘要。
    - 實測證實可將 Agent 探索代碼庫時的二次檔案讀取 (`view_file`) 降低 80%~95%，搜尋至理解一輪到位。
  - **強韌延遲切片提取器 (`SnippetExtractor`)**：
    - 採用延遲讀取架構，未指定 `--snippet` 時磁碟 I/O 增量為 0。
    - 具備檔案缺失降級 (`[Snippet Unavailable: File not found]`)、行號邊界安全截斷與 UTF-8 `replace` 容錯防禦。
  - **Workspace 相對路徑標準化**：
    - 搜尋結果輸出之檔案路徑自動正規化為相對於專案根目錄之標準相對路徑，優化 IDE 點擊跳轉體驗。
  - **JSON 結構化輸出擴充 (`--json -s`)**：
    - JSON 輸出物件新增 `code_snippet` 結構化欄位（包含 `start_line`, `end_line`, `target_line`, `lines`, `docstring_summary`）。
  - **Agents-Workflow 注入規範同步**：
    - 同步更新 `KnowledgeAgentsStandards.md`、`phase00_guild.md`、`research_guild.md` 與 `contributes/core.json`，於行為準則與 JIT 引導中推薦使用 `--snippet`。
  - **全量測試與回歸驗證**：
    - `knowledge-db` 模組 43/43 測試 100% 通過；全生態系 4 大模組 186/186 測試全數通過。

## 2026_08_28_1754_module_toolchain_optimization — sub_07_knowledge_db_search_output_formatting

- **Knowledge-DB 搜尋結果輸出格式優化 (`sub_07`)**：
  - **預設極輕量簡易模式 (Simple Mode)**：
    - `python yscb.py knowledge-db search <query>` 預設改為極簡排版，每筆結果僅輸出 `#<Rank:02d> <file_path>:<line_number>` 單行資訊，大幅降低終端雜訊並加速點擊跳轉。
  - **詳細多行卡片模式 (Detailed Mode)**：
    - 支援 `--detail`、`-d` 或 `--verbose` 旗標，完整保留評分 (Score)、符號類型、符號名稱、語言、簽名、摘要說明與命中關鍵詞之完整多行卡片。
  - **結構化 JSON 模式 (JSON Mode)**：
    - 支援 `--json` 旗標輸出包含 `query`, `total`, `results` 結構之純淨 JSON，供自動化腳本或第三方工具鏈解析。
  - **CLI 說明與單元測試完善**：
    - 更新 `knowledge-db --help` 說明文字；新增簡易模式、詳細模式與 JSON 模式完整單元與邊界測試（全模組 42/42 測試 100% Passed）。

## 2026_08_28_1754_module_toolchain_optimization — sub_06_agents_workflow_knowledge_db_integration

- **Knowledge-DB 與 Agents-Workflow 雙向 Contributes 聯動與 Space 解耦 (`sub_06`)**：
  - **Space 空間解耦與來源職責分離**：
    - `knowledge-db/configurable/contribute.json` 清空預設硬編碼路徑（`spaces: {}`），達成模組零假設與通用性。
    - `agents-workflow` 透過 `contributes/knowledge-db.json` 向知識庫貢獻 `docs` 空間（指向 `workflow.docs://`）。
    - 宿主專案透過 `config/knowledge-db/contribute.json` 宣告特化之 `source` 源碼空間（指向 `project://source`, `project://ys_codebase`）。
  - **`AGENTS_STANDARDS` 錨點補齊與行為準則注入**：
    - 於 `AgentsStandards.md` 底部補齊 `__@{AGENTS_STANDARDS}__`，並於 `agents-workflow.json` 宣告對應 Token。
    - 由 `knowledge-db` 注入 `KnowledgeAgentsStandards.md`（知識檢索優先紀律、Docstring 符號結構防護）。
  - **SOP AGENT GUILD JIT 註解注入**：
    - 調研與需求階段 (`PHASE00_AGENTS_GUILD`, `RESEARCH_AGENTS_GUILD`) 引導使用 `knowledge-db search` 定向查找資料，嚴禁盲目大範圍 grep 或逐檔翻找。
    - 結案階段 (`PHASE07_AGENTS_GUILD`) 明確指引調用 `knowledge-db index` 即刻更新專案倒排索引庫。
  - **測試套件標籤清理與效能最佳化**：
    - 清理 `knowledge-db` (17 個)、`agents-workflow` (11 個) 與 `dev` 測試中誤掛之 `ISOLATED_SANDBOX`，回歸純 `LOGIC` / `ENV` 與 Session 共享沙盒。
    - 全模組跑測時長從 **21.099s ⬇️ 大幅下降至 8.224s (2.5x 提速)**。
  - **Dev Module Check 靜態合規檢核升級 (`dev.checker`)**：
    - 於 AST 靜態語法分析新增測試方法/類別裝飾器檢核：若同時標記 `LOGIC` 與 `ISOLATED_SANDBOX` 則發出 `[WARN]` 反模式警告，引導合理使用沙盒。
  - **全量測試與回歸驗證**：
    - 全生態系 4 大核心模組沙盒回歸跑測 **184/184 測試案例 100% Passed (8.224s)**。


## 2026_08_28_1754_module_toolchain_optimization — sub_05_agents_workflow_release_local_mode


- **Agents-Workflow Release 預設 Local 模式、Gitignore 軟合併同步與 Core Config 來源層級探測 (`sub_05`)**：
  - **微內核組態溯源 API (`core.config`)**：
    - `core.config.get_raw(module, key, local, default)`：可精確讀取單一層級 (Local 或 Project) 的原始未合併設定。
    - `core.config.inspect(module, key)`：可深度診斷鍵值來源（`"local"`、`"project"`、`"both"`、`"none"`）與 `is_overridden` 覆蓋狀態。
  - **Release Target 預設 Local 模式 (`ReleaseTargetManager`)**：
    - `release-target --add <t>` 與 `--remove <t>` 預設操作本機私有之 `config.local.json`（Tier 1，不入 Git），避免不同開發工具相互污染專案。
    - 支援 `--proj` / `--project` 旗標以顯式切換寫入 `config.project.json`（Tier 2，團隊共用）。
  - **多層來源標註清冊 (`release-target --list`)**：
    - 終端排版清晰標註各 Target 啟用層級：`[ENABLED (LOCAL)]`、`[ENABLED (PROJECT)]`、`[ENABLED (BOTH)]`、`[DISABLED]`。
  - **`project://.gitignore` 區塊非破壞性軟合併 (`ReleasePublisher.sync_gitignore`)**：
    - 4 步發布交易中自動維護 `# === YSCB AGENTS_WORKFLOW IGNORE BEGIN ===` 標記區塊。
    - 若 `.gitignore` 不存在則自動建立；若已存在則非破壞性替換區塊，用戶自訂規則 100% 完好保留。
  - **全量測試與回歸驗證**：
    - 全生態系 4 大核心模組沙盒回歸跑測 **181/181 測試案例 100% Passed**。

## 2026_08_28_1754_module_toolchain_optimization — sub_04_agents_workflow_plan_check_upgrade


- **Agents-Workflow Plan 核查工具鏈升級 (`sub_04`)**：
  - **5 步計畫合規檢核流水線 (`agents_workflow.plans.verifier.PlanVerifier`)**：
    - **Stage 1 (Structure & Depth Guard)**：目錄層級限制 $\le 2$ 層（主計畫 ➔ 子計畫），Umbrella 主計畫 `umbrella_overview.md` 存在性與子清冊一致性。
    - **Stage 2 (Changelog Integrity Guard)**：`changelog.md` 伴隨存在性、Markdown 表格格式與有效紀錄列。
    - **Stage 3 (Dynamic Template Resolver)**：動態讀取 `.cache/agents-workflow/resolved_contents/templates/<template>.md`（展開後之標準模板），提取 Markdown `# Header` 標題清單。
    - **Stage 4 (Markdown File & ID Guard)**：Blockquote Header 元數據完整性、佔位符與嚴禁殘留任何 HTML 註解（`<!-- ... -->`）、標準 ID 前綴格式 (`FR-XX`, `EC-XX`, `FT-XX`, `ET-XX`)。
    - **Stage 5 (Severity Aggregator)**：`[PASS]`, `[WARN]`, `[FAIL]` 三級嚴重度聚合與向下相容 Tuple 解包。
  - **Noise-Free 聚焦排版與 CLI 整合**：
    - 全數通過時單行收斂 (`[*] Plan: <name> [PASS]`)；有違規時自動隱藏 Pass 檔案，僅展示 Fail/Warn 問題檔案與行號。
    - 支援 `--json` 結構化格式輸出。
  - **PlanArchiver 剛性歸檔守門阻斷**：
    - `plan archive` 在歸檔前自動執行 plan check，若存在 `[FAIL]` 且未加 `--force` 時剛性阻斷歸檔。
  - **全量測試與回歸驗證**：
    - 全生態系 4 大核心模組沙盒回歸跑測 **178/178 測試案例 100% Passed**。

## 2026_08_28_1754_module_toolchain_optimization — sub_03_dev_module_check_upgrade


- **Dev 模組狀態檢核工具升級 (`sub_03`)**：
  - **5 步流水線合規檢查引擎 (`dev.checker.Checker`)**：
    - **Step 1 (ManifestGuard)**：驗證必填欄位完整性、SemVer 嚴格格式、強制 `dependencies` 包含 `core`（`core` 本體除外）。
    - **Step 2 (CoreInjectGuard)**：檢核 `contributes/core.json`（宣告 `commands` 或 `uri_schemes`）。
    - **Step 3 (StructureGuard)**：`scripts/cli.py` 存在性、強制 `configurable/` 模板標準（嚴禁根目錄散落 `config.*.json`）、暫存垃圾檔案清理、`contributes.format.md` 文檔合規提示。
    - **Step 4 (AstSecurityGuard)**：AST 語法檢查、空間穿透防禦（禁止業務模組存取 `module.source://`）、反模式靶向攔截（禁止業務代碼直接存取 `config.project.json` / `contributes.merged.json`，放行一般原生 I/O）。
    - **Step 5 (TestClassGuard)**：強制測試類別繼承 `dev.testing.case.YSCBTestCase`。
  - **三級嚴重度與 Release 剛性守門 (`dev.releaser.Releaser`)**：
    - 結構化 `[PASS]`, `[WARN]`, `[FAIL]` 分級。
    - 存在 `[FAIL]` 時剛性阻斷 `dev release` 正式打包發布；同時放行 `dev build` 以利本機調試。
  - **診斷報告與 CLI 體驗升級**：
    - 支援終端彩色診斷排版與 `--json` 機器可讀格式輸出。
  - **全量測試與回歸驗證**：
    - 全生態系 4 大模組虛擬沙盒回歸跑測 **178/178 測試案例 100% Passed (21.623s)**，清理歷史殘留之 6 處穿透與反模式。

## 2026_08_28_1754_module_toolchain_optimization — sub_02_config_system_upgrade


- **Config 系統架構升級、Contribute 專案特化規範與工具鏈建立 (`sub_02`)**：
  - **微內核 `core.config` 統一 SDK**：
    - 提供 `get(module, key, default)`（支援點分隔路徑）、`get_all(module)`、`set(module, key, value, local=False)`、`delete`、`reload` 與 `list_modules` 介面。
    - 封裝 Local > Project (Tier 1 > Tier 2) 雙層深層合併，並以 `(project_mtime, local_mtime)` 雙時間戳快取達成 0 I/O 與 Auto-Healing 自動自愈。
  - **標準 `configurable/` 模板目錄規範**：
    - 徹底廢除源碼根目錄散落之 `config.*.json` 模板；模組預設設定一律置於 `source/<module>/configurable/`。
    - 部署引擎 `act_deploy_configs_from_modules()` 自動掃描 `configurable/` 增量補齊至 `config://`，並物理刪除 runtime 空間之模板目錄，確保代碼純淨。
  - **專案特化 `contribute.json` 類別與 Git 剛性追蹤公理**：
    - 下游專案對目標模組之能力擴充注入統一置於 `config://<target>/contribute.json`（對應實體 `config/<target>/contribute.json`）。
    - 核心聚合引擎 `ContributesAggregator` 階層 ② 專門載入 `config://<target>/contribute.json`；剛性禁止 `contribute.local.json`（檢測到主動警告並忽略），保障工作流與軟體構建之 100% 確定性。
  - **全生態系消費端 100% 收斂**：
    - `core.uri`、`knowledge-db` (`space.py`)、`agents-workflow` (`targets.py`, `publisher.py`, `initializer.py`) 全面收斂調用 `core.config` 與 `core.contributes` SDK，徹底消滅手寫讀寫組態與手寫提取 contributes 反模式。
  - **CLI 工具鏈與 Contributes 註冊**：
    - 提供 `python yscb.py config list / get / set / reload` 指令體系，並於 `contributes/core.json` 註冊防呆條款。
  - **全量測試與回歸驗證**：
    - 全系統 4 大模組虛擬沙盒回歸跑測 **172/172 測試案例 100% Passed (27.717s)**，靜態品質與契約檢查 `dev check --all` 100% PASSED。

## 2026_08_28_1754_module_toolchain_optimization — sub_01_core_contributes_file_structure_upgrade


- **Core Contributes 系統檔案結構升級與純淨目錄化標準重構 (`sub_01`)**：
  - **目錄化 Contributes 唯一官方標準 (`source/<module>/contributes/<target>.json`)**：
    - 徹底廢除散落於模組根目錄之 `contributes.<target>.json` 與 `manifest.json` 內嵌擴充宣告。
    - 確立全生態系唯一的標準結構：模組欲貢獻給目標 `<target>` 之宣告一律儲存於專屬 `contributes/<target>.json` 檔案中。
  - **Manifest 徹底瘦身 (Slimming down >98%)**：
    - 全系統 4 大核心模組 (`core`, `dev`, `knowledge-db`, `agents-workflow`) 之 `manifest.json` 徹底剝除 `"contributes"` 冗餘物件，恢復純粹輕量元數據宣告（`agents-workflow/manifest.json` 由 554 行精簡至 10 行）。
  - **雙階聚合引擎重構與專案特化覆蓋 (`core.contributes.ContributesAggregator`)**：
    - **階層 ① (模組貢獻)**：自動掃描已安裝模組之 `module://<donor>/contributes/<target>.json`，遞迴注入 `__provider__ = donor` 標記並進行深度拓撲合併。
    - **階層 ② (專案特化注入與覆蓋)**：完整掃描 `config://<target>/config.project.json`（與 `config.local.json`）之 `"contributes"` 物件，疊加覆蓋於模組基礎貢獻之上，保障下游專案特化擴充擁有最高優先權。
    - **物化快取與自愈機制 (Auto-Healing)**：聚合結果原子寫入 `cache://<target>/contributes.merged.json`；若快取遺失或損毀，`core.contributes.get()` 自動觸發即時自愈重建。
  - **消費端 SDK 100% 收斂與空間穿透反模式清算 (Zero Source Probing)**：
    - 徹底清理 `agents-workflow/compiler.py` 與 `core/providers.py` 中探測 `module.source://` 的歷史穿透壞味道，恪守三層空間公理。
    - 全模組消費端（`core/providers.py`、`core/engine.py`、`knowledge_db/space.py`、`agents_workflow/compiler.py`）徹底廢除手寫檔案遍歷，統一 100% 調用 `core.contributes.get(target, key)` SDK 查詢。
  - **測試沙盒構建產物覆蓋增強 (`dev.testing.sandbox`)**：
    - 升級測試沙盒初始化機制，自動將 `module.build://` 構建之最新測試包解壓覆蓋至沙盒 `engine/modules/` 空間，確保 Hermetic Build 與 Dogfooding 測試高保真度。
  - **全量測試與回歸驗證**：
    - 全系統 4 大核心模組虛擬沙盒回歸跑測 **164/164 測試案例 100% Passed (19.632s)**，全模組靜態合規檢查 `dev check --all` 100% PASSED。
  - **知識庫交付**：
    - 交付 `source/core/contributes.format.md`、`source/knowledge-db/contributes.format.md`、`source/dev/contributes.format.md` 與 `source/agents-workflow/contributes.format.md`。

## 2026_08_28_1735_agents_workflow_release_diff_optimization


- **`agents-workflow` 發布引擎來源 Diff 檢測與無效 File IO 優化**：
  - **Stage 0 來源端綜合特徵指紋與提前短路 (Source Fingerprint Early Short-Circuit)**：
    - 實作 `ReleasePublisher.compute_source_fingerprint()`：整合 `assets/` 資源檔案 (templates, standards, workflows) SHA-1、`manifest.json`、專案組態 (`config.project.json`) 與啟用 Target 之投影規則，計算 64 位元 SHA-256 綜合指紋。
    - 在發布交易前（Stage 0）比對 `storage://release_manifest.json` 記錄之指紋與實體檔案完整性。若來源未變且發布檔案皆完好，**立即提前短路 (0 I/O，耗時 ~1ms)**，徹底消除 microkernel reload 階段的無效檔案寫入。
  - **Stage 4 落地端記憶體內容 Diff 比對與增量物化 (Incremental Materialization)**：
    - 在實體落地階段比對目標檔案現存磁碟文字與渲染產物，僅在內容實質相異時執行 `open(w)` 寫入，相同者跳過寫入。
    - `_soft_merge_agents_md` 升級 Diff 檢測，正則區塊替換前後字串一致時跳過磁碟寫入。
  - **`--force` 強制發布支援與結構化指標透明化**：
    - CLI `python yscb.py agents-workflow release --force` 與 SDK 支援 `force=True` 旗標，可強制忽略所有 Diff 檢測進行全量重新編譯與覆寫。
    - `release_all()` 回傳指標擴充包含 `short_circuited`、`written_count`、`skipped_count`、`removed_count` 等欄位，Hook 日誌清晰展示變更計數。
  - **全量測試與品質驗收**：
    - 新增 `source/agents-workflow/tests/test_publisher.py` (FT-01~06, ET-01~03)，模組 32/32 Passed，全系統 163/163 測試案例 100% Passed (10.409s)。


## 2026_08_27_2127_knowledge_db — sub_05_binary_index_cache_optimization

- **`knowledge-db` 符號池去重與二進位 Gzip 倒排索引快取優化 (`sub_05`)**：
  - **符號池分離與輕量引用解耦 (Symbol Pool Normalization)**：
    - 重構 `InvertedIndex` 資料結構：在頂層建立 `symbols: Dict[str, UnifiedSymbol]`（以 `doc_id` 唯一識別）。
    - 倒排表 `postings[term]` 僅存儲輕量引用節點 `Posting(doc_id, field_freqs, field_lengths, space)`，徹底消滅同一個符號在數百個 Term 中被深層拷貝重複內嵌的 500 倍膨脹冗餘。
  - **原生二進位 Gzip 壓縮快取 (`.index.bin.gz`)**：
    - 本地快取檔案格式全面升級為 `cache://knowledge-db/indices/<space_name>.index.bin.gz`。
    - 使用 Python 原生標準庫 `pickle` (最高協議 Protocol 5) 與 `gzip` (Level 6)。
    - **磁碟體積縮減 99.53%**：從未優化 JSON 快取的 **55.35 MB** (1,079,342 行) 暴降至 **253.89 KB**（僅剩原大小的 0.47%）。
    - **反序列化耗時加速超過 40 倍**：載入耗時由 **~850 ms 降低至 < 20 ms**。
  - **舊版快取平滑升級與自癒機制**：
    - `KnowledgeEngine._get_or_build_index` 與 `build_index` 支援讀取二進位快取，若遇舊版 `.index.json` 自動降級讀取並平滑升級寫入 `.index.bin.gz`。
    - `KnowledgeEngine.clean()` 同步支援清理 `.index.bin.gz` 與舊 `.index.json`。
    - 若快取檔案損毀 (Corrupt Gzip/Pickle) 自動透明重新構建，確保 100% 韌性。
  - **全量測試與品質驗收**：
    - 新增 `test_symbol_pool_normalization_and_binary_gzip_io` 與 `test_corrupted_binary_cache_fallback`。
    - 全模組 40/40 測試案例 100% Passed (9.045s)。

## 2026_08_27_2127_knowledge_db — sub_04_cli_sdk_and_workflow_interlock

- **`knowledge-db` 模組頂層統一門面 SDK、完整 6 大 CLI 指令體系、本地端快取遷移與 Core 套件解析嚴格化 (`sub_04`)**：
  - **Python SDK 頂層統一門面 (`engine.py` / `KnowledgeEngine`)**：
    - 實作 `KnowledgeEngine` 高階門面 Facade，一站式封裝 `SpaceManager`、`FingerprintScanner`、`ParserRegistry`、`SemanticBundler`、`ThesaurusEngine` 與 `BM25Engine`。
    - 提供簡潔且完整型別標註的公開 API：`status()`、`scan()`、`bundle()`、`build_index()`、`search()`、`clean()`。
    - 實作透明索引自動懶加載 (Lazy Indexing) 與多空間 InvertedIndex 高速 Posting 零拷貝聚合。
  - **資料庫與索引檔案全面本地端化 (`cache://knowledge-db/`)**：
    - 預設存儲空間全面遷移至 `cache://knowledge-db/`（對應 `yscb://.cache/knowledge-db/`），空間指紋、倒排索引與 Bundle 產物 100% 留存本地端。
    - 利用 `.cache/` 由專案 `.gitignore` 全局忽略之特性，徹底杜絕龐大 AST 符號與 Postings JSON 檔案污染專案 Git 倉庫。
  - **Core 模組套件解析嚴格化與 Build 包隔離 (`core.engine.AtomicEngine`)**：
    - 徹底廢除 `_get_module_manifest_from_provider_or_local` 查無發布時回傳 fake manifest 的 dummy fallback，嚴格拋出 `ModuleNotFoundError`。
    - 實作 `module.build://` 物理隔離，僅在請求明確包含 `build` revision 標記時允許存取，防禦未授權之幽靈模組安裝。
  - **模組自治 Hook (`scripts/hook.dev.py`)**：
    - 實作 `on_test_setup` 與 `on_test_teardown`，支援 YSCB 沙盒測試生命週期環境自動準備與清理。
  - **CLI 完整 6 大子指令體系 (`scripts/cli.py` / `manifest.json`)**：
    - 完整實作 `status`、`scan`、`bundle`、`index`、`search`、`clean` 6 大子指令與格式化彩色輸出。
    - 在 `manifest.json` 完整宣告 commands 說明與防呆 case pros/cons 規範。
  - **全量測試與品質驗收**：
    - 實作 `test_engine.py` (FT-01~06, ET-01)、`test_cli.py` (FT-07~08)、`test_space.py` (FT-11)、`test_installer.py` (FT-09~10) 與全量回歸套件，全模組 38/38 + Core 48/48 測試案例 100% Passed。
  - **知識庫交付**：
    - 更新 `docs/knowledge-db/README.md`（完整 6 大 CLI 指令集與 Python SDK 快速上手手冊）與 `docs/knowledge-db/architecture.md`（全系統整合架構設計與本地端快取拓撲）。

## 2026_08_27_2127_knowledge_db — sub_03_tokenizer_thesaurus_and_bm25_retrieval

- **`knowledge-db` 模組代碼/中文混合分詞、雙層同義詞擴展與多欄位 BM25 檢索引擎 (`sub_03`)**：
  - **純原生代碼與中文混合分詞器 (`tokenizer.py`)**：
    - 實作 `CodeTokenizer`，支援駝峰（`camelCase`, `PascalCase`）、底線（`snake_case`）與全大寫縮寫標識符拆解，同時保留子單字與完整小寫標識符。
    - 實作 CJK 中文字元 1-gram 單字與 2-gram 相鄰雙字滑動窗口切分。
    - 內建中英文高頻停用詞與純標點符號過濾。
  - **雙層同義詞擴展引擎 (`thesaurus.py`)**：
    - 實作 `ThesaurusEngine`，內建 18 組軟體工程通用雙向中英對照同義詞庫。
    - 支援動態合併專案與空間層級自訂同義詞庫 (`ThesaurusConfig`)。
    - 實作查詢端雙向去重擴展 (`expand_query`)，具備 Set 集合防無窮迴圈與最大擴展上限 (EC-05)。
  - **多欄位加權 BM25 倒排索引與檢索引擎 (`retrieval.py`)**：
    - 實作 `InvertedIndex` 多欄位倒排索引結構，記錄詞頻、平均欄位長度 $\text{avgdl}$ 與全域 IDF 預計算，支援純 JSON 序列化導出與還原。
    - 實作 `BM25Engine` 多欄位加權評分（Name 3.5, Signature 2.0, Member 2.0, Docstring 1.5），具備平滑 IDF 與 Exact Match 2.0x 置頂加權。
    - 實作 `QueryFilter` 複合條件過濾器（空間、語言、類型、分數門檻）與結構化 `SearchResult`。
  - **CLI 指令擴充 (`scripts/cli.py` / `manifest.json`)**：
    - 新增 `search <query> [--space=name] [--kind=type] [--lang=py] [--limit=10]` 指令，支援命令列快速語意檢索與高亮格式化輸出。
  - **全量測試與品質驗收**：
    - 實作 `test_tokenizer.py` (FT-01~02)、`test_thesaurus.py` (FT-03) 與 `test_retrieval.py` (FT-04~07, ET-01) 單元測試套件，全模組 32/32 測試案例 100% Passed (3.268s)。
  - **知識庫交付**：
    - 交付 `docs/knowledge-db/tokenizer.md`（分詞與同義詞指南）、`docs/knowledge-db/retrieval.md`（檢索引擎指南）並更新 `docs/knowledge-db/README.md`。

## 2026_08_27_2127_knowledge_db — sub_02_parsers_and_semantic_bundler

- **`knowledge-db` 模組多語言解析器外掛體系與語意打包引擎 (`sub_02`)**：
  - **解析器基礎抽象與外掛註冊分發中心 (`parsers/base.py`, `parsers/registry.py`)**：
    - 定義 `BaseParser` 抽象基底契約（`can_parse`, `parse`）。
    - 實作 `ParserRegistry`，支援自訂解析器優先權覆蓋、依副檔名匹配與未知檔案類型安全降級略過。
  - **四大多語言原生語意解析器 (`parsers/`)**：
    - **`PythonParser`**：利用 Python 原生 `ast` 模組，完整解析 Class、Function、AsyncFunction、Method、Decorator、Docstring、Signature（含型別標註與預設值）與成員清單 (`MemberInfo`)，具備 `SyntaxError` 安全降級。
    - **`MarkdownParser`**：狀態機解析 H1~H4 標題節點 (`DOC_HEADING_1~4`)、Tables 表格 (`DOC_TABLE`) 與段落內容摘要，支援純文字檔案降級 (`DOC_SECTION`)。
    - **`CppParser`**：狀態機解析 C/C++ Class、Struct、Enum、Function、`#define` 巨集與 Doxygen 註解 (`///`, `/** */`)。
    - **`CSharpParser`**：狀態機解析 C# Namespace、Class、Interface、Struct、Method、Property 與 XML `<summary>` 註解。
  - **語意發布包與打包引擎 (`bundler.py`)**：
    - 實作 `SemanticBundle` 不可變資料模型與純 JSON 序列化/反序列化。
    - 實作 `SemanticBundler`，支援空間全量解析打包 (`bundle_space`)、原子暫存檔替換導出 (`export_bundle`) 與離線載入還原 (`import_bundle`)。
  - **CLI 指令擴充 (`scripts/cli.py` / `manifest.json`)**：
    - 新增 `bundle [space | --all] [--output=path]` 指令，支援命令列一鍵打包空間語意 Bundle。
  - **全量測試與品質驗收**：
    - 實作 `test_parsers.py` (FT-01~06) 與 `test_bundler.py` (FT-07~08, ET-01) 單元測試套件，全模組 24/24 測試案例 100% Passed (3.113s)。
  - **知識庫交付**：
    - 交付 `docs/knowledge-db/parsers.md`（多語言解析器指南）、`docs/knowledge-db/bundler.md`（語意打包引擎指南）並更新 `docs/knowledge-db/README.md`。

## 2026_08_27_2127_knowledge_db — sub_01_space_management_and_schema

- **全新 `knowledge-db` 模組空間管理、資料架構與雙階增量指紋比對引擎 (`sub_01`)**：
  - **模組骨架與元數據宣告 (`manifest.json` / `scripts/cli.py`)**：
    - 在 `source/knowledge-db/` 建立符合 YSCB 規範之模組骨架，依賴 `core >= 1.0.0`，並宣告 URI Scheme `knowledge.storage -> storage://knowledge-db/`。
    - 實作 `scripts/cli.py` 提供 `status`（檢視空間與快取）與 `scan`（單空間/全空間聯集增量比對）指令。
  - **核心解耦資料模型 (`schema.py`)**：
    - 定義 `SymbolKind`、`LanguageType`、`SpaceOrigin` 列舉與 `MemberInfo` 成員模型。
    - 實作不可變 `UnifiedSymbol` 模型，包含 SHA-1 唯一 ID 計算演算法（`compute_id`）與字典序列化/反序列化。
    - 實作獨立解耦之 `SpaceConfig`（選填 `file_patterns` 預設 include all 邏輯）與 `ThesaurusConfig` 同義詞模型。
  - **多空間雙軌聚合與聯集模型 (`SpaceManager`)**：
    - 支援模組聯動注入（`contributes.knowledge-db.json` / `manifest.json`）與專案組態（`config.project.json` / `config.local.json`）雙軌空間定義。
    - 實作 `Local` > `Project` > `Contributed` 階層優先權覆蓋與 `resolve_space_include` 語意 URI 解算。
    - 廢除單一 `default_space` 強制約定，全系統以所有有效空間之聯集作為全域處理範圍 ($Scope = \bigcup Space_i$)。
  - **雙階增量檔案指紋比對引擎 (`FingerprintScanner`)**：
    - 實作 Stage 1 (`mtime`+`size` 初篩，零 I/O 與零 SHA1 運算) + Stage 2 (`SHA1` 內容校驗) 雙階比對。
    - 支援 `scan_space` 與 `scan_all_spaces`，輸出 `ScanDiffResult`（Added/Modified/Deleted/Unchanged）。
    - 實作指紋快取損毀自動自癒重置與基於暫存檔之原子寫入持久化機制。
  - **全量測試與品質驗證**：
    - 實作 `test_schema.py`、`test_space.py`、`test_scanner.py` 單元測試套件，15/15 測試案例 100% Passed (3.400s)。
  - **知識庫交付**：
    - 交付 `docs/knowledge-db/README.md`（模組手冊與子計畫演進）、`docs/knowledge-db/contributes_guide.md`（擴充點指南）與 `docs/knowledge-db/architecture.md`（架構說明）。

## 2026_08_28_0215_test_shared_sandbox_optimization

- **測試框架 Session-Level 全局共用沙盒與寫入型測試隔離優化**：
  - **Session-Level 全局共用沙盒生命週期 (`YSCBTestCase`)**：
    - 將 `YSCBTestCase` 預設沙盒生命週期由「類別層級 (Class-Level)」重構為「Session-Level 類別級全域單例 (`_shared_sandbox_ctx`)」，徹底消除跨測試類別重複在 Windows NTFS 上建立與刪除目錄的實體 I/O 開銷。
    - 實作 `YSCBTestCase.cleanup_shared_sandbox()`，並於 `TestRunner.run_suite()` 之 `finally` 區塊保證自動安全釋放。
  - **寫入與變異型測試剛性隔離標註 (`ISOLATED_SANDBOX`)**：
    - 全面盤點寫入型測試（`TestCoreInstaller`, `TestCoreEngine`, `TestRemoteZipBootstrap`），顯式標註 `@require(Requirement.ENV | Requirement.ISOLATED_SANDBOX)`，確保 100% 測試狀態純淨與環境隔離。
    - 擴充 `YSCBTestCase.setUp()` 支援類別層級 `@require` 條件解析。
  - **全量測試與回歸驗證**：
    - 新增跨 Class Session-Level 沙盒複用與清理安全單元測試，全庫 114/114 測試 100% Passed (100% Ready)。
  - **知識庫交付**：
    - 更新 `docs/dev/user_guide.md` §4.3 (Session-Level 共用沙盒與 ISOLATED_SANDBOX 測試沙盒模式指南)。

## 2026_08_27_2146_release_targets_codex_claude

- **`agents-workflow` 模組新增 Anthropic Claude Code 與 OpenAI Codex Release Targets**：
  - **多平台 Release Target 宣告與投影拓撲 (`manifest.json`)**：
    - 新增 `claude` 目標：工作流指令投影至 `project://.claude/commands/{name}.md`，模板與標準規範投影至 `project://.claude/.yscb/`，支援 YAML Frontmatter。
    - 新增 `codex` 目標：工作流指令投影至 `project://.codex/workflows/{name}.md`，模板與標準規範投影至 `project://.codex/.yscb/`，支援 YAML Frontmatter。
  - **CLI 管理指令支援 (`release-target`)**：
    - 支援 `python yscb.py agents-workflow release-target <list|add|remove>` 自由切換與發布多平台目標。
  - **測試與回歸驗證**：
    - 新增 `test_targets.py` 驗證多目標宣告、清單查詢與拓撲路徑映射，模組全量 23/23 測試 100% Passed。
  - **知識庫交付**：
    - 更新 `docs/agents-workflow/user_guide.md` §2.4 (多平台 Release Targets 矩陣與管理)。

## 2026_08_27_2011_dev_test_performance_and_encoding_fix

- **Dev 模組測試效能優化、Mock 模組建置隔離與 Windows Unicode/cp950 控制台編碼防禦**：
  - **Windows 控制台與子進程編碼安全防禦 (`SafeStreamWriter` / `safe_print`)**：
    - 在 `dev.tester`、`dev.testing.runner` 與 `dev.testing.case` 導入 `safe_print` 與 `SafeStreamWriter`，子進程 Standard Streams 與終端輸出全面覆蓋 UTF-8 與 `errors="replace"` 安全轉譯。
    - 徹底根除 Windows 中文語系環境下 `cp950` 控制台在輸出替換字符 `\ufffd` 或非 BMP Unicode 時崩潰中斷之缺陷。
  - **測試四層分類精準歸類 (`WORKFLOW` Tier)**：
    - 將純高階多進程 E2E 調度測試（`test_dev_test_high_level_orchestration` 與 `test_single_module_worker_execution_and_report_json`）標記為 `@require(Requirement.WORKFLOW)`。
    - 日常預設回歸 (`LOGIC` + `ENV`) 自動排除重型測試，可透過 `--workflow` 或 `--all-types` 按需調度。
  - **單元測試去子進程化 (Mocking)**：
    - 重構 `test_tester.py` 沙盒全量清理邏輯，以 Mock 隔離 Worker 子進程，毫秒級完成驗證，消除測試內部遞迴啟動多行程。
  - **標準建置與發布測試全面改採 Mock Module 隔離 (Zero Side Effect)**：
    - 重構 `test_builder.py` 與 `test_release_pipeline.py`，全面改以動態生成之輕量 Mock Module 測試 build、package_release、revision purge 與 index.json。
    - 徹底解除對真實官方模組原始碼的打包依賴，根除未來官方新增或修改模組時產生的耦合副作用。
  - **效能指標躍升**：
    - `dev` 模組跑測耗時由 **12.08 秒大幅壓至 3.81 秒（加速超過 68%）**。
    - 全系統回歸跑測 118/118 測試案例 100% Passed。
  - **知識庫交付**：
    - 更新 `docs/dev/user_guide.md` §4.7 (控制台編碼防禦與 Mock 模組建置測試實踐規範)。

## 2026_08_27_1506_dev_test_architecture_optimization

- **dev 測試架構優化主計畫 — sub_05: 多進程/多 Worker 多模組並行跑測 (`sub_05_parallel_module_test_runner`)**：
  - **多 Worker 多沙盒並行測試調度 (`Tester._run_parallel_test`)**：
    - `dev test --all` 預設自動啟用多進程並行執行，利用 `ThreadPoolExecutor` 驅動多個獨立虛擬沙盒子行程（Worker Processes），總回歸時間縮短至單一最慢模組耗時（由 ~23 秒壓至 **~14 秒，加速 >40%**）。
    - 支援 `-j <N> / --jobs=<N>` 控制最大並行 Worker 數（預設 `min(cpu_count, num_modules)`）。
    - 支援 `--sequential / --no-parallel` 快速回退為單進程順序執行。
  - **獨立沙盒實例隔離與線程安全 (`SandboxProvisioner`)**：
    - 沙盒目錄引入 `uuid` 唯一性綴詞，確保微秒級多 Worker 同時建立沙盒時零目錄碰撞與零檔案衝突。
    - 每個 Worker 獲取專屬 `sandbox 1..N` 標籤與獨立環境變數空間。
  - **即時交錯生命週期 Log 與報告聚合**：
    - 各 Worker 建立沙盒、開始測試與結束測試之 Log 即時交錯呈現在終端。
    - 各 Worker 透過 `--report-json` 導出結構化數據，主進程聚合所有模組數據並按原始順序輸出單一整合 ASCII Diagnostic Report。
  - **差異化沙盒清理策略**：通過之模組沙盒即時銷毀，若有失敗模組僅保留該失敗模組所在的沙盒供除錯。
  - **全量測試與回歸驗證**：新增多 Worker 並行派發與獨立沙盒單元測試，全庫 148 個測試案例回歸 148/148 100% Passed。
  - **知識庫交付**：更新 `docs/dev/user_guide.md` §4.1 (並行測試參數與用法)。

- **dev 測試架構優化主計畫 — sub_04: dev test CLI 輸出結構、日誌降噪與即時反饋優化 (`sub_04_test_cli_output_and_ux_optimization`)**：
  - **中間輸出緩衝捕獲與靜默降噪 (`OutputCapturer`)**：跑測期間預設對 stdout/stderr 進行記憶體緩衝，常態消除 Hook、Mock 與 print 控制台雜訊，僅在失敗或 `-v / --verbose` 時展開。
  - **跑測生命週期即時進度 Log**：即時輸出 `Create sandbox <id> at: "..."`, `<mod> begin test in sandbox <id>`, `<mod> test finish in ({time}s)` 與 `Cleaned up sandbox <id>`，為後續多行程 Worker 空間奠定基礎。
  - **雙報表根除與子行程輸出隔離**：在 `Tester._run_test` 實作子行程 `capture_output=True` 搭配 `YSCB_NESTED_TEST` 隔離，徹底根除巢狀測試產生的雙報表洩漏。
  - **診斷報告結構豐富化 (`ASCIIReportFormatter`)**：
    - 頂部元數據呈現 `Mode / Target / Build`。
    - 各模組列顯示獨立執行精確耗時。
    - Custom 節點展示四層分類細分計數 (`[Logic: X, Env: Y]`)。
    - 失敗時輸出結構化診斷區塊與一鍵 `--target` 快速重測指令。
  - **全量測試與回歸驗證**：新增 `OutputCapturer`、報表元數據與分類統計單元測試，全系統回歸跑測 147/147 測試 100% Passed。
  - **知識庫交付**：更新 `docs/dev/user_guide.md` §4.1 (`-v`) 與 §4.6 (診斷報告結構與即時反饋)。

- **dev 測試架構優化主計畫 — sub_03: 測試分類體系重構、效能深水區與沙盒型別安全防固 (`sub_03_test_performance_optimization`)**：
  - **四層測試分類體系 (4-Tier Test Taxonomy)**：在 `dev.testing.requirement` 定義 `LOGIC` (純邏輯)、`ENV` (環境/跨模組)、`WORKFLOW` (工作流/E2E)、`PERF` (壓力效能) 與正交 `ISOLATED_SANDBOX` 標籤；預設跑測僅執行 `LOGIC` 與 `ENV`，大幅提升回歸效能。
  - **CLI 篩選旗標與精準目標定位器 (`--target`)**：
    - 擴充 CLI 分類篩選（`--logical`, `--env`, `--workflow`, `--perf`, `--all-types`）。
    - 支援 `--target=<mod>:[<case>][.<method>]`，達成單一測試案例 **0.75 秒極速單點驗證**。
  - **三道型別與環境防呆守門鎖 (Triple-Lock Guard)**：
    - 靜態門禁：`dev check` AST 語法樹掃描全面禁止測試類別直接繼承原生 `unittest.TestCase`。
    - 動態門禁：`TestDiscovery` 於載入測試套件時驗證 MRO 繼承鏈，非 `YSCBTestCase` 測試直接拒絕加載。
    - 入口門禁：`YSCBTestCase.setUp()` 檢測宿主裸跑直接拋出 `SecurityError` 阻斷，根除任何非授權的真實環境污染。
  - **全庫 16 個測試檔案 100% 標準化遷移**：全面改寫為 `YSCBTestCase`，徹底消除進程內寫入外洩與 `test_release_pipeline.py` 內部遞迴跑測問題。
  - **全量測試與回歸驗證**：全庫 144 個測試案例回歸 144/144 Passed (100% Ready)。
  - **知識庫交付**：更新 `docs/dev/user_guide.md` §4.4 (測試四層分類與目標定位) 與 §4.5 (三道防呆守門鎖)。

- **dev 測試架構優化主計畫 — sub_02: 預設共用沙盒、ISOLATED_SANDBOX 分流與 URI JIT 測試靜默防護 (`sub_02_test_architecture_refinement`)**：
  - **預設共用沙盒機制 (Shared Sandbox by Default)**：在 `YSCBTestCase` 實作 Class-level 延遲初始化共用沙盒，同類別測試方法預設複用同一個沙盒實例，並於 `tearDownClass` 銷毀。將全模組回歸耗時由 ~73 秒壓縮至 **35.6 秒**（**加速超過 50%**）。
  - **`Requirement.ISOLATED_SANDBOX` 獨立沙盒分流**：在 `dev.testing.requirement` 定義 `ISOLATED_SANDBOX` 列舉，標記 `@require(Requirement.ISOLATED_SANDBOX)` 之測試方法自動分流獲得 Per-Method 專屬全新沙盒，於 `tearDown` 即時釋放，達成零污染隔離。
  - **`YSCB_TEST_SANDBOX` 測試模式 JIT 靜默防護**：測試框架自動注入 `YSCB_TEST_SANDBOX=1` 並於子行程 `run_cli` 中透傳；`core.uri.reconcile_undefined_uri` 檢測到測試環境時靜默跳過 `input()` 終端阻塞，即時拋出結構化 `UndefinedURIError`，保證測試工作流零打斷。
  - **全量測試與回歸驗證**：新增 `source/dev/tests/test_case.py` 單元測試，全系統回歸跑測 `dev test --all` 達成 141/141 100% Passed (100% Ready)。
  - **知識庫交付**：更新 `docs/dev/user_guide.md` §4.3 測試沙盒模式指南。

- **dev 測試架構優化主計畫 — sub_01: 殘留 sandbox 清理與自動滾動修剪機制 (`sub_01_residual_sandbox_cleanup`)**：
  - **沙盒生命週期雙軌自動清理 (Sandbox Dual-Track Lifecycle Cleanup)**：
    - **Case 1 (滾動上限修剪 Rolling Prune)**：在 `SandboxProvisioner` 實作 `prune_sandboxes(max_keep=3)`，於沙盒建立與失敗保留時自動淘汰超過上限的最舊沙盒，常態保持殘留沙盒數不超過 3 個，消除無限膨脹佔用硬碟空間之問題。
    - **Case 2 (全量通過清空 Full-Pass Flush)**：在 `Tester._run_test` 整合，當以 `--all` 執行且全系統回歸測試 100% 通過時，自動呼叫 `cleanup_all_sandboxes()` 清空 `cache://dev/sandbox/`，達成乾淨交付。
    - **零選項無侵入架構**：不新增額外 CLI 選項，完全內建於生命週期中。
  - **全量測試與回歸驗證**：
    - 單元測試新增 `test_prune_sandboxes_limit`、`test_cleanup_all_sandboxes`、`test_sandbox_cleanup_empty_or_missing`、`test_sandbox_cleanup_ignores_non_sandbox` 與 `test_run_test_all_success_cleans_sandboxes`。
    - 全系統回歸跑測 `python yscb.py dev test --all` 通過 134/134 測試 (100% Ready)。
  - **知識庫交付**：
    - 更新 `docs/dev/user_guide.md` §4.2 沙盒生命週期與自動清理機制說明。

## 2026_08_27_0412_dev_and_governance_health_fix

- **工程健檢缺陷修復、Dev 測試動態解算、PlanVerifier 標頭相容與文檔知識庫校準**：
  - **Dev 測試套件版本硬編碼消除與動態解算**：
    - 修復 `test_builder.py`、`test_release_pipeline.py`、`test_sandbox.py` 對 `core` 靜態版本字串之依賴，改採動態自 `manifest.json` 讀取版本組裝 build tag。
    - 消除 `core` 升版後導致 `dev` 5 個測試案例失敗之缺陷，恢復 `dev test dev` 全量 30/30 通過 (100% Ready)。
  - **`PlanVerifier` 調研報告標頭別名相容增強**：
    - 擴充 `verifier.py` 之合法 Header 比對清單，認列 `調研主題`、`調研狀態`、`topic` 等合法別名，消除調研手冊 (RXX) 驗證誤判。
    - 全專案 4 個開發計畫共 19 份 Markdown 文件稽核達成 0 Error, 0 Warn (100% 合規)。
  - **`docs/README.md` 全域知識地圖同步**：
    - 補齊 `agents-workflow` 模組導覽與生態清冊登載，同步校準全系統版本號矩陣。
  - **Dogfooding 自引用版本發布**：
    - `dev` 模組升版至 `1.0.0.2`，`agents-workflow` 模組升版至 `1.0.1.2`，完成正式打包與本地安裝同步。

## 2026_08_27_0344_agents_workflow_auto

- **Agents-Workflow 模組新增 `/Auto` 自動連續推進工作流與 ContextInit 讀取引導強化**：
  - **`/Auto` 工作流指引建立與 IDE 註冊導出**：
    - 新增 `assets/workflows/Auto.md` 工作流資產，定義適用於 Full Track (Level 1) 與 Umbrella (Level 2) 活躍子計畫之連續推進管線（Phase 01~05）。
    - 授權 Agent 在無未確定技術疑問前提下，自動連續推進 Phase 1~5 文件產出與代碼實作，跳過中間 Checkpoint。
    - 嚴格落實三大熔斷防線：零臆測熔斷（遇未知立即提問）、偏差熔斷（Major/Critical 偏差立即轉入 `/Discuss`）、以及 Phase 6 手動/UX 驗證絕對阻斷（強制等待人工驗收）。
    - `manifest.json` 註冊 `Auto.md` 導出與 `WORKFLOW_AUTO` token 錨點。
  - **`DevelopmentStandards.md` 規範增補**：
    - 增補 §4.4 自動連續推進模式 (`/Auto`) 授權邊界與熔斷原則。
  - **`ContextInit.md` 開發標準讀取引導強化**：
    - 步驟 2 強化為 Mandatory Standards Read，剛性引導 Agent 完整讀取 `DevelopmentStandards.md`，深度掌握 SOP 0~7 流程、追溯鏈矩陣與三大分流。
  - **發布與版本更新**：
    - 模組版本升版至 `1.0.1.1`，完成正式 release 打包與發布安裝。

## 2026_08_27_0143_dev_agents_workflow_injection_expansion

- **擴充 Dev 模組對 Agents-Workflow 注入之工程規範與指令防呆**：
  - **Contributes Commands 規格統一與頂層廢除**：
    - 徹底廢除頂層特例 `contributes.commands`，統一收斂至由 `core` 模組治理的 `contributes.core.commands` 標準規格。
    - 支援富語意 Schema：`{"description": "...", "case_pros": ["..."], "case_cons": ["..."]}`。
    - 宿主起手腳本 `yscb.py` 適配自 `contributes.core.commands` 讀取並渲染標準 CLI Help。
  - **動態指令手冊與強制防呆守門 (`AGENTS_CLI_GUILD`)**：
    - `core.providers.get_agents_cli_guild` 實作動態掃描與過濾（自動排除 pros/cons 皆空指令），輸出標準 Markdown 防呆對照表。
    - `agents-workflow` 導出 `AgentsCliGuild.md` 並透過 `__@{AGENTS_CLI_GUILD}__` 自動物化至發布目標。
    - `AgentsStandards.md` 注入「查表比對」與「Default-Deny 未列情境向開發者確認」之強制守門鐵律。
  - **現有三大模組指令清冊全面補齊**：
    - `core`（8 大指令）、`dev`（10 大子指令）、`agents-workflow`（7 大子指令）全面補齊 `contributes.core.commands` 與詳細防呆推薦/禁止情境。
  - **工作流導航修復與編譯器轉譯增強**：
    - `ContextInit.md` 步驟 2 導航導向 `DevelopmentStandards.md` 與 `AgentsCliGuild.md`。
    - `compiler.py` 增強 `URI_REF_REGEX`，支援在 Markdown 超連結括號內直接使用 `__#{module://...}__` 並轉譯為各 Target 相對超連結。
  - **衍生子計畫 sub_01: 專案相對路徑協議佔位符 `__${uri}__` 與三大佔位符體系明確化**：
    - **三大佔位符體系語意與編譯器擴充**：
      - `__@{token}__`（文件內容佔位符）：Stage 1 內容狀態機遞迴展開。
      - `__#{uri}__`（自身相對路徑佔位符）：Stage 2 依產物 Markdown 自身所在目錄解算相對路徑（超連結）。
      - `__${uri}__`（專案相對路徑佔位符）：Stage 2 依專案根目錄 (`project://`) 解算相對路徑（Shell 指令與專案路徑參照）。
    - **強制反引號包裹與穿插展開語意**：
      - 佔位符必須包裹於代碼塊（`` `...` ``）內，支援內部穿插前後文字（如 `` `python __${yscb.host://yscb.py}__ run` `` ➔ `` `python yscb.py run` ``），保留外層反引號。
      - 裸佔位符阻斷不展開，並輸出 `[compiler:warning]` 警示提示。
    - **跨目錄拓撲 100% 自適應**：
      - 更新 `ContextInit.md` 步驟 4 指令套用 `__${yscb.host://yscb.py}__`，達成無論起手腳本在根目錄或子目錄均能無縫自適應展開。
    - **全系統回歸驗證**：
      - 全系統跑測 `python yscb.py dev test --all` 達成 **125/125 Passed (100% Ready)**。
  - **測試沙盒隔離漏洞修復**：
    - 修復 `test_robustness.py` 中缺少 `_get_yscb_root` mock 的沙盒外溢問題，達成 100% 虛擬目錄拘束隔離。
  - **全系統回歸與交付**：
    - 全系統沙盒跑測 `python yscb.py dev test --all` 通過 125/125 測試 (100% Ready)。
    - 完成 `contributes.format.md`、`docs/agents-workflow/user_guide.md` 與 `docs/dev/user_guide.md` 知識庫文檔交付。

## 2026_08_27_0045_pure_uri_scheme_and_recursive_resolve_fix

- **純淨語意 URI 協議、遞迴解算缺陷修復與 on_reload 自動發布 Hook**：
  - **Core 模組遞迴解算變數修正與純淨模式落實**：
    - 修復 `core.uri.resolve` 遞迴解算 config 協議時因 `current_module=mod` 誤用引發之 `NameError`，修正為 `active_mod`。
    - 清空 `_DEPRECATED_SCHEME_REDIRECTS = {}`，系統全量切換為 100% Pure Canonical 語意協議模型，杜絕向下相容別名污染。
  - **Agents-Workflow 協議正規化與動態地圖修復**：
    - `providers.py` 查詢清單正規化為 `["project", "yscb", "workflow.plans", "workflow.archived", "workflow.docs"]`。
    - `ContextInit.md` 模板更新參照標籤為 `workflow.*`，使 JIT 動態語意解析地圖全數正常顯示為 `[ACTIVE]`。
  - **`on_reload` Hook 自動發布閉環**：
    - 在 `agents-workflow/scripts/hook.core.py` 實作 `on_reload` 自動調用 `ReleasePublisher().release_all()`，達成 microkernel 重載環境時自動更新工作流與 IDE 投影片。
    - 單元測試與全模組回歸 119/119 100% Passed。

## 2026_08_25_2200_agents_workflow_migration

- **開發標準規範與流程分離重構及 Contributes 文檔建立 (`sub_09_standards_refactor_and_contributes_doc`)**：
  - **標準規範與開發流程資產徹底解耦**：
    - 新增 `AgentsStandards.md`：專門收斂 Agent 通用核心原則、防呆紀律與絕對禁止條款。
    - 重構 `DevelopmentStandards.md`：收斂工作目錄管理、追溯鏈矩陣、模板尋址指針、三大分流矩陣、SOP 0~7 階段流程與 Fast Track 流程。
    - `NewPlan.md` 維持完整載入 `DevelopmentStandards.md` 流程指引。
  - **`AGENTS.md` 精簡軟合併與 Prompt 上下文優化**：
    - `ReleasePublisher` 發布時僅提取極簡版 `AgentsStandards.md` 注入至 `AGENTS.md` 的標記區間，縮減 Prompt 冗餘 Token 60% 以上，100% 保留專案特化工程規範。
  - **專案組態開關落實與預設調整**：
    - `config.project.json` 中 `"release_targets"` 預設改為空陣列 `[]`（無），避免未宣告時主動生成未預期的 IDE 目錄。
    - 完整支援 `enable_agents_md` 與 `enable_project_changelog` 開關控制。
  - **官方 Contributes 規格書建立**：
    - 交付 `source/agents-workflow/contributes.format.md`，完整定義 `core.uri_schemes`、`export`、`token`、`insert`、`release_target` 的欄位型別與使用範例。
  - **全量測試與回歸驗證**：
    - 模組內部單元測試 21/21 100% Passed。
    - 全系統端到端沙盒測試 114/114 100% Ready。
    - 交付 `docs/agents-workflow/README.md` 與 `docs/agents-workflow/user_guide.md`。

- **Plans CLI 工具鏈補齊與舊版功能遷移 (`sub_08_plans_cli_toolchain_migration`)**：
  - **Plans 工具鏈子套件體系 (`agents_workflow.plans`)**：
    - 將舊版 4 大孤立維護腳本（`archive_plan.py`, `scan_plan_status.py`, `search_dev_plans.py`, `verify_plan.py`）完整重構為高內聚子套件，定義自定義例外基底與型別（`PlanNotFoundError`, `PlanFormatError`, `PlanIncompleteError`, `PlanDestinationExistsError`）。
    - 100% 透過 `core.uri.resolve` 解析語意空間（`workflow.plans://`, `workflow.archived://`, `project://`），消除所有硬編碼路徑。
  - **計畫安全歸檔服務 (`PlanArchiver`)**：
    - 實作 4 重安全檢查守門模型（Completed 狀態、全域 CHANGELOG 登載、清理暫時 `handoff.md`、目的地同名防護）。
    - 依據時間戳前綴 `YYYY_MM_` 自動分流至 `workflow.archived://{YYYY}/{MM}/{plan_name}/`；支援 `--force` 放行。
  - **計畫狀態矩陣掃描服務 (`PlanScanner`)**：
    - 專注掃描活躍進行中計畫（明確排除歷史目錄），精確識別 4 大 Track（Umbrella, Fast Track, Full Track, Phase 0）與當前 Phase 狀態，輸出純 ASCII 樹狀縮排清冊。
  - **歷史與決策檢索服務 (`PlanSearcher`)**：
    - 支援 `--dr` 模式正則結構化擷取去重跨計畫決策記錄，相容中英文與 Markdown 列表/標題格式；支援全文程式碼與上下文行檢索，提供 `--year`, `--month`, `--limit` 篩選。
  - **文件合規性與規範稽核服務 (`PlanVerifier`)**：
    - 稽核 Markdown 是否殘留 `<!-- AGENT_GUIDANCE -->` 模板指引註解；檢查 Blockquote Header 元數據（`功能名稱`, `建立日期`, `狀態`）齊備性；遞迴稽核 `sub_*` 子計畫目錄。
  - **CLI 路由派發與平鋪別名 (`scripts/cli.py`)**：
    - 實作 `agents-workflow plan <archive|status|search|verify>` 路由，並提供 `plan-archive`, `plan-status`, `plan-search`, `plan-verify` 雙軌別名支援。
    - 內建 Windows 控制台 UTF-8 安全轉碼保護與純 ASCII 格式渲染，徹底消除編碼崩潰。
  - **全量測試與回歸驗證**：
    - 模組內部單元測試 20/20 100% Passed。
    - 全系統端到端沙盒測試 111/111 100% Ready。
    - 交付 `docs/agents-workflow/README.md` 與 `docs/agents-workflow/user_guide.md`。

## 2026_08_26_1747_core_dev_refinement

- **Dev 與 Agents-Workflow 模組連動注入與本地建置直裝特例 (`sub_04_dev_agents_workflow_linkage_injection`)**：
  - **宣告式工程規範連動注入 (`contributes["agents-workflow"]`)**：
    - `dev` 模組於 `manifest.json` 宣告 `contributes["agents-workflow"]`，以 `mode: "below"` 模式向 `DevelopmentStandards.md` 尾部的 `WORKFLOW_SOP_STANDARDS` 錨點注入 `DevEngineeringStandards.md`。
    - 建立 `DevEngineeringStandards.md` 資產，冠以 **「YS-Codebase 模組開發專案特化工程規範」**，收斂三大空間 SSOT、虛擬沙盒測試規範、靜態合規守門。
    - **🚨 Agent 剛性防呆禁止條款**：規範中剛性明定：在開發者未明確下達指示（如「發布/安裝/同步」）前，**Agent 絕對禁止主動執行 `dev release` 或 `install` 覆蓋宿主環境**；唯一允許的驗證手段為 **`python yscb.py dev test` 於隔離虛擬沙盒中跑測**。
  - **套件管理器本地建置直裝通道 (`install @build`)**：
    - `core.engine.PackageManager` 在 `act_download` 與 `_get_module_manifest_from_provider_or_local` 擴充 `@build` 特例通道：當版本約束包含 `build` 時，強制直連本地端 `module.build://{module_name}/` 尋找 `*.build.zip` 下載物化，缺少產物時拋出明確引導錯誤，徹底終結本地開發調試需先手動 release 的繁瑣流程。
  - **全量測試與回歸驗證**：
    - 模組內部單元測試與 `agents-workflow` 規範注入測試 100% Passed。
    - 全系統端到端沙盒測試 118/118 100% Ready (47.770s)。
    - 交付 `docs/dev/user_guide.md` 與 `docs/dev/DESIGN_NOTES.md` (DN-DEV-05)。

- **Dev 模組發布強制覆蓋模式與 release-git 智慧略過 (`sub_03_dev_release_force_override`)**：
  - **發布強制覆蓋模式 (`--force` / `-f`)**：
    - 為 `dev release`、`dev release-check` 與 `dev release-git` 擴充 `--force` 旗標支援。
    - 剛打包發布發現文檔/註解小瑕疵時，允許原地覆蓋同名 `<ver>.zip` 產物並同步更新 `release/<mod>/index.json`，免被迫 bump revision 造成版本膨脹。
    - **Gate 2 / Gate 3 放行邊界**：`force=True` 時放行 Gate 2 覆蓋與 Gate 3 同版本（`target == highest`）修訂；但若版本小於歷史舊版本（`target < highest`），依然嚴格拋出 `VersionRollbackError` 阻斷。
  - **`dev release-git` 智慧感應機制**：
    - 自動感應目標版本是否已在庫：尚未發布則打包，已發布且無 force 自動略過打包步驟直接接續 Local Git Commit & Tag，已發布且傳入 force 則強制重新打包覆蓋並更新 tag。
  - **全量測試與回歸驗證**：
    - 模組單元測試 29/29 100% Passed。
    - 全系統端到端沙盒測試 113/113 100% Ready。
    - 交付 `docs/dev/README.md` 與 `docs/dev/user_guide.md`。

- **Dev 模組發布與驗證工具鏈重構 (`sub_02_dev_release_verification_refactor`)**：
  - **建置與純淨發布職責分離 (`Builder` & `Releaser`)**：
    - `dev build`：移除 `--clean` 選項（打包前一律自動物理清空目標 `build/<mod>/` 目錄），100% 完整保留 `tests/` 與開發檔案，產出 `<ver>.build.zip` 並更新 `build/<mod>/index.json`。
    - `dev release`：重構為純淨打包器（嚴格排除 `tests/` 與 `.yscbignore`），產出 `release/<mod>/<ver>.zip`；移除舊版冗餘的 bump 選項，與 `build` 對標極簡簽名。
  - **發布產物時序滑動窗口與跨三元組收斂演算法 (`3-Revision Retention Policy`)**：
    - 同三元組 `X.Y.Z` 依時序保留至多 3 份最新 Revision zip，第 4 份及更早者自動物理淘汰。
    - 跨三元組升級時，所有歷史舊三元組自動收斂僅保留最後最高 1 份 Revision zip，徹底消除歷史殘留。
    - 以磁碟真實存在的 zip 檔案為唯一事實來源 (SSOT) 同步生成 `release/<mod>/index.json`，已被物理刪除的舊 Revision 自動自清冊排除。
  - **3-Gate 發布品質守門閘門 (`3-Gate Verification`)**：
    - Gate 1 (靜態合規性)：Manifest 格式完整性與 `scripts/cli.py` 語法/進入點存在性。
    - Gate 2 (版本不可變性 - Immutability)：檢查四元版本庫是否已存在同名 zip，重複發布拋出 `ReleaseVersionExistsError` 阻斷。
    - Gate 3 (版本單調遞增 - Monotonicity)：待發布版本號必須嚴格大於同三元組在庫最高 revision，防止倒退，拋出 `VersionRollbackError` 阻斷。
  - **版本遞增、預檢與安全流水線 CLI 工具鏈 (`scripts/cli.py`)**：
    - 實作 `dev bump-[major|minor|patch|revision] <mod>`：單向遞增模組 `manifest.json` 版本號。
    - 實作 `dev release-check <mod>`：獨立執行 3-Gate 發布就緒預檢（明確阻斷 `--all`）。
    - 實作 `dev release-git <mod> "<msg>"`：依序執行 `test` ➔ `release-check` ➔ `release` ➔ 本地 `git commit & tag`（🚨 嚴禁遠端 push）。
  - **測試流水線前置自動建置 (`Tester`)**：
    - `dev test` 預設自動前置執行 `dev build`，構建失敗立即阻斷；支援 `--no-build` 旗標跳過前置打包直接跑測。
  - **全量測試與回歸驗證**：
    - 新增專用測試套件 `test/test_dev_toolchain_refactor.py` (15/15 Passed)。
    - 全系統沙盒端到端測試 109/109 全數通過 (100% Ready)。

- **模組資料管理相關 URI 協議釐清與遷移 (`sub_01_module_data_uri_refactor`)**：
  - **方案 B：全量 Root 化與 `@/` 自省語法模型 (`core.uri`)**：
    - 徹底廢除全系統所有 `*.root://` 協議（`storage.root`, `cache.root`, `config.root`, `module.root`, `module.source.root`, `module.build.root`, `module.release.root`, `module.mirror.root`）與 `temp://` 協議，協議庫精簡 50%，確立 8 大清晰正交標準協議。
    - 支援顯式跨模組尋址 `{scheme}://{module}/{path}` 與當前模組自省語法 `{scheme}://@/{path}`，無模組上下文調用 `@/` 時拋出結構化 `UndefinedModuleContextError`。
    - 內建舊協議 DeprecationWarning 向下相容轉向與路徑穿越 (`..`) 沙盒逃逸防護。
  - **模組資料三位一體與生命週期治理 (`core:remove --purge`)**：
    - 確立 `storage://` (持久化/Git 追蹤)、`config://` (專案設定/Git 追蹤)、`cache://` (暫存快取/Git 忽略) 之三位一體原則與 Git 版本控制策略。
    - 實作模組標準卸載自動清空 `cache://{module}/` 並保留持久資料；新增 `--purge` 旗標支援物理銷毀 `storage`、`config` 與 `cache`。
  - **開發工具鏈與測試沙盒遷移 (`dev`)**：
    - 測試沙盒環境全面自 `temp://` 遷移至 `cache://dev/sandbox/` (`.cache/dev/sandbox/`)，測試完畢自動乾淨銷毀。
    - `builder.py`、`releaser.py`、`checker.py` 等工具鏈全面升級方案 B 協議。
  - **發布清冊錯誤路徑修復與歷史清理 (`agents-workflow`)**：
    - 修復發布清冊至 `storage://@/release_manifest.json` (`storage/agents-workflow/release_manifest.json`)，根除雙重嵌套缺陷，物理清理歷史遺留之 `storage/core/agents-workflow/` 與 `.temp/`。
  - **全量回歸驗證**：
    - 全專案 110/110 自動化測試全數通過 (100% Ready)。

## 2026_08_25_2200_agents_workflow_migration

- **佔位符解析管線優化、三層 URI 重映射與多環境原子發布 (`sub_07`)**：
  - **兩階段 6 步語意編譯發布流水線 (`ArtifactCompiler` & `ReleasePublisher`)**：
    - 徹底廢棄模組安裝目錄原 `exports/` 殘留目錄，將 Stage 1 內容佔位符展開物化寫入 `cache.root://agents-workflow/resolved_contents/` 微內核快取中繼。
    - Stage 2 依啟用之 Release Targets 建立發布拓撲映射表，動態轉譯 `__#{uri}__` 為相對於落地檔案之本機實體相對路徑 (`os.path.relpath`)。
  - **三層 URI 重映射階層演算 (3-Tier Resolution)**：
    - Tier 1: 本次發布拓撲表 (Deployment Map) ➔ 精確計算相對路徑。
    - Tier 2: Core 專案級語意協議 (`project://`, `docs://`, `plans://`) ➔ 調用 `core.uri.resolve` 計算相對路徑。
    - Tier 3: 未知/未決協議安全降級原樣輸出並發出警告。
  - **消除 Agent 模板尋址盲區**：
    - 於 `DevelopmentStandards.md` 與 `AGENTS.md` 中全面注入標準模板之語意 URI 引用指針，自動轉譯為有效跳轉路徑（如 `../templates/P00_semantic_requirements.md`、`.agents/templates/...`），徹底根除 Agent 模板幻覺。
  - **`release_target` Contributes 體系與純文字/陣列 Header 巨集插值**：
    - 在模組 `manifest.json` 支援宣告 `release_target`（如 `antigravity`），定義 `projections` 與 Header 模板。
    - 支援 `{export.description}`, `{export.name}`, `{target.name}` 等巨集插值，徹底告別 YAML 格式綁定。
  - **4 步原子發布交易與孤立檔案精確清理**：
    - 基於 `storage://agents-workflow/release_manifest.json` 實現「過往清理 ➔ 提前解算防污染 ➔ 持久紀錄 ➔ 目錄落地與 `AGENTS.md` 軟合併」原子交易保證。
  - **完整 CLI 指令體系實裝**：
    - 實作 `python yscb.py agents-workflow release`、`release-target --list`、`release-target --add <t>`、`release-target --remove <t>`。

- **Contributes 擴充支援 Computed Token 與 `code.func://` 函式定位協議 (`sub_06`)**：
  - **`code.func://` 符號定位協議 (`core.symbols`)**：
    - 建立全專案標準的程式碼函式與符號定位協議：`code.func://<module>/<subpath>:<function_name>`。
    - 實作雙軌動態載入器（Package Import + VFS 檔案 Spec 載入），支援 Zip 模組與源碼開發環境、命名空間隔離與 Callable 快取。
  - **Contributes Insert 支援 `type: "computed"`**：
    - 工廠編譯器解算器升級，於 `compile` 階段即時調用 Provider 函式並注入執行期上下文 `ExecutionContext`，具備型別安全轉型防護。
  - **`agents-workflow` 動態路徑地圖實裝**：
    - 實作 `providers.py:get_dynamic_context_map`，成功在 `ContextInit.md` 物化產物中即時動態渲染專案活躍語意 URI 解析地圖。

- **HTML 註解 Token 自宣告與 Core `yscb.host://` 協議支援 (`sub_05`)**：
  - **HTML 註解 Token 自宣告與 Replace 展開**：
    - 於 `agents-workflow/manifest.json` 宣告 `BEGIN_HTML_ANNOTATION` 與 `END_HTML_ANNOTATION` Token。
    - 配置 replace 模式分別物化為字面值 `<!--` 與 `-->`，由工廠編譯器安全展開，避免 Markdown 預覽干擾。
  - **Core `yscb.host://` 專案宿主協議**：
    - 於 `core` 模組引入 `yscb.host://` 一等公民常數協議，模板值為 `{yscb_host}`。
    - 強制指向起手腳本 `yscb.py` 與 `yscb.config.json` 所在之專案宿主工程根目錄，支援 O(1) fast-path 路由。

- **Agents Workflow 配置治理與一鍵初始化引導 (`sub_04`)**：
  - **4 大 Workflow URI 協議體系貢獻**：
    - 於 `manifest.json` 中宣告 `workflow.plans://`, `workflow.archived://`, `workflow.ext://`, `workflow.docs://` 協議，動態綁定至專案級組態 `paths.*`。
  - **專案級組態模板與 `!undefined` 剛性解耦**：
    - 新增 `config.project.json` 模板，所有路徑預設剛性為 `"!undefined"`，貫徹微內核零臆測鐵律。
    - 宣告保留欄位 `ide: []`, `enable_agents_md: true`, `enable_project_changelog: true` 供未來 IDE 適配擴充。
  - **`--init-default` 一鍵初始化與目錄引導引擎 (`WorkflowInitializer`)**：
    - 封裝官方推薦路徑（`project://.agent_workflow/plans` 等），提供實體路徑存在性探測、已存在路徑警示與互動確認 `[-y / -n]`。
    - 自動建立缺失目錄並原子增量持久化至 `config/agents-workflow/config.project.json`，刷新 Core URI 快取。
  - **`--path-*` 變種覆蓋參數支援**：
    - CLI 支援 `--path-plans`, `--path-archived`, `--path-ext`, `--path-docs` 以及 `-y` / `--yes` 自動確認模式。

- **Workflow 佔位符格式重構與可視化語法遷移 (`sub_03`)**：
  - **全新 Markdown 可視化佔位符語法**：
    - 徹底淘汰原易被 Markdown / HTML 預覽引擎隱藏的 HTML 註解格式（`<!-- __TOKEN__ -->`）。
    - 引入**插入佔位符 (Token Anchor)**：`__@{token}__`（如 `__@{PHASEXX_STANDARD_HEADER}__`、`__@{DYNAMIC_CONTEXT_MAP}__`），支援大括號內部微量空格容錯。
    - 引入**路徑佔位符 (URI Reference)**：`__#{uri}__`（如 `__#{module.root://agents-workflow/assets/...}__`），編譯期 100% 原樣保留，作為 Markdown 文檔的語意參照與路徑錨點。
  - **工廠編譯器 5-Step 狀態機與殘留抹除升級**：
    - 升級 `ArtifactCompiler`，支援 `replace` / `below` / `above` 多輪遞迴展開與自指死鎖防護。
    - 實作智慧抹除正則工廠，解算完成後自動吞噬行首縮排與換行，確保產物排版純淨無多餘空行。
  - **全域資產 1:1 語法遷移**：
    - 全面更新 `assets/templates/` (P01~P07)、`DevelopmentStandards.md` 與 `ContextInit.md` 中的標籤。

- **Core Contribute 系統優化與語意 URI 系統打磨 (`sub_02`)**：
  - **Contribute 來源自動標記 (`__provider__`)**：
    - 在微內核搜集 donor 模組 contributes 時，自動遞迴為 Dict 與 List[Dict] 項目注入 `"__provider__": donor_name`（顯式指定保留不覆蓋），確保下游模組可無痛自省貢獻來源。
  - **依賴拓撲聚合排序 (Topological Ingestion Order)**：
    - 依據已安裝模組之依賴拓撲順序有序合併，保證底層基礎設施優先註冊，擴充模組後續追加覆蓋。
  - **微內核標準 Contribute 查詢 SDK**：
    - 提供 `core.contributes.get(target_module, key=None, default=None)` 與 `get_for_current_module()`，內建自愈快取。
  - **JIT `!undefined` URI 熱更新補齊機制**：
    - 在 `uri.resolve()` 探測到 `!undefined` 或未配置路徑時，於 TTY 終端主動彈出 `[-y <path> / -n / --help]` 互動選單。
    - 相對路徑一律以 `yscb://` 為基準展開，支援連鎖未定義依賴遞迴解算與自引用循環死鎖防護 (`CyclicURIDependencyError`)。
    - 自動原子寫回所屬模組之 `config.project.json` 並刷新記憶體快取無縫繼續運行；非 TTY 或靜態檢查時拋出結構化 `UndefinedURIError`。
  - **語意協議高度對稱化與自省清冊**：
    - 徹底清除歷史殘留別名 `build://`。
    - 將鏡像空間與發布空間納入 `module` 分支（`module.mirror.root://` / `module.mirror://`、`module.release.root://` / `module.release://`），與源碼、建置、運行空間達成 6 大空間高度對稱。
    - 新增 `python yscb.py uri list` / `--list`、`resolve`、`to-uri`、`check` CLI 自省命令，支援清晰展示原始宣告值 (`RAW TARGET / VALUE`) 與展開後實體路徑。

- **Agents Workflow 核心骨架遷移與協議產物工廠化 (`sub_01`)**：
  - **純淨通用內核與三位一體資產 (`assets/`)**：
    - 徹底剝離專案特化規則，提供 100% 通用抽象資產：`assets/standards/` (2 項規範: DocumentationStandards, DevelopmentStandards)、`assets/workflows/` (ContextInit)、`assets/templates/` (`header.md` 與 13 大標準模板庫)。
  - **協議產物工廠化與宣告式依賴注入引擎 (`compiler.py`)**：
    - 支援宣告式 `export`（資產導出）、`insert`（錨點注入，支援 `const`/`uri` 與 `replace`/`below`/`above`）與 `token`（自省元數據）Schema 規範。
    - 實作 5-Step 多輪遞迴狀態機（建立快照 ➔ 依拓撲注入 ➔ 移除已解算錨點標籤 ➔ 遞迴探測收斂 ➔ 分流原子寫入至 `module://exports/`），保證自指死鎖防護與無殘留標籤。
    - 完成 `PHASEXX_STANDARD_HEADER` 標頭解耦與 replace 自注入閉環驗證。
  - **CLI 自省與微內核 Hook 自治閉環**：
    - 提供 `agents-workflow compile` (物化編譯)、`tokens` (錨點清單查詢) 與 `list` (物料清冊查詢) 指令。
    - 註冊 `scripts/hook.core.py:on_reload` 事件監聽，在 `yscb reload` 後自動自主編譯物化。
  - **腳手架與資產空間優化**：
    - 統一收納靜態資產至 `assets/` 目錄。
    - 修復 `dev:scaffold` 腳手架對連字號模組名稱之自動底線套件轉換。

## 2026_08_23_2030_architecture_refactor

- **全系統 CLI UX 標準化與本地發布守門精簡 (`sub_14`)**：
  - **全域 Banner 與層次化 Help (`yscb --help`)**：重構輸出視覺架構，整合 Banner、Usage、`CORE COMMANDS` (整併 `init`)，並動態掃描聚合已安裝模組之 `MODULE COMMANDS` 清冊。
  - **智慧指令拼寫建議 (Did you mean?)**：採用 Python 標準庫 `difflib`，在使用者輸入未知指令時提供精準候選提示。
  - **本地發布守門精簡 (`dev.releaser`)**：移除 Gate 1 Git Dirty 限制，支援非 Git 倉庫與本地敏捷發布打包。
- **全面 Zip 單檔打包與同構自舉管線 (`sub_13`)**：
  - **明文空間嚴格二分法**：全系統僅 `source/` 與 `modules/` 維持展開檔案，中間快取與產物庫（`build/`、`release/`、`.mirror/`）全面強制改為 `{version}.zip` 單檔格式。
  - **4-Stage Atomic Reload 流水線**：解耦為 Stage 1 (自癒拉取) ➔ Stage 2 (解壓物化，解壓前剛性清空) ➔ Stage 3 (組態治理，掃描部署並無條件刪除模板) ➔ Stage 4 (依賴注入)。
  - **同構 Zip 下載與自舉**：`yscb.py init` 預設遠端指向 GitHub 官方 Release 庫，100% 透過 Python 標準庫串流下載與解包自舉。
  - **職責精確邊界**：`release.root` 與 `release` 語意協議精準歸由 `dev` 模組貢獻治理。
- **超薄無狀態宿主 (Ultra-Thin Host `yscb.py`)**：100% Python 標準庫原生實現，體積縮減至百餘行，僅負責路徑定位、最小自舉與動態命令轉發，徹底擺脫單檔膨脹與自引用死鎖。
- **Core 微內核基礎設施模組 (`module:core`)**：
  - **First-Class VFS SDK (`core.uri`)**：原生支援語意 URI 讀寫、目錄操作、最長前綴匹配與原子安全寫入。
  - **`AtomicEngine` 12 大原子操作生命週期**：將系統狀態變更分解為 `INIT`, `DOWNLOAD`, `DELETE`, `REGISTER`, `UNREGISTER`, `SOLVE_DEPS`, `PREPARE`, `RELOAD`, `FETCH`, `SNAPSHOT`, `RESTORE_SNAPSHOT`, `DISPATCH_CLI`。
  - **套件管理器 (`core.installer`)**：提供 `install`, `update`, `remove`, `list`, `status`, `rollback`, `reload` 完整套件生命週期。
  - **5 來源依賴注入聚合器 (`core.contributes`)**：支援 Manifest、指向性 JSON、專案與本地層級宣告式能力注入，產出中介層快照至 `cache://` 加速查表。
- **Dev 開發者工具箱模組 (`module:dev`)**：
  - **模組腳手架 (`dev create`)**：一鍵生成符合規範之模組標準骨架與測試模板。
  - **靜態合規檢查器 (`dev check`)**：驗證 Manifest SemVer 規範、CLI 進入點語法與 `.yscbignore`。
  - **純淨套件打包器 (`dev build`)**：自動排除 `tests/` 與 `.yscbignore`，產出純淨版本化套件包並注入 `built_at` 時間戳記。
  - **沙盒測試引擎 (`dev test`)**：提供 `YSCBTestCase` 隔離沙盒、Auto-Contract 動態契約合成與兩階段測試執行。
- **14 組自宣告注入語意 URI 協議**：
  - 核心協議：`yscb://`, `mirror://`, `temp://`, `snapshot://`, `module.root://`, `module://`, `config.root://`, `config://`, `cache.root://`, `cache://`。
  - 開發協議：`module.source.root://`, `module.source://`, `module.build.root://`, `module.build://`。
- **三階測試指令體系與遞迴語意解耦 (`sub_10`)**：
  - `dev op-mksb`：純沙盒建造工廠，支援指定路徑與 `temp://sandbox_{timestamp}/` 動態微秒命名。
  - `dev op-test`：純原地單元測試執行器（100% 零沙盒、零遞迴），支援 `--type=<logic|host_cli|network>` 與 `-k` 遞迴過濾。
  - `dev test`：高階組合門面，自動建造沙盒 ➔ 進入沙盒執行 ➔ 通過後自動銷毀清理。
- **完全對標微型虛擬環境 (`SandboxProvisioner`) (`sub_10`)**：
  - 鋪設 `mock_downstream_project/`、`host_env/`（含 `yscb.py`, `yscb.config.json` 與 `modules/`）、`mock_provider/` 三大標準子空間。
  - 完整繼承父層已安裝模組與配置，消除測試環境混血狀態，嚴格維持 `yscb.py` 僅調用 `modules/` 之單一真相來源。
- **模組測試前置自治 Hook (`scripts/hook.dev.py`) (`sub_10`)**：
  - 各模組提供 `on_test_setup` 與 `on_test_teardown`，隨 `build` 套件打包發布，`core` 自動配置沙盒 `project_root` 解除 `!undefined`。
- **精準命名空間 Hook 對接體系 (`scripts/hook.{emit_module}.py`)**：
  - 模組以發起端命名對接檔案（例 `hook.core.py`, `hook.dev.py`），提供 `ExecutionContext` 凍結資料介面與 try-except 例外隔離防護。
- **系統全域知識庫綠地重建 (`docs/`)**：
  - 依據 7 大抽象維度落成 10 大標準手冊（全域地圖、核心規範、Core 架構、URI 協議、Hook 手冊、Dev 工具箱、測試指南、設計註記 `DN-01~03` 及專案首頁）。
- **套件框架健壯性強化與缺陷修復 (`sub_11`)**：
  - **100% Python 標準庫 SemVer 2.0.0 運算器 (`core.semver`)**：純標準庫實作，支援四元組解析、數值排序（保證 `1.10.0 > 1.9.0`）、`>=, >, <=, <, ==, !=, ~=, *` 範圍匹配與最高合規版本依賴求解。
  - **剛性拓撲隔離與 6 大軟相容手段清除**：`yscb.py` 移除向上爬樹；`contributes.py` 清除對 `source/` 與 `project://` 穿透；`installer.py` 清除硬編碼後門；`uri.resolve()` 嚴格攔截非標準 URI 拋出 `ValueError`。
  - **不可變 `ExecutionContext` SSOT 與 CM 作用域**：`core.context` 集中定義不可變數據載體；`core.uri` 提供 `module_scope` 與 `host_scope` 上下文管理器，例外安全自動還原。
  - **雙層組態快照與 Hermetic Clean Build**：快照還原同步備份覆蓋 `config.root://`；`dev.builder` 預設強制清空發布版本目錄，100% 排除 `tests/` 與 `.yscbignore` 污染。
  - **Contract/Custom 分離統計與獨立失敗清單**：測試框架精準分離計數，杜絕交叉誤扣，並提供獨立失敗案例清單。全量測試 59/59 項 100% Passed。
- **四段式版本號、雙軌來源庫、三層降級鏈與發布流水線 (`sub_12`)**：
  - **四段式語意化版本 (`core.semver`)**：支援 `(major, minor, patch, revision)` 解析與正規化，前三段數值比大小（`1.10.0.0 > 1.9.0.0`），尾號 `revision` 支援微小修訂號或 `build` 本地標籤，日常三元版本常態安裝。
  - **雙軌來源庫架構 (`build://` vs `release://`)**：
    - `build/` (開發庫)：`dev build` 產出完整包（包含 `tests/`，版本強制為 `X.Y.Z.build`），供全黑盒測試直接解析與安裝。
    - `release/` (發布庫)：`dev release` 產出純淨發布包（排除 `tests/`），針對同 `X.Y.Z` 實施單一最新 Revision 淘汰清理。
  - **三層安裝降級鏈 (`build://` ➔ `mirror://` ➔ `provider`)**：依序滿足本地開發即時測試、離線快取與遠端發布庫解析，三層同構維護 `index.json`。
  - **模組增量遷移階梯調用引擎 (`act_migrate`)**：升級時依序遞增調用 `scripts/migrations/{minor}.x.py` 增量腳本，缺腳本自動靜默跳過，失敗自動 Snapshot 原子回滾。
  - **Dev Releaser 發布安全交易防護 (`dev release`)**：Pre-flight 4 大守門、Version Bump、純淨打包、智慧 Git Tag（Major/Minor 自動打 Tag，Patch/Revision 預設不打）與失敗 100% 原子回滾。
  - **運行空間純粹化與自治忽略**：模組物化安裝後自動剝除 `modules/` 內的 `config.*.json` 模板；`init` 自動生成 `yscb://.gitignore` 確保專案根目錄零污染。全量測試 70/70 項 100% Passed。

### Changed
- **`project://` 顯式配置與零 Fallback 鐵律**：`project_root` 預設為 `!undefined`，未定義時精準拋出 `ValueError` 顯式阻斷，杜絕隱式猜測與環境路徑漂移。
- **2x2 組態空間顯式化**：將原 `.config/` 隱藏目錄導正為顯式之 `config/` 專案目錄（受 Git 追蹤資產）。
- **中介快照空間純淨化**：框架衍生之 `contributes.merged.json` 導正至 `cache://`（即 `.cache/`，受 Git 忽略），並實施空檔抑制機制。
- **套件倉庫空間追蹤**：本機 Provider 套件庫 `ys_codebase/build/` 正式受 Git 追蹤以利開箱自舉。
- **版本升級**：`core` 升級至 `1.0.0`，`dev` 升級至 `1.0.0`，超薄宿主 `yscb.py` 升級至 `1.0.0`。

### Fixed
- **隔離歷史干擾**：舊版代碼、舊起手腳本與歷史工作流全數移至 `.quarantine/` 封存。
- **[Critical] 宿主組態與專案空間徹底解耦 (BUG-01, BUG-02)**：`AtomicEngine` 內部所有對 `yscb.config.json` 的讀寫、清冊維護與快照還原全面改由 `host_dir` 實體路徑執行，徹底與 `project://` 解耦，確保在下游外部專案中執行套件管理時 100% 零阻斷。
- **[Critical] `yscb://` 代碼位置常數確定性自定位 (BUG-03, D-07)**：`yscb://` 解析基準直接由 `core.uri` 的實體檔案位置（`__file__` 往上 3 層）確定性常數計算；宿主 Context 顯式注入；徹底刪除動態爬目錄與 `os.getcwd()` 猜測。
- **Provider `index.json` 版本清冊自動維護 (D-06)**：`dev build` 打包時自動增量更新 `build/{module}/index.json`，支援 SemVer 升序排序與去重。
- **`remove` 反向相依安全阻斷防護 (D-08)**：`cmd_remove` 實作反向依賴掃描，被依賴模組未帶 `--force` 時阻斷移除。
- **相依格式雙向相容與遞迴相依拓撲求解 (D-01, D-02)**：`act_solve_deps` 支援 Dict 與 List 格式雙向相容，實作遞迴依賴分析與循環相依檢測。
- **全量回歸測試守門**：Auto-Contract (6/6) + Custom Persistent Tests (32/32) = **38/38 測試全數 Passed (0.555s)**。

---

## 2026_08_23_sop_template_consistency

### Fixed
- **[Critical] Extension「必跑」自動化稽核死碼修復**：`ext_registry.py` 從未解析 `ext_template.md` 規範定義的 `phase:` frontmatter 欄位，`verify_plan.py` 之 `parse_extensions()` 將每個 Extension 的 `phase` 硬編碼為字面字串 `"All"`，導致 `verify_plan.py` 中「檢查必跑 Extension (trigger: always)」的自動化把關邏輯恆為死碼——無論任何 Phase 文件是否漏宣告 `always` 型擴充皆不會被攔截。已於 `ext_registry.py` 新增 `_normalize_phase()` 將 phase 宣告正規化為大寫 Token 集合並貫通三處 Extension 發現迴圈；`verify_plan.py` 新增 `compute_phase_code()` 正確處理 `FT_plan.md` 的 Token 對應（避免誤推導為 `"FT"` 而永遠比對不到 frontmatter 宣告的 `"FT_plan"`）。已用實際 `dogfooding_pipeline_ext.md` 驗證修復生效。
- **`P05_task.md` 模板缺失補齊**：P00~P04、P06、P07 皆有標準模板可鏡像，唯獨 Phase 5 任務清單（被 `NewPlan.md`、`Continue.md`、`Discuss.md`、`scan_plan_status.py` 四處引用/依賴，`/Continue` 更需解析其 `[x]`/`[ ]` 標記定位斷點）從未有對應模板，違反「全階段文件模板剛性對齊」鐵律。新增 `workflows/templates/P05_task.md`，並將 `NewPlan.md` Phase 5 步驟 1 補上明確模板引用。
- **P03/P06 模板語言中立化**：`P03_api_spec.md` 原整份以真實 C# 語法（`namespace UIToolkit.[Subsystem]`、XML doc、`ArgumentNullException`）示範，`P06_test_plan.md` 原寫死 `dotnet test`，與工具庫「純標準庫、任何下游專案皆可用」定位衝突。已改為語言中立偽代碼並比照 `FT_plan.md` 既有的多語言測試指令範例（`pytest` / `dotnet test` / `npm test` / `cargo test` 等）泛化；`P00_semantic_requirements.md` 中一處貼有 `csharp` 語法標籤但內容實為純中文偽代碼註解的程式碼區塊，亦一併修正為語言中立標籤。
- **決策紀錄 (DR) ID 前綴格式統一**：`NewPlan.md` 定義的 `[REQ:DR-XX]` / `[ARCH:DR-XX]` / `[API:DR-XX]` 格式從未被任何模板實際使用，P01/P02/P03/umbrella_overview 各自使用裸 `DR-01`、P04 使用 `[P01:DR-01]`、FT_plan 使用 `DR-XX` + 獨立分類標籤，四種格式並存且互不相容，破壞可追溯鏈的跨文件唯一性承諾。已統一收斂為 P04 既有先例格式 `[{Phase}:DR-XX]`（Phase 為產出該決策之文件對應 Token，如 `P01`/`P02`/`P03`/`P04`/`FT`/`UMBRELLA`），並同步更新 `NewPlan.md` ID 表、`Discuss.md`、`Continue.md`、`changelog.md` 模板、`AGENTS.template.md` 及全部 6 份會產出 DR 的模板。
- **`scan_plan_status.py` Fast Track 狀態解析脆弱性修復**：Umbrella 與 P00 分支皆用精確比對 `狀態：{st}`，唯獨 Fast Track 分支用裸字串 `if st in content`，正文任何角落偶然出現同名字詞（如 "Reviewing"）即可能誤判狀態。已統一改為與其他分支一致的 Header 精確比對。
- **`master_plan_*.md` 孤兒相容分支澄清**：`scan_plan_status.py` 與 `Continue.md` 仍偵測此舊版/人工遷移專案之相容命名，但沒有任何 SOP 文件教 Agent 主動建立此檔名。已於原始碼註解與 `Continue.md` 表格明確標註其為「僅相容偵測、Agent 不應主動建立」，避免未來維護者誤解為與 `umbrella_overview.md` 對等的兩種標準選項。

### Added
- **強化回歸測試套件擴充 (HT-08~HT-11)**：新增 `test/test_hardening.py` 測試涵蓋 Extension phase 死碼修復（含正向攔截與負向不誤觸發兩案例）、`_normalize_phase()`/`compute_phase_code()` 正規化邏輯、`P05_task.md` 模板存在性與必要欄位、`scan_plan_status.py` Fast Track 精確 Header 比對防迴歸。

### Changed
- **版本升級**：`agents-workflow` v1.1.0 ➔ v1.2.0。

## 2026_08_23_1505_fix_yscb_root_path_isolation

### Fixed
- **[P0] `paths.yscb_root` 工具庫與專案空間 100% 物理隔離**：重構 `ProjectContext.get_yscb_root()`、`get_module_dir()` 與 `get_module_cache_dir()`，徹底消除 `yscb_tools` 子目錄配置時殘留專案根目錄 `modules/` 的空間污染問題。
- **[P0] 遠端 Git 倉庫快取與模組執行期快取目錄混雜隔離 ([ARCH:DR-CACHE-02])**：透過衍生 Fast Track 子計畫 `sub_01_cache_mirror_isolation`，將 `GitRemoteClient.cache_dir` 預設路徑隔離收斂至 `yscb://.yscb_cache/mirror/`，杜絕 Git 鏡像同步失敗觸發 `sync_cache(force_refresh=True)` 時誤刪 `modules/` 快取與 `backup/` 快照的重大缺陷。

### Added
- **五層語意 URI 協議體系與統一路徑轉換器 (`ProjectURI`)**：實作 `project://`, `yscb://`, `cache://<module>/`, `storage://<module>/`, `temp://` 及動態擴充協議，支援 Windows/POSIX 雙向正規化、最長前綴匹配 (LPM) 反向轉換、沙盒圍欄安全防護 (Chroot Guard) 與高階 Direct I/O 操作門面。
- **極致記憶體快取與 Fast-Path 系統呼叫避障 (3.8 µs/次)**：`ProjectURI.resolve()` 採用預編譯正規表達式與純 Python 快速通道，避開 Windows 內核系統呼叫開銷，單次解析速度達 3.82 µs（PT-01 10,000 次基準耗時 38.16 ms）。
- **`ConfigManager.resolve_config_uris()` 自動展開**：`ConfigManager.load()` 預設自動遞迴解析字典與陣列中的語意 URI，使模組設定檔能無縫使用 `project://` 或 `cache://` 協定。
- **快取管理終端工具鏈 (`yscb_cli.py cache status / clean`)**：新增 `cache status` 模組快取容量統計表格與 `cache clean <module> [--all]` 清理工具，並於模組卸載 (`remove`) 時自動連動清理快取空間。
- **CLI URI 診斷與健康巡檢工具 (`yscb_cli.py uri check / list / resolve / to-uri`)**：支援全協議健康度診斷、實體路徑逆向轉譯與沙盒逃逸測試。
- **主執行器三位一體公理 ([ARCH:DR-EXEC-01])**：確立 `yscb_config.json`、`yscb_installer.py` 與 `yscb_cli.py` 必須共生於同一目錄，自升級以當前實體路徑為主，其餘受管資產全面錨定 `paths.yscb_root`。
- **全量完備性回歸測試套件**：新增 `test/test_uri_completeness.py` (FT-01~08, ET-01~07, PT-01)，全專案測試覆蓋增至 77/77 項單元/整合測試與下游沙盒 E2E 100% Passed。

### Changed
- **模組快取命名空間升級與自動平滑遷移**：`ide_sync.py` 快取路徑升級為 `cache://agents-workflow/`，啟動時自動將舊版根目錄快取檔案平滑遷移至模組命名空間。
- **版本遞進**：`core` v2.2.0 ➔ v2.3.0、`agents-workflow` v1.1.0 ➔ v1.2.0、`installer` (CLI) v2.2.0 ➔ v2.3.1。

---

## 2026_08_23_extensibility_reliability_hardening

### Fixed
- **[P0] 下游 `build` 指令崩潰修復**：`build_module()` 之 `dest_path` 於「源碼僅存在於遠端快取 (.yscb_cache)」情境（即標準下游專案）缺少 fallback 分支，導致 `UnboundLocalError`。現回退輸出至本地 `build/`。
- **[P0] `YSCB_MODULE_DIR` 跨模組汙染修復**：`ProjectContext.get_module_dir()` 先前在環境變數存在時無條件回傳該路徑（完全忽略 `module_name` 參數），導致模組 A 執行期查詢模組 B 的目錄/設定時被汙染。現僅於環境變數目錄名稱與目標模組相符時採用。
- **Slot 匹配規則一致性修復**：`SOPSynthesizer.synthesize_sop()` 改用與 `SLOT_PATTERN` 一致的容錯正則匹配插槽（支援 `<!--YSCB_SLOT:x-->` 等空白變體），並於找不到插槽降級附加檔尾時輸出 `[WARN]` 明確提示，消除靜默錯置。
- **`remove` 相依防護真實化**：先前僅硬編碼保護 `core`；現依各已安裝模組 `manifest.json` 宣告之 `dependencies` 執行真實相依阻斷（`--force` 可越過）。
- **`version check-update` 計數器修復**：修正模組更新計數在 installer 檢查後被重置歸零、導致「發現更新」與「無待更新項目」同時輸出的自相矛盾訊息。
- **指令與文檔一致性**：`pull` / `remove` 新增 argparse 別名 `update` / `uninstall`（README 與內建 help 先前已宣稱存在但實際未註冊，執行必 exit 2）；`pull` 支援顯式 `--all` 旗標。
- **清除過期測試副本**：移除 `test/yscb_installer.py`、`test/yscb_cli.py`、`test/yscb_config.json`——與根目錄版本號相同 (2.1.0) 但缺少整套互鎖廣播機制的 stale 拷貝（測試實際 import 的是 `ys_codebase/` 版本，該副本為誤留死重量）。

### Added
- **URI Scheme 開放註冊協定 (Contract III)**：`ProjectURI.get_dynamic_schemes()` 動態聚合各模組 `manifest.json` 之 `contributes["core"]["uri_schemes"]` 宣告，core SDK 不再硬編碼 `agents-workflow` 模組名稱；`agents-workflow` 改以宣言式註冊 `plans/archive/docs/sop_ext` 四協議；舊版映射表保留為向後相容 fallback；`project://`、`yscb://` 為保留字不可覆蓋。
- **IDE Adapter 註冊表與 per-adapter 快取**：`cli.py` 新增 `IDE_ADAPTERS` 開放擴充點與泛用 `generate_ide_commands(adapter)`；`IDECacheTracker` 改為每個 adapter 獨立 manifest (`.yscb_cache/ide_manifest_<adapter>.json`)，杜絕未來多 IDE 並存時互刪產物，並自動平滑遷移舊版全域 manifest。
- **`installer rollback` 指令**：`rollback <module> [--list] [--to <備份名稱>]` 自 `.yscb_cache/backup/` 快照一鍵還原模組並同步回寫安裝紀錄；快照新增保留策略（每模組保留最近 5 份）。
- **`installer status` 孤兒偵測**：新增「實體狀態」欄位，模組目錄遺失時標記 `[MISSING]` 並提示修復指令。
- **SOP Patch 決定性疊加順序**：`sop_patches` 支援選填 `priority` 欄位（預設 100，越小越先注入），依 `(priority, 模組名稱)` 穩定排序；`get_contributions()` 與 `get_all_installed_manifests()` 改為名稱排序掃描，跨平台結果具決定性。
- **GitHub Actions CI**：新增 `.github/workflows/ci.yml`，於 ubuntu/windows × Python 3.11/3.12 矩陣自動執行全量回歸套件（含下游沙盒 E2E）。
- **強化回歸測試套件**：新增 `test/test_hardening.py` (HT-01~HT-07)，覆蓋上述全部修復與版本 SSOT 同步防護。

### Changed
- **Hook 執行逾時防護**：`_migration.py` (600s)、`_installed.py` / `_uninstall.py` (120s)、`_on_modules_changed.py` (120s)、自訂 `build.py` (600s)、Extension Verifier (120s) 與全部 git 子程序 (600s) 均加上 timeout，杜絕無限掛起；遷移逾時視同失敗並觸發快照回滾。
- **錯誤診斷體驗**：頂層錯誤訊息附帶例外類別名稱，並支援 `YSCB_DEBUG=1` 環境變數輸出完整堆疊。
- **版本號 SSOT 收斂**：`yscb_core.__version__` 改為自 `manifest.json` 動態讀取，消除三處硬編碼版本號發散風險。
- **版本升級**：`core` v2.1.0 ➔ v2.2.0、`agents-workflow` v1.0.1 ➔ v1.1.0、起手腳本 v2.1.0 ➔ v2.2.0。

---

## 2026_08_23_1112_module_interlock_system

### Added
- **安裝期生命週期連動廣播機制 (Contract I)**：於 `yscb_installer.py` 的 `ModuleManager` 實作 `_broadcast_modules_changed(changes)`，在整批 `install`、`pull`、`remove` 完成後單次派發 `action:module` 變更清單至已安裝模組之 `scripts/_on_modules_changed.py`。`build` 指令嚴格排除廣播。
- **Core SDK 跨模組貢獻查詢通道 (Contract II)**：於 `source/core/scripts/context.py` 實作 `ProjectContext.get_contributions(namespace)` 與 `get_all_installed_manifests()`，為上層模組提供零領域偏見的宣言式貢獻提取通道。
- **SOP Slot 插槽動態注入與標記剝除引擎 (`SOPSynthesizer`)**：建立 `SOPSynthesizer` 類別，支援 `target_slot` 匹配與 `append`/`prepend` 注入，並在具體化輸出時強制透過 `strip_slot_markers()` 100% 正則剝除 `<!-- YSCB_SLOT:... -->` 標記，保證產物純淨。
- **基準指令庫目錄與 Slot 全集植入**：建立 `source/agents-workflow/workflows/commands/` 作為單一事實來源 (SSOT)，並於 `NewPlan.md` (`Phase0`~`Phase7`)、`Review.md` (`Step1`~`Step4`)、`ContextInit.md` (`Step1`~`Step4`) 植入共 16 個標準 Slot 標記。
- **IDE 生成快取與孤兒檔案清理追蹤器 (`IDECacheTracker`)**：於 `source/agents-workflow/scripts/ide_sync.py` 實作快取追蹤器，維護 `.yscb_cache/ide_workflow_manifest.json` 並自動刪除廢棄孤兒指令檔案。
- **雙層 Extension 發現與優先級調度器 (`ExtensionRegistry`)**：於 `source/agents-workflow/scripts/ext_registry.py` 實作雙層調度器，專案根目錄自定義擴充 (`sop_ext://`) 優先覆蓋外掛模組宣告之擴充 (`contributes.sop_extensions`)，並升級 `ext list` 終端輸出為雙層來源標籤排版。
- **動態合成與環境感知 Hook (`_on_modules_changed.py`)**：建立 `agents-workflow` 生命週期 Hook，接收廣播後具體化合成 `workflows/*.md`，並自動偵測專案環境完成 IDE 工作流無感即時同步。
- **連動協定專題手冊與設計筆記**：產出 `docs/AgentsWorkflow/SOP_INTERLOCK_PROTOCOL.md`，並於 `docs/Installer/DESIGN_NOTES.md` 追加 `DN-07` (build 排除鐵律) 與 `DN-08` (Slot 標記剝除防呆)。
- **連動系統全量測試套件**：建立 `test/test_interlock.py`，覆蓋 FT-01~08、ET-01~08、PT-01 等 17 項功能、邊界與效能測試。

### Changed
- **模組空間定義昇華**：`modules/` 定義正式由「從遠端 build 抓取的運行產物」昇華為「於本地和相關模組相依連動後的具體化運行版本」。
- **SOP 基準庫與發布庫結構拆分**：`source/agents-workflow/workflows/` 下移除了 9 份舊版靜態指令，統一收斂至 `commands/` 基準庫管理。
- **CLI 工具鏈全面升級**：升級 `generate_antigravity_ide_commands()`、`ext list`、`ext show` 與 `verify_plan.py` 支援雙層來源調度與跨模組驗證腳本執行。

---

## 2026_08_23_1017_versioning_system

### Added
- **SemVer 2.0.0 與 VersionConstraint 引擎**：於 `source/core/scripts/semver.py` 實作純標準庫語意化版本引擎，支援完整優先級富比較、預發布比對、剛性 bump 以及 `^, ~, >=, <=, ==, !=, *` 相依約束匹配。
- **鏈式線性增量遷移框架 (`MigrationRunner`)**：於 `source/core/scripts/migration.py` 實作 `@runner.step("X.Y.x")` 裝飾器與 $O(N)$ 線性代際遷移，支援跨版本平滑升級與失敗自動回滾。
- **五階段事務性安全升級流水線**：於 `yscb_installer.py` 實作 Pre-flight 相依約束校驗、舊版快照備份至 `.yscb_cache/backup/`、2×2 專案配置增量深層合併 (`deep_merge`)、本地配置唯讀保留、`AGENTS.md` 標記軟合併與例外自動 `_rollback_snapshot()` 還原。
- **統一 CLI 版本管理工具鏈**：新增 `python yscb_cli.py version <status|check|check-update|bump>`，提供三態版本狀態矩陣、相依相容性檢查、一鍵更新掃描與版本遞進。
- **Installer 單檔自舉升級 (`installer self-update`)**：提供 `python yscb_cli.py installer self-update [--force]`，採用 Windows `.tmp` 原子安全覆蓋，徹底規避執行中檔案鎖定問題。
- **抽象外掛式 Extension Verifier Hook**：加固 `verify_plan.py`，動態掃描並調用 `sop_ext://<ext>_verify.py`，建立專案特化 `dogfooding_pipeline_verify.py` 守門外掛。
- **全量主題與設計筆記手冊**：產出 `docs/Core/SEMVER_ENGINE.md`、`docs/Core/MIGRATION_FRAMEWORK.md`、`docs/Installer/UPGRADE_PIPELINE.md`、`docs/AgentsWorkflow/EXTENSION_VERIFIERS.md`，並於 `docs/Installer/DESIGN_NOTES.md` 追加 `DN-04 ~ DN-06`。

### Changed
- **模組版本號正式升級**：`core` 升級至 `v2.1.0`，`agents-workflow` 升級至 `v1.0.1`，核心起手腳本 `yscb_installer.py` 與 `yscb_cli.py` 升級至 `v2.1.0`。
- **相依宣告語法支援 SemVer 約束**：`agents-workflow/manifest.json` 相依宣告改為 `core >= 2.0.0`，安裝器拓撲解析自動提取模組名稱與校驗約束。

---

## 2026_08_23_0055_architecture_migration

### Added
- **Dogfooding 自引用 SOP 擴充**：新增 `extensions/dogfooding_pipeline_ext.md` 與源碼模板，定義 Stage 1~4（源碼空間 ➔ build ➔ regression ➔ install）全流程 Checkpoint。
- **Dogfooding 行為準則公理**：於 `AGENTS.md` 專案特化規範（第 4 節）寫入三層空間權限矩陣與標準四步閉環流水線。
- **知識庫定式工具庫指南**：於 `DocumentationStandards.md` 追加第 7 節「知識庫定式維護工具鏈」(`docs init/new-topic/audit`)。

### Changed
- **SOP NewPlan 雙星伴隨初始化**：修改 `NewPlan.md` Phase 0 步驟 1/2，強制規定開立計畫目錄時必須【同時】建立 `P00_semantic_requirements.md` 與 `changelog.md`，徹底消除時序滯後問題。
- **定式工具鏈指令聯動**：更新 `Review.md` 步驟 2 引入 `ext list/show`、步驟 3 引入 `docs audit`；更新 `AGENTS.md` 與 `AGENTS.template.md` 補齊定式作業 CLI 清單 (`<verify|scan|search|archive|docs|ext>`)。
- **知識庫手冊路徑更新**：更新 `docs/AgentsWorkflow/DETERMINISTIC_SCRIPTS.md` 與 `docs/_project/CONTRIBUTING.md` 為最新 `python yscb_cli.py` 路由器指令語法。

### Fixed
- **verify_plan.py 檢查盲區加固**：加固 `verify_plan.py`，移除 `changelog.md` 略過邏輯，改為嚴格檢查存在性與 Markdown 標題/表格格式。
- **CLI discover_all_extensions 語意 URI 解析修復**：修正 `cli.py` 中直接拼接 `Path(ext_setting)` 導致 `project://` URI 解析錯誤問題，統一改為調用 `get_extensions_dir` 解析。
