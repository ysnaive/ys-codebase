# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_08_wave_a_core_and_ast_perf  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `core` Worker Pool $O(1)$ 熱查表與一致指紋 | `HotWorkerPool._ensure_worker` 熱路徑改採無鎖 $O(1)$ 查表（不逐 RPC 重跑全模組 SHA-256）；計算指紋處統一傳入 `sdk_catalog`，確保具依賴模組 100% 命中快路徑 | P0 | [P00:DR-01] |
| **FR-02** | `core` RPC 幀可信快路徑與 `ModuleDatabase` 調優 | 內部可信 RPC 幀避開重複 `clone_strict_json_object`／`validate_wire_json_object`；`ModuleDatabase` 啟用 `cached_statements=128`、`PRAGMA cache_size=-32768`、`schema_version` 快取虛擬表檢查、僅 DDL 事務驗證內部物件、讀取免逐欄 `val.encode("utf-8")` | P0 | [P00:DR-01] |
| **FR-03** | `core` Watcher 剪枝與 `SpaceHasher`/`SpaceScanner` 加速 | `PollingDirectoryWatcher` 保持零硬編碼預設過濾（移除 `DEFAULT_WATCHER_IGNORED_DIRS`），改由 `SpaceRegistry.is_watch_dir_pruned` 精確剪枝各 Space `exclude` 與 `core` `control_roots` 運行目錄；POSIX `entry.is_symlink()`；開機非同步啟動初始掃描不阻斷 `daemon.json`；`SpaceHasher` `trusted_parent_verified` 免重複祖先 `lstat`；`SpaceScanner` 零異動復用 Merkle、`_patch_paths_locked` 先濾交集、`iter_raw_files` 純 stat 列檔 | P0 | [P00:DR-01] |
| **FR-04** | `ast` 4-Pass 連結器 $O(1)$ 倒排化與單檔快取 | `_WorkspaceIndex` 預建 `syms_by_dot_suffix`、`syms_by_cpp_suffix`、`file_suffix_map`、`children_by_parent_name`；記憶化 `_resolve_module_file`、`mro_ancestors`（`deque`）、`_enclosing_type_id` 與單檔 `call_cache`；過濾非空 wildcard；移除 Pass 3 無用 `compile_dag`；執行 `cancel_token` 輪詢 | P0 | [P00:DR-01] |
| **FR-05** | `ast` CST 單遍語意雜湊、SQLite 索引與 999 參數防崩潰 | 外提 `import tree_sitter` + 單遍葉串流 `bisect` 語意雜湊；`store.py` 補齊 `idx_folded_file`/`idx_sym_file_byte`、冷建略過冗餘 `edge_fingerprint`/DELETE、`load_body_only_context` 分塊 `IN (<=500)` + `ft_short` 去重；`engine.py` `_expand_polymorphic_overrides` 與 `_traverse_edges_from_snapshot` 改有界分跳 BFS（分塊 `<=500`）並下推 `unresolved` 過濾條件 | P0 | [P00:DR-01] |
| **FR-06** | `ast` P2 高 ROI 衛生與大倉壓測門禁 | `_find_enclosing_symbol_id` 與 Markdown 章節查表改 `bisect`；多目標 `slice_parts` 同檔單次解析；`grammar_registry` 改實例 `threading.local()`；`_ensure_snapshot_ready` 水位對齊時略過 `spaces.diff()`；補 1,500+ 檔 / 15,000+ 符號 C# 風格合成連結基準測試 | P1 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `ast` `traverse_edges` 或 `load_body_only_context` 展開超過 1,000 個符號 ID | 全數 `IN (...)` 查詢強制分塊 $\le 500$ 參數，絕不觸發 SQLite `OperationalError: too many SQL variables` |
| **EC-02** | `ast` 繼承環（`A -> B -> A`）與菱形繼承遍歷 | `deque` + `visited` 去重保證每節點至多展開一次、零無限迴圈且順序與既有實作一致 |
| **EC-03** | `core` `trusted_parent_verified=False` 之非受控單檔雜湊或 symlink 攻擊測試 | 預設 `False` 完整執行祖先 symlink 走訪；僅 `_walk_own_entries` 頂層至葉驗證路徑顯式傳入 `True`（POSIX 保留 `O_NOFOLLOW`+`fstat`，Win 保留葉節點 reparse 檢查） |
| **EC-04** | `core` 模組檔案異動或顯式 `reload` 時 Worker 需偵測過期 | `ModulesWatcher` / reload 遞增 `_group_epochs` 觸發排空重建；指紋比對一致納入 `sdk_catalog` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 連結器效能 | 1,500 檔 / 15,000+ 符號（含外部 `using System.*` 與未解析點呼叫）合成 C# 專案 4-Pass `run_full_4pass_link` `< 3.0s` |
| **NFR-02** | 架構與靜態合規 | `dev check core --strict` 與 `dev check ast --strict` 0 fails / 0 warns；`test_core_architecture.py` 100% PASS |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `test_core_architecture.py` 嚴格禁止跨協作者私有屬性存取（`Cross-collaborator private access forbidden`）與內部層級反向依賴；新增任何跨檔輔助函式均須使用公開名稱且遵守 Core 內部 DAG。
- **`[!NOTE]`** Linux 容器 `/workspace` FUSE 掛載跑 Tier 1 SQLite WAL 沙盒測試偶發 `SIGBUS`；`core`（Tier 0）全量測試可直接於本機驗證，`ast` 純邏輯/連結器/L0 測試於本機驗證，全量 Tier 1 SQLite 終測統一歸入 `sub_10 P06` Windows 原生驗收。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core:
  HotWorkerPool._ensure_worker -> O(1) _workers[group_key] + epoch check (no per-RPC SHA-256)
  RpcFrame / wire -> _frame_from_trusted_wire + skip redundant re-validation
  PollingDirectoryWatcher -> ignored build dirs + dir_pruner + POSIX d_type + async init scan
  ModuleDatabase -> cached_statements=128 + 32MB cache + schema_version vtab cache + DDL-only audit
  SpaceHasher / SpaceScanner -> trusted_parent_verified + 0-delta Merkle reuse + pre-filtered patch_paths

ast:
  _WorkspaceIndex -> O(1) dot/cpp suffix + file_suffix_map + (parent_id, name) + active_wildcards
  4-Pass Linker -> per-file call_cache + deque memoized MRO + drop dead compile_dag + cancel_token
  CST Hashing -> module-level tree_sitter + single-pass leaf stream bisect
  Store/Engine -> idx_folded_file + idx_sym_file_byte + chunked IN(<=500) + bounded BFS + SQL pushdown
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/execution/runtime/worker_pool.py` | Modify | `_ensure_worker` $O(1)$ 熱路徑 + 統一傳遞 `sdk_catalog` |
| `core_v2/yscb/source/core/core/execution/rpc/channel.py` | Modify | 內部可信幀避開重複 `clone_strict_json_object` |
| `core_v2/yscb/source/core/core/execution/runtime/wire.py` | Modify | 支援可信解碼免重複遞迴 `validate_wire_json_object` |
| `core_v2/yscb/source/core/core/filesystem/fs/watcher.py` | Modify | 移除硬編碼預設忽略清單、新增 `dir_pruner` 介面、POSIX `d_type` 檢查 |
| `core_v2/yscb/source/core/core/execution/daemon/service.py` | Modify | 非同步初始 watcher 掃描、注入剪枝器與 `_scan_core_module_tree` stat 快取 |
| `core_v2/yscb/source/core/core/filesystem/storage/database.py` | Modify | `cached_statements=128`、32MB `cache_size`、`schema_version` 快取、DDL-only 檢查、免逐欄 UTF-8 重編碼 |
| `core_v2/yscb/source/core/core/filesystem/space/{hasher,scanner,registry}.py` | Modify | `trusted_parent_verified`、零異動 Merkle 復用、`_patch_paths_locked` 先濾交集、POSIX `IS_WINDOWS` gate、`iter_raw_files` |
| `core_v2/yscb/source/core/core/surface/bootstrap/space_sync.py` | Modify | `sync_gitignore_and_readonly_impl` 改用 `iter_raw_files` |
| `core_v2/yscb/source/ast/ast_engine/{linker,sync_engine,store,engine,hashing,grammar_registry,l0_service}.py` | Modify | 全套 `AST-P0-1..3`、`AST-P1-1..8` 與關鍵 `AST-P2` |
| `core_v2/yscb/source/ast/ast_engine/parsers/{treesitter_driver,custom_parsers}.py` | Modify | 外提 `import tree_sitter`、`bisect` 符號與 Markdown 章節查詢、單遍 CST 語意雜湊 |
| `core_v2/yscb/source/ast/tests/test_l1_store_and_linker.py` | Modify | 新增 1,500+ 檔 C# 風格大倉連結效能測試與 >1,000 ID SQLite 分塊測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `ModuleDatabase` 寫入端保留嚴格型別與 UTF-8 驗證，僅於受 SQLite UTF-8 契約保護之讀取列移除冗餘 `val.encode("utf-8")`；`PRAGMA mmap_size` 在 Linux FUSE 掛載存在 `SIGBUS` 風險，故僅設定 `PRAGMA cache_size = -32768`（純堆內快取，跨平台 100% 安全零 `SIGBUS`）。
- **[P02:DR-02]** `HotWorkerPool._ensure_worker` 保留顯式 reload 與 spawn 期間之指紋驗證（統一含 `sdk_catalog`），熱路徑僅檢 `fast.state == READY` 與 `_group_epochs`，避免每次 RPC 全模組 SHA-256。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core: space/hasher.py & space/registry.py (backward-compatible keyword defaults)
def hash_space_file(
    abs_path: str,
    *,
    policy: HashPolicy = HashPolicy.ADAPTIVE,
    large_threshold_bytes: int = LARGE_FILE_THRESHOLD_BYTES,
    trusted_parent_verified: bool = False,
) -> FileHashResult: ...

# ast: linker.py (backward-compatible optional cancel_token)
def run_full_4pass_link(
    files: Mapping[str, LinkFileRecord],
    registry: GrammarRegistry,
    *,
    cancel_token: Optional[CancellationToken] = None,
) -> LinkOutcome: ...

def run_body_only_link(
    dirty_paths: frozenset[str],
    files: Mapping[str, LinkFileRecord],
    existing_bindings: Mapping[str, Mapping[str, ImportBindingRow]],
    registry: GrammarRegistry,
    *,
    preloaded_partial_peers: Optional[Mapping[str, list[str]]] = None,
    preloaded_pair_decls: Optional[Mapping[str, list[tuple[str, str, str]]]] = None,
    cancel_token: Optional[CancellationToken] = None,
) -> dict[str, tuple[ResolvedEdgeRow, ...]]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：所有公開 SDK DTO 與錯誤碼維持 0 變更；取消操作維持拋出既有 `OperationCancelledError`。
- **階段決策紀錄**：`[P03:DR-01]` 所有新參數均帶向後相容預設值，不破壞任何既有呼叫端或契約快照。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 覆蓋 `R01` 內全部 `core` 與 `ast` P0/P1 及關鍵 P2 項
- [x] **邊界防護**：EC-01 ~ EC-04 覆蓋 SQLite 999 參數上限、繼承環、symlink 隔離與熱重載
- [x] **依賴純淨**：0 新增外部依賴，100% 符合 `dev check --strict` 與 Core 內部 DAG
- **靈魂拷問與防護解法**：若測試在同進程修改 `.modules/<mod>/` 檔案後不經 `reload` 立即呼叫 RPC，是否預期 `worker_pool` 偵測變更？動刀前須先核對 `core/tests/` 內針對 `worker_pool` 指紋測試之斷言，若測試確實以「直接覆寫磁碟檔驗自動偵測」為契約，則改採 `(mtime_ns, size)` 輕量 stat 緩存取代全量 SHA-256，兼顧 100% 測試相容與 `<0.2ms` 速度！

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `docs/` | N/A | 1.x 主線零觸碰紅線，2.0 活規格待總遷移統一轉正 |
| **微觀註解** | `core`/`ast` 異動源碼 Docstrings | Modify | 補齊倒排索引、快取不變量與分塊查詢說明 |

- **決策定稿**：**[P04:DR-01]** 動刀前逐檔核查 `worker_pool`、`database`、`watcher` 與 `ast` 既有測試契約，確保零破壞既有安全與語意測試。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `core` 效能修復（`CORE-P0-1..5`、`CORE-P1-1..2`、`CORE-P2-1/5`）並跑通 `dev check core --strict` 與 `dev test core`
- [x] **TASK-02**：實作 `ast` 連結器與解析／倉儲效能修復（`AST-P0-1..3`、`AST-P1-1..8`、關鍵 `AST-P2`）並跑通 `dev check ast --strict`
- [x] **TASK-03**：於 `ast/tests/test_l1_store_and_linker.py` 與 `core/tests/` 補齊大倉 C# 合成連結效能回歸測試與 >1,000 ID 分塊測試
- [x] **TASK-DOC**：更新關鍵異動函式 Docstrings 並收尾 `sub_08` `P06_test_plan.md`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
