# 延後審計清單 (Deferred Audit — Exit B)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

> **Exit B 分流紀律**：凡於 `code.perf-run` 多 Wave 閉環中發現之優化／修補候選，若觸及 Public API 簽名變更、外部破壞性契約、規格模糊需開發者拍板或超出不變性邊界，一律零改碼登記於本文件，留待 `code.perf-review` 統一裁決。

---

## 1. 待審計總覽表 (Deferred Audit Summary)

| 編號 | 類別 | 目標模組 / 符號 | 實測熱點 / 缺陷摘要 | 觸及不變性原因 | 預估效益 / 風險 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **DA-01** | API 擴展 | `core.SpaceClient` / `ast.QueryNodesInput` | 批次 `resolve_uris` RPC 與 `QueryNodesInput` 欄位投影（`include_detail` / `fields`） | 變更 Public SDK 方法／凍結 DTO 簽名 | 低風險；Exit A (`P2`/`P5`) 已涵蓋 85–90% 收益 |
| **DA-02** | Public 介面瘦身 | `core.packaging.env.pool.ImmutableVenvPool` | `compute_env_spec` 與 `resolve_group_specs` 為 1 行轉發靜態方法 | 列於 `core.packaging.env.__all__` 公開介面並為測試與 `contract_compiler.py` 呼叫 | 零效能收益；移除屬破壞性 API 變更 |
| **DA-03** | 跨模組 SDK 共享 | `core` ↔ `dev` PEP 503/440 pip 解析、`space` ↔ `contributes` URI 提取、`cli` ↔ `sdk` 欄位解包 | 跨模組／跨鎖定 DAG 邊界之重複小工具（模組內已於 Exit A 去重） | 跨模組共享須擴充 `core.surface.sdk.__all__`（57/44 鎖定）或跨越 `filesystem`↔`metadata` DAG 邊界 | 模組內去重後已消除主要維護風險 |
| **DA-04** | 啟動效能 (`W2-B1`) | `core/foundation/__init__.py` | 允許 `core.foundation` 使用 PEP 562 延遲載入 `proc`/`profiler`（消除每次 CLI 預載 `subprocess`/`tracemalloc`/`pickle`） | `test_core_architecture.py` 刻意將 `core/foundation/__init__.py` 排除於 `_ALLOWED_PEP562_FACADE_INITS` 之外 | 高收益（每次 CLI -55~65ms / -13–15%）；須開發者拍板放寬門面規則 |
| **DA-05** | 公開介面清理 (`W2-H-03`) | `core.surface.cli.detect_caller_mode` | `detect_caller_mode` 在全倉 0 呼叫者，但匯出於 `core.surface.cli.__all__` | 移除公開門面符號屬潛在外部相容性異動 | 零效能收益；低風險但屬公開符號移除 |
| **DA-06** | 跨子包微克隆 (`W2-H-10`) | `profiler.py`↔`wire.py`、`fs/atomic.py`↔`config/snapshot.py`、`env/pool.py`↔`provider_adapter.py` | 3 組 9–20 行跨子包小輔助函式重複（其中 `atomic.py` 與 `snapshot.py` 重試參數不同） | 跨子包共享須擴充 `core.foundation`/`fs`/`env` 之 `__all__`（其中 `foundation.__all__` 與 `docs/core/foundation.md` 對齊） | 低收益 vs 擴張公開門面表面積，建議維持現狀 |
| **DA-07** | 冷啟動效能 (`W3-P7`) | `core/packaging/{installer,env}/__init__.py`、`core/execution/daemon/__init__.py`、`core/surface/bootstrap/__init__.py` | `WorkspaceKernelFactory` 冷匯入即預載 `installer` (102ms)、`daemon` (66ms)、`packaging.env` (35ms) | 須修改 `test_core_architecture.py` `_ALLOWED_PEP562_FACADE_INITS` 白名單放行四處 PEP 562 門面 | 高收益（`02_status_cold` -170~220ms / -16–21%，`03_dev_check` -8–11%）；建議與 `DA-04` 併案評估 |
| **DA-08** | Public SDK 擴展 (`W3-P8`) | `yscb.ast.sdk.QueryNodesInput` (`names` 過濾欄) | `kdb docs check` Phase-1 查詢 197 檔回傳 866 個型別節點（619KB / 118ms），若加 `names` 過濾僅回 84 筆（61KB / 12ms，9.5× 快） | 變更凍結 Public SDK DTO `QueryNodesInput` 欄位簽名 | 高收益（`09_kdb_docs_check_warm` 再降 -100~110ms / -13–14%）；建議後續小版擴充 SDK 時採納 |
| **DA-09** | Public SDK 擴展 (`W3-P6 Part 1`) | `yscb.ast.sdk.SyncOutput`（回報已掃描空間集） | `kdb docs check` 觸發 `AST_CATCH_UP_SYNC_REF` 後無法得知 AST 已掃描哪些空間，仍須重掃文檔空間 (~15-20ms) | 若無 `SyncOutput` 明確回報已掃空間，跳過 `ctx.spaces.scan` 會漏掃 KDB 獨有空間 | 中低收益（-15~20ms）；建議與 `DA-08` 一併納入後續 AST SDK 擴容評估 |
| **DA-10** | 孤立內部模組清理 (`W5-H-02`) | `agents-workflow/agents_workflow/_byte_patch.py` | 68 行生產碼在全倉 0 生產呼叫者，僅由孤立單測 `test_foundation_and_markdown.py:41-61` 與 `docs/agents-workflow/compiler.md:13` 引用 | 移除須同步刪除既有單測（觸及本閉環測試斷言不變性紅線） | 零效能收益；建議後續常規維護移除並同步清理孤立單測與文檔 frontmatter |
| **DA-11** | Public SDK 擴展 (`W7-P-Obs`) | `core.surface.sdk.TaskContext` / `ast_engine/parsers/treesitter_driver.py` | 2-thread 平行化 `TreeSitterDriver.parse_file`（利用 `py-tree-sitter` C 層釋放 GIL 與既有 thread-local parser）實測 `2950.8 -> 2427.1ms`（`-523.7ms / -8.6%`） | `dev/ast_rules.py:928-975`（`FORBIDDEN_UNMANAGED_THREAD`）禁業務模組自建執行緒，須由 Core SDK 新增託管平行執行原語 | 中高效益（`04_ast_cold_index` 再降 ~8.6%）；建議未來 SDK 擴容評估 |
| **DA-12** | 跨子包微克隆 (`W17-H-01`/`W17-H-02`) | `config/matrix.py`↔`cli/entrypoint.py`、`bootstrap/lazy_sessions.py`↔`cli/fast_session.py` | `.modules/` 漂移掃描（~65L，manifest 讀寫具微差）與 `try_fast_hot_invoke` 守門（扣除共用 RPC 後實質重疊 ~25L，flight/config 分支語意不同） | `test_core_architecture.py:1621-1635` 強制跨子包共用須擴充 `core.metadata.config.__all__` / `core.surface.cli.__all__` 公開門面 | 零效能收益 vs 擴張公開門面表面積，建議維持現狀 |
| **DA-13** | 孤立私有轉發 (`W17-H-03`) | `dev/testing/worker.py:265-268` (`_case_matches_filter`) | 1 行私有薄轉發至 `match_filter_expr`，全倉生產碼 0 引用，僅由 `dev/tests/test_testing_kit.py:398,403,410` 單測直接引用 | 物理移除須同步修改既有單元測試斷言（觸及本閉環測試斷言不變性紅線，性質同 `DA-10`） | 零效能收益；建議後續常規維護移除並改測 `match_filter_expr` |

---

## 2. 詳細條目 (Detailed Entries)

### DA-01：批次 `SpaceClient.resolve_uris` 與 `QueryNodesInput` 欄位投影
- **目標模組 / 符號**：`yscb/source/core/core/execution/runtime/contracts.py::SpaceClient`、`yscb/source/ast/ast_engine/models.py::QueryNodesInput`
- **實測瓶頸證據**：Wave 1 基線中 `ast.grep` / `ast.catch_up_sync` 出現 N+1 `core.space.resolve_uri` IPC，且 `kdb docs check` 呼叫 `ast.query_nodes` 分配 +12.76 MB。
- **為何觸及不變性（Exit B 依據）**：擴充 `SpaceClient` 公開方法或變更凍結 DTO `QueryNodesInput` 欄位屬 Public SDK 契約異動。
- **建議後續處置**：Wave 1 已由 Exit A（`P2` 本地 `ctx.resolve_uri` + `P5` 兩階段 `kinds` 過濾）吃下主要收益；若未來有第三方 Tier 1 模組重度需要再另立 `code.full`。

### DA-02：`ImmutableVenvPool.compute_env_spec` / `resolve_group_specs` 薄轉發
- **目標模組 / 符號**：`yscb/source/core/core/packaging/env/pool.py:495-503`
- **實測瓶頸證據**：兩靜態方法直接轉發至 `env_compute_spec_from_deps` / `env_resolve_manifest_specs`。
- **為何觸及不變性（Exit B 依據）**：屬 `core.packaging.env.__all__` 公開類別方法並被多處測試直接呼叫，刪除會破壞相容性。
- **建議後續處置**：維持現狀（公開門面便利方法）。

### DA-03：跨模組與跨 DAG 邊界小工具重複
- **目標模組 / 符號**：`dev` ↔ `core` PEP 503/440 解析、`space/rules.py:964` ↔ `contributes/aggregator.py:1014`、`cli/index.py:198` ↔ `sdk/declarative.py:517`
- **實測瓶頸證據**：同模組內部副本已於 Exit A（`H-03`/`H-07`）收斂，僅餘跨模組或受 `sdk.__all__`（57/44）與 `test_core_architecture.py` DAG 鎖定之跨層副本。
- **為何觸及不變性（Exit B 依據）**：強行抽離須更動公開 SDK 符號數或調整核心子包 DAG 依賴拓撲。
- **建議後續處置**：維持模組與 DAG 邊界純淨，或於未來大版本 SDK 擴容時再統一匯出。

### DA-04：`core/foundation/__init__.py` 啟用 PEP 562 惰性匯入 (`W2-B1`)
- **目標模組 / 符號**：`yscb/source/core/core/foundation/__init__.py`
- **實測瓶頸證據**：Wave 2 `-X importtime` 實測顯示每次 CLI 呼叫（`01`/`05`–`10`）有 55–65ms 耗於 `core.foundation.proc`（30.5ms：`subprocess`/`uuid`/`platform`）與 `core.foundation.profiler`（23.6ms：`tracemalloc`/`pickle`）之預先匯入。
- **為何觸及不變性（Exit B 依據）**：`test_core_architecture.py` `_ALLOWED_PEP562_FACADE_INITS` 與 `foundation/__init__.py` 文件契約明確禁止於 `core.foundation` 啟用 `__getattr__`。
- **建議後續處置**：強烈推薦開發者於結案審批後另立小型計畫放行 `core.foundation` PEP 562，可讓全生態每次 CLI 再降 13–15%。

### DA-05：零引用公開門面函式 `core.surface.cli.detect_caller_mode` (`W2-H-03`)
- **目標模組 / 符號**：`yscb/source/core/core/surface/cli/caller_mode.py:319-332`、`core/surface/cli/__init__.py`
- **實測瓶頸證據**：全倉（含測試）零呼叫者，均改用 `detect_caller_environment`。
- **為何觸及不變性（Exit B 依據）**：列於 `core.surface.cli.__all__` 公開門面清單。
- **建議後續處置**：可於下個次版本棄用或保留作為便利函式。

### DA-06：跨子包微克隆（9–20 行小輔助） (`W2-H-10`)
- **目標模組 / 符號**：`foundation/profiler.py:621`↔`runtime/wire.py:39`、`fs/atomic.py:407`↔`config/snapshot.py:118`、`env/pool.py:807`↔`bootstrap/provider_adapter.py:134`
- **實測瓶頸證據**：每組僅 9–20 行（`atomic.py` 6×10ms 與 `snapshot.py` 8×15ms 參數本就不同）。
- **為何觸及不變性（Exit B 依據）**：`_verify_cross_package_public_exports` 要求跨子包引用必須擴充目標子包 `__all__`（含受文檔鎖定之 `core.foundation.__all__`）。
- **建議後續處置**：收益遠小於公開門面膨脹成本，建議維持現狀。

### DA-07：冷啟動子包 PEP 562 惰性匯入 (`W3-P7`)
- **目標模組 / 符號**：`core/packaging/installer/__init__.py`、`core/packaging/env/__init__.py`、`core/execution/daemon/__init__.py`、`core/surface/bootstrap/{__init__,factory}.py`
- **實測瓶頸證據**：Wave 3 `-X importtime` 實測 `from core.surface.bootstrap import WorkspaceKernelFactory` 耗 525.4ms，其中 `installer`（102.5ms）、`daemon.service`（66ms）與 `packaging.env`（34.8ms）於所有 `--cold` 唯讀指令皆未被使用。
- **為何觸及不變性（Exit B 依據）**：須修改 `test_core_architecture.py` `_ALLOWED_PEP562_FACADE_INITS` 白名單。
- **建議後續處置**：強烈推薦與 `DA-04` 合併立項，預期讓 `--cold` 全家桶再降 220–280ms。

### DA-08：`ast.sdk.QueryNodesInput.names` 精確名稱集合下推 (`W3-P8`)
- **目標模組 / 符號**：`yscb/source/ast/sdk.py::QueryNodesInput`、`yscb/source/ast/ast_engine/engine.py`、`yscb/source/knowledge-db/knowledge_db/governance/checker.py`
- **實測瓶頸證據**：Wave 3 實測 `09_kdb_docs_check_warm` Phase-1 傳送 866 個型別節點（619KB JSON / 118.4ms），若以已知 233 個反引號前綴下推 SQL `s.name IN (...)` 僅回 84 筆（61KB / 12.4ms，9.5× 加速）。
- **為何觸及不變性（Exit B 依據）**：修改凍結 Public SDK DTO `QueryNodesInput`。
- **建議後續處置**：推薦於下一輪 AST 2.1 SDK 擴容時新增選配 `names: tuple[str, ...] = ()`（向後相容）。

### DA-09：`ast.sdk.SyncOutput` 回報已掃描空間以消除 KDB 重掃 (`W3-P6 Part 1`)
- **目標模組 / 符號**：`yscb/source/ast/sdk.py::SyncOutput`、`yscb/source/knowledge-db/knowledge_db/sync/coordinator.py`
- **實測瓶頸證據**：`docs_check` 呼叫 `AST_CATCH_UP_SYNC_REF` 後再掃描文檔空間多耗 ~15–20ms；因 `SyncOutput` 未揭露已掃空間清單，盲目跳過將導致 KDB 獨有空間漏掃。
- **為何觸及不變性（Exit B 依據）**：擴充 `SyncOutput` 公開 DTO 欄位。
- **建議後續處置**：與 `DA-08` 一併納入後續 AST SDK 擴容評估。

### DA-10：無生產呼叫者之內部模組 `agents_workflow/_byte_patch.py` (`W5-H-02`)
- **目標模組 / 符號**：`yscb/source/agents-workflow/agents_workflow/_byte_patch.py:1-68`
- **實測瓶頸證據**：全倉生產碼 0 匯入／0 呼叫，僅 `tests/test_foundation_and_markdown.py:21,41-61` 孤立單測與 `docs/agents-workflow/compiler.md:13` 引用。
- **為何觸及不變性（Exit B 依據）**：物理刪除須同步移除既有單元測試與文檔引用，觸犯閉環測試斷言不變性。
- **建議後續處置**：結案後於常規維護移除檔案、孤立單測與文檔 `source_paths` 條目。

### DA-11：AST 2-Thread 平行解析需 Core 託管執行緒池原語 (`W7-P-Obs`)
- **目標模組 / 符號**：`yscb/source/ast/ast_engine/parsers/treesitter_driver.py`、`yscb/source/core/core/surface/sdk/`
- **實測瓶頸證據**：Wave 7 盲審實測 2-thread 平行化 `TreeSitterDriver.parse_file`（`py-tree-sitter` C 層釋放 GIL + 既有 thread-local `GrammarRegistry.get_parser`）可使解析耗時 `2950.8 -> 2427.1ms`（`-523.7ms / -8.6%` on `04_ast_cold_index`）。
- **為何觸及不變性（Exit B 依據）**：`dev/ast_rules.py:928-975`（`FORBIDDEN_UNMANAGED_THREAD`）明禁業務模組匯入 `concurrent.futures`/`threading.Thread`，須於 Core Public SDK 新增受控並發執行原語。
- **建議後續處置**：若後續需進一步壓縮大型倉庫冷索引耗時，於 Core SDK 設計受控 worker map 原語時一併納入評估。

### DA-12：Core 跨子包門面邊界重複輔助 (`W17-H-01` / `W17-H-02`)
- **目標模組 / 符號**：`core/metadata/config/matrix.py:2291-2394`↔`core/surface/cli/entrypoint.py:1158-1220`；`core/surface/bootstrap/lazy_sessions.py:1082-1172`↔`core/surface/cli/fast_session.py:489-559`
- **實測瓶頸證據**：兩組皆為跨子包內部輔助（第一組讀 manifest 嚴格度有微差；第二組 `external_flight_owner`/`FlightLogRouter` 與組態來源有差異，實質重疊約 25 行）。
- **為何觸及不變性（Exit B 依據）**：`test_core_architecture.py:1621-1635` 強制跨子包符號匯入必須擴充目標子包公開 `__all__`。
- **建議後續處置**：比照 `DA-06` 建議維持現狀，或於日後整併內部共用門面時再一併處理。

### DA-13：零生產引用私有薄轉發 `dev/testing/worker.py::_case_matches_filter` (`W17-H-03`)
- **目標模組 / 符號**：`yscb/source/dev/dev/testing/worker.py:265-268`
- **實測瓶頸證據**：全倉生產碼 0 引用，僅 `yscb/source/dev/tests/test_testing_kit.py:398,403,410` 直接匯入斷言。
- **為何觸及不變性（Exit B 依據）**：物理刪除須修改既有單測斷言，違反本閉環測試斷言不變性紅線（同 `DA-10`）。
- **建議後續處置**：結案後於常規維護移除並將測試改指 `match_filter_expr`。
