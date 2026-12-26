# 專題調研與分析報告 (Research Report)

> **調研主題**：Core 2.0 文檔治理系統歸一 `knowledge-db`、URI 命名空間統一（`aw.*` / `kdb.docs://`）與軟體領域 `coding.*` 典範分類及下游檢測擴充調研  
> **建立日期**：2026-12-26  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  經前期盤點與設計對齊，現行 `agents-workflow`、`knowledge-db` 與 `agents-workflow-coding` 在文檔治理上存在三處結構性錯位：
  1. **職責錯位**：`agents-workflow` 引擎代碼對 `docs/` 零依賴，卻持有 `workflow.docs://`、`/docs` 空間與整本 `standards-docs` 手冊；反之專責文檔治理的 `knowledge-db` 僅持有 `manual-kdb` 與 13 行 `doc-governance-guide.md`，並硬寫了 5 個含軟體語境的預設 `doc_types`。
  2. **URI 命名空間分裂**：`agents-workflow` 貢獻的 6 個 URI Scheme 混用 `workflow.*`（`plans`/`archived`/`roadmap`/`docs`）與無前綴短名（`standard://`/`template://`），未依貢獻模組統一命名空間。
  3. **軟體領域文檔粒度與下游檢核缺口**：缺乏對齊經典軟工典範（IEEE/arc42 ＋ Diátaxis）的命名空間 `doc_types`（`coding.*`），也欠缺類似 `aw` 門禁 `@task` 的 `kdb` 下游檢測擴充點，導致「正式模組缺少使用端行為規格書 SSOT（無法裁決設計 vs BUG）」無法自動把關。

- **調研目標與已確認設計約束（純唯讀零生產修改）**：
  - 盤點上述重構在跨 3 模組源碼、契約 JSON、技能／參考／模板資產、測試集與本倉 25 篇 `docs/` 的精確爆炸半徑與隱性耦合點。
  - 確立 **4 項已對齊紅線**：① `docs/` 空間、`kdb.docs://` 與 `standards-docs` 全數歸一至 `knowledge-db`，`agents-workflow` 純化為工作流引擎（零依賴 `kdb`）；② `agents-workflow` 全部 URI Scheme 統一為 `aw.*`（`aw.plans://`、`aw.archived://`、`aw.roadmap://`、`aw.standard://`、`aw.template://`）；③ `knowledge-db` 徹底去領域化（`doc_types: []`，開放 Tag 模型對未註冊 type 靜默載入，新增 `checkers` `@task` 擴充點掛載於 `kdb docs check`）；④ `agents-workflow-coding` 必選相依 `knowledge-db`，貢獻 7 類 `coding.*`（`overview`/`architecture`/`spec`/`design`/`reference`/`guide`/`adr`）與選項 A 正式模組伴生 `coding.spec` 檢測器（預設 `WARN`，`--strict` 升 `ERROR`）。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 三模組目標職責與相依拓撲

```mermaid
flowchart TD
    CORE["core (微內核)"]
    AST["ast (語法與圖譜)"]
    AW["agents-workflow<br/>純工作流與計畫引擎 (aw.*)<br/>空間: /plans；零依賴 kdb"]
    KDB["knowledge-db<br/>領域無關文檔治理與詞典平台 (kdb.docs://)<br/>擁有: /docs、standards-docs、doc_types=[]、checkers 擴充點"]
    AWC["agents-workflow-coding<br/>軟體工程能力包 (必選相依 aw + kdb)<br/>貢獻: coding.* 7 類、coding-docs.md、check_coding_docs"]

    CORE --> AST
    AST --> AW
    AST --> KDB
    KDB -. "optional: 註冊 manual-kdb / standards-docs / kdb.sync-docs" .-> AW
    AW --> AWC
    KDB --> AWC
```

- **無環與零額外環境成本驗證**：`knowledge-db` 為純 stdlib **Tier 0** 模組（`pip_dependencies: {}`），僅依賴 `core` + `ast`；`agents-workflow-coding` 增列 `"knowledge-db": ">=2.0.0.0"` 不引入任何 `.venv` 或第三方套件，亦不形成循環依賴。

---

### 2.2 跨倉爆炸半徑實證盤點（AST 全倉掃描）

#### A. URI Scheme 統一正名影響面

| 變更對照 | 全倉命中規模 | 關鍵 Python／資產熱點（實證行號） |
| :--- | :---: | :--- |
| `workflow.docs://` → `kdb.docs://` | 8 檔 / 20 處 | `agents-workflow/contributes/core.json`、`agents-workflow/sdk.py`（`AwPathsConfig.docs` 移交 `KnowledgeDBConfig.paths.docs`）、`releaser.py:203`、`how-to-config-yscb/references/config-draft-templates.md:11`、`standards-docs`、`coding-docs.md`；`context-init/SKILL.md:27` 與 `how-to-yscb/references/workflow-recipes.md:10` 須加 `@{if.begin}(module="knowledge-db")` 保護 |
| `workflow.{plans,archived,roadmap}://` → `aw.{plans,archived,roadmap}://` | 13～17 檔 / 96 處 | `agents-workflow/contributes/core.json`、`plan_engine.py:1325`、`plan_groups.py`、`backlog.py`、`knowledge-db/.../doc-governance-guide.md:13`、`test_plan_engine_and_backlog.py:264,273,536,537,1083`、各技能與 `docs/agents-workflow/*.md`（`core/tests/test_vfs_storage_space.py` 為獨立模擬測試，不動） |
| `standard://` → `aw.standard://` | 39 檔 / 74 處 | `agents-workflow/sdk.py:138`（`EntryProjectionSpec.source` 預設值）、`compiler.py:688,1803,1804`、`releaser.py:152`、`builtins_macros.py:665`、`packaging_cli.py:248`、`plan_engine.py:1214`、`test_compiler_and_releaser.py:546-596`、`contributes/agents-workflow.json`（`core/tests/_cli_e2e_suite.py:10755` 為獨立模擬測試，不動） |
| `template://` → `aw.template://` | 36 檔 / 72 處 | `builtins_macros.py:673`、`builtins_plan_hooks.py:194,222,367,429,460,625,666,1075,1108`（含 `SemanticUri("template", ...)` 建構子）、`packaging_cli.py:254`、`agents_workflow_coding/gates.py:157,293,1005,1056,1069,1333`、`contributes/agents-workflow.json` |
| **第 4／5 模組連動（`dev` / `ast`）** | 2 檔 / 2 處 | `yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md:55` 含未保護之 `@{skill}("standards-docs")`，須加 `@{if.begin}(has_skill="standards-docs")...@{if.end}()`；`yscb/source/ast/assets/config_guide.md:3` 須更新為同時列明 `knowledge-db`（`/docs`）與 `agents-workflow`（`/plans`） |

> **本倉組態核查（`R2-C01`）**：`yscb/config/agents-workflow/config.project.json:4-9` 目前明文含 `"docs": "project://docs"`，因 `SchemaExporter`（`additionalProperties: false`）與 `DataclassCodec` 皆嚴格拒收未知鍵（`CONFIG_INVALID`），切換前必先移除該鍵（`yscb/config.local/` 與 `configurable/*.tmpl` 均無衝突鍵；外部專案若有 `config.local/agents-workflow/config.local.json` 覆寫 `paths.docs` 須同步遷至 `knowledge-db`）。`agents_workflow/_validation_cache.py` 為 0 舊 scheme 引用。  
> **強制原子切換順序（防自舉死鎖與 `CONFIG_INVALID`）**：因舊版已安裝 `dev_validator`/`compiler` 仍硬編碼 `standard://` 且 `dev test` 沙盒自已安裝 `module://` 複製依賴，實作後必依序執行：**Step 0** 先移除 `yscb/config/agents-workflow/config.project.json` 之 `"docs"` 鍵；**Step 1** 五模組（`agents-workflow`、`knowledge-db`、`agents-workflow-coding`、`dev`、`ast`）各自 `python yscb.py dev build <mod> --no-check`；**Step 2** 單筆原子交易安裝 `python yscb.py install agents-workflow@build knowledge-db@build agents-workflow-coding@build dev@build ast@build --force`（已由 `dev.install_local_build` 白名單直通）；**Step 3** `python yscb.py aw release --force && python yscb.py dev check --all --strict` 與全模組 `dev test`，並以 `ast grep` 驗證四模組內零殘留舊 scheme 與 `SemanticUri("standard"/"template", ...)`。

#### B. `standards-docs` 與 `kdb.docs://` 移交 `knowledge-db` 完整清單

- **新增 `knowledge-db/contributes/core.json` 與 `knowledge-db/contributes/ast.json`**：
  - `core.json`：宣告 `uri_schemes["kdb.docs"]`（`config_binding: "knowledge-db.paths.docs"`）與 `spaces["docs"]`（`entries: ["kdb.docs://"]`、`include: ["*.md", "*.txt", "*.json", "*.yaml", "*.yml"]`、`exclude: [".git"]`、`watch: true`）。
  - `ast.json`（`R2-C02`）：宣告 `{"spaces": ["/docs"]}`，確保獨立安裝 `knowledge-db`（無 `agents-workflow`）時 `ast` 仍索引 `/docs` 並發射 `AST_INDEX_UPDATED_EVENT` 驅動 `bg_sync`。
- **組態與空間自註冊**：`knowledge_db/config.py`（自 `core.surface.sdk` 匯入 `SemanticUri`、自 `core.surface.sdk.advanced` 匯入 `TaskId`）新增 `KdbPathsConfig(docs: SemanticUri = SemanticUri.parse("project://docs"))` 掛載於 `KnowledgeDBConfig.paths`；`knowledge-db/contributes/knowledge-db.json` 改為 `"spaces": ["/docs"]`、`"doc_types": []`，同步更新 `Lexicon.DocSpaces`、`README.md:45-49`、`config_guide.md` 與 `test_governance_and_e2e.py:61`。
- **`standards-docs` 移交與純化**：將 `agents-workflow/assets/skills/standards-docs/` 與 `STANDARDS_DOCS_DOMAIN_GUIDES` 移交 `knowledge-db`（於 `knowledge-db/contributes/agents-workflow.json` 宣告），內容剝離軟體專屬假設（`README.md`/`DESIGN_NOTES.md` 與寫死 `doc_type` 清單），僅留領域無關通則（SSOT 分界、Frontmatter 開放 tag 契約、相對連結、`D1`–`D4`＋`checkers` 模型與 `STANDARDS_DOCS_DOMAIN_GUIDES` 插槽）。
- **`agents-workflow` 純化清理**：移除 `contributes/core.json` 之 `workflow.docs` 與 `spaces.docs`、`sdk.py` 之 `AwPathsConfig.docs`、`releaser.py:203` 舊指紋鍵；`contributes/knowledge-db.json` 與 `contributes/ast.json` 同步收斂為 `{"spaces": ["/plans"]}`；更新 `README.md:59`、`skill-creator/references/extension-guide.md:42`（15 個基座插槽，標明 `STANDARDS_DOCS_DOMAIN_GUIDES` 由 `knowledge-db` 貢獻）與 `test_base_assets_e2e.py:1,62,111`（17 顆基座技能，移除 `standards-docs` 斷言）。

---

### 2.3 `knowledge-db` 開放標籤模型與 `checkers` `@task` 擴充點設計

1. **`doc_types` 開放標籤契約與零冗餘重建（`frontmatter.py` & `coordinator.py`）**：
   - `knowledge-db/contributes/knowledge-db.json` 設 `"doc_types": []`。
   - `frontmatter.py::classify_markdown_document` 與 `make_doc_classifier` 移除過時之 `allowed_doc_types` 檢核參數（同步更新 `module_entry.py` 與 `test_governance_and_e2e.py` 5 處呼叫端）；僅檢核 `doc_type` 為必填非空合法字串，未註冊之 `doc_type` 靜默照實寫入 `managed_docs.doc_type`（0 ERROR / 0 WARN）。
   - `coordinator.py::compute_config_hash`（`WM_CONFIG_HASH`）收斂為僅雜湊 `effective_spaces`（避免安裝／移除註冊 `doc_types` 之模組觸發全倉 SQLite＋AST 重建）；改將 `(effective_spaces, enabled_checkers, registered_doc_types)` 併入 `WM_LAST_DOCS_CHECK_SIG`。

2. **下游檢測 `@task` 擴充點契約（`config.py`、`sdk.py`、`module_entry.py`）**：
   - **擴充點與專案停用覆寫**：`KDB_EXTENSION_POINTS` 新增 `ExtensionPointSpec(name="checkers", payload_type=Mapping[str, DocCheckerSpec], merge_strategy=MergeStrategy.MERGE)`，其中 `DocCheckerSpec(task: Optional[TaskId] = None, enabled: bool = True, description: str = "")`（`task` 採 `Optional` 以支援專案層 `config://knowledge-db/contribute.json` 僅寫 `{"enabled": false}` 覆寫停用）。
   - **強型別凍結 DTO（`yscb.knowledge_db.sdk`）**：
     - `DocCheckCategory` 新增 `CUSTOM_RULE = "CUSTOM_RULE"`，`DocValidationIssue` 新增向後相容欄位 `rule_id: str = ""`；`DocsCheckOutput.render_text()` 於 `rule_id` 非空時渲染為 `({iss.category.value}:{iss.rule_id})`。
     - `DocCheckHookRequest(managed_docs: tuple[ManagedDocRecord, ...], unmanaged_docs: tuple[UnmanagedDocRecord, ...], path_prefixes: tuple[str, ...], strict: bool, registered_doc_types: tuple[str, ...], docs_root: str = "")`（`docs_root` 為 `kdb.docs://` 解析後相對於 `project://` 之 POSIX 前綴，如 `"docs"` 或 `"documentation"`）。
     - `DocCheckHookResult(issues: tuple[DocValidationIssue, ...] = ())`
   - **快取邊界、共用派發、防鎖重入、Fail-Closed 與 `WARN` 可見度**：
     - **嚴格隔離 D1–D4 快取與雙入口共用派發（`R2-C03`）**：維持 `_run_docs_check_core` / `_ProbeTaskContext` / `DocsCheckCacheEntry` 僅負責基礎 `D1`–`D4`（不污染 `_ProbeTaskContext`）；於 `knowledge-db/module_entry.py` 抽出共用內部輔助 `_run_enabled_checkers_and_merge(...)`，由 **`docs_check`**（於 D1–D4 快取命中或重跑之後）與 **`gate_sync_docs`**（於 `run_docs_check` 之後，單次載入 `ctx.load_contributes()`）兩處統一調用。若已啟用 `checkers` 為空則零成本直接回傳基礎報告；否則一律以 **`repo.list_docs(scope="all", path_prefixes=())` 取得全倉未過濾之 `managed_docs`/`unmanaged_docs`** 搭配正規化 `path_prefixes`（防部分路徑檢核誤報缺伴生檔）與 `docs_root = cfg.paths.docs.rel_path.strip("/")`（當 `scheme == "project"`）即時派發各 checker，合併 `issues` 並重算 `error_count`/`warn_count` 與 `WM_LAST_DOCS_CHECK_GEN`。
     - **鎖序與 Fail-Closed**：下游 checker `@task` 強制宣告 `lock=None`、`security=SecurityTier.SAFE` 且禁止回呼持 `kdb:db` 鎖之任務；若啟用中 checker 缺 `task`、找不到任務或 `ctx.call` 失敗，回報 `DocIssueSeverity.ERROR`（`CUSTOM_RULE`、`rule_id=f"checker_error:{checker_id}"`）阻斷烙印而不中斷其餘檢核。
     - **`kdb.sync-docs` 簽章與 `WARN` 透傳**：`_build_stored_non_plan_docs_sig` / `_scan_non_plan_space_sig` 納入活躍 `checkers` 與 `registered_doc_types` 指紋防陳舊快通；`gate_sync_docs` 於 `error_count == 0` 且 `warn_count > 0` 時，將精簡 WARN 摘要（含前幾筆 `rule_id @ file_path`）寫入 `AwPlanGateResult.summary`（確保 `plan_engine.py:939` 經 `passed_notes` 顯示給使用者）並同步附帶 `issues=warn_issues`；非快通之 `is_passed_reverify`（`live_sig != prev_sig`）必依最新 `report` 重算 `summary`，不得沿用舊 `self_step.summary` 導致陳舊 WARN 文案殘留（`R3-C02`）。

---

### 2.4 `agents-workflow-coding` 7 類 `coding.*` 典範與選項 A 伴生檢測規則

| `doc_type` | 典範對應 | 讀者視角與職責定位 | `check_coding_docs` 規則 |
| :--- | :--- | :--- | :--- |
| **`coding.overview`** | System / Module Overview（arc42 §1） | 專案或模組本體入口導覽 | 位於 `<docs_root>/<subpath>/README.md`（排除 `<docs_root>/README.md` 與 `_project` 子樹，支援多層 `<Category>` 如 `Render/Layout`）且具非空 `source_paths` 時，**觸發伴生檢查** |
| **`coding.architecture`** | Architecture Spec（ISO 42010 / C4） | 宏觀系統分層、依賴拓撲與領域模型 | 選配，走通用 `D1`–`D4` |
| **`coding.spec`** | SRS / Functional Spec（IEEE 29148） | **下游／使用端行為 SSOT**（使用者故事、使用情境與邊界承諾，裁決設計 vs BUG） | 須由正式模組目錄（或其 `related_docs`）至少伴生 1 份 |
| **`coding.design`** | SDD / Technical Design（arc42 §5–8） | 維護者內部實作、動態機制、管線／Schema 或單一複雜類別深解 | 選配，不強制伴生 `coding.spec` |
| **`coding.reference`** | Diátaxis: Reference | 純契約速查（CLI 旗標、Public SDK、組態 Schema、錯誤碼） | 選配，受 `D4` 符號錨點檢核 |
| **`coding.guide`** | Diátaxis: How-To / Tutorial / Runbook | 步驟導向操作、設定、開發教程與排錯維運指南 | 選配 |
| **`coding.adr`** | ADR（Nygard）＋防坑備忘 | 反直覺工程妥協、`DN-XX`/`ADR-XX` 決策權衡與不可打破不變量 | 選配（嚴守防膨脹公理） |

- **選項 A 伴生檢測規則（`agents-workflow-coding.check_coding_docs`，`lock=None`）**：
  - 正規化 `docs_root = req.docs_root.strip("/")`（當 `docs_root` 非空時剝除 `f"{docs_root}/"`，為空代表 `project://` 根目錄則直接以 `fp` 計算 `rel`，免產生前導 `/` 失配），篩選 `req.managed_docs` 中 `status not in ("deprecated", "archived")`、`rel.endswith("/README.md")`（排除根目錄 `README.md` 與 `_project` 子樹，天然支援單層與多層 `<Category>`）、`doc_type == "coding.overview"` 且 `len(source_paths) > 0` 的正式模組入口檔，計算 `cat_dir = f"{docs_root}/{subpath}" if docs_root else subpath`。
  - 若該檔案命中 `req.path_prefixes`（採目錄邊界比對）或全倉檢核，檢查「同 `f"{cat_dir}/"` 子樹內」或「該入口 `related_docs` 經剝除 `#anchor` 並相對於 `cat_dir` 執行 `posixpath.normpath` 正規化後之目標」是否存在至少 1 篇非 `deprecated`/`archived` 且 `doc_type == "coding.spec"` 之託管文檔；缺漏即回傳 `DocValidationIssue(category=DocCheckCategory.CUSTOM_RULE, rule_id="coding.missing_spec", severity=ERROR if req.strict else WARN, ...)`。
  - `AwCodingConfig.testing == "off"` 與文檔治理正交，**不得**停用 `check_coding_docs` 或 `kdb.sync-docs`。

---

### 2.5 反向反詰與多輪對抗審計收斂紀錄（Round 1–3 紅藍隊）

- **Round 1（紅隊 4 Blocker / 4 Major / 1 Minor → 藍隊 9/9 `ACCEPT`）**：確立 4→5 模組 `--no-check` 打包＋單筆原子安裝防自舉死鎖（`R1-C01`）、補入 `dev` 模組 `manual-yscb-dev` 與獨立 `aw` 條件宏保護（`R1-C02`）、隔離 D1–D4 快取與 `checkers` 並以 `AwPlanGateResult.summary` 穿透 `plan_engine` 顯示 WARN（`R1-C03`）、引入 `docs_root` 與相對 `#anchor` 正規化（`R1-C04`）、補全 `knowledge-db/contributes/core.json`、`checkers` `MERGE`＋`Optional[TaskId]`＋Fail-Closed、`WM_CONFIG_HASH` 去 `doc_types` 及 3 處 `aw-coding` E2E 連動（`R1-C05`..`R1-C09`）。
- **Round 2（紅隊 2 Blocker / 1 Major / 1 Minor → 藍隊 4/4 `ACCEPT`）**：
  1. **切換前清 `paths.docs` 防 `CONFIG_INVALID`（`R2-C01`）**：核實 `yscb/config/agents-workflow/config.project.json:4-9` 含 `"docs": "project://docs"`，將移除該鍵納入切換 Step 0（已核對 `config.local/` 與 `configurable/*.tmpl` 均無殘留）。
  2. **`contributes/ast.json` `/docs` 歸屬同步移轉（`R2-C02`）**：新增 `knowledge-db/contributes/ast.json`（`["/docs"]`）、收斂 `agents-workflow/contributes/ast.json` 為 `["/plans"]`，同步更新 `ast/assets/config_guide.md:3` 並將 `ast` 納入單次原子熱部署批次。
  3. **`docs_check` 與 `gate_sync_docs` 共用派發＋全倉未過濾語料（`R2-C03`）**：明定 `_run_enabled_checkers_and_merge(...)` 雙入口共用，並一律傳入 `repo.list_docs(scope="all", path_prefixes=())` 防單檔檢核誤報。
  4. **空 `docs_root` 正規化與 `TaskId` 匯入邊界（`R2-C04`）**：明定 `TaskId` 自 `core.surface.sdk.advanced` 匯入與 `docs_root.strip("/")` 空根目錄正規化。
- **Round 3 終局收斂（紅隊 `0 Blocker / 0 Major / 2 Minor` → `NO_BLOCKERS_FOUND`）**：全倉 4 處收斂壓力角落（`dev`/`ast`/`core`、空/非 `project://` `docs_root`、全量 URI 硬編碼、水位與退出碼）全數驗證乾淨，順帶補記 2 項微修：`R3-C01`（納入 `how-to-config-yscb/SKILL.md:41`、`test_plan_engine_and_backlog.py:1088,1090`、`knowledge-db/contributes/agents-workflow.json:48` 冗餘自注入與 `doc-governance-guide.md:5` 舊措辭）與 `R3-C02`（`gate_sync_docs` 非快通重驗依最新 `report` 重算 `summary`）。
- **本倉 5 目錄 vs 6 模組備忘**：本倉現有 `docs/` 為 **5 個模組目錄**涵蓋 6 支源碼模組（`docs/agents-workflow/` 共用 `aw` 與 `aw-coding`），階段 2（`sub_08`）再決定於該目錄放 2 份 `coding.spec` 或拆出 `docs/agents-workflow-coding/`。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. 文檔治理全數歸一 `knowledge-db`（`kdb.docs://`＋`/docs`＋領域無關 `standards-docs`＋`doc_types: []` 開放標籤＋`checkers` 擴充點）、`agents-workflow` 全 URI 統一 `aw.*` 且零依賴 `kdb`、`agents-workflow-coding` 必選相依 `kdb` 並貢獻 7 類 `coding.*` 與選項 A 模組伴生 `coding.spec` 檢測器（`WARN` / `--strict` 升 `ERROR`），整體相依為純單向無環 Tier 0 DAG，且已完整定位全部硬編碼 URI 與快取／測試連動點。
  2. 建議採**兩階段分治落地**：
     - **階段 1（於本子計畫 `sub_07` 銜接 `code.full`）**：完成三模組架構移轉、URI 正名（`aw.*` / `kdb.docs://`）、`kdb` 開放標籤與 `checkers` 機制、`aw-coding` 7 類 `coding.*`＋`check_coding_docs`＋`coding-docs.md`、既有 25 篇 `docs/` 標頭與連結遷移，以及全倉測試回歸（此時 `kdb docs check` 針對本倉未補 `coding.spec` 之模組會如實呈報 `WARN` 驗證新 checker 生效）。
     - **階段 2（後續 `sub_08`）**：專責為本倉 6 支正式模組撰寫高品質下游使用端行為規格書（`coding.spec`），使全倉 `kdb docs check --strict` 達成 0 ERROR / 0 WARN 完滿 dogfooding。

- **後續建議**：請審閱本調研報告，指示：① 是否確認上述設計與兩階段切分；② 確認後是否於 `sub_07` 直接掛載 `code.full`（或先調整某處細節）開展實作。

- [x] 確認開發者對調研結論與後續方向之拍板（2026-12-26 開發者拍板同意 3 輪對抗審計收斂後之完整設計與兩階段切分，授權於 `sub_07` 掛載 `code.full --auto` 連續推進至 `code.p06` 待人工驗收）
