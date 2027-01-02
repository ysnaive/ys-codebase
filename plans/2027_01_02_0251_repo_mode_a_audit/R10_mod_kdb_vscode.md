# 專題調研與分析報告：`knowledge-db` 與 `vscode-support` 模組 Mode A 程式碼與測試全量靜態審計 (R10)

> **調研主題**：YS-Codebase 2.0 `knowledge-db` 與 `vscode-support`（含內嵌 VS Code TypeScript 擴充套件）`Mode A` 唯讀全量 `/code-audit` 與 `/test-audit`（Shard R10）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  本報告隸屬 YS-Codebase 2.0 全倉 `Mode A` 唯讀品質與測試靜態審計之 **Shard R10**，針對第一方知識庫文檔治理與領域詞典模組 `knowledge-db`，以及 VS Code 工作區投影、Pylance SDK 存根橋接與路線 A 本地工作區擴充模組 `vscode-support`（涵蓋 Python 後端與 `extension_src/` 內嵌 TypeScript / MJS 雙半部），執行 100% 檔案覆蓋之 Micro（單檔控制流、型別與資源生命週期）＋ Meso（模組內分層、死碼收斂與擴充點契約）＋ Macro（跨模組純 SDK 邊界與線索相容性）深度審計。
- **調研範疇與約束條件**：
  1. **鎖定生命週期模式**：`[Mode A]`（允許破壞性清理、移除過時分支／相容別名／空轉發殼層與 0 引用內部死碼；所有刪除建議均須通過 `python yscb.py ast refs` 與 `python yscb.py ast grep` 全倉雙重實證，並詳列同步更新呼叫端座標）。
  2. **100% 納管生產與組態資產清冊（共 46 個生產程式碼檔 + 13 個清單／貢獻／範本檔）**：
     - **`yscb/source/knowledge-db/`**：全部 **26** 個生產 `.py` 檔（`module_entry.py`、`sdk.py`、`knowledge_db/{__init__,_prof,config,entry_dtos}.py`、`knowledge_db/governance/{__init__,ast_adapter,checker,frontmatter,gate,gfm,hooks,probe_cache}.py`、`knowledge_db/lexicon/{__init__,engine,mutations,store}.py`、`knowledge_db/store/{__init__,models,repository,schema}.py`、`knowledge_db/sync/{__init__,bg_sync,coordinator,spaces}.py`），外加 `manifest.json`、`contributes/{agents-workflow,ast,core,knowledge-db}.json` 與 `assets/**`。
     - **`yscb/source/vscode-support/`**：全部 **9** 個生產 `.py` 檔（`module_entry.py`、`sdk.py`、`vscode_support/{__init__,_paths,ext_synthesizer,jsonc,schema_projector,stub_bridge,workspace_sync}.py`）＋ 全部 **11** 個內嵌擴充建置與源碼檔（`extension_src/{build.mjs,package.json}`、`extension_src/src/{activityConsole,configWebview,dashboardWebview,extension,offlineStore,rpcClient,safetyRouter,types,viewCoordinator}.ts`），外加 `manifest.json`、`.yscbignore`、`configurable/config.project.json.tmpl`、`contributes/{agents-workflow,core,dev,knowledge-db,vscode-support}.json`、`assets/extension/bundle_manifest.json` 與 `assets/schemas/*.json`。
  3. **100% 納管測試資產清冊（共 9 個測試檔）**：
     - **`yscb/source/knowledge-db/tests/`（4 檔）**：`test_governance_unit.py`、`test_kdb_e2e.py`、`test_lexicon.py`、`test_store_and_sync.py`。
     - **`yscb/source/vscode-support/`（5 檔）**：`tests/__init__.py`、`tests/test_bundle_sync.py`、`tests/test_ext_synthesizer.py`、`tests/test_jsonc_and_projector.py`、`extension_src/test/extension.test.mjs`。
  4. **嚴重度與反過度工程準則**：嚴格依循 `CodeQualityStandards.md` 四大護欄與 `D1`–`D5` / `S1`–`S6` / `T-01`–`T-06` 矩陣；LOC 僅作探索線索，絕不強拆共享鎖狀態機或單一累加器管線。
     - `[P0]`：跨模組線索契約斷裂、單檔混雜正交變更軸（違反 SRP/CCP）、資源／`Disposable`／子行程句柄洩漏、吞沒關鍵錯誤或繞過核心安全抽象。
     - `[P1]`：SLAP 抽象層級混雜、重複控制流與 `try/except` 骨架、巢狀 `> 3` 層、長參數列／無型別 `object` 或 `JsonObject` 狀態傳遞、雙重驗證 0 引用死碼。
     - `[P2]`：區域魔術常數或輕微命名收斂。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 純 SDK 邊界、拓撲結構與公開契約盤點 (Macro & Meso Architecture)

#### 2.1.1 純 SDK 隔離與憲法級不變量實證結果
經全量掃描 `knowledge-db`（26 個生產 `.py` + 4 個測試 `.py`）與 `vscode-support`（9 個生產 `.py` + 4 個測試 `.py`）之所有頂層與局部匯入語句，並交叉比對 `manifest.json` 與 `contributes/*.json`：

1. **零私有 `core.*` 穿透（100% 純 SDK 合規）**：
   - `knowledge-db` 生產程式碼僅匯入 Python 標準庫、`core.surface.sdk`、`core.surface.sdk.advanced`（`NullProfiler`、`Profiler`、`TaskId`、`VfsStat`、`JsonValue`）、硬依賴 `yscb.ast.sdk` 及自身公開 `yscb.knowledge_db.sdk`。選配依賴 `yscb.agents_workflow.sdk` 100% 封裝於 `yscb/source/knowledge-db/knowledge_db/entry_dtos.py:16-77` 之 `try / except ImportError` Fallback DTO 區塊內，且零 `SPACE_UPDATED_EVENT`、`pickle`、`os.environ`、`pathlib.Path`、`threading.Lock` 或生產端 `# type: ignore`。
   - `vscode-support` 生產程式碼僅匯入 Python 標準庫、`core.surface.sdk`、`core.surface.sdk.advanced`（`AggregatedContributes`、`JsonValue`、`TaskId`）及自身 `sdk.py`，零程序內延遲匯入（`0` deferred imports）、零模組內循環依賴（`module_entry.py` → `workspace_sync.py` → `{ext_synthesizer, schema_projector, stub_bridge}` → `{jsonc, _paths}` → `sdk.py` 呈嚴格單向 DAG）。
2. **雙半部（Python 合成器 × TypeScript 執行期）安全與零喚醒邊界合規**：
   - `assets/extension/bundle_manifest.json` 與 `extension_src/src/*.ts` 9 個原始檔 SHA-256 及 `assets/extension/dist/extension.js`（`144,550` bytes `< 200 KiB`）100% 同步；`.yscbignore` 嚴格排除 `extension_src/` 與 `node_modules/`。
   - `RpcConnectionFsm`（`rpcClient.ts:38-78`）強制以 `fs.realpathSync.native` 比對 `daemon.json.workspace_root === realYscbRoot` 後始建立 `127.0.0.1` TCP 連線；`resolveSandboxedUri`（`safetyRouter.ts:164-270`）完整攔截 `..`、`@/`、懸空／越界符號連結與 `config.local` / `daemon.json` / `.env*` 機密黑名單；`buildSanitizedHumanPtyEnvDelta`（`safetyRouter.ts:294-315`）對全部 28 個 AI/CI 鍵寫入 `null` 覆寫並禁止機密進入 CLI `argv`。

#### 2.1.2 公開跨模組契約與 VS Code 擴充點引用邊界盤點
為防止 `[Mode A]` 誤刪合法跨模組公開契約，以下列出經 `ast refs` + `ast grep` 全倉驗證之公開契約面（**全部保留，零誤刪**）：

| 契約載體 | 公開符號／擴充鍵清冊 | 跨模組／外部真實消費端實證 | 處置結論 |
| :--- | :--- | :--- | :---: |
| `yscb/source/knowledge-db/sdk.py`（`__all__` 共 24 項） | `DocCheckCategory`, `DocIssueSeverity`, `DocValidationIssue`, `DocCheckHookRequest`, `DocCheckHookResult`, `ManagedDocRecord`, `UnmanagedDocRecord`, `DocsCheckInput/Output`, `DocsListInput/Output`, `MeansInput/Output`, `KdbStatusInput/Output`, `SpaceCorpusStats`, `LexiconEntry`, `LexiconSourceKind`, `DocScopeFilter`, `DocStatus`, `KDB_{MEANS,DOCS_LIST,DOCS_CHECK,STATUS}_REF` | `agents-workflow-coding`（`module_entry.py:13`、`doc_checkers.py:8-15`、`test_aw_coding_gates_and_e2e.py:891,1140`）直接消費 `DocCheckHookRequest/Result`、`DocCheckCategory`、`DocIssueSeverity`、`DocValidationIssue`、`ManagedDocRecord`、`DocsCheckInput`、`KDB_DOCS_CHECK_REF`；其餘皆為 `@task` CLI/RPC 強型別 I/O DTO 與公開 `TaskRef`。 | **全數保留** |
| `yscb/source/vscode-support/sdk.py`（22 項公開常數／型別／`TaskRef`） | `VIEW_PROTOCOL_VERSION`, `MAX_VIEW_TREE_DEPTH`, `MAX_VIEW_TOTAL_NODES`, `CONTRIB_ID_PATTERN`, `MODULE_ID_PATTERN`, `validate_contrib_identifier`, `VscodeSupportConfig`, `VSCODE_EXTENSION_POINTS`, `Contributed{View,StatusBar,Diagnostics}Spec`, `JsonSchemaBindingSpec`, `QuickPickItemSpec`, `ViewActionSpec`, `ViewNodeCommand`, `ViewNode`, `ViewMetricItem`, `ViewHeaderCard`, `ViewTreeResponse`, `StatusBarBadgeResponse`, `WorkspaceDiagnosticItem`, `WorkspaceDiagnosticsResponse`, `VscodeSyncInput`, `VscodeProjectionReport`, `VSCODE_{STATUS,SYNC,REVERT}_REF` | `agents-workflow`（`vscode_dtos.py:143-153`、`vscode_providers.py:29-36`、`module_entry.py:64-67`）與 `gdrive-workspace`（`vscode_dtos.py:154-164`、`vscode_providers.py:21-30`、`module_entry.py:71-75`）直接匯入 `ViewProtocol v1` 全套 DTO；`Contributed*Spec` 由 Core `Contributes 2.0` 編譯器解碼各模組 `contributes/vscode-support.json`。 | **全數保留**（補齊 `__all__` 封裝私有工廠函式） |
| `ext_synthesizer.py` 合成之 VS Code `package.json` 視圖與指令 ID | 3 個內建視圖（`yscb.daemonRuntime`, `yscb.daemonProfiling`, `yscb.modulesConfig`）、動態視圖 `yscb.contrib.<owner>.<vid>`、17 個 `contributes.commands`（`yscb.{startDaemon,reloadDaemon,stopDaemon,refreshAll,openConsole,openConfigGui,syncWorkspace,daemonStatusBarMenu,openLatestDaemonLog,hideModule,unhideModule}` 及 6 個 `yscb.node.*`）與執行期內部指令（`yscb._dispatchNodeCommand`, `yscb.copyDaemonErrors`, `yscb.dismissDaemonErrors`） | 17 個宣告指令與 3 個執行期內部指令 1:1 對應 `extension.ts:643, 1545-1650` 之 `registerCommand` 及 `viewCoordinator.ts:656, 728-730, 749` Markdown Tooltip `command:` URI。 | **全數保留** |

---

### 2.2 五維度靜態診斷總表 (D1-D5 Tiered Findings Matrix)

本分片共檢出 **12 項結構與程式碼診斷發現**（`[P0]` **2 項**、`[P1]` **8 項**、`[P2]` **2 項**）：

| ID | 檔案與行號 (`File:Line`) | 維度 | 嚴重度 | 核心異味與缺陷摘要 | 處方法則 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| `[C-01]` | `yscb/source/vscode-support/vscode_support/workspace_sync.py:72-95, 489-666` | `D4` / `D5` | `[P0]` | `DevCheckFinding` 線索欄位與 `yscb.dev.sdk.CheckFinding` 嚴重失配（漏必填 `category`、`file` vs `file_path`、`line: None` vs `int = 0`、`"fail"` vs `"FAIL"`），一旦檢出違規即觸發 `DataclassCodec` 解碼失敗並吞沒全部 9 條 `VSCODE_*` 規則為 `EXTERNAL_VALIDATOR_ERROR` | `S5` |
| `[C-02]` | `yscb/source/vscode-support/extension_src/src/extension.ts:152-1895` | `D1` / `D4` | `[P0]` | 單一 `1,744` 行 `activate()` 閉包混雜 **6 條正交變更軸**與 6 個前向可變空函式指標（致 `1,897` 行 0% 直接單元測試），且存在 Config `WebviewPanel` 未納管／重複多開、`vscode.git` 倉庫關閉監聽器累積與 `TreeView.onDidChangeVisibility` 等 `Disposable` 洩漏 | `S6`, `S5` |
| `[C-03]` | `yscb/source/knowledge-db/module_entry.py:5, 601-639`<br>`yscb/source/knowledge-db/knowledge_db/governance/checker.py:523, 628-633, 665, 688` | `D4` / `D1` / `D2` | `[P1]` | `module_entry.py:616` 使用未匯入之 `Sequence` 型別註記（執行期 `get_type_hints` 拋 `NameError`）且底層空間統計收集器違反 SLAP；`run_docs_check` 殘留 0 呼叫端啟用之預設 `stamp_watermark=True` 分支，潛藏繞過 `ast_sync_ok` 與下游 `checkers` 誤蓋水位線風險 | `S2`, `S6` |
| `[C-04]` | `yscb/source/knowledge-db/knowledge_db/{governance,lexicon,store,sync}/__init__.py`<br>`yscb/source/vscode-support/module_entry.py:221`<br>`yscb/source/vscode-support/extension_src/src/viewCoordinator.ts:304-312` | `D2` | `[P1]` | 經 `ast refs` + `ast grep` 雙重實證之 0 生產引用死碼：(1) `knowledge-db` 4 個未曾被套件級匯入之內部 `__init__.py` 桶裝重匯出（共 122 行）；(2) `vscode-support` 頂層廢棄實例 `MODULE = VscodeSupportModule()`；(3) `DaemonRefreshTracker` 已退役之 Wave 1 方法 `recordSelfDispatch` / `cancelSelfDispatch` | `S2`, `S6` |
| `[C-05]` | `yscb/source/knowledge-db/module_entry.py:482-559`<br>`yscb/source/knowledge-db/knowledge_db/governance/gate.py:296-395` | `D3` | `[P1]` | `docs_check` 與 `execute_gate_sync_docs` 重複實作探針快取重驗、`run_enabled_checkers_and_merge` 與雙水位線簽章蓋印骨架，且 `gate_sync_docs` 快取未命中時退化為 `trust_indexed_paths=False` 亦未回填 `_docs_check_cache` | `S3` |
| `[C-06]` | `yscb/source/knowledge-db/module_entry.py:129, 165-209, 616-628`<br>`yscb/source/knowledge-db/knowledge_db/governance/hooks.py:25-58, 181-305`<br>`yscb/source/knowledge-db/knowledge_db/lexicon/mutations.py:60`<br>`yscb/source/knowledge-db/knowledge_db/sync/coordinator.py:124-160` | `D3` / `D4` | `[P1]` | 5 處重複手寫 `SpaceClient` 批次轉單筆 `(SPACE_NOT_FOUND, ACCESS_DENIED)` 退避骨架（致 `scan_non_plan_space_sig` `try/except` 巢狀 `> 3` 層）；6 處以無型別 `agg: Optional[object]` 傳遞 `AggregatedContributes` | `S3`, `S4`, `S5` |
| `[C-07]` | `yscb/source/knowledge-db/knowledge_db/governance/ast_adapter.py:473-684`<br>`yscb/source/knowledge-db/knowledge_db/governance/checker.py:329-468`<br>`yscb/source/knowledge-db/knowledge_db/governance/frontmatter.py:247-248`<br>`yscb/source/knowledge-db/knowledge_db/sync/coordinator.py:282-284` | `D3` / `D4` | `[P1]` | 6 個治理函式重複傳遞 5–6 個快取字典（參數達 9–11 個）；`_prewarm_docs_ast_caches` 於 `<= 16` 檔回退分支重複走訪 `norm_source_paths` 且漏濾 `_NON_CODE_ASSET_EXTS`；`frontmatter.py` 與 `coordinator.py` 重複實作 BOM/CRLF 正規化與 BLAKE2b-64 雜湊 | `S3`, `S5` |
| `[C-08]` | `yscb/source/vscode-support/extension_src/src/types.ts:100-122`<br>`yscb/source/vscode-support/extension_src/src/viewCoordinator.ts:519-521, 662-708`<br>`yscb/source/vscode-support/extension_src/src/dashboardWebview.ts:38-40, 97-130`<br>`yscb/source/vscode-support/extension_src/src/{configWebview,rpcClient,extension}.ts` | `D3` / `D4` | `[P1]` | `DaemonStatusSnapshot` 6 個核心子結構退化為無型別 `JsonObject` 且散落 5 處無檢驗 `as unknown as` 強轉；`viewCoordinator.ts` 與 `dashboardWebview.ts` 重複定義 `safeNum` 與 ~35 行 Daemon 狀態／Quiesce／Reload／健康度推導骨架 | `S3`, `S5` |
| `[C-09]` | `yscb/source/vscode-support/extension_src/src/configWebview.ts:34-98, 224-625`<br>`yscb/source/vscode-support/extension_src/src/offlineStore.ts:276-364`<br>`yscb/source/vscode-support/extension_src/src/activityConsole.ts:205-224` | `D3` / `D1` | `[P1]` | `configWebview.ts` 於 TypeScript 主機端與 402 行內嵌 HTML `<script>` 字串重複實作兩套 JSON Schema `$ref` 遞迴機密欄位探測器；`offlineStore.ts` 與 `activityConsole.ts` 3 處重複實作 `.jsonl` 排除符號連結之常規檔目錄掃描迴圈 | `S1`, `S3` |
| `[C-10]` | `yscb/source/vscode-support/sdk.py:1-355`<br>`yscb/source/vscode-support/extension_src/src/types.ts:131`<br>`yscb/source/vscode-support/vscode_support/workspace_sync.py:302-666` | `D1` / `D2` | `[P1]` | `vscode-support/sdk.py` 缺少 `__all__` 匯出護欄（暴露私有 `_empty_*` 工廠）且 `ViewNodeCommand.kind` 與前端專屬 `"open_git_diff"` 未明確分層；`workspace_sync.py` 混放 `settings.json` 同步／還原鍵表與 `dev check` 捆包驗證器 | `S1`, `S6` |
| `[C-11]` | `yscb/source/knowledge-db/module_entry.py:528`<br>`yscb/source/knowledge-db/knowledge_db/governance/{ast_adapter.py:610,checker.py:525,gate.py:328}` | `D5` | `[P2]` | 探針快取容量 `4`、Phase-1 型別下推門檻 `16` 及輸出摺疊預設上限 `25`（未對齊引用 `sdk._DOCS_CHECK_DEFAULT_CAP`）散落魔術數值 | `S5` |
| `[C-12]` | `yscb/source/vscode-support/vscode_support/workspace_sync.py:617` | `D5` | `[P2]` | 擴充捆包體積上限 `200 * 1024` 直接硬編碼於驗證分支，未提升為模組級具名常數 `_MAX_EXTENSION_BUNDLE_BYTES`（對照 `build.mjs:13`） | `S5` |

---

### 2.3 P0 關鍵缺陷、契約斷裂與正交職責混雜深度剖析

#### 1. `[C-01]` `[P0]` `workspace_sync.py` 之 `DevCheckFinding` 與 `dev.sdk.CheckFinding` 跨模組線索契約斷裂 (`D4` / `D5`)
- **實證座標**：
  - 生產端定義：`yscb/source/vscode-support/vscode_support/workspace_sync.py:72-95, 489-666`（掛載於 `yscb/source/vscode-support/contributes/dev.json:1-8` 之 `check_validators`）。
  - 呼叫端契約：`yscb/source/dev/sdk.py:201-234`（`CheckFinding`、`CheckValidatorInput`、`CheckValidatorOutput`）與 `yscb/source/dev/dev/checker.py:1507-1550`（`_run_external_check_validators`）。
- **根因剖析**：
  `dev/checker.py:1507-1514` 以強型別 `TaskRef(validator.task_id, CheckValidatorInput, CheckValidatorOutput)` 跨模組呼叫 `vscode-support.validate_contributes_and_bundle`。當工作區完全合規（`findings == ()`）時，`{"findings": []}` 可順利通過 `DataclassCodec` 反序列化，導致日常無違規狀態下完全掩蓋線索失配；然而一旦觸發全部 9 條驗證規則之任一條（`VSCODE_CONTRIB_JSON_INVALID`、`VSCODE_CONTRIB_ID_INVALID`、`VSCODE_ACTION_ID_INVALID`、`VSCODE_ACTION_ID_DUPLICATE`、`VSCODE_BUNDLE_MISSING`、`VSCODE_BUNDLE_TOO_LARGE`、`VSCODE_BUNDLE_DRIFT`、`VSCODE_BUNDLE_SRC_DRIFT`、`VSCODE_BUNDLE_CHECK_ERROR`），雙方欄位即發生四重衝突：
  1. `dev.sdk.CheckFinding` 要求必填無預設值欄位 `category: str`，`DevCheckFinding` 完全缺漏；
  2. `dev.sdk.CheckFinding` 欄位名為 `file_path: str = ""`，`DevCheckFinding` 卻輸出 `file: Optional[str] = None`；
  3. `dev.sdk.CheckFinding` 要求 `line: int = 0`（非 `Optional`），`DevCheckFinding` 卻預設序列化 `"line": null`；
  4. `dev/checker.py:1062-1066`（`_emit_finding`）比對大寫 `CheckSeverity`（`"FAIL"` / `"WARN"` / `"OFF"`），`DevCheckFinding` 卻填寫小寫 `"fail"`。
  結果 `ctx.call(val_ref, val_req)` 直接拋出 `CODEC_VALIDATION_FAILED`，被 `dev/checker.py:1515` 攔截降級為單筆籠統之 `EXTERNAL_VALIDATOR_ERROR`，**100% 吞沒真實規則 ID、錯誤檔案路徑與修復提示**。
- **無損重構處方 (`S5`)**：
  比照 `yscb/source/knowledge-db/knowledge_db/entry_dtos.py:16-77` 之選配依賴標準模式，建立獨立驗證器模組（如 `vscode_support/validator.py`），以 `try: from yscb.dev.sdk import CheckFinding, CheckValidatorInput, CheckValidatorOutput except ImportError:` 定義 100% 欄位與預設值對齊之 `_FallbackCheckFinding(rule_id: str, category: str, message: str, line: int = 0, file_path: str = "", severity: str = "FAIL")`，將所有規則改填 `category="CONTRACT"`、`file_path=...`、`line=0`、`severity="FAIL"`，並補齊 `dataclasses.fields` 雙向契約對齊測試。

#### 2. `[C-02]` `[P0]` `extension.ts` 1,744 行單體 `activate()` 混雜 6 條正交變更軸與 `Disposable` 資源洩漏 (`D1` / `D4`)
- **實證座標**：`yscb/source/vscode-support/extension_src/src/extension.ts:85-1895` 與 `yscb/source/vscode-support/extension_src/build.mjs:33-53`。
- **根因剖析**：
  1. **違反 SRP/CCP 之六軸正交耦合（`D1`）**：`activate(context)`（`L152-1895`，單一函式長達 `1,744` 行）將 6 條完全正交之變更軸全部塞入同一閉包作用域，並被迫宣告 6 個可變空函式指標（`dispatchCommandRef`、`syncDaemonTitleRef`、`copyDaemonErrorsRef`、`dismissDaemonErrorsRef` 於 `L302-305`，`applyHiddenModules` 於 `L413`，`triggerContributedOnly` 於 `L741`）作跨數百行前向綁定：
     - **軸 A（互動式 PTY 終端與子行程 REPL，`L1315-1533`）**：`openYscbConsole`、`runConsoleLine`、ANSI 游標／歷史列編輯器、`childProcess.spawn` 與 `PerfLogTailer` 500ms 輪詢，與側邊欄視圖零共享狀態；
     - **軸 B（模組組態 WebviewPanel 控制器，`L443-552`）**：`openConfigGui`、`refreshPanelState` 與機密儲存互動；
     - **軸 C（`vscode.git` 擴充觀察器與狀態映射，`L834-923`）**：`initGitObserver`、`attachGitRepo`、`mapGitStatus`、`collectGitChangedItems`；
     - **軸 D（內建 Daemon Runtime / Profiling 雙 WebviewView、0px 狀態列與錯誤已讀持久化，`L238-395, 648-831`）**；
     - **軸 E（動態貢獻 `views` / `status_bar` / `diagnostics` 註冊與動作派發器，`L85-142, 554-645, 925-1220`）**；
     - **軸 F（檔案系統監聽器群與焦點感知輪詢迴圈，`L1651-1894`）**。
     此結構亦導致 `build.mjs --test-modules`（`build.mjs:36-44`）只能編譯其餘 7 個 `.ts` 檔，使 `extension.ts`（佔 TypeScript 總量 33%）處於 **0% 直接單元測試覆蓋**盲區。
  2. **`Disposable` 與面板生命週期洩漏（`D4`）**：
     - **Config `WebviewPanel` 未納管與重複多開（`L443-552`）**：`vscode.window.createWebviewPanel`（`L444`）既未推入 `context.subscriptions`，亦未以 `Map<string, vscode.WebviewPanel>` 按 `modId` 去重復用（點擊同一模組 N 次會開啟 N 個重複組態分頁，且擴充停用時不會自動銷毀開啟中之分頁）；`panel.onDidDispose`（`L451`）與 `panel.webview.onDidReceiveMessage`（`L509`）回傳之 `Disposable` 亦遭丟棄。
     - **Git 倉庫關閉監聽器洩漏（`L857-876`）**：`attachGitRepo` 將 `repo.state.onDidChange(notifyGitViews)` 直接推入全域 `context.subscriptions`（`L860`），但 `api.onDidCloseRepository`（`L875`）未釋放已關閉倉庫之監聽器（於 Git worktree／子模組反覆開關期間持續累積死監聽器，且 `WeakSet` 無法回收被 `context.subscriptions` 強引用之閉包）。
     - **視圖事件 `Disposable` 漏掛載（`L313, 332, 340, 360, 368, 372, 951, 960, 964, 983`）**：`treeViewRef.onDidChangeVisibility`（`L983`）回傳之 `Disposable` 未納入 `context.subscriptions`；3 處 `resolveWebviewView` 重複註冊 `onDidReceiveMessage` / `onDidChangeVisibility` 時未將舊有視圖監聽器收斂至隨 `onDidDispose` 釋放之局部 `Disposable` 容器。
- **無損重構處方 (`S6` + `S5`)**：
  按正交變更軸將 `extension.ts` 拆分為獨立可測控制器（`ptyConsoleController.ts`、`configPanelController.ts`、`gitChangesObserver.ts`、`daemonViewsController.ts`、`contribViewsController.ts`），消除全部 6 個可變前向函式指標：
  1. `configPanelController.ts` 以 `Map<string, vscode.WebviewPanel>` 實作同 `modId` 單例 `panel.reveal()`，並於擴充 `dispose()` 及 `onDidDispose` 完整釋放面板與訊息監聽器；
  2. `gitChangesObserver.ts` 以 `Map<VsGitRepo, vscode.Disposable>` 管理每倉 `state.onDidChange`，於 `onDidCloseRepository(repo)` 精確呼叫 `.dispose()` 並移除鍵值；
  3. 所有 `TreeView` / `WebviewView` 事件訂閱統一收斂至隨視圖與 `context.subscriptions` 雙向釋放之清理清單，並將無 `vscode` 硬耦合之協調邏輯納入 `build.mjs --test-modules` 單元測試。

---

### 2.4 P1 結構耦合、重複骨架與型別契約處方 (`C-03` ~ `C-10`) 與 P2 局部收斂 (`C-11` ~ `C-12`)

#### 2.4.1 `knowledge-db` 模組 P1 / P2 發現與處方
1. **`[C-03]` `[P1]` 未匯入 `Sequence` 註記與過時 `stamp_watermark=True` 預設分支 (`D4` / `D1` / `D2`)**：
   - `yscb/source/knowledge-db/module_entry.py:5` 僅匯入 `from collections.abc import Mapping`，卻於 `L616`（`_collect_covered_space_files`）標註 `entry_groups: list[Sequence[object]] = []`，任何呼叫 `typing.get_type_hints` 或靜態型別檢查皆會觸發 `NameError: name 'Sequence' is not defined`；且 `_collect_covered_space_files`（`L601-639`）屬探針快取底層空間檔案快照收集細節，置於頂層 `module_entry.py` 違反 SLAP，應按 `S2`/`S6` 連同 `Sequence` 匯入一併下沉至 `knowledge_db/governance/probe_cache.py`。
   - `yscb/source/knowledge-db/knowledge_db/governance/checker.py:523, 628-633, 665, 688`：`_run_docs_check_core` 與 `run_docs_check` 預設 `stamp_watermark: bool = True`，但全倉 7 處呼叫端（`module_entry.py:513`、`gate.py:315`、`test_governance_unit.py:348,470,578,702,726`）100% 傳入 `stamp_watermark=False`。因水位線不變量強制要求「必須在執行下游 `checkers` 合併且 `ast_sync_ok=True` 後始可寫入 `WM_LAST_DOCS_CHECK_GEN` 與 `WM_LAST_DOCS_CHECK_SIG`」，保留預設 `True` 分支一旦被新呼叫端誤用，將直接寫入空白 `spaces_sig=""` 並繞過 `checkers` 門禁。`[Mode A]` 下應直接刪除 `stamp_watermark` 參數與 `L628-633` 分支，同步移除 7 處呼叫端冗餘參數。
2. **`[C-05]` `[P1]` `docs_check` 與 `execute_gate_sync_docs` 雙重驗證／快取／蓋印骨架重複及快取未回填 (`D3`)**：
   - `yscb/source/knowledge-db/module_entry.py:482-559` 與 `yscb/source/knowledge-db/knowledge_db/governance/gate.py:296-395` 重複編排「探針快取重驗 → `D1`–`D4` 掃描 → `run_enabled_checkers_and_merge` → `error_count == 0 and sync_res.ast_sync_ok` 雙水位線蓋印／歸零」管線；且 `gate.py:246, 310-317` 將 `docs_check_cache` 宣告為唯讀 `Mapping`，於快取未命中時退回呼叫 `run_docs_check(..., trust_indexed_paths=False)`，既喪失已同步索引路徑之零 VFS `stat` 快取優化，亦未回填 `_docs_check_cache`。
   - **處方 (`S3`)**：於 `knowledge_db/governance/` 提煉共用 `execute_cached_docs_check_pipeline(ctx, repo, cfg, sync_res, eff_spaces, doc_types, checkers, docs_check_cache, *, path_prefixes, strict)`（`docs_check_cache: dict[tuple[object, ...], DocsCheckCacheEntry]`），在保留 `docs_check`（回傳 `DocsCheckOutput`）與 `gate_sync_docs`（`strict=False`、組裝 `AwPlanGateResult` 與前 5 筆 `WARN` 摘要）20% 呈現差異前提下，100% 統一快取命中、快取回填、`trust_indexed_paths=True` 與雙水位線蓋印邏輯。
3. **`[C-06]` `[P1]` 5 處重複 `SpaceClient` 批次退避骨架與 6 處無型別 `agg: Optional[object]` (`D3` / `D4`)**：
   - `module_entry.py:165-209`、`module_entry.py:616-628`、`governance/hooks.py:181-204`、`governance/hooks.py:233-305`（`try/except` 巢狀達 4 層）與 `sync/coordinator.py:124-160` 共 5 處重複手寫「`len(sids) >= 2` 呼叫 `status_many` / `scan_many` / `list_files_many`，捕獲 `(SPACE_NOT_FOUND, ACCESS_DENIED)` 後逐筆回退單空間查詢」。應於 `knowledge_db/sync/spaces.py` 提煉 `batch_space_statuses`、`batch_scan_spaces` 與 `batch_list_space_files`（`S3` + `S4`），將 `scan_non_plan_space_sig` 壓平至 `<= 2` 層縮排。
   - `module_entry.py:129`、`governance/hooks.py:25, 34, 43, 51` 與 `lexicon/mutations.py:60` 將 `agg` 標註為 `Optional[object]`；應改自 `core.surface.sdk.advanced` 匯入公開 `AggregatedContributes`（`S5`）。
4. **`[C-07]` `[P1]` 治理管線 9–11 參數快取資料泥團、回退分支非程式碼副檔名漏濾與重複雜湊 (`D3` / `D4`)**：
   - `ast_adapter.py:473-565`（11 參數）、`ast_adapter.py:568-684`（9 參數）與 `checker.py:329-468`（11 參數）等 6 個函式重複傳遞 `file_sym_cache`、`ancestor_cache`、`vfs_exists_cache`、`vfs_is_dir_cache`、`dir_files_cache`、`slug_cache`；應以 `S5` 封裝為 `@dataclass(slots=True) class _DocsCheckCaches`，將簽章收斂至 `<= 5` 參數。
   - `ast_adapter.py:591-609` 已走訪全部非 `deprecated`/`archived` 文檔之 `norm_source_paths` 並過濾 `_NON_CODE_ASSET_EXTS`，但當 `len(candidate_files) <= 16` 或 `not p1_ok` 時，落入 `L641-656` 重新走訪同一雙層迴圈，且**漏掉 `_posix_ext_lower(rel) not in _NON_CODE_ASSET_EXTS` 過濾**，導致目錄型 `source_paths` 內之 `.md`/`.json`/`.png` 資產被送入 `AST_QUERY_NODES_REF`；應合併為單次檔案探索（`S3`）。
   - `frontmatter.py:247-248` 與 `sync/coordinator.py:282-284`（`_quick_md_hash`）重複實作 BOM/CRLF 正規化與 8-byte BLAKE2b `content_hash`；應提煉單一 `compute_markdown_content_hash(raw_text)` SSOT，杜絕雜湊演算法漂移導致全量重解析之風險。
5. **`[C-11]` `[P2]` 魔術常數收斂 (`D5`)**：將 `module_entry.py:528` 之 `4` 提升為 `_DOCS_CHECK_CACHE_CAP: Final[int] = 4`、`ast_adapter.py:610` 之 `16` 提升為 `_PHASE1_PUSHDOWN_MIN_FILES: Final[int] = 16`，並令 `checker.py:525, 667, 690` 與 `gate.py:328` 統一引用 `sdk._DOCS_CHECK_DEFAULT_CAP`（`25`）。

#### 2.4.2 `vscode-support` 模組 P1 / P2 發現與處方
1. **`[C-08]` `[P1]` `DaemonStatusSnapshot` 無型別 `JsonObject` 欄位與重複 Daemon 狀態推導骨架 (`D3` / `D4`)**：
   - `extension_src/src/types.ts:100-122` 將 `active_tier1_workers`、`profiler_summary`、`recent_background_errors`、`in_flight_tasks`、`active_locks`、`quiesce_state` 6 個欄位定義為原始 `JsonObject` / `Record<string, JsonValue>`，且 `extension.ts:1016, 1143, 1184`、`configWebview.ts:121`、`rpcClient.ts:525` 存在 5 處無結構校驗之 `as unknown as` 轉型。
   - `viewCoordinator.ts:519-521, 662-708`（`buildDaemonStatusBarState`）與 `dashboardWebview.ts:38-40, 97-130`（`buildDaemonDashboardPayload`）各自定義私有 `safeNum`，並逐行複製 ~35 行 `isReloading` / `isRunning` / `quiesce` / `inFlightCount` / `activeTurns` / `degraded` / `computeUnackedDaemonErrors` 狀態分類邏輯。
   - **處方 (`S3` + `S5`)**：於 `types.ts` 補齊 `Tier1WorkerSnapshot`、`InFlightTaskSnapshot`、`ActiveLockSnapshot`、`QuiesceStateSnapshot`、`BackgroundErrorSnapshot` 介面與輕量型別守衛函式；於 `viewCoordinator.ts` 提煉共用 `deriveDaemonHealthSummary(snap, busyAction, errorAck)` 供狀態列與儀表板共用。
2. **`[C-09]` `[P1]` `configWebview.ts` 雙重 JSON Schema 機密掃描器與 3 處重複 `.jsonl` 目錄掃描 (`D3` / `D1`)**：
   - `extension_src/src/configWebview.ts` 於 TypeScript 主機端（`_schemaContainsSecretNode`，`L34-98`）與 `buildConfigWebviewHtml` 402 行內嵌 `<script>` 字串（`resolveSchema` / `isDirectSecret` / `schemaContainsSecret`，`L327-404`）重複維護兩套 `$ref` / `properties` / `anyOf` 遞迴機密探測器。應按 `S1` + `S3` 於主機端 TypeScript 預先解析各欄位之 `{ key, scType, nullable, directSecret, containsNestedSecret, enumValues, defaultValue, description }` 描述陣列傳入 Webview，刪除前端 ~80 行無型別重複 Schema 解析碼，並使欄位推導邏輯可直接受 Node 單元測試驗證。
   - `offlineStore.ts:276-306`（`findLatestLogUri`）、`offlineStore.ts:323-351`（`PerfLogCache.scan`）與 `activityConsole.ts:205-224`（`PerfLogTailer.listRegularJsonlFiles`）3 處重複實作 `readdirSync` + `.endsWith(".jsonl")` + `lstatSync` 排除符號連結之常規檔列舉；應於 `offlineStore.ts` 提煉單一 `listRegularJsonlFiles(dirPath)` 共用（`S3`）。
3. **`[C-10]` `[P1]` `vscode-support/sdk.py` 補齊 `__all__`、前後端 `ViewNodeCommand.kind` 分層與 `workspace_sync.py` 職責拆分 (`D1` / `D2`)**：
   - 為 `yscb/source/vscode-support/sdk.py` 補齊顯式 `__all__`（對齊 `knowledge-db/sdk.py:382-407`，封裝 `_empty_json_object` 與 `_empty_nested_args`）；並於 `extension_src/src/types.ts:130-143` 將純前端 Git 變更列專用之 `"open_git_diff"` 分離為 `ClientViewNodeCommand = ViewNodeCommand | { kind: "open_git_diff"; target_uri: string }`，使 `ViewNodeCommand` 與 Python `sdk.py:196` 保持 1:1 協定鏡像。
   - 將 `workspace_sync.py:489-666` 之 `dev check` 驗證器拆出至獨立 `vscode_support/validator.py`（配合 `[C-01]`），並於 `workspace_sync.py:356-475` 提煉受管鍵對照表以收斂 `run_sync` 與 `run_revert` 之鏡像合併／移除骨架（`S1` + `S6`）。
4. **`[C-12]` `[P2]` 魔術常數收斂 (`D5`)**：將 `workspace_sync.py:617` 之 `200 * 1024` 提升為 `_MAX_EXTENSION_BUNDLE_BYTES: Final[int] = 200 * 1024`。

---

### 2.5 Mode A 死碼雙重驗證與反向反詰 (Dual-Verified Dead Code & Falsification)

#### 2.5.1 `D2` / `Mode A` 刪除與破壞性收斂雙重驗證清冊 (`ast refs` + `ast grep`)

| 目標符號／檔案 | `ast refs` 靜態圖譜結果 | `ast grep` 全倉字面掃描結果 | 需同步更新之呼叫端 (`Callers to Update in Sync`) | `Mode A` 處置動作 |
| :--- | :--- | :--- | :--- | :--- |
| `yscb/source/knowledge-db/knowledge_db/governance/__init__.py`（8 項重匯出） | `0` 筆關聯 | 僅 `test_governance_unit.py:60-66` 匯入子模組（`import ast_adapter` 等），`0` 處匯入套件重匯出符號 | 無（`0` 處呼叫端） | 刪除桶裝重匯出，收斂為 3 行空 `__all__: tuple[str, ...] = ()`（對齊 `knowledge_db/__init__.py`） |
| `yscb/source/knowledge-db/knowledge_db/lexicon/__init__.py`（8 項重匯出） | `0` 筆關聯 | 僅 `test_lexicon.py:14-16` 匯入子模組，`0` 處匯入套件重匯出符號 | 無（`0` 處呼叫端） | 同上，收斂為空 `__all__` |
| `yscb/source/knowledge-db/knowledge_db/store/__init__.py`（14 項重匯出） | `0` 筆關聯 | 僅 `test_store_and_sync.py:39-41` 與 `test_governance_unit.py:67-68` 匯入子模組，`0` 處匯入套件重匯出符號 | 無（`0` 處呼叫端） | 同上，收斂為空 `__all__` |
| `yscb/source/knowledge-db/knowledge_db/sync/__init__.py`（7 項重匯出） | `0` 筆關聯 | 僅 `test_store_and_sync.py:42-44` 與 `test_governance_unit.py:69-70` 匯入子模組，`0` 處匯入套件重匯出符號 | 無（`0` 處呼叫端） | 同上，收斂為空 `__all__` |
| `checker.py` 之 `stamp_watermark` 參數與 `L628-633` 分支（`[C-03]`） | 僅內部傳遞 `run_docs_check` → `_run_docs_check_core` | 全倉 17 處命中（100% 傳入 `stamp_watermark=False`，`0` 處使用 `True`） | `yscb/source/knowledge-db/module_entry.py:513`、`yscb/source/knowledge-db/knowledge_db/governance/gate.py:315`、`yscb/source/knowledge-db/tests/test_governance_unit.py:348, 470, 578, 702, 726`（另同步更新 `docs/knowledge-db/governance.md:72-73` 描述） | 移除 `stamp_watermark` 參數與死分支，水位線統一由 checker 後置管線蓋印 |
| `yscb/source/vscode-support/module_entry.py:221` 之 `MODULE = VscodeSupportModule()` | `0` 筆關聯 | 全倉 377 個 `.py` 檔僅 `module_entry.py:221` 1 處定義；且 `core/execution/runtime/module_loader.py:905-948` 僅讀取 `create_module()` 或自動實例化 `Module` 子類別 | 無（`0` 處呼叫端） | 直接刪除 `MODULE = VscodeSupportModule()`，消除載入期冗餘廢棄實例 |
| `viewCoordinator.ts:304-312` 之 `DaemonRefreshTracker.recordSelfDispatch` & `cancelSelfDispatch` | `0` 筆關聯 | 生產端 `extension_src/src/*.ts` `0` 呼叫（已被 `beginSelfCall`/`finishSelfCall` 取代）；僅舊測試與設計備忘引用 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs:1179, 1184, 1187, 1446, 1447, 1452, 1453`（移除過時 Wave 1 測試斷言）及 `docs/vscode-support/DESIGN_NOTES.md:80`（更新文檔方法名） | 刪除兩個已退役 Wave 1 方法並重新執行 `npm run build` 更新捆包雜湊 |

#### 2.5.2 疑似異味之反向反詰與偽陽性排除 (Adversarial Falsification)
1. **`RpcConnectionFsm.getEpoch()`（`rpcClient.ts:135-137`）— 排除 `D2` 死碼刪除**：雖 `ast refs` 顯示生產端 0 呼叫，但 `extension.test.mjs:292, 306` 透過此 1 行唯讀觀察器驗證 Daemon 重啟 `boot_id` 切換時連線世代遞增，屬避免測試直接耦合私有欄位 `connectionEpoch` 之合法測試探針（符合 `exploration-and-delegation.md` §3 第 3 款排除條件）。
2. **`yscb.copyDaemonErrors` / `yscb.dismissDaemonErrors` 未列入 `ext_synthesizer.py` `_BUILTIN_COMMANDS` — 排除漏註冊缺陷**：兩者於 `extension.ts:1603-1604` 透過 `registerCommand` 註冊，僅供受信任 `MarkdownString`（`md.isTrusted = true` 於 `L690`）狀態列懸浮卡片點擊觸發；不寫入 `package.json` `contributes.commands` 與 `yscb._dispatchNodeCommand` 同理，可避免污染全域 Command Palette，屬刻意設計。
3. **`yscb.daemonStatusBarMenu`（`ext_synthesizer.py:47`、`extension.ts:1626`）— 排除死指令**：雖狀態列主點擊已改綁 `workbench.view.extension.yscb-explorer`（`extension.ts:393`），但該指令仍暴露於 Command Palette（`"YSCB: Daemon Quick Actions"`）並由 `test_ext_synthesizer.py:476` 明文鎖定為公開快捷選單入口，應予保留。
4. **Python `_serialize_action_spec`（`ext_synthesizer.py:165-235`）與 TypeScript `TaskCliIndexCache`（`safetyRouter.ts:505-551`）雙端解析 `tasks.index.json` — 排除跨語言冗餘**：前者於 `vscode sync` 期靜態烘焙 `ViewActionSpec` 標題／列內動作，後者於點擊期動態解析 RPC `ViewNodeCommand`（`kind: "run_task" | "pick_and_run"`）執行期回傳之任意 `task_id`，執行時機與生命週期正交，不可強行合併。
5. **`readJsonlChunkSafe`（`offlineStore.ts:17-83`）尾端不完整行偏移推進 — 排除生產資料遺失**：生產端唯一呼叫者 `PerfLogCache.scan`（`L356`）恆傳入 `byteOffset = 0`（僅於檔案超過 `64 KiB` 時觸發 `readStart > 0` 並以 `0x0A` 安全切齊首行 UTF-8 邊界），且後續寫入改變 `st.size` 後會整窗重讀，無增量偏移漏行問題。

---

### 2.6 測試套件六大異味審計 (Test Suite Audit: `T-01` ~ `T-06`)

針對 `knowledge-db`（4 個 `.py` 測試檔）與 `vscode-support`（4 個 `.py` 測試檔 + 1 個 `.test.mjs` 擴充測試檔，合計 **9 個測試檔**）逐行對照 `T-01`–`T-06` 準則審計如下：

| 異味 ID | 檢出座標 (`File:Line`) | 異味實證與根因剖析 | 淨化與修復處方 |
| :---: | :--- | :--- | :--- |
| `[T-01]`<br>空洞／寬鬆斷言與過度 Mock 受測目標 | • `yscb/source/vscode-support/tests/test_ext_synthesizer.py:438-440, 502, 576-589, 610-622`<br>• `yscb/source/knowledge-db/tests/test_governance_unit.py:846, 864-866, 947, 977-981`<br>• `yscb/source/vscode-support/extension_src/test/extension.test.mjs:494-498, 945-951, 1361-1382, 1512-1516` | 1. **`test_ext_synthesizer.py` 無型別字典呼叫掩蓋 `P0` 契約斷裂**：以字串 `"vscode-support.validate_contributes_and_bundle"` 與 `out["findings"] if isinstance(out, dict) else out.findings` 寬鬆雙分支取值，繞過 `yscb.dev.sdk.CheckValidatorOutput` 強型別 `TaskRef` 解碼，直接漏抓 `[C-01]` 線索崩潰。<br>2. **`test_governance_unit.py` 同時 Mock 受測核心管線**：於 `TestGovernanceHooksGateAndStatusUnit` 同時 `patch.object` 替換 `sync_docs_workspace`、`run_docs_check`、`run_docs_check_with_probes` 與 `find_plan_affected_managed_docs`，並設 `vfs = None`，導致 `gate.py:300` 探針快取重驗分支在單元測試中 100% 被跳過。<br>3. **`extension.test.mjs` 脆弱 `<script>` 原始碼字串包含檢查**：以 `html.includes('scType === "array" || scType === "object"')`、`!pHtml.includes("if (p.alerts.length > 0)")` 檢查內嵌 JS 程式碼片段而非實際解析行為。 | 1. 全面改用強型別 `TaskRef`（`VSCODE_SYNC_REF`、`TaskRef(..., CheckValidatorInput, CheckValidatorOutput)` 與 `DEV_CHECK_REF`）斷言真實回傳 DTO。<br>2. 以記憶體型 `_InMemoryKdbVfs` + 真實 SQLite `:memory:`/`ModuleDatabase` 驅動 `gate_sync_docs` 真實管線，移除對受測函式本身之 `patch.object`。<br>3. 配合 `[C-09]` 將 Schema 欄位推導提煉為純 TypeScript 函式直接作行為斷言，HTML 測試僅驗證 CSP nonce 與關鍵 DOM 資料屬性。 |
| `[T-02]`<br>碎片檔、時間序命名與重複假物件樣板 | • `yscb/source/vscode-support/tests/test_bundle_sync.py:1-58`<br>• `yscb/source/knowledge-db/tests/{test_governance_unit.py,test_store_and_sync.py,test_lexicon.py,test_kdb_e2e.py:175-219}`<br>• `yscb/source/vscode-support/extension_src/test/extension.test.mjs:22-91, 878-928, 1127-1145, 1385, 1457, 1494` | 1. **單方法碎片檔**：`test_bundle_sync.py`（58 行單一測試方法）與 `test_ext_synthesizer.py:605-664` 驗證完全相同之 200 KiB 上限、`dist_sha256` 與 `sources` SHA-256 同步契約。<br>2. **30+ 個重複內聯 Fake 類別**：`test_governance_unit.py`（18 個 `_FakeVfs`/`_FakeCtx`/`_FakeRepo`）、`test_store_and_sync.py`（13 個 `_Fail*Ctx`/`_Repo`）與 `test_lexicon.py`（3 個內聯假物件且含方法內 `import json` 於 `L106, 111`）高度重複；另有 2 段零 I/O 純 DTO `render_text()` 單元測試誤置於 120s `@e2e_test` `test_kdb_e2e.py:175-219`。<br>3. **工單／波次命名與重複 Mock TCP Server**：`extension.test.mjs` 含 `"Wave 1 regressions: ..."`（`L1385`）、`"Wave 2 regressions: ..."`（`L1457`）、`"REV-02 regressions: ..."`（`L1494`）歷史工單標題，且重複手寫 3 套 `net.createServer` RPC 封包解析器。 | 1. 將 `test_bundle_sync.py` 整併入 `test_ext_synthesizer.py` 後刪除該碎片檔。<br>2. 於 `knowledge-db/tests/` 提煉共用強型別測試雙身（消除全部 9 處測試端 `# type: ignore`），並將 `test_kdb_e2e.py:175-219` 純 DTO 摺疊渲染斷言遷回 `LogicalTestFixture`。<br>3. 將 `Wave 1` / `Wave 2` / `REV-02` 重命名並整併入對應領域測試區塊，統一復用參數化 `startMockDaemon`。 |
| `[T-03]`<br>死碼／墓碑測試 | • `yscb/source/vscode-support/extension_src/test/extension.test.mjs:1178-1191, 1444-1454` | 兩處測試區塊專門呼叫生產端已 0 引用之過時 Wave 1 API `DaemonRefreshTracker.recordSelfDispatch()` 與 `cancelSelfDispatch()`（生產端 `extension.ts:749, 762` 已全面改用 Wave 2 `beginSelfCall` / `finishSelfCall`，後者已由 `L1471-1491` 完整覆蓋）。 | 隨 `[C-04]` 刪除 `recordSelfDispatch` / `cancelSelfDispatch` 同步移除過時 Wave 1 呼叫，保留 `observeSnapshot` 首次快照基準與 `boot_id` 重置邊界斷言於 `beginSelfCall`/`finishSelfCall` 測試中。 |
| `[T-04]`<br>反向耦合與靜態文檔字串 Grep | • `yscb/source/knowledge-db/tests/test_governance_unit.py:114-115, 322, 330, 382, 431, 432, 442, 484, 548`<br>• `yscb/source/knowledge-db/tests/test_store_and_sync.py:162` | **好消息**：全部 9 個測試檔 **0 處匯入私有 `core.*` 內部模組**，100% 遵守純 SDK 與 `dev.testing` 公開夾具邊界。惟 `test_governance_unit.py:114-115` 直接讀取 `SKILL.md` 字串作子字串斷言，且測試雙身因未標註 `QueryNodesInput`/`ResolveInput`/`TraverseEdgesInput` 型別縮窄而留下 9 處 `# type: ignore`。 | 以 `isinstance(payload, QueryNodesInput)` 等顯式型別縮窄取代 9 處 `# type: ignore`；移除靜態 `SKILL.md` 字串包含微斷言（交由 `aw compile` 契約驗證）。 |
| `[T-05]`<br>沙箱殘留與跨平台符號連結脆弱性 | • `yscb/source/vscode-support/tests/test_ext_synthesizer.py:554, 625, 631`<br>• `yscb/source/vscode-support/tests/test_jsonc_and_projector.py:199-204`<br>• `yscb/source/vscode-support/extension_src/test/extension.test.mjs:143-144, 717, 821, 1097` | 1. **共享 `WorkspaceTestFixture` 模組殘留**：`create_mock_source_module` 建立之 `bad-contrib`、`bad-contrib-json`、`mock-bundle-check`、`demo-alpha`、`demo-beta` 未註冊 `addCleanup` 刪除，污染同類別後續測試之 `module.source://` 掃描集合。<br>2. **Windows 無特權環境 `fs.symlinkSync` 硬失敗**：`extension.test.mjs` 4 處無條件執行 `fs.symlinkSync`，在未開啟開發者模式之原生 Windows 主機執行 `npm test` 時會因 `EPERM` 直接中斷整批測試。 | 1. 所有 `create_mock_source_module` 呼叫統一配對 `self.addCleanup(shutil.rmtree, mod_dir, True)`。<br>2. 於 `extension.test.mjs` 封裝 `trySymlinkOrSkipOnWinEperm` 輔助函式（僅在 `process.platform === "win32"` 且 `err.code === "EPERM"` 時標記子斷言略過，Linux/macOS/特權 NTFS 維持 100% 強制執行）。 |
| `[T-06]`<br>核心公開 API 與錯誤邊界負向測試缺口 | 詳見下方 `ET-KDB-01..05` 與 `ET-VSC-01..06` | `knowledge-db` 缺少專案詞典損毀 JSON、`gate_sync_docs` 探針快取命中、`health_check` 3 種警告碼與 `clean` 任務級測試；`vscode-support` 缺少 `dev.check` 負向端到端解碼、JSONC 括號／註解損毀細分分支、RPC 惡意／超時封包與 `extension.ts` 抽出控制器之生命週期測試。 | 按下方 11 項 `ET-*` 規格於既有子系統測試檔補齊正負向斷言（零新增碎片檔）。 |

#### 必補負向與邊界測試規格清冊 (`T-06` Supplements)
- **`knowledge-db` 補強規格（`ET-KDB-01` ~ `ET-KDB-05`）**：
  - `ET-KDB-01`（入 `test_lexicon.py`）：`lexicon.json` 頂層非 JSON 物件或 `"entries"` 非物件時拋 `CODEC_VALIDATION_FAILED`；重複 `execute_lexicon_add` 與移除不存在詞條拋 `BUSINESS_FAILURE`。
  - `ET-KDB-02`（入 `test_governance.py`）：`execute_gate_sync_docs` 於真實 VFS 下探針快取命中、檔案變更失效與快取回填驗證。
  - `ET-KDB-03`（入 `test_governance.py`）：`KnowledgeDbModule.health_check` 覆蓋 `kdb.spaces_stale`、`kdb.unwatched_doc_spaces`、`kdb.docs_never_checked` 與 `kdb.ok` 四態，以及 `KnowledgeDbModule.clean` 單空間與 `--all` 清空 `_docs_check_cache` 行為。
  - `ET-KDB-04`（入 `test_governance.py`）：Frontmatter `related_docs` 指向存在 `.md` 但含失效 `#broken-heading` 錨點時觸發 `D3_BROKEN_LINK_OR_ANCHOR`（`line=1`），以及損毀 `doc_refs_json` / `source_paths_json` 安全容錯。
  - `ET-KDB-05`（入 `test_store_and_sync.py`）：`AST_PARSE_FILES_REF` 回傳 `ok=True` 但 `value.errors` 非空字典時（`coordinator.py:362-367`），中止交易並拋 `BUSINESS_FAILURE` 且不推進水位線。
- **`vscode-support` 補強規格（`ET-VSC-01` ~ `ET-VSC-06`）**：
  - `ET-VSC-01`（入 `test_ext_synthesizer.py`）：`CheckFinding` / `CheckValidatorInput` / `CheckValidatorOutput` 選配 Fallback DTO 與 `yscb.dev.sdk` 之 `dataclasses.fields` 1:1 對齊測試，以及透過真實 `DEV_CHECK_REF`（或強型別 `TaskRef`）在含違規 `findings` 時完整還原 `VSCODE_*` `rule_id`、`category="CONTRACT"` 與 `file_path`。
  - `ET-VSC-02`（入 `test_jsonc_and_projector.py`）：`jsonc.py` 未閉合區塊註解 `/*`、括號錯配 `{"a": [1}}`、頂層 `}` 後殘留字元、缺 `:` 與屬性間缺 `,` 等 5 種 `CONFIG_INVALID` 負向邊界。
  - `ET-VSC-03`（入 `test_jsonc_and_projector.py`）：`_collect_tier1_site_packages` 面對 `core.env.check` 回傳 `quick_ok=False`、跨磁碟機無法相對化與重複 `env_dir` 之過濾與排序。
  - `ET-VSC-04`（入 `extension.test.mjs`）：`RpcConnectionFsm` 面對 `FRAME_TOO_LARGE`（`> 64 MiB` 標頭）、`FRAME_JSON_INVALID`、`HELLO_REJECTED`（`ok: false` 或 `boot_id` 不符）、`HANDSHAKE_TIMEOUT` 與 `sendControl` 逾時之安全斷線至 `SLEEPING` 並拒絕所有掛起請求。
  - `ET-VSC-05`（入 `extension.test.mjs`）：`sanitizeViewTree` 超過 `MAX_VIEW_TREE_DEPTH = 12` 與 `MAX_VIEW_TOTAL_NODES = 1000` 之截斷保護。
  - `ET-VSC-06`（入 `extension.test.mjs`）：自 `extension.ts` 拆出之控制器生命週期測試（同 `modId` Config 面板單例復用與 `dispose` 清理、Git 倉庫 `onDidCloseRepository` 監聽器釋放、`reconcileHiddenModulesFromDaemon` 並發 `hiddenSaveSeq` 防覆寫護欄）。

---

### 2.7 測試檔案與方法級 1:1 整併映射表 (1:1 File & Method-Level Consolidation Map)

#### 2.7.1 檔案級 1:1 整併總表（涵蓋全部 9 個測試檔：Keep 4 / Merge 4 / Delete 1）

| # | 現有測試檔案路徑 | 目標子系統測試檔案 | 檢出異味 ID | 處置動作 | 整併與淨化說明 |
| :-: | :--- | :--- | :---: | :---: | :--- |
| 1 | `yscb/source/knowledge-db/tests/test_governance_unit.py` | `yscb/source/knowledge-db/tests/test_governance.py` | `[T-01]` `[T-02]` `[T-04]` `[T-06]` | **Merge** | 更名為標準子系統檔名 `test_governance.py`；抽離 18 個重複內聯 Fake 類別並消除 8 處 `# type: ignore`；解除 `gate_sync_docs` 過度 Mock；吸納 `test_kdb_e2e.py` 內 2 段純 DTO 渲染單元斷言並補齊 `ET-KDB-02..04` |
| 2 | `yscb/source/knowledge-db/tests/test_kdb_e2e.py` | `yscb/source/knowledge-db/tests/test_kdb_e2e.py` | `[T-02]` `[T-06]` | **Keep** | 保留為全模組唯一 `@e2e_test` 端到端沙箱測試；移出 2 段純記憶體 DTO `render_text()` 斷言至 `test_governance.py`，並補充真實 CLI `clean` / `health_check` 驗證 |
| 3 | `yscb/source/knowledge-db/tests/test_lexicon.py` | `yscb/source/knowledge-db/tests/test_lexicon.py` | `[T-02]` `[T-06]` | **Keep** | 保留為詞典子系統正典測試檔；改用共用記憶體 VFS 測試雙身（移除方法內 `import json`）並補齊 `ET-KDB-01` 負向測試 |
| 4 | `yscb/source/knowledge-db/tests/test_store_and_sync.py` | `yscb/source/knowledge-db/tests/test_store_and_sync.py` | `[T-02]` `[T-04]` `[T-06]` | **Merge** | 整併 13 個內聯 Fake `_Ctx`/`_Repo` 雙身至共用強型別測試輔助器（消除 `# type: ignore[arg-type]`），並補齊 `ET-KDB-05` |
| 5 | `yscb/source/vscode-support/tests/__init__.py` | `yscb/source/vscode-support/tests/__init__.py` | 無 | **Keep** | 與單倉其餘模組一致之 `unittest` 測試套件標記檔，原樣保留 |
| 6 | `yscb/source/vscode-support/tests/test_bundle_sync.py` | `yscb/source/vscode-support/tests/test_ext_synthesizer.py` | `[T-02]` | **Delete** | 58 行單方法碎片檔；將 `test_bundle_manifest_matches_ts_sources_and_size_cap` 1:1 併入 `test_ext_synthesizer.py` 之 `TestExtensionSynthesizerAndValidator` 後刪除本檔 |
| 7 | `yscb/source/vscode-support/tests/test_ext_synthesizer.py` | `yscb/source/vscode-support/tests/test_ext_synthesizer.py` | `[T-01]` `[T-02]` `[T-05]` `[T-06]` | **Merge** | 吸納 `test_bundle_sync.py`；全面改用強型別 `TaskRef` 消除 `isinstance(..., dict)` 寬鬆斷言；補齊 `addCleanup` 清理臨時模組與 `ET-VSC-01` `dev.sdk` 契約對齊／負向測試 |
| 8 | `yscb/source/vscode-support/tests/test_jsonc_and_projector.py` | `yscb/source/vscode-support/tests/test_jsonc_and_projector.py` | `[T-05]` `[T-06]` | **Keep** | 保留為 JSONC／Schema 投影／Pylance 存根橋接正典測試檔；為 `demo-alpha`/`demo-beta` 補齊 `addCleanup` 並新增 `ET-VSC-02..03` |
| 9 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs` | `yscb/source/vscode-support/extension_src/test/extension.test.mjs` | `[T-01]` `[T-02]` `[T-03]` `[T-05]` `[T-06]` | **Merge** | 移除已退役 `recordSelfDispatch`/`cancelSelfDispatch` 墓碑斷言；收斂 `Wave 1`/`Wave 2`/`REV-02` 歷史命名與 3 套重複 Mock TCP Server；補齊 Windows `EPERM` 符號連結守衛與 `ET-VSC-04..06` |

#### 2.7.2 方法與測試區塊級 1:1 整併映射表 (Method & Block-Level 1:1 Map)

| 來源檔案與測試類別／區塊 | 現有方法或 `test(...)` 名稱與行號 | 目標檔案與目標方法／區塊 | 處置與強化重點 |
| :--- | :--- | :--- | :--- |
| `test_governance_unit.py`<br>`TestKdbConstitutionalAudit` | • `test_pure_stdlib_zero_default_business_spaces_and_contributes` (`L77-127`)<br>• `test_optional_agents_workflow_fallback_loadable_and_full_dto_parity` (`L129-169`) | `test_governance.py`<br>`TestKdbConstitutionalAudit`（同名保留） | 移除 `L114-115` 靜態 `SKILL.md` 字串包含微斷言（`[T-04]`），保留完整憲法級零第三方依賴、禁制符號與 `agents-workflow` DTO 對齊檢查 |
| `test_governance_unit.py`<br>`TestGfmAndFrontmatterUnit` | • `test_gfm_slug_and_heading_extraction_edges` (`L175-200`)<br>• `test_frontmatter_quotes_inline_lists_and_negative_cases` (`L202-262`) | `test_governance.py`<br>`TestGfmAndFrontmatterUnit`（同名保留） | 100% 保留正負向 Frontmatter 與 GFM Slug 邊界覆蓋 |
| `test_governance_unit.py`<br>`TestGovernanceCheckerUnit` | • `test_docs_check_batches_ast_queries_traversals_and_folds_excess_warnings` (`L267-374`)<br>• `test_phase1_names_pushdown_resolve_overload_and_suffix_rejection` (`L376-490`)<br>• `test_d4_same_name_types_duplicate_dirs_and_rust_double_colon` (`L492-584`)<br>• `test_d3_host_absolute_display_text_unc_drive_relative_and_url_unquote` (`L586-632`)<br>• `test_docs_check_probe_cache_revalidation_and_invalidation` (`L634-730`) | `test_governance.py`<br>`TestGovernanceCheckerUnit`（同名保留 + 吸納 DTO 渲染與 `ET-KDB-04`） | 改用共用強型別 `_FakeTaskContext` / `_InMemoryKdbVfs`（消除 8 處 `# type: ignore` 與 `stamp_watermark=False` 冗餘參數）；吸納 `test_kdb_e2e.py:175-219` 之 `DocsListOutput` / `DocsCheckOutput` 摺疊渲染斷言，並補入 `ET-KDB-04` |
| `test_governance_unit.py`<br>`TestGovernanceHooksGateAndStatusUnit` | • `test_checkers_dispatch_fail_closed_override_warn_summary_and_reverify` (`L735-882`)<br>• `test_gate_sync_docs_fast_pass_and_ast_sync_ok_false_watermark_block` (`L884-1009`)<br>• `test_union_docs_sig_parity_and_status_union_and_error_handling` (`L1011-1140`) | `test_governance.py`<br>`TestGovernanceHooksGateAndStatusUnit`（同名保留 + `ET-KDB-02..03`） | 解除對 `sync_docs_workspace` / `run_docs_check` 之 `patch.object` 雙重 Mock 與 `vfs = None`（`[T-01]`），實測 `gate_sync_docs` 探針快取命中／回填（`ET-KDB-02`）及 `health_check` 四態／`clean` 任務（`ET-KDB-03`） |
| `test_kdb_e2e.py`<br>`TestKdbCompiledContractsAndScenariosE2E` | • `test_compiled_tasks_lexicon_d1_d4_and_sync_docs_e2e` (`L55-349`) | `test_kdb_e2e.py`<br>`TestKdbCompiledContractsAndScenariosE2E`（同名保留） | 遷出 `L175-219` 純記憶體 DTO `render_text()` 區塊至 `test_governance.py`（`[T-02]`）；就地補充 `KnowledgeDbModule.clean` 與 `health_check` 沙箱端到端斷言 |
| `test_lexicon.py`<br>`TestDualSourceLexicon` | • `test_bidirectional_synonyms_filtering_and_dn_dr_rejection` (`L22-84`)<br>• `test_lexicon_cache_checks_exists_and_racy_clean_window` (`L86-164`) | `test_lexicon.py`<br>`TestDualSourceLexicon`（同名保留 + `ET-KDB-01`） | 替換內聯 `_MemVfs` 與方法內 `import json`，新增 `test_lexicon_corrupt_json_and_duplicate_or_missing_mutations`（`ET-KDB-01`） |
| `test_store_and_sync.py`<br>4 個測試類別 | • `TestDocStoreAndClean.test_multi_space_doc_delta_and_ref_counted_clean` (`L51-116`)<br>• `TestSchemaV4PurgeMigration.test_v3_to_v4_drops_retired_tables_and_preserves_docs` (`L122-165`)<br>• `TestSpacesAndBgSync.test_normalize_and_resolve_effective_spaces` (`L171-196`)<br>• `TestSpacesAndBgSync.test_bg_sync_folds_events_filters_spaces_and_dispatches` (`L198-252`)<br>• `TestSyncCoordinatorGuards` 3 個錯誤守衛方法 (`L258-558`) | `test_store_and_sync.py`（4 類別保留 + `ET-KDB-05`） | 將 13 個內聯假物件收斂至共用強型別測試雙身（消除 `L162` `# type: ignore`），並於 `TestSyncCoordinatorGuards` 補入 `AST_PARSE_FILES_REF` `value.errors` 非空負向測試（`ET-KDB-05`） |
| `vscode-support/tests/__init__.py` | 套件標記檔 (`L1`) | `vscode-support/tests/__init__.py` | **Keep**（原樣保留） |
| `test_bundle_sync.py`<br>`TestExtensionBundleSync` | • `test_bundle_manifest_matches_ts_sources_and_size_cap` (`L25-54`) | `test_ext_synthesizer.py`<br>`TestExtensionSynthesizerAndValidator.test_live_bundle_manifest_matches_ts_sources_and_size_cap` | **Method-Merge + Delete Source File**（1:1 併入 `test_ext_synthesizer.py` 後刪除 `test_bundle_sync.py`） |
| `test_ext_synthesizer.py`<br>`TestSdkContractsAndWhitelist` & `TestExtensionSynthesizerAndValidator` | • `TestSdkContractsAndWhitelist` 8 個方法 (`L94-427`)<br>• `TestExtensionSynthesizerAndValidator` 4 個方法 (`L433-664`) | `test_ext_synthesizer.py`（雙類別保留 + 吸納 `test_bundle_sync` + `ET-VSC-01`） | 將字串／字典 `c.call` 與 `isinstance(..., dict)` 全面升級為強型別 `VSCODE_SYNC_REF` 與 `TaskRef(..., CheckValidatorInput, CheckValidatorOutput)`（`[T-01]`）；為臨時模組補齊 `addCleanup`（`[T-05]`）；新增 `test_dev_check_validator_dto_parity_and_end_to_end_violation_reporting`（`ET-VSC-01`） |
| `test_jsonc_and_projector.py`<br>`TestJsoncAndHelpers` & `TestWorkspaceProjectorAndBridge` | • `TestJsoncAndHelpers` 5 個方法 (`L53-178`)<br>• `TestWorkspaceProjectorAndBridge` 5 個方法 (`L184-468`) | `test_jsonc_and_projector.py`（雙類別保留 + `ET-VSC-02..03`） | 為 `demo-alpha` / `demo-beta` 補齊 `addCleanup`（`[T-05]`）；於 `TestJsoncAndHelpers` 補齊 `ET-VSC-02` 5 種損毀 JSONC 負向邊界，於 `TestWorkspaceProjectorAndBridge` 補齊 `ET-VSC-03` Tier 1 `site-packages` 過濾測試 |
| `extension.test.mjs`<br>12 個 `test(...)` 區塊 | • 前 9 個核心領域 `test(...)` 區塊 (`L93-1383`)<br>• `"Wave 1 regressions: ..."` (`L1385-1455`)<br>• `"Wave 2 regressions: ..."` (`L1457-1492`)<br>• `"REV-02 regressions: ..."` (`L1494-1517`) | `extension.test.mjs`（收斂為 10 個按子系統命名之領域 `test(...)` 區塊 + `ET-VSC-04..06`） | 1. 刪除 `L1178-1191` 與 `L1444-1454` 對死碼 `recordSelfDispatch` / `cancelSelfDispatch` 之呼叫（`[T-03]`）；<br>2. 將 `Wave 1`（快照欄位與連接埠驗證）、`Wave 2`（`setVisible` 與 `beginSelfCall`/`finishSelfCall`）、`REV-02`（`mergePerfTimings` supervisor 過濾）併入既有 RPC／Coordinator／Perf 領域區塊，徹底消除工單／波次標題（`[T-02]`）；<br>3. 統一 3 處 Mock TCP Server 為共用 `startMockDaemon`，將 `<script>` 原始碼字串包含檢查升級為純 TS Schema 描述器與抽出控制器之直接單元測試，並補齊 Windows `EPERM` 符號連結守衛與 `ET-VSC-04..06` |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **架構隔離基線健全，惟存在 2 項必須優先修復之 `[P0]` 缺陷**：`knowledge-db`（26 個生產 `.py`）與 `vscode-support`（9 個生產 `.py` + 11 個擴充源碼／建置檔）100% 遵守 Core 2.0 純 SDK 匯入邊界（零私有 `core.*` 穿透、零程序內循環／延遲匯入、零機密入 CLI `argv`、零被動喚醒 Daemon）。全分片共檢出 **`[P0]` 2 項、`[P1]` 8 項、`[P2]` 2 項**：
     - **`[C-01]`（`[P0]`）**：`vscode-support` 之 `DevCheckFinding` 與 `yscb.dev.sdk.CheckFinding` 線索契約失配，導致 `dev check` 於檢出任何 `VSCODE_*` 違規時因 `DataclassCodec` 解碼失敗而吞沒全部具體診斷；
     - **`[C-02]`（`[P0]`）**：`extension_src/src/extension.ts` 單一 `1,744` 行 `activate()` 閉包混雜 6 條正交變更軸（致 `1,897` 行 0% 直接單元測試），且存在 Config `WebviewPanel` 未納管／重複多開、`vscode.git` 倉庫關閉監聽器洩漏與視圖事件 `Disposable` 漏掛載。
  2. **`[Mode A]` 死碼與重複骨架收斂效益明確**：經 `ast refs` + `ast grep` 全倉雙重實證，可安全清除 `knowledge-db` 4 個 0 引用內部 `__init__.py` 重匯出桶、`checker.py` 過時 `stamp_watermark=True` 預設分支、`vscode-support/module_entry.py` 廢棄 `MODULE` 實例與 `DaemonRefreshTracker` 已退役 Wave 1 方法，並收斂 `docs_check`/`gate_sync_docs` 雙重管線、5 處 `SpaceClient` 批次退避骨架、雙重 JSON Schema 機密掃描器與 3 處 `.jsonl` 目錄掃描迴圈，同時 **100% 保留** `yscb.knowledge_db.sdk`（24 項）與 `yscb.vscode_support.sdk`（22 項）公開跨模組契約。
  3. **測試套件 1:1 淨化藍圖（全部 9 個測試檔：Keep 4 / Merge 4 / Delete 1）**：刪除單方法碎片檔 `test_bundle_sync.py`（併入 `test_ext_synthesizer.py`），將 `test_governance_unit.py` 淨化更名為 `test_governance.py`，消除無型別字典呼叫盲區、過度 Mock、共享沙箱臨時模組殘留、歷史波次／工單命名與 30+ 個重複內聯假物件，並補齊 `ET-KDB-01..05` 與 `ET-VSC-01..06` 共 11 組核心負向邊界測試。

- **後續建議（選填）**：
  1. **建議銜接交付軌道**：因本分片同時涵蓋 `P0 > 0` 之跨模組 `dev.sdk` 驗證器契約修復、`extension.ts` 多控制器正交拆分（含 TypeScript 捆包重編譯）及兩模組測試套件淨化，建議併入全倉審計後續之 **`aw.batch` 批次子計畫**（或拆為兩個獨立 **`code.full`** 計畫：**Sub-Plan A `knowledge-db` 治理管線收斂與測試淨化**、**Sub-Plan B `vscode-support` 契約修復、`extension.ts` 正交拆分與雙半部測試補強**）推進落地。
  2. **下游實作必跑驗證門禁序列**：
     - **`knowledge-db`**：`python yscb.py dev check knowledge-db --strict` → `python yscb.py dev test knowledge-db -j 2` → `python yscb.py dev build knowledge-db && python yscb.py install knowledge-db@build --force`；同步核對 `docs/knowledge-db/{governance,reference,DESIGN_NOTES}.md`。
     - **`vscode-support`**：先於 `yscb/source/vscode-support/extension_src` 執行 `npm run typecheck && npm run build && npm test` 更新 `assets/extension/dist/extension.js` 與 `bundle_manifest.json`，再執行 `python yscb.py dev check vscode-support --strict` → `python yscb.py dev test vscode-support -j 2` → `python yscb.py dev build vscode-support && python yscb.py install vscode-support@build --force` → `python yscb.py vscode sync`；同步更新 `docs/vscode-support/{design,reference,DESIGN_NOTES}.md`。

- [x] 確認開發者對調研結論與後續方向之拍板
