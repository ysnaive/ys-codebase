# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-26  
> **上游討論**：[R01_docs_governance_unification.md](./R01_docs_governance_unification.md)（經 3 輪盲眼紅藍隊對抗審計收斂 `NO_BLOCKERS_FOUND`）  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | URI Scheme 命名空間全面統一 | `agents-workflow` 全部 URI 統一為 `aw.*`（`aw.plans://`、`aw.archived://`、`aw.roadmap://`、`aw.standard://`、`aw.template://`）；`workflow.docs://` 與 `docs` space 移交 `knowledge-db` 改名為 `kdb.docs://`（綁定 `knowledge-db.paths.docs`，預設 `project://docs`）；`knowledge-db` 新增 `contributes/core.json` 與 `contributes/ast.json`（`["/docs"]`），`agents-workflow` 收斂為僅 `/plans`。 | DR-01 | P0 |
| **FR-02** | `standards-docs` 移交 `knowledge-db` 並去領域化 | `standards-docs`（`SKILL.md` + `author_guide_and_checklist.md`）與 `STANDARDS_DOCS_DOMAIN_GUIDES` 插槽自 `agents-workflow` 移交 `knowledge-db`，內容純化為領域無關通則；`agents-workflow` 與 `dev`（`manual-yscb-dev`）對 `kdb.docs://` 與 `standards-docs` 補齊 `@{if}` 條件保護，確保無 `kdb` 時 `aw` 獨立編譯零錯誤。 | DR-02 | P0 |
| **FR-03** | `kdb` 開放標籤 `doc_types: []` 與 `checkers` 擴充點 | `knowledge-db` 內建 `doc_types: []`；`frontmatter.py` 對非空未註冊 `doc_type` 靜默當 tag 載入（0 ERROR / 0 WARN）；`WM_CONFIG_HASH` 移出 `doc_types`；新增 `checkers` 擴充點（`Mapping[str, DocCheckerSpec]`, `MERGE`, `task: Optional[TaskId]`）與 `DocCheckHookRequest`/`DocCheckHookResult`、`DocCheckCategory.CUSTOM_RULE`＋`rule_id`，由共用 `_run_enabled_checkers_and_merge` 於 `docs_check` 與 `gate_sync_docs` 一併執行（傳全倉未過濾 `list_docs()`＋`path_prefixes`＋`docs_root`）。 | DR-03 | P0 |
| **FR-04** | `aw-coding` 必選相依 `kdb`、7 類 `coding.*` 與選項 A 檢測器 | `agents-workflow-coding/manifest.json` 必選相依 `knowledge-db >= 2.0.0.0`；透過 `contributes/knowledge-db.json` 貢獻 7 類 `coding.{overview,architecture,spec,design,reference,guide,adr}` 與 `checkers`（`agents-workflow-coding.check_coding_docs`, `lock=None`）；凡 `<docs_root>/<subpath>/README.md`（排除根目錄與 `_project` 子樹，支援多層 `<Category>`）具 `doc_type == "coding.overview"` 且非空 `source_paths`，須於同目錄子樹或正規化 `related_docs`（剝 `#anchor`）伴生至少 1 份 `coding.spec`，缺漏報 `WARN`（`--strict` 升 `ERROR`）；同步更新 `coding-docs.md`。 | DR-04 | P0 |
| **FR-05** | 本倉 25 篇 `docs/` 與組態遷移 | `yscb/config/agents-workflow/config.project.json` 移除舊 `"docs"` 鍵；本倉 25 篇 `docs/` 的 `doc_type` 依典範遷移為 `coding.{overview,architecture,design,adr}` 並更新 `aw.*`/`kdb.docs://` 文案引用（6 模組 `coding.spec` 撰寫留歸 `sub_08`）。 | DR-05 | P1 |
| **EC-01** | `kdb` `checkers` 快取隔離、Fail-Closed 與 `WARN` 可見度 | D1–D4 `DocsCheckCacheEntry` 與 `checkers` 嚴格分離（不修改 `_ProbeTaskContext`）；啟用中 checker 缺 `task` 或呼叫失敗必回報 `DocIssueSeverity.ERROR`（`CUSTOM_RULE:checker_error:<id>`）阻斷水位烙印；`WM_LAST_DOCS_CHECK_SIG` 納入活躍 `checkers` 與 `registered_doc_types`；`gate_sync_docs` 於 `warn_count > 0` 將精簡 WARN 寫入 `summary` 並在非快通重驗依最新 `report` 重算。 | DR-03 | P0 |
| **EC-02** | 空 `docs_root`、部分路徑與 `testing="off"` 邊界 | `docs_root == ""`（`project://`）不產生前導 `/` 失配；單檔 `kdb docs check docs/core/README.md` 仍以全倉 `managed_docs` 查找伴生 `coding.spec` 零誤報；`testing="off"` 不停用 `check_coding_docs` 或 `kdb.sync-docs`；`core/tests/{_cli_e2e_suite,test_vfs_storage_space}.py` 獨立模擬不誤改。 | DR-04 | P0 |
| **NFR-01** | 零殘留舊 Scheme 與全倉回歸全綠 | 5 模組依 Step 0→3 原子切換部署後，`ast grep` 驗證四模組（`aw`/`kdb`/`aw-coding`/`dev`）零殘留舊 scheme 與 `SemanticUri("standard"/"template", ...)`；`dev check --all --strict` 7/7 PASS、`aw release --force` 0 warnings、受影響 5 模組 `--all-scopes` 回歸全綠。 | DR-01 | P0 |

- **既有踩坑與限制備忘**：`yscb/config/agents-workflow/config.project.json` 具 `"docs"` 鍵須於安裝前先刪防 `CONFIG_INVALID`；`TaskId` 自 `core.surface.sdk.advanced` 匯入；切換必經 5 模組 `dev build --no-check` + 單筆原子 `install ...@build --force` 防自舉死鎖。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：單向無環 Tier 0 拓撲 `core → ast → {agents-workflow (aw.* / /plans), knowledge-db (kdb.docs:// / /docs / standards-docs / doc_types=[] / checkers)} → agents-workflow-coding (coding.* 7 類 + check_coding_docs)`。
- **測試策略歸類**：跨模組架構移轉與功能擴充 → 歸戶既有子系統測試檔：
  - `yscb/source/agents-workflow/tests/{test_base_assets_e2e,test_compiler_and_releaser,test_plan_engine_and_backlog}.py`（更新 `aw.*` scheme、17 顆基座技能與獨立 `aw` 無 `kdb` 編譯全通）
  - `yscb/source/knowledge-db/tests/test_governance_and_e2e.py`（補測開放 tag `doc_types: []`、`/docs` 自擁有、`checkers` `MERGE` 停用覆寫、Fail-Closed 錯誤、`rule_id` 渲染、部分 `path_prefixes` 全倉語料與 `gate_sync_docs` WARN `summary` 透傳）
  - `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py`（更新 3 處 `kdb.sync-docs` 織入 E2E、補測 `check_coding_docs` 正負向含多層 `<Category>`、自訂 `docs_root`、空 `docs_root`、`related_docs#anchor`、`--strict` 升級與 `testing="off"` 維持啟用）

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/config/agents-workflow/config.project.json` | Modify | Step 0 移除舊 `"docs"` 鍵防 `CONFIG_INVALID` |
| `yscb/source/agents-workflow/contributes/{core,agents-workflow,knowledge-db,ast}.json` | Modify | 統一 `aw.*`、移除 `workflow.docs`/`spaces.docs`/`standards-docs`/`STANDARDS_DOCS_DOMAIN_GUIDES`，`ast`/`kdb` 空間收斂至 `["/plans"]` |
| `yscb/source/agents-workflow/sdk.py`、`agents_workflow/{compiler,releaser,builtins_macros,builtins_plan_hooks,packaging_cli,plan_engine,plan_groups,backlog,markdown_verifier}.py` | Modify | 移除 `AwPathsConfig.docs` 與 `releaser.py:203` 指紋鍵，全量正名 `aw.standard`/`aw.template`/`aw.{plans,archived,roadmap}` |
| `yscb/source/agents-workflow/assets/skills/standards-docs/**` | Delete | 移交至 `yscb/source/knowledge-db/assets/skills/standards-docs/` |
| `yscb/source/agents-workflow/assets/{skills,templates}/**/*.md`、`README.md` | Modify | 全量正名 `aw.*`，為 `context-init` 與 `workflow-recipes` 加 `module="knowledge-db"` 條件保護，更新 `extension-guide` 與 `how-to-config-yscb` |
| `yscb/source/knowledge-db/contributes/{core,ast}.json` | New | 宣告 `kdb.docs://`、`spaces.docs` 與 `ast` `["/docs"]` |
| `yscb/source/knowledge-db/contributes/{knowledge-db,agents-workflow}.json` | Modify | `spaces: ["/docs"]`、`doc_types: []`；接管 `standards-docs` 技能與 `STANDARDS_DOCS_DOMAIN_GUIDES` 插槽，清理舊自注入 |
| `yscb/source/knowledge-db/assets/skills/standards-docs/**`、`assets/{config_guide,skills/manual-kdb/references/doc-governance-guide}.md`、`README.md` | New/Modify | 建立去領域化 `standards-docs` 並同步 `kdb.docs://`/`aw.plans://`/開放標籤/`checkers` 文案 |
| `yscb/source/knowledge-db/{sdk.py,module_entry.py}`、`knowledge_db/{config.py,governance/frontmatter.py,sync/coordinator.py}` | Modify | 新增 `KdbPathsConfig`、`DocCheckerSpec`、`checkers` 擴充點、`CUSTOM_RULE`+`rule_id`、`DocCheckHookRequest`/`Result`、開放標籤分類、`WM_CONFIG_HASH` 去 `doc_types`、`_run_enabled_checkers_and_merge` 與 `gate_sync_docs` WARN `summary` |
| `yscb/source/agents-workflow-coding/{manifest.json,module_entry.py,contributes/knowledge-db.json}`、`contributes/agents-workflow.json`、`agents_workflow_coding/{gates.py,doc_checkers.py}`、`assets/**` | New/Modify | 新增 `knowledge-db >= 2.0.0.0` 相依、7 類 `coding.*`＋`check_coding_docs`（`lock=None`）、正名 `aw.*`/`kdb.docs://`、更新 `coding-docs.md` |
| `yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md`、`yscb/source/ast/assets/config_guide.md` | Modify | 條件保護 `standards-docs` 參考；更新 `/docs` 空間歸屬說明 |
| `docs/**/*.md`（25 篇託管文檔） | Modify | `doc_type` 改標為 `coding.{overview,architecture,design,adr}` 並更新 `aw.*`/`kdb.docs://` 引用 |

- **ADR-01**：`checkers` 採 `Mapping[str, DocCheckerSpec]`（`MergeStrategy.MERGE`, `task: Optional[TaskId] = None`）並於 `D1`–`D4` 快取之後由共用 `_run_enabled_checkers_and_merge` 即時派發，同時支援專案覆寫停用、零快取陳舊風險與零 `_ProbeTaskContext` 膨脹。
- **ADR-02**：`agents-workflow-coding` 必選相依 `knowledge-db`（Tier 0 純 stdlib，無環零額外 `.venv`），消除大量 `has_skill="standards-docs"` 條件分支；`agents-workflow` 則維持零依賴 `knowledge-db`。

---

## 3. 介面與例外契約規格 (P03)

```python
# yscb/source/knowledge-db/knowledge_db/config.py
@dataclass(frozen=True, slots=True)
class KdbPathsConfig:
    docs: SemanticUri = SemanticUri.parse("project://docs")

@dataclass(frozen=True, slots=True)
class DocCheckerSpec:
    task: Optional[TaskId] = None
    enabled: bool = True
    description: str = ""

@dataclass(frozen=True, slots=True)
class KnowledgeDBConfig:
    max_rendered_issues: int = 25
    paths: KdbPathsConfig = field(default_factory=KdbPathsConfig)

# yscb/source/knowledge-db/sdk.py
class DocCheckCategory(Enum):
    ...
    CUSTOM_RULE = "CUSTOM_RULE"

@dataclass(frozen=True, slots=True)
class DocValidationIssue:
    file_path: str
    line: int
    category: DocCheckCategory
    severity: DocIssueSeverity
    message: str
    fix_hint: str = ""
    rule_id: str = ""

@dataclass(frozen=True, slots=True)
class DocCheckHookRequest:
    managed_docs: tuple[ManagedDocRecord, ...]
    unmanaged_docs: tuple[UnmanagedDocRecord, ...]
    path_prefixes: tuple[str, ...] = ()
    strict: bool = False
    registered_doc_types: tuple[str, ...] = ()
    docs_root: str = ""

@dataclass(frozen=True, slots=True)
class DocCheckHookResult:
    issues: tuple[DocValidationIssue, ...] = ()
```

- **錯誤與例外契約**：啟用中 checker 缺 `task`、找不到任務或 `ctx.call` 失敗時採 Fail-Closed 回報 `DocIssueSeverity.ERROR`（`CUSTOM_RULE`, `rule_id=f"checker_error:{checker_id}"`），阻斷 `WM_LAST_DOCS_CHECK_GEN` 烙印但不中斷其餘檢核；checker `@task` 須宣告 `lock=None`、`SecurityTier.SAFE` 且禁止回呼持 `kdb:db` 鎖之任務。
- **Bottom-Up 實作順序**：① Step 0 清 `yscb/config/agents-workflow/config.project.json` `"docs"` → ② `agents-workflow` 純化與 `aw.*` 正名 → ③ `knowledge-db` 接管 `kdb.docs://`/`/docs`/`standards-docs`＋開放標籤＋`checkers` → ④ `agents-workflow-coding` 加 `kdb` 相依＋7 類 `coding.*`＋`check_coding_docs`＋`coding-docs.md` → ⑤ `dev`/`ast` 兩處微調 → ⑥ 5 模組 `--no-check` 打包＋單筆原子 `install ...@build --force`＋`aw release --force` → ⑦ 本倉 25 篇 `docs/` 遷移與全量測試回歸。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：
  1. 自舉切換死鎖：先清 `config.project.json` `"docs"`，五模組 `dev build --no-check` 後單筆原子 `install ...@build --force`，再跑 `aw release --force`、`dev check --all --strict` 與 `dev test`。
  2. 單檔檢核誤報與快取污染：`_run_enabled_checkers_and_merge` 一律傳全倉未過濾 `list_docs()`＋`path_prefixes`，且嚴格置於 D1–D4 `DocsCheckCacheEntry` 之後執行。
  3. 獨立 `aw` 無 `kdb` 編譯安全：`manual-yscb-dev`、`context-init`、`workflow-recipes` 全數以 `@{if}` 保護，並於 `test_base_assets_e2e.py` 實機驗證。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/**/*.md`（25 篇） | Modify | 全數改標 `coding.*` 並同步更新 `aw.*`/`kdb.docs://`、`kdb` 開放標籤／`checkers`、`aw-coding` 必選 `kdb` 與 7 類規格（`code.p07` / `kdb.sync-docs` 終驗對齊） |
| **微觀 (Docstrings)** | `knowledge-db/{sdk,module_entry,config,frontmatter,coordinator}.py`、`agents-workflow-coding/doc_checkers.py`、`agents-workflow/{sdk,plan_engine,backlog}.py` | Modify | 同步公開介面 Docstrings 與新 DTO 說明 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：Step 0 移除 `yscb/config/agents-workflow/config.project.json` `"docs"` 鍵，完成 `agents-workflow` 全部 `aw.*` 正名、移除 `docs`/`standards-docs` 歸屬及 `dev`/`ast` 兩處連動（FR-01, FR-02）
- [x] **TASK-02**：完成 `knowledge-db` 接管 `kdb.docs://`/`/docs`/`standards-docs`、`doc_types: []` 開放標籤、`WM_CONFIG_HASH` 收斂與 `checkers` 擴充點雙入口共用派發（FR-01, FR-02, FR-03, EC-01）
- [x] **TASK-03**：完成 `agents-workflow-coding` 必選 `kdb` 相依、7 類 `coding.*`、`check_coding_docs` 選項 A 檢測器、`aw.*`/`kdb.docs://` 正名與 `coding-docs.md` 更新（FR-01, FR-04, EC-02）
- [x] **TASK-04**：執行 5 模組原子切換部署、遷移本倉 25 篇 `docs/`、更新與擴充全量測試並通過全軌道回歸與零殘留 `ast grep` 守門（FR-05, NFR-01）
- [x] **TASK-DOC**：同步更新異動模組 Docstrings 與公開註解（中觀 `docs/` 已先遷移 `coding.*` 與現況敘述，將於 `kdb.sync-docs` / `code.p07` 終檢）

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | Pre-UX 盲審補強 `doc_checkers.py` 拒收越界 `..`/絕對路徑/非 `project://` `related_docs`、先正規化 `./` 前綴並改純字串正規化避開 `posixpath` 隔離違規；`kdb` 將 `docs_root` 納入 `WM_LAST_DOCS_CHECK_SIG` | 已於源碼與測試修補完畢 |
