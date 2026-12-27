# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游討論**：[../discuss_downstream_ux_spec.md](../discuss_downstream_ux_spec.md)｜[../downstream_ux_spec.md](../downstream_ux_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `ast` 未建庫明確橫幅與 `status` 修復提示 | 維持 `auto_sync_max_dirty_files = 5` 與零空間不建庫契約；當 `is_stale=True` 且 `ast_generation == 0` 時，`QueryNodesOutput` 與 `TraverseEdgesOutput` 輸出 `[INDEX NOT BUILT: <M> files; run 'python yscb.py ast sync' or pass --sync]`（與 `ast_generation > 0` 之 `[STALE SNAPSHOT: ...]` 明確區分）；`StatusOutput.render_text` 於 `db=missing` 或 `is_stale=True` 補上修復提示。 | DR-01, DR-02 | P0 |
| **FR-02** | `ast` `STORAGE_CORRUPT` 修復提示與唯讀 `health_checks` 探針 | `AstStore.get_or_open` 攔截 `STORAGE_CORRUPT` 並補附 `remediation="Run 'python yscb.py ast clean' ..."`；新增純唯讀無鎖 `ast.health_check`（絕不建庫、絕不觸發同步），並透過 `yscb/source/ast/contributes/core.json`（嚴格僅註冊 `health_checks`，零 `spaces`/`uri_schemes` 侵入）接入 `yscb doctor`。 | DR-07, DR-08 | P0 |
| **FR-03** | `knowledge-db` `docs check` AST 追平失敗顯式告警 | `sync_docs_workspace` 呼叫 `AST_CATCH_UP_SYNC_REF` 失敗時記錄明確警告訊息至 `SyncResult.ast_sync_warning`（禁靜默退回舊 AST 世代），由 `DocsCheckOutput.warnings` 渲染呈現。 | DR-01 | P1 |
| **FR-04** | `knowledge-db` `status` 過期／未監看空間提示與唯讀 `health_checks` 探針 | `KdbStatusOutput` 新增 `unwatched_spaces` 欄位（偵測未納入 `ast` 追蹤之文檔空間）與 `render_text` 過期／未建庫修復提示；新增純唯讀無鎖 `knowledge-db.health_check`（未建庫絕不建立 DB）並註冊至 `knowledge-db/contributes/core.json` `health_checks`。 | DR-07, DR-08 | P0 |
| **EC-01** | 零副作用唯讀探針與憲法邊界 | `ast.health_check` 與 `knowledge-db.health_check` 在未建庫工作區執行後不得留下 `index.db`；`ast/contributes/core.json` 嚴禁宣告 `spaces`/`uri_schemes`；`knowledge-db` 維持純標準庫隔離與零 `# type: ignore`。 | DR-07, DR-08 | P0 |
| **NFR-01** | 跨模組零回歸與雙層文檔同步 | `dev check {ast,knowledge-db} --strict` 0 fails/warns，`dev test {ast,knowledge-db} -j 2`（預設 scope）全過；熱部署 `@build` 後 `python yscb.py doctor --cold` 全探針呈現正常。 | DR-01 | P0 |

- **既有踩坑與限制備忘**：遵循 `dev-mod-ast` 與 `dev-mod-kdb` — `ast` 根目錄禁 `__init__.py` 與 `ast/` 子目錄、`sdk.py` 禁 `Any`/`print(`/ `getattr(`、`ast.health_check` 必宣告 `lock=None`；`knowledge-db` 禁 `pathlib.Path`/`os.environ`/`threading.Lock`/`# type: ignore`、維持 `WM_CONFIG_HASH` 與 `WM_LAST_DOCS_CHECK_SIG` 分離。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  - `ast`：`sdk.py`（`QueryNodesOutput`/`TraverseEdgesOutput`/`StatusOutput` 呈現增強）→ `ast_engine/store.py`（`STORAGE_CORRUPT` remediation）→ `module_entry.py`（`ast.health_check`）+ `contributes/core.json`（僅 `health_checks`）。
  - `knowledge-db`：`sync/coordinator.py`（`SyncResult.ast_sync_warning`）→ `sdk.py`（`DocsCheckOutput.warnings`、`KdbStatusOutput.unwatched_spaces`）→ `module_entry.py`（`docs_check`/`status`/`health_check`）+ `contributes/core.json`（新增 `health_checks`）。
- **測試策略歸類**：既有業務功能擴充 + 可觀測性強化 → 更新並擴充 `ast/tests/` 與 `knowledge-db/tests/` 既有子系統測試檔，執行預設 scope `dev test -j 2 --cold`。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/ast/{sdk.py,module_entry.py,ast_engine/store.py,contributes/core.json}` | Modify/Add | `[INDEX NOT BUILT]` 橫幅、`StatusOutput` 提示、`STORAGE_CORRUPT` 修復建議、純唯讀 `ast.health_check` 與 `health_checks` 註冊。 |
| `yscb/source/knowledge-db/{sdk.py,module_entry.py,contributes/core.json,knowledge_db/sync/coordinator.py}` | Modify | `AST_CATCH_UP_SYNC_REF` 失敗顯式告警、`KdbStatusOutput` 未監看空間與修復提示、純唯讀 `knowledge-db.health_check` 與 `health_checks` 註冊。 |
| `yscb/source/ast/tests/*`、`yscb/source/knowledge-db/tests/*` | Modify | 更新 `TestAstConstitutionalAudit`（守護零 `spaces`/`uri_schemes` 侵入）與冷空庫橫幅斷言，補齊 `health_check`、未監看空間與 AST 同步失敗告警測試。 |

- **ADR-01**：`ast/contributes/core.json` 僅作為 `core` 5th 擴充點 `health_checks` 註冊載體，並由 `TestAstConstitutionalAudit` 靜態鎖死不得含 `spaces`/`uri_schemes`/`gated_allow_rules`，完整延續 AST 零空間侵入憲法不變量。

---

## 3. 介面與例外契約規格 (P03)

```python
# ast/module_entry.py
def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult: ...

# knowledge-db/sdk.py
@dataclass(frozen=True, slots=True)
class DocsCheckOutput(HumanRenderable, ExitCodeProvider):
    ...
    warnings: tuple[str, ...] = ()

@dataclass(frozen=True, slots=True)
class KdbStatusOutput(HumanRenderable):
    ...
    unwatched_spaces: tuple[str, ...] = ()

# knowledge-db/module_entry.py
def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult: ...
```

- **錯誤與例外契約**：`AstStore.get_or_open` 遇 `STORAGE_CORRUPT` 補附 `python yscb.py ast clean` 修復建議；兩支 `health_check` 純唯讀、無鎖、絕不建立 `index.db` 且不拋未捕捉例外。
- **Bottom-Up 實作順序**：`ast` → `knowledge-db` → `dev check --strict` + `dev test -j 2 --cold` → `@build` 熱部署 → `python yscb.py doctor --cold` 實機驗證 → 雙層文檔同步。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：`knowledge-db` 啟動後若尚未建置 `index.db`，`status` / `health_check` 若直接呼叫 `repo.read_summary()` 可能透過 `ModuleDatabase` 觸發建庫。須核實 `KdbRepository` 在 `db_exists=False` 時為零建庫唯讀探測，確保 `doctor` 不產生任何磁碟副作用。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/ast/reference.md`, `docs/knowledge-db/reference.md` | Modify | 同步 `ast.health_check`、`knowledge-db.health_check`、`[INDEX NOT BUILT]`、`DocsCheckOutput.warnings` 與 `KdbStatusOutput.unwatched_spaces`。 |
| **隨包 (`README.md`)** | `yscb/source/ast/README.md`, `yscb/source/knowledge-db/README.md` | Modify | 同步健康檢查探針與狀態提示說明。 |
| **微觀 (Docstrings)** | 上述異動源碼檔 | Modify | 維持精簡 Docstring，零工單編號。 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `ast` `[INDEX NOT BUILT]` 橫幅、`StatusOutput` 修復提示、`STORAGE_CORRUPT` 修復建議、`ast.health_check` 與 `contributes/core.json`。
- [x] **TASK-02**：實作 `knowledge-db` `AST_CATCH_UP_SYNC_REF` 失敗告警、`KdbStatusOutput` 未監看空間與修復提示、`knowledge-db.health_check` 與 `contributes/core.json`。
- [x] **TASK-03**：補齊雙模組測試並通過 `dev check --strict`、`dev test -j 2 --cold`（預設 scope）、`@build` 熱部署、實機 `doctor` 與雙層文檔同步。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| - | Minor | 無偏差 | - |
