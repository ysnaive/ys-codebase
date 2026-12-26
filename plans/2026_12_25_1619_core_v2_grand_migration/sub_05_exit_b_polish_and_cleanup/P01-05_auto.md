# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-26  
> **上游討論**：[discuss_init.md](./discuss_init.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | Core 五門面 PEP 562 惰性匯入 | `core/foundation/__init__.py`、`core/packaging/{installer,env}/__init__.py`、`core/execution/daemon/__init__.py`、`core/surface/bootstrap/__init__.py` 改採 `_LAZY_EXPORTS` + `__getattr__` + `__dir__`；`factory.py`/`entrypoint.py`/`fast_session.py`/`locale_chain.py`/`context_vars.py` 改以套件命名空間延遲取用重型子模組；既有 `__all__` 與啟動工廠註冊語意 100% 等價。 | DR-01 | P0 |
| **FR-02** | `QueryNodesInput.names` 精確下推 | `yscb.ast.sdk.QueryNodesInput` 新增選配 `names: tuple[str, ...] = ()`（預設空不篩選），`ast` 端下推 SQL `s.name IN (...)`；KDB `checker.py` Phase-1 `_batch_query_file_type_map` 傳入已知反引號型別名集縮小回傳集。 | DR-02 | P0 |
| **FR-03** | `SyncOutput.scanned_spaces` 去重掃描 | `yscb.ast.sdk.SyncOutput` 新增選配 `scanned_spaces: tuple[str, ...] = ()` 回報 `sync_index` 本次實際成功執行 `ctx.spaces.scan` 之空間 ID 集；KDB `sync_docs_workspace` 僅對已被覆蓋之空間略過重複 `ctx.spaces.scan`，未涵蓋之 KDB 獨有空間仍強制掃描。 | DR-02 | P0 |
| **FR-04** | 封版前 3 處死碼移除 | 刪除 `core.surface.cli.detect_caller_mode`（含 `cli/__init__.py` 匯出）、`agents_workflow/_byte_patch.py`（含孤立單測與 `docs/agents-workflow/compiler.md` 引用）與 `dev/testing/worker.py::_case_matches_filter`（單測改測 `match_filter_expr`）。 | DR-03 | P1 |
| **FR-05** | `aw plan status` 子計畫樹狀顯示 | `agents_workflow/plan_engine.py::run_plan_status` 渲染子計畫列時省略父計畫目錄前綴，改以統一欄位 `*` 標記搭配 `├─`/`└─` 僅列 `sub_XX_<slug>`；頂部 `Active plan:` 與 `PlanStatusOutput.active_plan` 維持完整相對路徑。 | DR-04 | P1 |
| **EC-01** | 超大 `names`+`files` 999 參數上限防護 | `QueryNodesInput.names` 與 `files` 同時超大（各 >500）時分塊查詢維持單次 SQL 綁定數 <= `SQLITE_IN_CHUNK_SIZE`（500），並保持確定性排序與結果去重。 | DR-02 | P0 |
| **EC-02** | 精確空間鍵對齊與未掃描回退 | `SpaceScanner` 以獨立 `target_key` 維護世代，KDB 僅在 `sp.space_id in ast_scanned_spaces` 精確相符時略過重掃（不跨 union/owned 推斷）；`skip_scan=True` 或掃描失敗之空間不納入 `scanned_spaces`，KDB 照常掃描。 | DR-02 | P0 |
| **EC-03** | 門面無效屬性與工廠註冊時序 | 5 個新 PEP 562 門面對未知屬性必拋 `AttributeError`、`dir()` 含全部 `__all__`；匯入 `core.surface.bootstrap` 仍立即完成 CLI/SDK 工廠註冊且不預載 `factory`/`installer`/`daemon`/`env`。 | DR-01 | P0 |
| **NFR-01** | 冷啟動與暖檢核效能收益與零迴歸 | 6 模組 `dev check --all --strict` 7/7 PASS、`kdb docs check --strict` 25/25 PASS、受影響模組全量回歸全綠；冷啟動 `02_core_status_cold`/`03_dev_check_all_cold` 與 `01_launcher_help_cold` 實測顯著加速。 | DR-01, DR-02 | P1 |

- **既有踩坑與限制備忘**：`test_core_architecture.py` 禁止函式內區域匯入（L788）且強制檢查每個 PEP 562 門面 `_LAZY_EXPORTS` 鍵集與 `__all__` 一致（L1609）；跨子包引用須改用頂層 `import core.<pkg> as _<alias>` + `if TYPE_CHECKING:`。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：維持 Core 六域單向 DAG 與 `ast` → `knowledge-db` 單向 SDK 邊界不變；PEP 562 門面僅在屬性首度讀取時觸發子模組載入；`QueryNodesInput.names` 與 `SyncOutput.scanned_spaces` 以向後相容預設值經凍結 DTO 跨行程傳遞。
- **測試策略歸類**：功能擴充 + 效能優化 + 行為清理 → 歸戶既有子系統測試檔：
  - `yscb/source/core/tests/test_core_architecture.py`（擴充 `_ALLOWED_PEP562_FACADE_INITS` 並補測 5 門面惰性隔離與 `__dir__`）
  - `yscb/source/ast/tests/test_l1_store_and_linker.py`（補測 `QueryNodesInput.names` 精確篩選、分塊 >500 與 `SyncOutput.scanned_spaces` 正負情境）
  - `yscb/source/knowledge-db/tests/test_governance_and_e2e.py`（補測 Phase-1 `names` 下推與 `scanned_spaces` 精準去重含 union 不誤略過）
  - `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`（補測 `run_plan_status` 樹狀格式與 `Active plan:` 完整路徑）與 `test_foundation_and_markdown.py`（清理 `_byte_patch` 孤立單測）
  - `yscb/source/dev/tests/test_testing_kit.py`（移除 `_case_matches_filter` 匯入並改測 `match_filter_expr`）

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/__init__.py` | Modify | 改為 PEP 562 `_LAZY_EXPORTS` + `__getattr__` + `__dir__`（惰性載入 `proc`/`profiler` 等） |
| `yscb/source/core/core/packaging/{installer,env}/__init__.py` | Modify | 改為 PEP 562 惰性門面 |
| `yscb/source/core/core/execution/daemon/__init__.py` | Modify | 改為 PEP 562 惰性門面 |
| `yscb/source/core/core/surface/bootstrap/__init__.py` | Modify | 改為 PEP 562 惰性門面，並以無預載包裝函式註冊 CLI/SDK 工廠 |
| `yscb/source/core/core/surface/bootstrap/factory.py` | Modify | 以頂層套件別名（`_installer`/`_env`/`_daemon`/`_fnd`）延遲載入重型子系統 |
| `yscb/source/core/core/surface/cli/{entrypoint,fast_session}.py`、`core/metadata/config/locale_chain.py`、`core/execution/runtime/{context_vars,cli_contracts,daemon_wire}.py` | Modify | 透過 `core.foundation` 套件別名延遲取用 `proc`/`profiler` 符號，確保 `--help` 零重型子模組載入 |
| `yscb/source/core/core/surface/cli/{caller_mode,__init__}.py` | Modify | 移除零引用公開函式 `detect_caller_mode` 及其門面匯出 |
| `yscb/source/core/core/packaging/installer/deployer.py` | Modify | `_replace_dir_with_lock_retry` 鎖衝突退避重試、Step 2 `staging -> target` 句柄鎖就地同步回退、死行程 `.staging_*` 清理與 `finally` 殘餘容錯 |
| `yscb/source/core/tests/{test_core_architecture,test_metadata_packaging}.py` | Modify | 更新 `_ALLOWED_PEP562_FACADE_INITS`、補測 5 門面惰性行為與 `deployer` `virtiofs`/NTFS 鎖衝突重試／就地同步回退 |
| `yscb/source/ast/sdk.py`、`ast_engine/{engine,sync_engine}.py` | Modify | 新增 `QueryNodesInput.names`（含分塊 SQL 下推）與 `SyncOutput.scanned_spaces` |
| `yscb/source/knowledge-db/knowledge_db/{governance/checker,sync/coordinator}.py` | Modify | 消費 `QueryNodesInput.names` 下推與 `SyncOutput.scanned_spaces` 精準去重掃描 |
| `yscb/source/agents-workflow/agents_workflow/_byte_patch.py` | Delete | 刪除零生產引用之死模組 |
| `yscb/source/agents-workflow/agents_workflow/plan_engine.py` | Modify | `run_plan_status` 子計畫列改採樹狀符號 `├─`/`└─` 省略父目錄前綴 |
| `yscb/source/dev/dev/testing/worker.py`、`tests/test_testing_kit.py` | Modify | 移除 `_case_matches_filter` 並改測 `match_filter_expr` |

- **ADR-01**：遵循 `test_core_architecture.py` 禁函式內匯入規則，統一採頂層 `import core.<subpkg> as _alias` + `if TYPE_CHECKING:` 配合 PEP 562 門面達成零冷啟動預載。
- **ADR-02**：Core `SpaceScanner` 以獨立 `target_key` 維護每個空間世代，故 `SyncOutput.scanned_spaces` 於 KDB 端僅採精確集合比對 `sp.space_id in ast_scanned_spaces`（禁止跨 union/owned 推斷略過），確保零漏掃。

---

## 3. 介面與例外契約規格 (P03)

```python
# yscb/source/ast/sdk.py (backward-compatible optional fields)
@dataclass(frozen=True, slots=True)
class QueryNodesInput:
    ...
    names: Annotated[
        tuple[str, ...],
        Option(summary="Filter by exact symbol name(s)"),
    ] = ()

@dataclass(frozen=True, slots=True)
class SyncOutput(HumanRenderable):
    ast_generation: int
    relink_mode: Literal["noop", "body_only", "contract_relink", "rebuild"]
    parsed_files: int
    deleted_files: int
    rewritten_edge_files: int
    total_symbols: int
    total_edges: int
    elapsed_ms: float
    scanned_spaces: tuple[str, ...] = ()

# Core PEP 562 facades (foundation, installer, env, daemon, bootstrap)
def __getattr__(name: str) -> object: ...  # Raises AttributeError for unknown names
def __dir__() -> list[str]: ...            # Returns sorted({*globals(), *__all__})

# agents_workflow/plan_engine.py
# Sub-plan row format: f"{s_mark}   {branch} {sub_name} {s_bracket}" where branch in ("├─", "└─")
```

- **錯誤與例外契約**：5 處 PEP 562 門面遇未宣告屬性必拋 `AttributeError`；`QueryNodesInput.names` 含空字串時正規化剔除，全空等價不篩選；`SyncOutput.scanned_spaces` 在 `skip_scan=True` 或掃描遇 `SPACE_NOT_FOUND`/`ACCESS_DENIED` 時不寫入該空間。
- **Bottom-Up 實作順序**：① Core 5 門面 PEP 562 + `factory.py`/CLI 延遲引用 + 刪 `detect_caller_mode` → ② `ast` `QueryNodesInput.names` + `SyncOutput.scanned_spaces` → ③ `knowledge-db` 消費 `names` 與 `scanned_spaces` → ④ `agents-workflow` 刪 `_byte_patch.py` + `run_plan_status` 樹狀顯示 → ⑤ `dev` 刪 `_case_matches_filter` → ⑥ 補寫測試與全量回歸。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：
  1. `core.surface.bootstrap` 匯入副作用：保留頂層 3 筆 `register_*_factory` 註冊，透過薄閉包延遲讀取 `WorkspaceKernelFactory` / `open_sdk_child_dispatcher_pool`，確保不預載 `factory.py` 與下層 3 大子系統。
  2. `core.foundation` 循環或反射審計：`test_core_architecture.py` 強制檢查 `_LAZY_EXPORTS` 鍵集完全等於 `__all__` 且 `__getattr__` 不得觸發任何額外模組副作用；對 `core/foundation/__init__.py` 同樣驗證。
  3. `QueryNodesInput.names` + `files` 組合分塊：當兩者皆超過單塊容量時採笛卡爾分塊查詢並去重排序，絕不觸碰 SQLite 999 參數上限。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/foundation.md`、`docs/ast/engine.md`、`docs/knowledge-db/governance.md`、`docs/agents-workflow/compiler.md`、`docs/agents-workflow/plan_engine.md` | Modify | 移除 `_byte_patch.py` `source_paths`、更新 `core.foundation` PEP 562 門面說明與 `QueryNodesInput.names`/`SyncOutput.scanned_spaces` 契約（留待 `code.p07` / `kdb.sync-docs` 統一收斂） |
| **微觀 (Docstrings)** | 各異動門面 `__init__.py`、`ast/sdk.py`、`engine.py`、`sync_engine.py`、`plan_engine.py` | Modify | 同步更新模組頂部職責邊界 Docstring 與新欄位說明 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 Core 5 門面 PEP 562 惰性匯入、延遲引用調整與 `test_core_architecture.py` 白名單（FR-01, EC-03）
- [x] **TASK-02**：實作 `ast` `QueryNodesInput.names` + `SyncOutput.scanned_spaces` 與 `knowledge-db` 消費端優化（FR-02, FR-03, EC-01, EC-02）
- [x] **TASK-03**：實作 3 處死碼清理（`detect_caller_mode`、`_byte_patch.py`、`_case_matches_filter`）與 `aw plan status` 樹狀顯示（FR-04, FR-05）
- [x] **TASK-04**：於既有子系統測試檔補齊全部正向／邊界／負向測試並完成全受影響模組回歸（NFR-01）
- [x] **TASK-DOC**：同步更新異動模組 Docstrings 與公開註解（中觀 `docs/` 留待 `kdb.sync-docs` / `code.p07` 對齊）

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Major | Pre-UX 盲審發現 `SpaceScanner` 以獨立 `target_key` 維護快照，union 掃描不會更新 owned 空間世代，原 ADR-02 跨 union→owned 略過會造成漏掃 | 已將 `coordinator.py` 改為精確 `sp.space_id in ast_scanned_spaces` 並補測，同步**已回寫** §1 EC-02 與 §2 ADR-02 |
| TASK-04 | Major | 於 `/workspace`（Windows `virtiofs`）熱部署 `core@build` 時觸發 `os.replace(staging_raw, target_raw)` `PermissionError [Errno 13]`（根因：`virtiofs` 上宿主掃描器／監聽器對 `staging` 內新寫檔案持有唯讀句柄即拒目錄改名，而 Step 2 缺退避重試與句柄鎖就地同步回退） | 獲開發者指令根因修復 `deployer.py`（`_replace_dir_with_lock_retry` + Step 2 `_inplace_atomic_sync_directory` 回退 + `finally` 容錯）並補單測及 `/workspace` 實機雙鎖壓力驗證，同步**已回寫** §2 異動檔案清單 |
