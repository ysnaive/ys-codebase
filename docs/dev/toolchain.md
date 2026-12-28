---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/dev/contributes/core.json"
  - "yscb/source/dev/contributes/agents-workflow.json"
  - "yscb/source/dev/dev/ast_rules.py"
  - "yscb/source/dev/dev/builder.py"
  - "yscb/source/dev/dev/checker.py"
  - "yscb/source/dev/dev/discovery.py"
  - "yscb/source/dev/dev/releaser.py"
  - "yscb/source/dev/dev/sandbox_provisioner.py"
  - "yscb/source/dev/dev/tester.py"
  - "yscb/source/dev/dev/testing/__init__.py"
  - "yscb/source/dev/dev/testing/assertions.py"
  - "yscb/source/dev/dev/testing/contract.py"
  - "yscb/source/dev/dev/testing/filter_expr.py"
  - "yscb/source/dev/dev/testing/fixtures.py"
  - "yscb/source/dev/dev/testing/requirements.py"
  - "yscb/source/dev/dev/testing/sandbox.py"
  - "yscb/source/dev/dev/testing/worker.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "../core/README.md"
last_updated: "2026-12-28"
---

# `dev 2.0` 工具鏈內部設計手冊

本手冊面向 `dev` 維護者，詳述五大核心子系統的內部資料流、演算法與實作協同：AST 靜態檢查與雙層快取、確定性三契約建置、二層隔離沙盒測試與 Auto-Contract 2.0、宣告式變更集與 DAG 發布交易引擎，以及 `contributes/core.json` 權限保護。下游契約見 [下游規格書](./spec.md)，完整規則與 API 查表見 [精確查表規格](./reference.md)。

---

## 1. 無特例 AST 靜態憲法檢查與雙層快取 (`dev/checker.py` & `dev/ast_rules.py`)

`dev check` 遵循「引擎零模組名硬編碼特判」原則，共定義 **47 條** `KNOWN_RULE_IDS`（涵蓋 `MANIFEST`、`STRUCTURE`、`IMPORT`、`QUALITY`、`ISOLATION`、`CONTRACT` 六大類別，完整代碼表見 [reference.md §2](./reference.md#2-dev-check-47-條規則代碼查表)）。

### 1.1 檢查執行管線

1. **前置組態與策略載入**：`_load_validated_policy()` 透過 `validate_check_config()` 嚴格校驗 `rule_overrides`（禁止保留非模組 ID、未知規則與路徑穿越）與 `rule_severities`（`FAIL`/`WARN`/`OFF`），違規即拋 `CONFIG_INVALID`。
2. **修剪走訪 (`dev/discovery.py`)**：`compile_exclude_patterns()` 將 `_BUILTIN_SCAN_EXCLUDES` 與模組 `.yscbignore` 預編譯為 `CompiledExcludePatterns`（精確名／副檔名／目錄前綴／區段級 POSIX glob 分流），於 `_walk_source_files_pruned()` 走訪時直接剪枝略過無關目錄，同時保留 `tests/` 供語法與測試基類驗證。
3. **雙層 `blake2b` 稽核快取**：
   - **記憶體層**：`DevModule` 持有上限 `_PY_AUDIT_CACHE_MAX_ENTRIES = 2048` 筆之 `_py_audit_cache`（常駐 Daemon 零磁碟重讀）。
   - **持久化磁碟層**：`cache://dev/py_audit_cache.json`（`schema_version = 1`），由 `_compute_py_audit_engine_fp()` 對 `len(KNOWN_RULE_IDS)` 與 `module://dev/dev/{ast_rules,checker,discovery}.py` 位元組雜湊產生 `engine_fp`；引擎程式碼或規則數異動時自動失效重算。
   - **快取鍵構成**：源碼檔以 `(kind="src", mod_id, rel_posix, blake2b_16, is_tier0, own_top_names, declared_dep_pkgs, sibling_pkgs, declared_pip_pkgs)` 為鍵；測試檔以 `("test", rel_posix, is_test_unit, blake2b_16)` 為鍵；啟動器檔以 `("__workspace_launcher__", display_path, full_audit, sha256)` 為鍵。
4. **單次 AST 遍歷與專門稽核**：`audit_python_source()` 透過 `_collect_audit_nodes_fast()` 單次收集關注節點，結合 `check_file_syntax()`（`ast.parse` + 純記憶體 `compile` 捕捉 `SyntaxWarning`）、`check_py311_fstring_compat()`（UTF-8 位元組切片檢查 `ast.FormattedValue.value` 反斜線，並於 Python 3.11 語法失敗時回退純詞法掃描 `_scan_py311_fstring_backslashes_text` 使 3.11 與 3.12+ 統一報告 `PY311_FSTRING_BACKSLASH`）、`symtable`（未定義／未使用區域變數）與 `tokenize`（`# type: ignore`）完成單檔規則判定。
5. **非 `--static-only` 契約與擴充驗證**：
   - `contributes/<target>.json` 優先讀取已安裝之 `module://<target>/contributes/_schema.json`；若未安裝但存在於 `module.source://<target>`，則即時呼叫 `core.compile_contracts` 取得 Schema 並套用 `_validate_json_schema_value()` 遞迴驗證。
   - 透過 `ctx.load_contributes()` 解碼 `check_validators` 擴充點（`CheckValidatorContribution`），按 `trigger_contributes_targets` 篩選並以 `CheckValidatorInput`（透傳已編譯之 `tasks_index` 供驗證器直接複用）呼叫外部驗證任務，回傳之 `CheckFinding` 一併經 `_emit_finding()` 套用專案覆寫策略。
6. **工作區級啟動器守門 (`check_workspace_launcher`)**：僅於 `dev check --all` 透過純 `ScopedVfs` 探測 `yscb.host://yscb.py`（執行完整 `audit_launcher_source()`）與 `project://scripts/bootstrap_cabin.py`（語法與 Python 3.11 f-string 相容性），零模組名硬編碼。

---

## 2. 確定性建置與三契約編譯 (`dev/builder.py`)

`dev build`（含 `--release`）與 `dev bump` 共用 `package_module_zip_bytes()` 執行純記憶體編譯與封裝，絕不污染 `module.source://<mod>/`。

```mermaid
flowchart TD
    A["package_module_zip_bytes"] --> B{"run_check?"}
    B -- "是" --> C["check_single_module (static_only=True)"]
    B -- "否" --> D["ctx.call(core.compile_contracts)"]
    C --> D
    D --> E["修剪走訪源碼 (排除內建 + .yscbignore + 既有契約檔)"]
    E --> F{"for_release?"}
    F -- "是" --> G["額外排除 tests/"]
    F -- "否" --> H["保留 tests/"]
    G --> I["序列化三份確定性契約 JSON (_thaw_json + sort_keys)"]
    H --> I
    I --> J["記憶體組裝 Zip (create_system=3, 2020-01-01, 0o644)"]
    J --> K{"for_release 且 > 20 MiB?"}
    K -- "是" --> L["拋 BUSINESS_FAILURE"]
    K -- "否" --> M["回傳 zip_bytes + SHA-256"]
```

| 構建面向 | 本地 `@build.zip` (`for_release=False`) | 正式 `<ver>.zip` (`for_release=True`) |
| :--- | :--- | :--- |
| 輸出路徑 | `module.build://<mod>/<ver>.build.zip` | `module.release://<mod>/<ver>.zip`（唯讀穿隧） |
| 內建排除集 | `__pycache__`, `*.pyc`, `*.pyo`, `.git`, `.DS_Store`, `.pytest_cache`, `*.egg-info`, `.yscbignore`, `.changes` + `.yscbignore` 規則 | 同左，額外強制排除 `tests/` |
| 編譯三契約 | 必產 `tasks.index.json`；若有宣告則另產 `config.schema.json` 與 `contributes/_schema.json` | 同左（走訪期忽略源碼內任何同名殘留） |
| 體積上限 | 無硬上限 | 強制 ≤ `MAX_RELEASE_PACKAGE_BYTES`（`20 MiB`） |
| 舊檔清理安全性 | 新封包寫入成功後，才依 `clean=not req.no_clean` 刪除同目錄舊檔 | `dev build --release` 僅穿隧寫入目標 `<ver>.zip`（絕不清理 `module.release://<mod>/` 既有舊檔，`--no-clean` 忽略）；`dev bump` 提交前失敗於 `finally` 刪除半成品並還原 `manifest.json` |

---

## 3. 二層隔離沙盒測試引擎與 Auto-Contract 2.0 (`dev/tester.py` & `dev/testing/`)

`dev test` 實作四階段兩段式（Parallel → Serial）隔離測試管線，將受測模組之 `@build` 產物與最小依賴閉包部署至 `cache://dev/sandboxes/<run_id>/`。

```mermaid
flowchart TD
    S1["Stage 1: 建置 @build 與模板配給\n(閉包依賴 + Tier 1 影子 venv)"] --> S2["Stage 2: 隔離 Discovery 子行程\n(--discover 解析三軸與 -k 表達式)"]
    S2 --> L{"--list?"}
    L -- "是" --> END1["立即回傳清單與元資料"]
    L -- "否" --> P1["Stage 3A: Parallel Phase\n(ThreadPoolExecutor 並發派發 Worker)"]
    P1 --> P2["Stage 3B: Serial Phase\n(Stress / Perf / Manual / 獨佔能力)"]
    P2 --> S4["Stage 4: 完整日誌落檔\ncache://dev/test-logs/<mod>_latest.log"]
    S4 --> G["守門檢核: 反零執行假綠 + --perf 0-skip"]
    G --> C["清理通過沙盒 + 全域滾動修剪\n(失敗保留 max_kept_sandboxes=3)"]
```

### 3.1 閉包模板配給與影子 Tier 1 Venv (`dev/sandbox_provisioner.py`)

- **最小依賴閉包**：自宿主 `module://` 遞迴收集 `core` + 必填 `dependencies` + 已安裝之 `optional`，複製至 `_template_<mod>/.yscb/.modules/<dep>/` 時跳過 `tests/`，將受測 `@build.zip` 解包（展開 `configurable/*.tmpl` 至 `.yscb/config/<mod>/`），並複製 `yscb.host://yscb.py` 與隔離版 `yscb.config.json`。
- **條件式 Worker 克隆**：僅當執行單元包含需要 `TestRequirement.WORKSPACE` 之個案時，才由 `_template_<mod>` 複製獨立 Worker 沙盒；純 `LogicalTestFixture` 單元免拷貝工作台。
- **Tier 1 影子 Venv**：透過授權內核任務 `core.env.list` 匹配閉包環境（缺漏即報 `ENV_BUILD_FAILED` 引導 `yscb env repair`），由 `fast_materialize_shadow_venv()`（POSIX 直譯器符號連結、Windows 複製執行檔與 DLL，退回 `_NoSymlinkEnvBuilder`）建立輕量影子 `.venv/` 並以 `_yscb_host_venv.pth` 指向宿主 `site-packages`。
- **安全清理**：全數透過 `delete_sandbox_tree()` → `safe_rmtree_sandbox()` 後序迭代清理，遇符號連結或 NTFS Junction 僅解除連結本身而不穿透宿主目錄，且先解除唯讀位再刪檔。

### 3.2 Worker 執行橋接與 Auto-Contract 2.0 (`dev/testing/worker.py` & `contract.py`)

- **隔離啟動**：`dev/tester.py` 以 `-X utf8 -B -W error::ResourceWarning` 啟動子行程，注入 `YSCB_TEST_SANDBOX=1`、`YSCB_LOCALE=""`（清空宿主語系覆寫防沙盒穿透）、`YSCB_DEV_TEST_WORKER_CONTEXT_FILE` 與（非 `--network` 時）`YSCB_OFFLINE=1`。`worker.py` 將沙盒 `.modules/<target>` 與 `core` 置入 `sys.path`，並於 `sys.meta_path` **尾部**掛載唯讀 `_SandboxSdkMetaFinder` 解析 `yscb.<mod>.sdk`（不搶佔 `ProtectedModuleLoader` 置頂權）。
- **資源洩漏攔截**：`_UnitTestResult` 於每個測項前後掛載 `sys.unraisablehook` 並於 `stopTest()` 執行 `gc.collect()`，搭配 `LogicalTestFixture.tearDown()` 及 `AutoContractTestCase.test_client_local_load_and_close_clean` 形成三層防線。
- **`-k` 篩選剖析 (`filter_expr.py`)**：純遞迴下降剖析器（零 `eval`/`ast.parse`），支援 `not > and > or` 與括號，且僅將獨立詞視為運算子（避免 `order`/`android` 誤判）。
- **Auto-Contract 2.0**：`AutoContractTestCase` 繼承 `WorkspaceTestFixture` 並標記 `@contract_test`，自動驗證已安裝 `manifest.json` v2、編譯契約嚴格 JSON 結構、`YscbClient.local` 零 `ResourceWarning` 啟停，以及 `yscb --help` / `yscb <mod> --help` 渲染。

---

## 4. 宣告式變更集與 DAG 純淨發布引擎 (`dev/releaser.py`)

```mermaid
flowchart TD
    T["解析目標模組\n(單一或 --all 篩選含 .changes/ 之模組)"] --> DAG["compile_dag 僅依硬依賴 dependencies 拓撲排序\n(雙向 optional 不視為硬環；硬環拋 BUSINESS_FAILURE)"]
    DAG --> DEP{"上游依賴是否失敗?"}
    DEP -- "是" --> SKIP["級聯略過下游模組並回報失敗"]
    DEP -- "否" --> GATES["發布前預檢 Gates\nGate 1 靜態+契約 / Gate 2 .changes/ / Gate 3 單調性 / 選配 Gate 4 測試"]
    GATES --> DRY{"--dry-run?"}
    DRY -- "是" --> PREVIEW["回傳預覽結果 (零磁碟異動)"]
    DRY -- "否" --> MUT["穿隧寫入升版後 manifest.json"]
    MUT --> PKG["package_module_zip_bytes(for_release=True)\n排除 tests/ 且 ≤ 20 MiB"]
    PKG --> WZIP["穿隧寫入 module.release://<mod>/<ver>.zip"]
    WZIP --> WIDX["穿隧更新 module.release://<mod>/index.json\n套用選配 ReleaseRetentionConfig 二維視窗"]
    WIDX --> COMMIT["不可逆提交點 (committed = True)\n提交前任一失敗 -> finally 刪半成品 zip 並還原 manifest.json"]
    COMMIT --> POST["提交後收尾: 刪 .changes/、刪超窗舊 zip\n發射 ordered DEV_MODULE_RELEASED_EVENT"]
    POST --> SYNC{"全部成功且 --sync-launcher?"}
    SYNC -- "是" --> LCH["穿隧複製 yscb.py 並產出 yscb.py.sha256"]
    SYNC -- "否" --> DONE["回傳 ReleaseModuleOutput"]
    LCH --> DONE
```

- **單次折疊演算法 (`_fold_changes`)**：聚合 `<mod>/.changes/*.json` 計算單次遞增之 `SemVer4`（`major > minor > patch > revision`；`critical > recommended > optional`；依檔名保序去重以 `"; "` 串接摘要）。
- **不可逆提交點與回滾邊界**：`_release_single_module()` 以 `committed = True` 標記 `manifest.json`、`<ver>.zip` 與 `index.json` 三者落盤完成；之前失敗一律於 `finally` 刪除半成品並還原 `manifest.json`，之後只執行不可逆後置收尾與事件發射。
- **二維留存視窗 (`_apply_retention_window`)**：在套用 `max_triplets` × `max_revisions_per_triplet` 淘汰視窗時，先保留所有 `status == "active"`（含 `yanked: true`）版本參與計算，超窗者標為 `pruned` 並刪除實體 `.zip`，再於頂層 `versions` 清單剔除 `yanked: true`。

---

## 5. `contributes/core.json` 唯讀空間與 `gated_allow_rules`

| 貢獻區塊 | 宣告內容 | 執行期效果 |
| :--- | :--- | :--- |
| `uri_schemes.module.release` | `target_uri = "yscb://release"` | 掛載 `module.release://` 獨立發布空間並標記 `dev` 為原生提供者 |
| `spaces.readonly` | `entries`: `["module.release://", "module.source://"]`<br>`include`: `["module.release://**", "module.source://*/manifest.json"]` | 阻擋一般任務誤寫已發布產物與模組清單（觸發 `READONLY_VIOLATION`）；僅 `dev` 經 `ScopedVfs.*_through_readonly()` 穿隧寫入並重鎖 |
| `gated_allow_rules` | `dev.install_local_build`、`dev.bump_dry_run`（精確正則見 [spec.md §3](./spec.md#3-track-a-本地熱部署白名單-gated_allow_rules)） | 安裝 `dev` 時自動放行純本機 `@build` 熱部署與零寫入 `dev bump --dry-run` 免權杖直通，其餘一律 Fail-Closed 退回 `GATED` |
| `health_checks.source_hygiene` | `task_id = "dev.health_check"`、`supports_remote = false`、`timeout_sec = 5.0` | 向 `yscb doctor` 註冊 `dev` 模組純本地唯讀源碼健康探針 |
