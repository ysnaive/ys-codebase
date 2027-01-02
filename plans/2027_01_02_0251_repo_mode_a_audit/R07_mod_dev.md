# 專題調研與分析報告：`dev` 模組全量源碼與測試套件 Mode A 靜態審計 (R07)

> **調研主題**：YS-Codebase 2.0 `yscb/source/dev/` 全量生產源碼（21 檔 Python + 5 檔契約組態）與測試套件（8 檔 Python）之 `Mode A` 唯讀靜態品質審計（`/code-audit`）與測試純化審計（`/test-audit`）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  - 本報告為全倉 `Mode A`（允許破壞性清理與單一入口收斂）唯讀品質審計之 **Shard R07**，負責官方開發者工具鏈模組 `dev`（Tier 0 純標準庫與純 `core.surface.sdk` 邊界，涵蓋 `dev create`、`dev check`、`dev build`、`dev test`、`dev change`、`dev manifest`、`dev release-check`、`dev bump`、`dev index-patch`、`dev.health_check` 及跨模組公開門面 `yscb.dev.sdk` 與 `dev.testing`）。
  - 核心目標為在不修改任何倉儲檔案之前提下，逐行檢視 100% 受託檔案，以雙重靜態查證（`python yscb.py ast refs` + `python yscb.py ast grep`）定位純 SDK 邊界繞過、進程級可變快取、無狀態假實例方法、`S2` 一行轉發空殼、跨檔重複骨架、深層巢狀與長參數元組傳遞，並針對 `tests/` 8 支測試檔產出 `T-01`～`T-06` 氣味診斷與檔案／方法級 1:1 收斂映射表。
- **調研範疇與約束條件**：
  - **生產程式碼範疇（100% 覆蓋，共 21 支 `.py` 檔 / 11,475 LOC + 5 支宣告／組態檔）**：
    - 頂層門面與宣告：`yscb/source/dev/module_entry.py`（342L）、`yscb/source/dev/sdk.py`（770L）、`yscb/source/dev/manifest.json`（22L）、`yscb/source/dev/contributes/core.json`（39L）、`yscb/source/dev/contributes/agents-workflow.json`（26L）、`yscb/source/dev/configurable/config.project.json.tmpl`（43L）、`yscb/source/dev/.yscbignore`（7L）。
    - 核心工具鏈引擎：`yscb/source/dev/dev/__init__.py`（3L）、`yscb/source/dev/dev/_prof.py`（11L）、`yscb/source/dev/dev/models.py`（159L）、`yscb/source/dev/dev/scaffold.py`（141L）、`yscb/source/dev/dev/discovery.py`（305L）、`yscb/source/dev/dev/builder.py`（288L）、`yscb/source/dev/dev/ast_rules.py`（1,557L）、`yscb/source/dev/dev/checker.py`（2,689L）、`yscb/source/dev/dev/sandbox_provisioner.py`（647L）、`yscb/source/dev/dev/tester.py`（935L）、`yscb/source/dev/dev/releaser.py`（1,163L）。
    - 公開測試工具包（`dev.testing`）：`yscb/source/dev/dev/testing/__init__.py`（103L）、`yscb/source/dev/dev/testing/assertions.py`（154L）、`yscb/source/dev/dev/testing/contract.py`（70L）、`yscb/source/dev/dev/testing/filter_expr.py`（181L）、`yscb/source/dev/dev/testing/fixtures.py`（421L）、`yscb/source/dev/dev/testing/requirements.py`（454L）、`yscb/source/dev/dev/testing/sandbox.py`（468L）、`yscb/source/dev/dev/testing/worker.py`（614L）。
  - **測試程式碼範疇（100% 覆蓋，共 8 支 `.py` 檔 / 4,506 LOC / 13 個測試類別 / 83 個測試方法）**：
    - `yscb/source/dev/tests/__init__.py`（1L）、`test_scaffold.py`（81L）、`test_sdk.py`（175L）、`test_builder.py`（331L）、`test_testing_kit.py`（502L）、`test_runner.py`（592L）、`test_release.py`（1,135L）、`test_checker.py`（1,689L）。
  - **生命週期模式與硬性紅線**：鎖定 `` `[Mode A]` ``（允許移除相容別名、轉發空殼與零引用公開輔助方法，須同步列出全倉 `file:line` 呼叫端更新清單）；嚴格遵守四大反過度設計護欄與 `S6` **三大禁拆守門（Three No-Split Gates）**，絕不以 LOC 為由強拆共享上下文之線性規則管線或自指紋引擎檔案。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 模組拓撲、純 SDK 邊界與三大禁拆守門評估 (Meso Architecture & Three No-Split Gates)

1. **模組內單向依賴 DAG（ADP 驗證結果：零循環依賴）**：
   - 契約底層：`sdk.py`（純 stdlib + `core.surface.sdk(.advanced)`）→ `dev/models.py`（唯一轉匯層 + 內部 `CORE_COMPILE_CONTRACTS_REF`）。
   - 工具鏈層：`module_entry.py` → `{scaffold, releaser → tester → sandbox_provisioner → builder → checker → ast_rules → discovery → models}` + `_prof.py`。
   - 測試框架層：`dev/testing/__init__.py` → `{contract → fixtures → {assertions, requirements, sandbox}, filter_expr}`；`dev/testing/worker.py` 為獨立子行程入口。
   - **方法內延遲匯入正當性核驗**：`module_entry.py` 各 `@task` 方法內之延遲匯入係確保唯一 `DispatchMode.HYBRID` 熱任務 `dev.health_check` 與契約探測免於預載 7,000+ 行冷態 AST／發布引擎；`dev/testing/worker.py`（`L35, L264-267, L573`）之方法內匯入則因該檔以獨立子行程直跑，須先由 `main()` 執行 `_bootstrap_worker_sys_path()` 掛載沙盒 `@build` 路徑後方能解析 `core.*` 與 `dev.testing.*`。兩者均屬合法架構隔離邊界，**全模組 0 循環依賴**。
2. **純 SDK 邊界與宿主 I/O 橋接核驗**：
   - 全 21 支生產 `.py` 檔之靜態 `import` 100% 僅依賴 Python 3.11+ 標準庫與 `core.surface.sdk` / `core.surface.sdk.advanced`，且 `sdk.py`、`configurable/config.project.json.tmpl` 與 `yscb/config/dev/config.project.json` 三處 `rule_overrides["dev"]` 豁免清單完全一致。
   - **唯一越界缺口（見 `P1-01`）**：`dev/testing/fixtures.py:L283-284` 透過動態字串 `importlib.import_module("core.surface.bootstrap")` 載入 `core` 私有套件，且 `dev/ast_rules.py` 未將 `importlib.import_module` 納入 `FORBIDDEN_DYNAMIC_REFLECTION` 攔截範圍。
3. **`S6` 三大禁拆守門（Three No-Split Gates）核驗**：
   - `dev/ast_rules.py`（1,557L）與 `dev/checker.py`（2,689L）同屬共享單一上下文（`SourceAuditContext` / `_ModuleAuditContext`）與單一違規累加器（`findings` / `issues`）之線性靜態規則管線（命中 **Gate 2**），且受 `_PY_AUDIT_ENGINE_URIS`（`checker.py:L1564-1568`）源碼內容自指紋雜湊保護（命中 **Gate 3**）——**嚴禁按 LOC 強行拆檔**。
   - `dev/models.py`（159L）為 `dev.md` §2 明定之 `_yscb_v2_sdk_*` 單一類別身分轉匯樞紐——**嚴禁刪除或繞過**。
   - `dev/contributes/core.json` 之 `/readonly` 鎖（`module.release://**`、`module.source://*/manifest.json`）與兩條最小權限 `gated_allow_rules` 正則完全符合 Fail-Closed 安全不變量。

### 2.2 全量生產檔案覆蓋矩陣 (100% File Coverage Matrix)

| 檔案路徑（相對於倉儲根目錄） | 非空 LOC | 職責角色與純 SDK／豁免邊界 | 審計結論與命中編號 |
| :--- | :---: | :--- | :--- |
| `yscb/source/dev/manifest.json` | 22 | 模組 v2 清單（Tier 0，僅依賴 `core >=2.0.1.0`） | `Pass`（局部潤飾 `P2-03`） |
| `yscb/source/dev/contributes/core.json` | 39 | `module.release` URI、`/readonly` 保護與 2 條 Fail-Closed `gated_allow_rules` | `Pass`（100% 合規） |
| `yscb/source/dev/contributes/agents-workflow.json` | 26 | `manual-yscb-dev` 技能包與 3 處插槽投射宣告 | `Pass`（100% 合規） |
| `yscb/source/dev/configurable/config.project.json.tmpl` | 43 | `config://dev` 預設組態範本（與 `sdk.py` 及倉儲組態三方同步） | `Pass`（100% 合規） |
| `yscb/source/dev/.yscbignore` | 7 | 打包與掃描預設忽略規則 | `Pass`（100% 合規） |
| `yscb/source/dev/module_entry.py` | 342 | 14 支 `COLD_ONLY` CLI 任務與 1 支 `HYBRID` `dev.health_check` 門面 | `P1-05`, `P1-06`, `P2-03` |
| `yscb/source/dev/sdk.py` | 770 | `yscb.dev.sdk` 純契約公開 DTO、`DevConfig`、14 個 `TaskRef` 與事件 | `Pass`（100% 純契約 SSOT） |
| `yscb/source/dev/dev/__init__.py` | 3 | 內部套件空匯出標記 | `Pass` |
| `yscb/source/dev/dev/_prof.py` | 11 | 容納測試替身之零開銷 `prof_scope` 輔助器 | `Pass` |
| `yscb/source/dev/dev/models.py` | 159 | `yscb.dev.sdk` 單一身分轉匯層與 `CORE_COMPILE_CONTRACTS_REF` | `P1-05`（收斂內部 `CORE_ENV_LIST_REF`） |
| `yscb/source/dev/dev/scaffold.py` | 141 | `dev create` 純 `ScopedVfs` 模組骨架生成器 | `P1-05`（保留字集合重複） |
| `yscb/source/dev/dev/discovery.py` | 305 | 源碼模組探索、`.yscbignore` 預編譯匹配與部分 PEP 503/440 工具 | `P1-02`, `P1-05` |
| `yscb/source/dev/dev/builder.py` | 288 | `dev build`（含 `--release`）契約編譯與確定性記憶體 Zip 封裝 | `P1-05`, `P1-06` |
| `yscb/source/dev/dev/ast_rules.py` | 1,557 | 純記憶體 Python AST / `symtable` / `tokenize` / 啟動器靜態規則引擎 | `P1-01`, `P1-07` |
| `yscb/source/dev/dev/checker.py` | 2,689 | 47 條通用合規規則、Manifest v2、兩層快取與外部驗證器引擎 | `P1-02`, `P1-05`, `P1-06`, `P1-08`, `P2-02` |
| `yscb/source/dev/dev/sandbox_provisioner.py` | 647 | 單模組依賴閉包模板沙盒、影子 Tier 1 `.venv` 與滾動清理 | `P1-04`, `P1-05`, `P2-02` |
| `yscb/source/dev/dev/tester.py` | 935 | 四階段 Parallel/Serial 測試調度器（豁免 `FORBIDDEN_UNMANAGED_THREAD`） | `P1-05`, `P1-06` |
| `yscb/source/dev/dev/releaser.py` | 1,163 | `.changes/`、唯讀 `manifest.json` 穿隧、DAG 發布交易與 `index-patch` | `P1-06`, `P1-09` |
| `yscb/source/dev/dev/testing/__init__.py` | 103 | `dev.testing` 公開測試工具集靜態匯出門面 | `P1-04`（收斂過度匯出內部常數） |
| `yscb/source/dev/dev/testing/assertions.py` | 154 | `TaskOutcome`、`YscbError`、`CliRunResult` 與 `@dataclass` 強型別斷言 | `Pass`（保留為唯一斷言入口） |
| `yscb/source/dev/dev/testing/contract.py` | 70 | `AutoContractTestCase` 內建 4 項沙盒動態契約測試 | `P1-04`（同步更新 `assert_cli_ok` 呼叫） |
| `yscb/source/dev/dev/testing/filter_expr.py` | 181 | `-k` 布林篩選詞法與遞迴下降剖析器（零 `eval`） | `P2-01` |
| `yscb/source/dev/dev/testing/fixtures.py` | 421 | 三層測試基類（豁免 `HOST_PATHLIB` / `DYNAMIC_REFLECTION`） | `P1-01`, `P1-04`, `P2-02` |
| `yscb/source/dev/dev/testing/requirements.py` | 454 | 三軸宣告裝飾器、門禁、`StressTestGuard`、`PerformanceAssert` | `P1-03`, `P1-04`, `P2-01` |
| `yscb/source/dev/dev/testing/sandbox.py` | 468 | Worker 上下文守門、`safe_rmtree_sandbox`、高速沙盒 I/O 與隔離子行程 | `P1-04`, `P1-05`, `P2-02` |
| `yscb/source/dev/dev/testing/worker.py` | 614 | 隔離 Worker 子行程入口、`_SandboxSdkMetaFinder` 與 `_UnitTestResult` | `P2-01`, `P2-02` |

### 2.3 生產源碼靜態診斷總表 (D1-D5 Tiered Diagnostic Matrix)

本分片共檢出 `` `[P0]` `` **0 項**、`` `[P1]` `` **9 項**、`` `[P2]` `` **3 項**（無資源洩漏、無循環依賴、無靜默吞錯）：

| 編號 | 檔案與行號座標 | 維度 | 等級 | 靜態氣味與架構問題摘要 | 對應重構律 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| **`P1-01`** | `yscb/source/dev/dev/testing/fixtures.py:L140,L283-284`<br>`yscb/source/dev/dev/ast_rules.py:L942,L1060` | `D5` | `` `[P1]` `` | `WorkspaceTestFixture.client()` 以 `importlib.import_module("core.surface.bootstrap")` 動態偷渡私有 `core.*` 套件；且 `ast_rules.py` 漏檢 `importlib.import_module` 動態匯入。 | `S5`, `S6` |
| **`P1-02`** | `yscb/source/dev/dev/checker.py:L164,L195-196,L239-287,L341-383`<br>`yscb/source/dev/dev/discovery.py:L293-344` | `D1` / `D5` | `` `[P1]` `` | `checker.py` 殘留無鎖進程全域可變快取 `_PKG_DISTS_CACHE = {}`；PEP 503/440 規範校驗分裂於 `discovery.py` 與 `checker.py` 兩檔，迫使 `releaser.py` 反向耦合 `checker.py`。 | `S2`, `S5`, `S6` |
| **`P1-03`** | `yscb/source/dev/dev/testing/requirements.py:L495-527` | `D1` / `D4` | `` `[P1]` `` | `StressTestGuard.run_concurrent(self, ...)` 為零狀態假實例方法，與官方文件 `docs/dev/reference.md:L103` 及技能手冊宣告之靜態呼叫 `StressTestGuard.run_concurrent(...)` 失配（直呼即拋 `TypeError`）。 | `S2` |
| **`P1-04`** | `yscb/source/dev/dev/testing/fixtures.py:L196-257,L382-417`<br>`yscb/source/dev/dev/testing/sandbox.py:L69-71,L79-81,L93-95`<br>`yscb/source/dev/dev/testing/requirements.py:L63-65`<br>`yscb/source/dev/dev/testing/__init__.py:L32-36,L71-78`<br>`yscb/source/dev/dev/sandbox_provisioner.py:L37,L326` | `D2` | `` `[P1]` `` | `` `[Mode A]` `` 雙重驗證死碼、1 行 `S2` 轉發空殼與過度匯出：`LogicalTestFixture` 6 支 1 行斷言轉發空殼、`create_mock_package`（0 呼叫）、3 個未用 `HostPath` 屬性（0 呼叫）、死常數 `EXPLICIT_TEST_KINDS`（0 呼叫）、4 項內部常數過度匯出與 `_ENV_GROUP_RE` 1 行別名。 | `S2`, `S6` |
| **`P1-05`** | `yscb/source/dev/dev/checker.py:L126,L147-149,L168-178,L519-564,L993-1021,L2774-2781`<br>`yscb/source/dev/dev/sandbox_provisioner.py:L42-52,L168-236`<br>`yscb/source/dev/dev/testing/sandbox.py:L27,L255-299,L504-521`<br>`yscb/source/dev/dev/{builder,scaffold,tester}.py`、`module_entry.py:L376` | `D3` | `` `[P1]` `` | 跨檔重複契約與控制流骨架：(a) `_CoreEnvListReply`/`_CORE_ENV_LIST_REF` 雙份複製；(b) 生成契約檔名集合 3 處硬編碼、保留字與環境變數鍵重複；(c) Zip Slip + `configurable/*.tmpl` 解包邏輯雙份實作；(d) 實體 `os.scandir` 安全過濾迴圈 3 處重複；(e) `<name>` XOR `--all` 目標解析 4 處重複。 | `S3`, `S5` |
| **`P1-06`** | `yscb/source/dev/dev/checker.py:L472-497,L643-707,L1606-1628,L2483-2503`<br>`yscb/source/dev/dev/releaser.py:L786-821,L1091-1181` | `D4` | `` `[P1]` `` | `check_single_module` 高達 18 個鬆散參數，`DevCheckWarmCache` 以 9 元組／5 元組位置索引（`mf_memo[0..2]`、`mf_memo[3:]`）及單元素可變串列盒 `[None]` 傳遞快取狀態；`builder`/`tester` 跨檔取用私有 `_LazyPyAuditDiskCache`，而 `releaser` `--all` 漏接共用磁碟快取導致逐模組重讀重寫磁碟。 | `S3`, `S5` |
| **`P1-07`** | `yscb/source/dev/dev/ast_rules.py:L194-283,L877-1147,L1247-1353` | `D1` / `D3` | `` `[P1]` `` | `audit_python_source` 長達 271 行（含 14 個散落別名 `set[str]` 與 5～6 層巢狀分派）；`_scan_py311_fstring_backslashes_text` 巢狀深達 **7～8 層**；`_check_symtable._walk` 巢狀達 5 層。 | `S1`, `S4`, `S5` |
| **`P1-08`** | `yscb/source/dev/dev/checker.py:L636-911,L2300-2392,L2624-2762` | `D1` / `D3` | `` `[P1]` `` | `_validate_manifest_v2` 長達 276 行（5 層巢狀且冷熱路徑重複 25 行 `entry_exists` 檢核）；`check_workspace_launcher`（139L）重寫 `_audit_py_entry` 兩層快取骨架且雜湊演算法無故分歧（`sha256` vs `blake2b-16`）。 | `S1`, `S3` |
| **`P1-09`** | `yscb/source/dev/dev/releaser.py:L489-542,L856-922,L925-1076,L1184-1274` | `D1` / `D3` | `` `[P1]` `` | `_release_single_module`（152L）混雜預檢、回滾交易寫入與提交後清理／事件發射；`_update_release_index_tunneled` 與 `patch_release_index` 重複 `index.json` 排序序列化尾部；`update_manifest_dep` 分支寫回重複。 | `S1`, `S3` |
| **`P2-01`** | `yscb/source/dev/dev/testing/filter_expr.py:L19`<br>`yscb/source/dev/dev/testing/worker.py:L30`<br>`yscb/source/dev/dev/testing/requirements.py:L442-454` | `D5` | `` `[P2]` `` | `_OP_KINDS` 為未凍結 `dict[str, str]`、`_MOD_PKG_RE` 缺 `Final` 標註；`_probe_symlink_capability` 於同一 Worker 內對每個 `@requires(SYMLINK)` 測項重複建刪磁碟暫存目錄與符號連結。 | `S5` |
| **`P2-02`** | `yscb/source/dev/dev/testing/worker.py:L458-459`<br>`yscb/source/dev/dev/checker.py:L355,L371`<br>`yscb/source/dev/dev/sandbox_provisioner.py:L507`<br>`yscb/source/dev/dev/testing/fixtures.py:L273-275` | `D5` | `` `[P2]` `` | 散落魔術常數（`16384`、`16`、`300`）；`WorkspaceTestFixture.setUp` 先 `mkdtemp` 建立空目錄旋即在 `clone_sandbox_dir` 內 `safe_rmtree_sandbox` 刪除重建，且於複製成功後才登記 `_ephemeral_dirs`。 | `S4`, `S5` |
| **`P2-03`** | `yscb/source/dev/manifest.json:L5,L19`<br>`yscb/source/dev/module_entry.py:L327` | `D5` | `` `[P2]` `` | `manifest.json` 與 `DevModule.description` 描述字串微幅漂移，且 `manifest.json["release"]["summary"]` 仍停留於早期草創摘要。 | `S5` |

### 2.4 無損重構處方與雙重驗證全倉影響半徑 (Lossless S1-S6 Prescriptions & Dual-Verified Blast Radius)

#### 1. `P1-01`（`D5` 純 SDK 邊界修補與 `importlib.import_module` 靜態守門補強）
- **實證問題**：`dev/testing/fixtures.py:L283-284` 為使獨立 Worker 行程中之 `YscbClient.local(...)` 取得 `_SdkBootstrapRegistry` 工廠註冊，直接呼叫 `importlib.import_module("core.surface.bootstrap")` 穿透 `core` 私有套件邊界；且 `dev/ast_rules.py` 雖追蹤 `importlib_aliases`（`L895, L942`），卻僅攔截 `importlib.reload`（`L1060`），未攔截 `importlib.import_module` 或 `from importlib import import_module`，形成純字串動態私庫匯入盲區。此外 `fixtures.py:L140` 使用 `hasattr(self, "_worker_ctx")` 觸發反射豁免依賴。
- **無損處方**：
  1. 於 `core.surface.sdk.advanced` 提供正式公開冪等啟動鉤子（如 `ensure_local_sdk_bootstrap() -> None`），由 `WorkspaceTestFixture.client()` 透過純 SDK 匯入呼叫，徹底移除 `"core.surface.bootstrap"` 字串耦合；並於 `LogicalTestFixture` 類別層級宣告 `_worker_ctx: Optional[WorkerContext] = None`，將 `L140` 改為 `if self._worker_ctx is not None:`。
  2. 於 `dev/ast_rules.py` 將 `from importlib import import_module` 與 `<importlib_alias>.import_module(...)` 納入 `FORBIDDEN_DYNAMIC_REFLECTION` 規則（先核查全倉受管模組之合法動態載入點並補齊 `rule_overrides` 後啟用，確保 `dev check --all --strict` 100% 零誤殺）。

#### 2. `P1-02`（`D1`/`D5` 拔除進程全域 `_PKG_DISTS_CACHE` 並收斂 PEP 503/440 純函式至 `discovery.py`）
- **無損處方**：將 `checker.py:L164` 之 `_PKG_DISTS_CACHE` 遷入 `DevCheckWarmCache` 實例欄位（隨 `ScopedVfs` 生命週期自動輪換清空，消除跨 `YscbClient` 實例污染與 `test_checker.py:L774,L811` 手動 `.clear()` 耦合）；將零狀態純函式 `has_control_chars`、`normalize_pip_key`、`is_valid_pip_spec` 及 `_ARCHIVE_SPEC_SUFFIXES` 移入 `dev/discovery.py`，使 PEP 503/440 詞法與校驗單一收斂於 `discovery.py`，解除 `releaser.py` 對 `checker.py` 之匯入依賴。

#### 3. `P1-03`（`D1`/`D4` `StressTestGuard.run_concurrent` `S2` 靜態化與文件契約對齊）
- **無損處方**：將 `dev/testing/requirements.py:L498` 之 `StressTestGuard.run_concurrent` 改為 `@staticmethod def run_concurrent(fn: Callable[[int, int], None], *, workers: int = 4, iterations: int = 10) -> None:`，與同檔 `TestRequirementGate.evaluate` 及 `PerformanceAssert.*` 完全一致，修復照表呼叫 `StressTestGuard.run_concurrent(...)` 拋出 `TypeError` 之缺陷。
- **全倉雙重驗證同步更新點（`ast refs` + `ast grep` 合計 4 處）**：
  - `yscb/source/dev/tests/test_testing_kit.py:L262, L264, L306`（`StressTestGuard().run_concurrent` → `StressTestGuard.run_concurrent`）
  - `yscb/source/dev/tests/test_runner.py:L58`（內嵌字串樣本同步更新為 `StressTestGuard.run_concurrent`）

#### 4. `P1-04`（`D2` `` `[Mode A]` `` 雙重驗證死碼刪除、1 行 `S2` 轉發空殼收斂與公開門面精簡）

以下每一項刪除或收斂均已透過 `python yscb.py ast refs` 與 `python yscb.py ast grep` 掃描全倉 685 檔確認精確影響半徑：

| 目標符號與定義座標 | 類型 | 全倉程式碼／測試引用數 | `` `[Mode A]` `` 處置與同步更新清單（`Callers to Update in Sync`） |
| :--- | :---: | :---: | :--- |
| `LogicalTestFixture.assert_outcome_error` / `assert_cli_fail` / `assert_dataclass_equal`<br>(`yscb/source/dev/dev/testing/fixtures.py:L200-209,L231-257`) | 1 行 `S2` 轉發空殼 | **0** | **直接刪除**；同步移除 `docs/dev/reference.md:L89` 對基類轉發方法之描述，統一由 `from dev.testing import assert_*` 提供。 |
| `LogicalTestFixture.assert_outcome_ok` / `assert_yscb_error` / `assert_cli_ok`<br>(`yscb/source/dev/dev/testing/fixtures.py:L196-198,L211-229`) | 1 行 `S2` 轉發空殼 | **32**（跨 4 檔） | **刪除 1 行轉發空殼**，統一收斂至全倉 580+ 處已採用之 `assertions.py` 頂層純函式，同步更新全倉唯一 32 處呼叫點：<br>• `yscb/source/dev/dev/testing/contract.py:L71, L84`（改呼叫 `assert_cli_ok(self, ...)`）<br>• `yscb/source/dev/tests/test_runner.py:L529`（改呼叫 `assert_yscb_error(self, ...)`）<br>• `yscb/source/vscode-support/tests/test_jsonc_and_projector.py:L207, L234, L242, L247, L254, L272, L298, L302, L304, L326, L331, L341, L343, L344, L361, L364, L375, L386, L388, L468`（共 20 處，匯入並改呼叫 `assert_outcome_ok(self, ...)`）<br>• `yscb/source/vscode-support/tests/test_ext_synthesizer.py:L438, L444, L448, L496, L517, L534, L575, L592, L611`（8 處 `assert_outcome_ok` + `L444` 1 處 `assert_cli_ok`）<br>• `docs/dev/reference.md:L89` |
| `WorkspaceTestFixture.create_mock_package`<br>(`yscb/source/dev/dev/testing/fixtures.py:L382-417` 及 `L22` `import zipfile`) | 0-ref 死方法 | **0** | **直接刪除**（36 行）；同步清理文件引用：`docs/dev/reference.md:L90`、`yscb/source/dev/assets/skills/manual-yscb-dev/references/testing_and_sandbox.md:L30`。 |
| `SandboxEnv.host_path` / `SandboxEnv.project_host_path` / `CleanRoomEnv.root_host_path`<br>(`yscb/source/dev/dev/testing/sandbox.py:L69-71,L79-81,L93-95`) | 0-ref 死屬性 | **0**（含文件 0 引用） | **直接刪除**（保留唯一有實質呼叫之 `SandboxEnv.yscb_root_host_path` 於 `fixtures.py:L285`）。 |
| `EXPLICIT_TEST_KINDS`<br>(`yscb/source/dev/dev/testing/requirements.py:L63-65`、`testing/__init__.py:L33,L72`) | 0-ref 死常數 | **0** | **刪除公開匯出**，並於 `requirements.py` 讓 `_KindDecl` 直接由 `kind in _EXPLICIT_TEST_KINDS` 推導 `explicit`（消除各裝飾器重複手寫 `explicit=True/False`），同步更新 `docs/dev/reference.md:L99`。 |
| `HEAVY_LOGICAL_CONFLICT_REQUIREMENTS` / `EXCLUSIVE_REQUIREMENTS` / `SERIAL_TEST_KINDS` / `ParametrizeSpec`<br>(`yscb/source/dev/dev/testing/__init__.py:L32,L34-36,L71,L74,L76,L78`) | 過度匯出內部實作常數／DTO | 外部 **0**（僅模組內 `requirements.py` / `fixtures.py` 使用） | **自 `dev.testing.__all__` 移除並改為模組內部符號**，縮小公開測試 API 表面積；同步更新 `docs/dev/reference.md:L99-100`。 |
| `_ENV_GROUP_RE = VENV_GROUP_RE`<br>(`yscb/source/dev/dev/sandbox_provisioner.py:L37,L326`) | 1 行冗餘別名 | 僅本檔 `L326` **1** 處 | **直接刪除別名**，`L326` 直接使用已匯入之 `VENV_GROUP_RE`。 |

#### 5. `P1-05`（`D3` 跨檔重複契約、常數與 Zip／`scandir`／CLI 目標解析骨架統一收斂）
- **無損處方（`S3`/`S5` 含 20% 差異保護守門）**：
  1. **內部系統任務契約單一化**：將 `checker.py:L168-178` 與 `sandbox_provisioner.py:L42-52` 逐字重複之 `_CoreEnvListReply` 及 `_CORE_ENV_LIST_REF` 提煉至 `dev/models.py`（命名為 `CoreEnvListReply` 與 `CORE_ENV_LIST_REF`，與既有 `CORE_COMPILE_CONTRACTS_REF` 同構，同步更新 `tests/test_runner.py:L415`）。
  2. **跨檔常數單一真理來源（SSOT）**：
     - 於 `dev/models.py` 定義 `GENERATED_CONTRACT_PATHS: Final[tuple[str, ...]] = ("tasks.index.json", "config.schema.json", "contributes/_schema.json")`，統一供 `module_entry.py:L376`、`checker.py:L147-149` 與 `builder.py:L53-59` 共用。
     - 於 `dev/discovery.py` 定義 `RESERVED_NON_MODULE_IDS` 與 `SCAFFOLD_RESERVED_MODULE_IDS = RESERVED_NON_MODULE_IDS | {"core"}`，消除 `checker.py:L126` 與 `scaffold.py:L17` 雙份手寫清單。
     - `dev/tester.py:L56` 直接匯入 `dev.testing.sandbox.WORKER_CONTEXT_ENV_KEY`；並抽取共用 Python 子行程旗標前綴 `("-X", "utf8", "-B", "-W", "error::ResourceWarning")` 供 `tester.py:_build_worker_argv` 與 `testing/sandbox.py:build_python_cli_argv` 複用。
  3. **Zip Slip 與 `configurable/*.tmpl` 解包規則抽取（20% 差異守門）**：於 `dev/testing/sandbox.py` 提煉純函式 `validate_safe_zip_member(raw_name: str) -> Optional[PurePosixPath]` 與 `resolve_configurable_tmpl_rel(rel_posix: str) -> Optional[str]`，供 `fast_extract_zip_bytes`（拋 `ValueError`）與 `sandbox_provisioner.py:extract_zip_bytes_to_vfs`（捕捉 `ValueError` 轉譯為 `YscbError(ErrorCode.SECURITY_GATED, ...)`）共用，100% 保留雙路徑之錯誤碼與「目標組態檔已存在時不覆寫」語意。
  4. **實體 `os.scandir` 安全走訪與 `<name>` XOR `--all` 目標解析收斂**：於 `dev/discovery.py` 提煉 `iter_safe_scandir_entries(dir_path: str)`（封裝原子暫存檔過濾、`is_valid_vfs_segment`、`follow_symlinks=False` 與符號連結／重解析點攔截）供 `discovery.py:L94`、`checker.py:L522`、`checker.py:L993` 三處複用；並提煉 `validate_single_or_all_target(name: Optional[str], all_flag: bool, *, cmd_hint: str)` 統一 `checker.py`、`builder.py`、`tester.py`、`releaser.py` 四處入口參數檢核。

#### 6. `P1-06`（`D4` `check_single_module` 18 參數收斂、強型別快取紀錄與 `releaser` 批次磁碟快取補齊）
- **無損處方（`S3`/`S5`）**：
  1. 以 `@dataclass(frozen=True, slots=True)` 定義具名快取項目 `_StatMemoEntry(mtime_ns, size_bytes, ino, content_sig)`、`_ManifestMemoEntry(...)` 與 `_SchemaMemoEntry(...)`，徹底取代 `DevCheckWarmCache` 內易碎之 9 元組／5 元組位置索引（`mf_memo[0..2]`、`mf_memo[3:]`、`sc_memo[3]`）與單元素串列盒 `shared_envs_cache: list[...] = [None]`。
  2. 將 `DevModule` 上分散之 `_py_audit_cache`、`_py_stat_memo`、`_check_warm_cache` 與批次執行期之 `_LazyPyAuditDiskCache` 及 `shared_*_cache` 封裝為公開型別 `DevAuditSession`（附 `with session.batch_scope(ctx):` 自動單次延遲載入與 `flush` 磁碟快取），使 `check_single_module` 簽章自 **18 個參數收斂至 5 個**，消除 `builder.py`／`tester.py` 跨檔匯入私有 `_LazyPyAuditDiskCache`，並讓 `releaser.py` 之 `check_releases` 與 `release_modules --all` 共享單次磁碟快取讀寫。

#### 7. `P1-07`（`D1`/`D3` `ast_rules.py` 271 行巨型函式階段拆解與 7 層巢狀攤平）
- **無損處方（`S1`/`S4`/`S5`）**：
  1. 將 `audit_python_source`（`L877-1147`，271L）內 14 個局部可變別名集合收斂為不可變 `@dataclass(frozen=True, slots=True) class _ImportAliases`，拆分為 `_collect_import_aliases(all_nodes)`、`_audit_import_stmt(...)`、`_audit_attribute_access(...)`、`_audit_call_and_mutation(...)` 四個語意階段函式，主流程縮減至 ~35 行且巢狀嚴格 `<= 3` 層。
  2. 將 `_scan_py311_fstring_backslashes_text`（`L1247-1353`，巢狀深達 7～8 層）抽取 `_scan_fstring_literal(...)` 與 `_scan_fstring_interpolation(...)` 兩個詞法子階段，並以早期衛句（Guard Clauses）攤平 `_check_symtable._walk`（`L228-281`）之 5 層巢狀至 `<= 3` 層。

#### 8. `P1-08`（`D1`/`D3` `checker.py` `_validate_manifest_v2` 階段拆解與單檔快取稽核骨架統一）
- **無損處方（`S1`/`S3`）**：
  1. 將 `_validate_manifest_v2`（`L636-911`，276L）拆解為 `_try_resolve_warm_manifest(...)`、`_check_manifest_entry_target(...)`（消除 `L657-686` 熱路徑與 `L758-773` 冷路徑重複 25 行之 `entry_exists` 檢核）、`_validate_manifest_fields(...)` 與 `_build_parsed_manifest_info(...)`。
  2. 將 `check_workspace_launcher`（`L2624-2762`）與 `_audit_py_entry`（`L2300-2392`）重複之「`stat_memo` 命中 → `_lookup_py_audit_cache` → `read_bytes` + UTF-8 解碼 → 規則回呼 → `_store_py_audit_cache` + `_store_stat_memo_entry`」抽取為共用輔助器 `_audit_cached_py_target(...)`，統一採用 `blake2b(digest_size=16)` 內容指紋。

#### 9. `P1-09`（`D1`/`D3` `releaser.py` 發布交易階段化與 `index.json`／依賴寫回去重）
- **無損處方（`S1`/`S3`）**：
  1. 將 `_release_single_module`（`L925-1076`，152L）拆分為預檢／`--dry-run` 短路、`_commit_release_artifacts(...)`（封裝 `manifest.json` + `<ver>.zip` + `index.json` 寫入與 `committed` 前失敗原子回滾）及 `_finalize_committed_release(...)`（提交後 `.changes/` 清理、超窗 `.zip` 刪除與 `DEV_MODULE_RELEASED_EVENT` 發射），100% 維持 `committed = True` 不可逆提交點語意。
  2. 抽取 `_write_canonical_release_index(ctx, mod_id, description, releases_map)` 供 `_update_release_index_tunneled`（`L899-921`）與 `patch_release_index`（`L1249-1265`）共用；並抽取 `_commit_sorted_manifest_field(...)` 收斂 `update_manifest_dep`（`L499-542`）之重複排序與唯讀穿隧寫回尾部。

#### 10. `P2-01` ～ `P2-03`（`D5` 局部常數凍結、符號連結探測快取與清單描述對齊）
- **`P2-01`**：`filter_expr.py:L19` `_OP_KINDS` 改用 `Final[Mapping[str, str]] = MappingProxyType(...)`；`worker.py:L30` `_MOD_PKG_RE` 補齊 `: Final[re.Pattern[str]]`；`requirements.py:L442` `_probe_symlink_capability` 於 Worker 行程內按探測根目錄快取布林結果，避免重複磁碟建刪。
- **`P2-02`**：將 `worker.py:L458-459` 之 `16384`、`checker.py:L355,L371` 之 `16`、`sandbox_provisioner.py:L507` 之 `300` 提升為具名 `Final[int]` 常數；`fixtures.py:L273-275` 於呼叫 `clone_sandbox_dir` 前先將 `iso_root` 加入 `self._ephemeral_dirs`，並令 `clone_sandbox_dir` 使用 `shutil.copytree(..., dirs_exist_ok=True)` 免除無謂之先建後刪。
- **`P2-03`**：透過 `dev manifest set dev --description ...` 對齊 `manifest.json` 與 `DevModule.description` 文案，並更新過時之草創 `release.summary`。

### 2.5 反向反詰與假陽性排除紀錄 (Adversarial Falsification & Preserved Invariants)

1. **`yscb/source/dev/sdk.py` 全數 46 項公開匯出（保留 100%，零誤刪）**：雖然 `BuiltModuleRecord`、`CheckSeverity`、`ModuleChangesSummary` 等回應子結構在外部模組無直接 `import`，但均為 `DEV_*_REF` 強型別 `TaskRef` 編解碼契約與 `yscb.dev.sdk.__all__` 公開門面組件（由 `core` codec 反射消費），刪除將破壞 `TaskRef` 型別契約，故全數保留。
2. **`dev.testing.match_filter_expr`（保留）**：雖僅 `tests/test_testing_kit.py` 呼叫，但為 `docs/dev/reference.md:L103` 明文公開之單次便利 API（僅 4 行無狀態委派 `compile_filter_expr`），無維護負擔，予以保留。
3. **`checker.py` `_RELEASE_ALLOWED_KEYS` 同時容納 `type` 與 `release_type`（保留）**：經跨模組核驗 `yscb/source/core/core/metadata/config/manifest.py:L52,L387-397`，微內核 `ReleaseMeta` 正式支援該二擇一欄位契約，並非廢棄遺留分支。
4. **`releaser.py` 二維保留視窗對 `yanked: true` 版本之計數順序（保留）**：`_update_release_index_tunneled`（`L884-904`）先將所有 `status == "active"`（含 `yanked: true`）納入 `_apply_retention_window` 修剪，再於 `visible_versions` 濾除 `yanked: true`，完全符合 `dev.md` §4 防坑不變量。

### 2.6 測試套件六大氣味審計 (Test Audit: T-01 ~ T-06)

`yscb/source/dev/tests/` 共 8 支檔案（4,506 LOC、13 個測試類別、83 個測試方法），整體無計畫名／單號碎片檔且 100% 跑於隔離沙盒，惟存在以下六維具體氣味與反向邊界缺口：

1. **`` `[T-01]` `` 空洞／未觸發實質副作用斷言（2 處）**：
   - `yscb/source/dev/tests/test_release.py:L970-980`（`test_manifest_set_entry_rejects_dot_and_empty_segments`）：正向路徑傳入 `entry="module_entry.py"`（與初始值完全相同），導致 `set_manifest` 實際走入 `changed=False` 無異動早退分支，且僅斷言 `ok_out.module_id == "entry_chk"`，從未驗證實際穿隧改寫新入口檔（如 `pkg/custom_entry.py`、`ok_out.changed is True` 且 `"entry" in ok_out.updated_fields`）及目標入口檔不存在時拋 `BUSINESS_FAILURE`（`releaser.py:L428`）。
   - `yscb/source/dev/tests/test_runner.py:L67, L71, L303, L307`：內嵌受測腳本 `_SAMPLE_TESTS_PY`（`test_sample_e2e`、`test_sample_manual`）與 `par_test_b`（`test_beta`、`test_serial_gamma`）使用純佔位 `self.assertTrue(True)`，應改為驗證沙盒環境不變量（如 `os.environ.get("YSCB_TEST_SANDBOX") == "1"`）。
2. **`` `[T-02]` `` 跨檔重複測試、錯置類別與基類／替身樣板重複（4 處）**：
   - **跨檔重複 SDK 契約測項**：`yscb/source/dev/tests/test_release.py:L85-98`（`TestDevReleaseUnit.test_sdk_exports_release_refs_and_event`）與 `yscb/source/dev/tests/test_sdk.py:L32-84`（`TestDevSdkPureContract.test_sdk_identity_and_task_refs_alignment`）重複驗證 `DEV_*_REF.task_id` 與身分一致性，應併入 `test_sdk.py`。
   - **測試方法錯置於無關測試類別**：`yscb/source/dev/tests/test_testing_kit.py:L534-585`（`test_worker_unit_result_preserves_root_cause_on_cleanup_errors`）測試 `dev.testing.worker._UnitTestResult`，卻誤放於 `TestFilterExpr` 類別內，應遷回 `TestTestingKitDeclarationsAndAssertions`。
   - **純單元測項誤繼承重型 `WorkspaceTestFixture`**：
     - `yscb/source/dev/tests/test_checker.py` 單一 `TestDevChecker(WorkspaceTestFixture)` 涵蓋 4 項純記憶體／假 VFS 測項（`L713` `test_pruned_walk_and_cached_packages_distributions`、`L813` `test_compiled_exclude_patterns_and_pip_key_parsing`、`L1107` `test_schema_content_sig_handles_frozen_mappingproxy`、`L1133` `test_invalid_onboarding_command_rule`），無謂消耗工作台沙盒綁定開銷，應拆出同檔 `TestDevCheckerLogicalUnit(LogicalTestFixture)`。
     - `yscb/source/dev/tests/test_testing_kit.py:L341-434`（`TestWorkspaceIsolatedSandbox` 內之 `test_fast_shadow_venv_and_fast_copy_tree` 與 `test_safe_rmtree_sandbox_preserves_symlink_target`）全程僅使用 `self.temp_dir` 而未觸碰 `self.sandbox`，應改歸 `LogicalTestFixture`。
   - **三份複製貼上之 Spy VFS 替身與 `# type: ignore` 氾濫**：`yscb/source/dev/tests/test_checker.py` 於 `L1435-1463`（`_LocalPhysVfs`）、`L1619-1649`（`_SchemaSpyVfs`）、`L1784-1811`（`_AssetSpyVfs`）重複撰寫約 90 行結構雷同之實體路徑映射與 `read_log` 攔截替身（全檔伴隨 33 處 `# type: ignore`），應提煉單一模組級 `_RecordingPhysVfs` 共用替身。
3. **`` `[T-03]` `` 墓碑與死碼測試（現況 0 處；附 `Mode A` 同步防護）**：
   - 現有 8 支測試檔 **0 墓碑測試**（無 `assertFalse(hasattr(...))`）。執行 `P1-03`/`P1-04` 收斂時，須同步更新 `test_runner.py:L58,L529` 與 `test_testing_kit.py:L262,L264,L306`，嚴禁留下舊別名墓碑斷言。
4. **`` `[T-04]` `` 跨層／私有 `core.*` 內部耦合（2 檔共 4 處）**：
   - `yscb/source/dev/tests/test_builder.py:L9-10, L239-258`：直接匯入 `core` 私有內部類別 `from core.metadata.contributes import ContributesSchemaBundle` 與 `from core.surface.bootstrap import WorkspaceKernelFactory`，並在 `L246-258` 直接實例化 `WorkspaceKernelFactory.create(...)` 測試微內核之 `ensure_installed_tasks_indices` 回退探測（屬 `core` 內部職責）。應改以 `json.loads` 驗證編譯產物 `contributes/_schema.json` 結構並移除私有 `core.*` 匯入。
   - `yscb/source/dev/tests/test_release.py:L13-14, L331`：`L13` 自私有 `core.foundation` 匯入 `ModuleId, SemVer4`（應改自公開 `core.surface.sdk.advanced` 匯入）；`L14, L331` 自私有 `core.packaging.installer.models` 匯入 `ins_parse_remote_index`（應改為直接驗證 `index.json` 契約欄位或透過沙盒 `install` CLI 端對端驗證可安裝性）。
5. **`` `[T-05]` `` 沙盒衛生與裸 `shutil.rmtree` 風險（1 處）**：
   - 全 8 檔均隔離於 `temp_dir` / `sandbox` / `clean_room` 內，零宿主 `module.source://` 或 `yscb/config/` 污染；惟 `yscb/source/dev/tests/test_release.py:L738` 於沙盒目錄呼叫裸 `shutil.rmtree(dst)`，違反 `dev.md` §4 沙盒清理規範，應改用 `safe_rmtree_sandbox(dst)`。另 `test_checker.py:L774,L811` 對全域 `_PKG_DISTS_CACHE.clear()` 之直接改寫將隨 `P1-02` 一併根除。
6. **`` `[T-06]` `` 核心公開入口與負向錯誤攔截缺口（6 組必補 `ET` 案例）**：
   - **`ET-01`（`module_entry.py:DevModule.health_check` 零測試覆蓋）**：全測試集 **0 測項** 覆蓋 `dev.health_check`；須於 `test_checker.py` 補齊源碼目錄殘留 `tasks.index.json` / `config.schema.json` / `contributes/_schema.json` 回傳 `status="warn"`（`STALE_CONTRACT_ARTIFACT`）及乾淨目錄回傳 `status="ok"` 之正負向測試。
   - **`ET-02`（`dev check` 外部驗證器異常與磁碟快取損毀恢復）**：補測外部 `check_validators` 任務不存在或回傳失敗時產出 `EXTERNAL_VALIDATOR_ERROR`（`checker.py:L1486-1540`），以及 `cache://dev/py_audit_cache.json` 寫入損毀 JSON 或 `schema_version` 不符時自動安全忽略重建（`L1631-1677`）。
   - **`ET-03`（`dev build` 參數互斥與 `--release` 20 MiB 上限攔截）**：於 `test_builder.py` 補測 `BuildModuleInput()`（未給模組亦未加 `--all`）、`name` 與 `--all` 並存、非法模組名、空 `module.source://` 執行 `--all`，以及 `dev build <mod> --release` 超過 `MAX_RELEASE_PACKAGE_BYTES`（20 MiB）拋出 `BUSINESS_FAILURE`。
   - **`ET-04`（`dev test` 組態／旗標負向校驗、分層超時攔截與 `max_kept_sandboxes` 滾動修剪）**：於 `test_runner.py` 補測 `TestConfig` 非法值（`max_kept_sandboxes < 1`、`default_timeout_sec < 0` 或 `NaN`、`default_jobs < 0` → `CONFIG_INVALID`）、`--jobs -1` / `--timeout -1`（`CODEC_VALIDATION_FAILED`）、`_callTestMethod` 分層毫秒超時轉 `FAIL`（`fixtures.py:L179-187`），以及連續失敗超過 `max_kept_sandboxes` 時 `prune_sandbox_history` 確實刪除最舊沙盒。
   - **`ET-05`（`dev bump` / `release-check` 硬依賴環、損毀 `.changes/` 與 `manifest` 參數衝突）**：於 `test_release.py` 補測硬依賴循環 `A -> B -> A` 觸發 `Cyclic module dependency detected`（`BUSINESS_FAILURE`）、非法 `release.retention` 組態（`0` 或 `bool` → `CONFIG_INVALID`）、`.changes/` 混入非 `.json` 或損毀 JSON 檔（`Gate 2` 攔截）、`manifest set` 同時傳 `--venv-group` 與 `--clear-venv-group` 衝突、`manifest dep` 未加 `--optional` 卻傳 `--hint`，以及正向改寫新入口檔 `entry="sub/entry.py"`（`changed=True`）。
   - **`ET-06`（`dev.testing` 裝飾器非法參數與 `fast_extract_zip_bytes` 越界攔截）**：於 `test_testing_kit.py` 補測 `@stress_test(timeout_ms=-1)` / `bool`、`@test_timeout(True)`、`@requires("bad")`、`@parametrize` 空參數名／空資料列／`ids` 長度不符拋 `ValueError`，以及 `fast_extract_zip_bytes` 攔截絕對路徑／`..`／磁碟機前綴成員。

### 2.7 檔案級 1:1 測試收斂映射表 (File-Level 1:1 Consolidation Map)

8 支測試檔已具備清晰之 1:1 子系統邊界（**Keep: 8 / Merge: 0 / Delete: 0**），收斂重點為跨檔／跨類別方法歸位、拔除私有 `core.*` 耦合與補齊 `ET-01`～`ET-06` 負向守門：

| 現有測試檔路徑 | 對應生產子系統 | 檢出氣味編號 | 檔案處置 | 收斂與純化動作摘要 |
| :--- | :--- | :---: | :---: | :--- |
| `yscb/source/dev/tests/__init__.py` | `dev` 測試套件標記 | 無 | **Keep** | 維持 1 行套件說明標記。 |
| `yscb/source/dev/tests/test_scaffold.py` | `dev/scaffold.py` | 無 | **Keep** | 結構精煉（正負向與 VFS ACL 俱全），原位保留。 |
| `yscb/source/dev/tests/test_sdk.py` | `sdk.py`、`dev/models.py`、`worker.py` SDK 映射器 | `` `[T-02]` `` | **Keep** | 吸收 `test_release.py` 重複之 `test_sdk_exports_release_refs_and_event` 斷言。 |
| `yscb/source/dev/tests/test_builder.py` | `dev/builder.py` | `` `[T-04]` ``, `` `[T-06]` `` | **Keep** | 移除 `core.metadata.contributes` 與 `WorkspaceKernelFactory` 私有匯入；補齊 `ET-03` 負向與 20 MiB 上限測試。 |
| `yscb/source/dev/tests/test_checker.py` | `dev/checker.py`、`dev/ast_rules.py`、`dev/discovery.py`、`module_entry.py` | `` `[T-02]` ``, `` `[T-05]` ``, `` `[T-06]` `` | **Keep** | 拆出同檔 `TestDevCheckerLogicalUnit(LogicalTestFixture)` 承載 4 支零沙盒單元測試；抽共用 `_RecordingPhysVfs` 消除 3 份重複 Spy VFS；補齊 `ET-01` `dev.health_check` 與 `ET-02` 負向測試。 |
| `yscb/source/dev/tests/test_runner.py` | `dev/tester.py`、`dev/sandbox_provisioner.py` | `` `[T-01]` ``, `` `[T-06]` `` | **Keep** | 替換內嵌樣本之 `assertTrue(True)`；同步 `P1-03`/`P1-04`/`P1-05` 符號更新；補齊 `ET-04` 組態／超時／滾動沙盒修剪測試。 |
| `yscb/source/dev/tests/test_testing_kit.py` | `dev/testing/{assertions,contract,filter_expr,fixtures,requirements,sandbox,worker}.py` | `` `[T-02]` ``, `` `[T-06]` `` | **Keep** | 將錯置於 `TestFilterExpr` 之 `_UnitTestResult` 測項及 `TestWorkspaceIsolatedSandbox` 內 2 支純 `temp_dir` 測項歸位至 `LogicalTestFixture`；補齊 `ET-06` 負向測試。 |
| `yscb/source/dev/tests/test_release.py` | `dev/releaser.py`、`contributes/core.json` | `` `[T-01]` ``, `` `[T-02]` ``, `` `[T-04]` ``, `` `[T-05]` ``, `` `[T-06]` `` | **Keep** | 將重複 SDK 匯出測項併入 `test_sdk.py`；改用 `core.surface.sdk.advanced` 與公開驗證取代私有 `core.*` 匯入；`shutil.rmtree` 換為 `safe_rmtree_sandbox`；強化 `manifest set --entry` 正向異動並補齊 `ET-05` 負向測試。 |

### 2.8 方法級 1:1 全量測試盤點與收斂處方表 (Method-Level 1:1 Consolidation Table)

下表完整列舉全 8 支測試檔之 13 個類別與 83 個測試方法之 1:1 歸宿與純化處置：

| 來源檔案與類別 | 現有測試方法（含行號） | 氣味 | 目標檔案與類別 | 處置動作 |
| :--- | :--- | :---: | :--- | :--- |
| `tests/__init__.py` | *(無測試方法，套件標記 L1)* | — | `tests/__init__.py` | **Keep** |
| `test_scaffold.py`<br>`TestDevScaffold` | `test_create_scaffold_layout_and_passes_dev_check` (L25) | — | 同左 | **Keep** |
| 同上 | `test_create_rejects_reserved_and_invalid_names` (L53, `@parametrize`×4) | — | 同左 | **Keep** |
| 同上 | `test_create_rejects_existing_module_directory` (L71) | — | 同左 | **Keep** |
| 同上 | `test_create_respects_core_vfs_access_revocation` (L78) | — | 同左 | **Keep** |
| `test_sdk.py`<br>`TestDevSdkPureContract` | `test_sdk_identity_and_task_refs_alignment` (L32) | `` `[T-02]` `` | 同左 | **Method-Merge**（吸收 `test_release.py:L85` 全數 `TaskRef`/事件斷言） |
| 同上 | `test_sdk_source_has_zero_private_imports` (L86) | — | 同左 | **Keep** |
| 同上 | `test_worker_sdk_shim_rejects_missing_module_cleanly` (L107) | — | 同左 | **Keep** |
| `test_sdk.py`<br>`TestDevSdkCrossModuleCall` | `test_downstream_module_calls_dev_via_public_sdk` (L126) | — | 同左 | **Keep** |
| 同上 | `test_undeclared_downstream_cannot_import_dev_sdk` (L166) | — | 同左 | **Keep** |
| `test_builder.py`<br>`TestDevBuilder` | `test_build_deterministic_zip_and_clean_vs_no_clean` (L97) | — | 同左 | **Keep** |
| 同上 | `test_build_tier1_lazy_vs_eager_without_implicit_venv` (L139) | — | 同左 | **Keep** |
| 同上 | `test_build_precheck_blocks_and_all_partial_failure_preserves_prev` (L162) | — | 同左 | **Keep**（並於同檔新增 `ET-03` 參數互斥與空目錄測試） |
| 同上 | `test_build_and_install_at_build_dogfood` (L191) | — | 同左 | **Keep** |
| 同上 | `test_core_builtin_compile_and_fallback_probe_schema_round_trip` (L208) | `` `[T-04]` `` | 同左 | **Purify**（移除 `ContributesSchemaBundle` 與 `WorkspaceKernelFactory` 私有匯入，改驗純 JSON 契約） |
| 同上 | `test_build_release_deterministic_no_side_effects_preserves_existing_release_files` (L261) | `` `[T-06]` `` | 同左 | **Extend**（補入 `--release` > 20 MiB 拒絕斷言） |
| 同上 | `test_dev_build_emits_structured_progress` (L338) | — | 同左 | **Keep** |
| `test_checker.py`<br>`TestDevChecker` | `test_input_validation_and_missing_module` (L37) | — | 同左 | **Keep** |
| 同上 | `test_universal_rules_manifest_import_quality_isolation` (L60) | — | 同左 | **Keep**（同步加驗 `P1-01` `importlib.import_module` 攔截） |
| 同上 | `test_file_placement_docs_and_test_base_class_rules` (L174) | — | 同左 | **Keep**（並於同檔補 `ET-01` `dev.health_check` 測試） |
| 同上 | `test_self_sdk_import_allowed_in_both_forms` (L236) | — | 同左 | **Keep** |
| 同上 | `test_config_overrides_severities_contracts_and_validation` (L253) | — | 同左 | **Keep** |
| 同上 | `test_manifest_edge_cases_builtins_reflection_and_partial_all` (L306) | — | 同左 | **Keep** |
| 同上 | `test_implicit_cwd_precision_aliases_and_domain_objects` (L389) | — | 同左 | **Keep** |
| 同上 | `test_contributes_locales_and_extended_docs_pollution` (L499) | — | 同左 | **Keep** |
| 同上 | `test_daemon_safety_sdk_purity_tier1_and_custom_sibling_pkg` (L579) | — | 同左 | **Keep** |
| 同上 | `test_check_validators_contributes_extension_point` (L649) | `` `[T-06]` `` | 同左 | **Extend**（補 `ET-02` `EXTERNAL_VALIDATOR_ERROR` 負向案例） |
| 同上 | `test_pruned_walk_and_cached_packages_distributions` (L713) | `` `[T-02]` ``, `` `[T-05]` `` | `test_checker.py::TestDevCheckerLogicalUnit` | **Relocate & Purify**（改繼承 `LogicalTestFixture`，移除全域 `_PKG_DISTS_CACHE` 直接改寫） |
| 同上 | `test_compiled_exclude_patterns_and_pip_key_parsing` (L813) | `` `[T-02]` `` | `test_checker.py::TestDevCheckerLogicalUnit` | **Relocate**（改繼承 `LogicalTestFixture`） |
| 同上 | `test_dev_check_emits_structured_progress` (L841) | — | `test_checker.py::TestDevChecker` | **Keep** |
| 同上 | `test_py311_fstring_backslash_rule` (L865) | — | 同上 | **Keep** |
| 同上 | `test_readme_missing_internal_tags_and_expanded_docs_pollution` (L935) | — | 同上 | **Keep** |
| 同上 | `test_workspace_static_launcher_guard` (L1010) | — | 同上 | **Keep** |
| 同上 | `test_schema_content_sig_handles_frozen_mappingproxy` (L1107) | `` `[T-02]` `` | `test_checker.py::TestDevCheckerLogicalUnit` | **Relocate**（改繼承 `LogicalTestFixture`） |
| 同上 | `test_invalid_onboarding_command_rule` (L1133) | `` `[T-02]` `` | `test_checker.py::TestDevCheckerLogicalUnit` | **Relocate**（改繼承 `LogicalTestFixture`） |
| 同上 | `test_warm_check_cache_invalidation_and_physical_walk_hygiene` (L1164) | `` `[T-06]` `` | `test_checker.py::TestDevChecker` | **Extend**（補 `ET-02` 損毀磁碟 `py_audit_cache.json` 自動恢復測試） |
| 同上 | `test_scandir_fast_path_skips_non_regular_files` (L1231) | — | 同上 | **Keep** |
| 同上 | `test_win32_zero_ino_stat_memo_alignment_and_invalidation` (L1349) | `` `[T-02]` `` | 同上 | **Purify**（共用模組級 `_RecordingPhysVfs` 消除重複 Spy VFS 與 `# type: ignore`） |
| 同上 | `test_warm_schema_memo_hit_edit_and_delete_invalidation` (L1586) | `` `[T-02]` `` | 同上 | **Purify**（共用 `_RecordingPhysVfs`） |
| 同上 | `test_warm_non_py_asset_cache_hit_and_invalidation` (L1751) | `` `[T-02]` `` | 同上 | **Purify**（共用 `_RecordingPhysVfs`） |
| `test_runner.py`<br>`TestDevTestRunner` | `test_daily_discovery_execution_and_anti_false_green` (L98) | `` `[T-01]` ``, `` `[T-06]` `` | 同左 | **Purify & Extend**（替換內嵌樣本 `assertTrue(True)`；於同檔新增 `ET-04` `TestConfig`/旗標負向與 `max_kept_sandboxes` 滾動修剪測試） |
| 同上 | `test_boolean_filter_expression_selection_and_fast_fail` (L140) | — | 同左 | **Keep** |
| 同上 | `test_nested_explicit_tracks_all_scopes_and_manual_e2e` (L206) | `` `[T-01]` `` | 同左 | **Purify**（隨 `_SAMPLE_TESTS_PY` 一併強化沙盒實質斷言） |
| 同上 | `test_perf_zero_skip_guard_and_unraisable_capture` (L232) | `` `[T-06]` `` | 同左 | **Extend**（補 `ET-04` `_callTestMethod` 分層超時預算攔截測試） |
| 同上 | `test_zip_slip_archive_and_missing_module_rejected` (L253) | — | 同左 | **Keep** |
| 同上 | `test_provision_dependency_skips_tests_dir` (L267) | — | 同左 | **Keep** |
| 同上 | `test_provision_deploys_configurable_tmpl_and_strips_configurable_dir` (L287) | — | 同左 | **Keep** |
| 同上 | `test_dev_test_emits_sandbox_discover_test_and_finalize_progress` (L315) | `` `[T-01]` `` | 同左 | **Purify**（替換 `par_test_b` 內 `assertTrue(True)`） |
| `test_runner.py`<br>`TestDevCleanRoomE2E` | `test_clean_room_launcher_help_runs_isolated` (L376) | — | 同左 | **Keep** |
| `test_runner.py`<br>`TestTier1VenvIdentity` | `test_tier1_env_identity_canonical_hash_and_grouping` (L388) | — | 同左 | **Keep** |
| 同上 | `test_discover_tier1_venv_shared_group_multi_site_and_missing_error` (L409) | — | 同左 | **Keep**（同步 `P1-04`/`P1-05` 改用 `assert_yscb_error(self, ...)` 與 `dev.models.CoreEnvListReply`） |
| 同上 | `test_worker_env_clears_inherited_host_locale` (L536) | — | 同左 | **Keep** |
| 同上 | `test_execute_unit_handles_timeout_crash_bad_json_and_nonzero_exit` (L549) | — | 同左 | **Keep** |
| `test_testing_kit.py`<br>`TestTestingKitDeclarationsAndAssertions` | `test_three_axis_metadata_mro_precedence_and_auto_serial` (L57) | `` `[T-06]` `` | 同左 | **Extend**（補 `ET-06` `@stress_test`/`@test_timeout`/`@requires`/`@parametrize` 非法參數負向測試） |
| 同上 | `test_requirement_gate_conflict_fail_vs_missing_capability_skip` (L126) | — | 同左 | **Keep** |
| 同上 | `test_requirement_gate_venv_active_pass_vs_missing_skip` (L151) | — | 同左 | **Keep** |
| 同上 | `test_worker_context_host_python_passed_to_build_python_cli_argv` (L178) | — | 同左 | **Keep** |
| 同上 | `test_assertions_and_guards` (L225) | — | 同左 | **Keep**（同步 `P1-03` 改呼叫 `StressTestGuard.run_concurrent`） |
| 同上 | `test_parametrize_expansion_executes_cases` (L277, `@parametrize`×2) | — | 同左 | **Keep** |
| 同上 | `test_bare_execution_without_worker_context_raises_sandbox_security_error` (L280) | — | 同左 | **Keep** |
| 同上 | `test_stress_parallel_workers_guard_smoke` (L305) | — | 同左 | **Keep**（同步 `P1-03` 改呼叫 `StressTestGuard.run_concurrent`） |
| 同上 | `test_perf_metadata_resolution_budget` (L313) | — | 同左 | **Keep** |
| `test_testing_kit.py`<br>`TestWorkspaceIsolatedSandbox` | `test_isolated_sandbox_mutation_does_not_leak` (L326) | — | 同左 | **Keep** |
| 同上 | `test_fast_shadow_venv_and_fast_copy_tree` (L341) | `` `[T-02]` ``, `` `[T-06]` `` | `test_testing_kit.py::TestTestingKitDeclarationsAndAssertions` | **Relocate & Extend**（純 `temp_dir` 測試歸位至 `LogicalTestFixture`，補 `ET-06` `fast_extract_zip_bytes` Zip Slip 負向測試） |
| 同上 | `test_safe_rmtree_sandbox_preserves_symlink_target` (L412) | `` `[T-02]` `` | `test_testing_kit.py::TestTestingKitDeclarationsAndAssertions` | **Relocate**（純 `temp_dir` 測試歸位至 `LogicalTestFixture`） |
| `test_testing_kit.py`<br>`TestFilterExpr` | `test_empty_single_term_and_match_filter_expr` (L440) | — | 同左 | **Keep** |
| 同上 | `test_boolean_operators_precedence_and_tight_parens` (L452) | — | 同左 | **Keep** |
| 同上 | `test_keyword_boundary_protection` (L488) | — | 同左 | **Keep** |
| 同上 | `test_syntax_errors` (L511) | — | 同左 | **Keep** |
| 同上 | `test_worker_unit_result_preserves_root_cause_on_cleanup_errors` (L534) | `` `[T-02]` `` | `test_testing_kit.py::TestTestingKitDeclarationsAndAssertions` | **Relocate**（自 `TestFilterExpr` 移出歸位至測試框架核心類別） |
| `test_release.py`<br>`TestDevReleaseUnit` | `test_bump_semver4_and_fold_changes` (L44) | `` `[T-04]` `` | 同左 | **Purify**（`SemVer4` 改自 `core.surface.sdk.advanced` 匯入） |
| 同上 | `test_retention_window_keep_all_default_and_2d_pruning` (L64) | — | 同左 | **Keep** |
| 同上 | `test_sdk_exports_release_refs_and_event` (L85) | `` `[T-02]` `` | `test_sdk.py::TestDevSdkPureContract` | **Delete / Merged**（併入 `test_sdk.py:L32` `test_sdk_identity_and_task_refs_alignment`） |
| `test_release.py`<br>`TestDevReleaseWorkspace` | `test_contributed_module_release_readonly_and_manifest_tunnel` (L105) | `` `[T-06]` `` | 同左 | **Extend**（補 `ET-05` `--venv-group` 互斥與 `--hint` 無 `--optional` 負向檢查） |
| 同上 | `test_change_lifecycle_release_check_dry_run_and_index_patch` (L250) | `` `[T-04]` `` | 同左 | **Purify**（移除私有 `ins_parse_remote_index` 耦合，改驗公開 `index.json` 契約與安裝性） |
| 同上 | `test_release_dag_order_and_event_emission` (L377) | `` `[T-06]` `` | 同左 | **Extend**（補 `ET-05` 硬依賴循環 `A -> B -> A` 拋 `BUSINESS_FAILURE` 負向檢查） |
| 同上 | `test_release_2d_retention_pruning_via_config` (L452) | `` `[T-06]` `` | 同左 | **Extend**（補 `ET-05` 非法 `release.retention` 組態 `0`/`bool` 拋 `CONFIG_INVALID`） |
| 同上 | `test_yanked_version_excluded_from_versions_and_pruned_by_retention` (L498) | — | 同左 | **Keep** |
| 同上 | `test_release_failure_rollback_and_negative_guards` (L594) | `` `[T-06]` `` | 同左 | **Extend**（補 `ET-05` `.changes/` 非 `.json` 或損毀 JSON 檔之 `Gate 2` 負向攔截） |
| 同上 | `test_clean_room_yscb_dogfooding_and_flight_logs` (L732) | `` `[T-05]` `` | 同左 | **Purify**（`L738` `shutil.rmtree(dst)` 改用 `safe_rmtree_sandbox(dst)`） |
| 同上 | `test_release_upstream_skip_contract_check_standalone_sync_and_missing_zip` (L856) | — | 同左 | **Keep** |
| 同上 | `test_manifest_set_entry_rejects_dot_and_empty_segments` (L959) | `` `[T-01]` `` | 同左 | **Purify**（改驗證穿隧更新至真實新檔案 `sub/entry.py` 之 `changed=True` 與缺失檔案拒絕） |
| 同上 | `test_cli_bump_dry_run_allowlist_and_gated` (L985) | — | 同左 | **Keep** |
| 同上 | `test_bump_all_allows_mutual_optional_dependencies` (L1008) | — | 同左 | **Keep** |
| 同上 | `test_dev_release_check_and_release_emit_stage_progress` (L1038) | — | 同左 | **Keep** |
| 同上 | `test_bump_dry_run_sync_launcher_succeeds_without_writing` (L1086) | — | 同左 | **Keep** |
| 同上 | `test_change_add_and_index_patch_reject_invalid_arguments` (L1119) | — | 同左 | **Keep** |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **架構健康度與不變量遵從性**：`yscb/source/dev/`（21 支生產 `.py` / 11,475 LOC + 5 支組態契約檔）具備極高之模組化紀律——**`` `[P0]` `` = 0**（零循環依賴、零控制代碼／子行程洩漏、零靜默吞錯，`contributes/core.json` 之 `/readonly` 鎖與 Fail-Closed `gated_allow_rules` 嚴密合規，且 `ast_rules.py` / `checker.py` / `models.py` 均嚴格命中 `S6` 三大禁拆守門，無須亦不應按 LOC 拆檔）。
  2. **生產源碼收斂重點（`` `[P1]` `` = 9、`` `[P2]` `` = 3）**：主要改善軸集中於 (a) 以公開 `core.surface.sdk.advanced` 啟動鉤子取代 `fixtures.py:L284` 動態 `importlib.import_module("core.surface.bootstrap")` 並於 `ast_rules.py` 補上 `importlib.import_module` 靜態守門（`P1-01`）；(b) 拔除 `checker.py` 進程全域可變 `_PKG_DISTS_CACHE` 並收斂分裂之 PEP 503/440 純函式至 `discovery.py`（`P1-02`）；(c) 修正 `StressTestGuard.run_concurrent` 假實例方法與官方文件之靜態呼叫失配（`P1-03`）；(d) `` `[Mode A]` `` 雙重驗證刪除 `LogicalTestFixture` 6 支 1 行斷言轉發空殼（同步更新 `vscode-support` 與 `dev` 共 32 處呼叫）、0-caller `create_mock_package`、3 個死 `HostPath` 屬性、`EXPLICIT_TEST_KINDS` 與 4 項過度匯出內部常數（`P1-04`）；(e) 收斂跨檔重複契約／Zip 解包／`scandir`／CLI 目標解析骨架、以 `DevAuditSession` 將 `check_single_module` 18 參數與 9 元組快取強型別化，並對 `ast_rules.py`（7 層巢狀／271L）、`checker.py`（276L）、`releaser.py`（152L）執行無損階段拆解（`P1-05`～`P1-09`）。
  3. **測試套件收斂重點（8 檔：Keep 8 / Merge 0 / Delete 0；83 方法 1:1 映射完畢）**：檔案命名已 100% 1:1 對齊子系統；後續純化僅須消除 `test_builder.py` / `test_release.py` 對私有 `core.*` 之跨層匯入（`T-04`）、將 `test_release.py:L738` `shutil.rmtree` 換為 `safe_rmtree_sandbox`（`T-05`）、歸位 7 支錯置／重基類單元測試與合併重複 Spy VFS（`T-02`）、強化 `manifest set --entry` 實質異動斷言（`T-01`），並補齊 `dev.health_check` 等 6 組 `ET-01`～`ET-06` 負向邊界測試（`T-06`）。
- **後續建議（選填）**：
  - 建議併入全倉審計總計畫後，透過 **`aw.batch` 子計畫**（或針對跨 `core` + `dev` + `vscode-support` + `docs/dev/` 之 **`code.full` 正式交付工作流**）分兩波落地：(1) 第一波原子切換 `core.surface.sdk.advanced` 啟動鉤子、`ast_rules.py` `import_module` 規則與 `dev.testing` `Mode A` 門面收斂（同步熱部署 `core@build` + `dev@build` + `vscode-support@build` 並同步雙層文件）；(2) 第二波完成 `DevAuditSession` 強型別快取、`ast_rules`/`checker`/`releaser` 內部 `S1/S3/S4` 無損重構與 `ET-01`～`ET-06` 測試純化，全程以 `python yscb.py dev check --all --strict` 與 `python yscb.py dev test dev -j 2` 驗收。

- [x] 確認開發者對調研結論與後續方向之拍板
