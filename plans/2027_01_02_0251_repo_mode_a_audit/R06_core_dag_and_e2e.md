# 專題調研與分析報告：Core 六域單向 DAG 拓撲、雙層 SDK 門面與 E2E／RC 測試全量審計（R06）

> **調研主題**：Core 跨域單向 DAG 拓撲、雙層 SDK 門面衛生與全量 E2E／RC 測試套件審計（Shard R06，`Mode A`）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；全程嚴守 100% 唯讀審計與零猜測雙重驗證紀律。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  本報告負責全倉 `Mode A`（允許破壞性清理、門面收斂與呼叫端同步更新）唯讀程式碼與測試雙軌審計之 **Shard R06**。聚焦兩大系統級橫切面：
  1. **Macro Core 跨域架構審計（`/code-audit` `D1`–`D5` × `S1`–`S6`）**：針對 `yscb/source/core/core/` 六大領域（`surface -> execution -> packaging -> metadata -> filesystem -> foundation`，共 123 個正式 `.py` 檔、1,933 個匯入節點）驗證單向無環有向圖（DAG）隔離紅線、延遲匯入與動態匯入邊界、跨域重複公用程式（`S3`），以及 `core.surface.sdk`（63 符號）與 `core.surface.sdk.advanced`（46 符號）雙層公開門面之正交性、零下游引用符號去留與內部啟動器掛鉤外洩風險。
  2. **Core E2E 與 RC 測試套件深度審計（`/test-audit` `T-01`–`T-06`）**：100% 覆蓋指定之 **11 個 Core E2E／RC 測試與測試夾具檔案**（程式碼約 14,302 LOC，實體總行數 15,564L），全面診斷夾具重疊、孤兒進程清理乘法開銷、空洞／條件式斷言（`T-01`）、`_a/_b/_c` 與 `rc_e2e_a/b` 碎片化及子進程／壓縮包重複建置（`T-02`）、死旗標與追蹤編號殘留（`T-03`）、逆向耦合（`T-04`）、資源／Daemon 洩漏風險（`T-05`）及 CLI 負向安全／授權／損毀工作區覆蓋缺口（`T-06`），並產出完整 **1:1 檔案級與方法級整併映射表**。
- **調研範疇與約束條件**：
  - **生命週期模式**：鎖定 `[Mode A]`（允許移除相容轉發殼層、重組內部私有橋接門面、刪除碎片測試檔並同步更新全倉呼叫端）。
  - **嚴格分片邊界**：不重複審計 R01–R05 已負責之各單一子域微觀內部實作，亦不觸碰 `test_surface_cli_e2e_launcher.py` 或單元測試檔內部細節（僅於 1:1 整併映射時將其列為目標接收端）；全程零修改任何正式碼、測試碼或帳本。
  - **強制雙重驗證門檻**：凡涉及 `[D2]` 零下游引用 SDK 匯出移除或跨域死輔助函式收斂，均已透過 `python yscb.py ast refs` 與 `python yscb.py ast grep` 跨越全倉（685 個受管檔案，含正式碼、測試與文件）完成靜態圖與字面雙重查證。
  - **嚴重度準則**：
    - `[P0]`：單一門面混雜正交變更軸導致內核全域單例篡改入口外洩、跨域核心協定（如 Tier 1 `.venv` 雜湊與驗證）雙份平行實作具靜默分裂風險、或資源／行程句柄洩漏。
    - `[P1]`：1 行無狀態轉發殼層（`S2`）、跨域重複常數與型別代換骨架（`S3`）、公開門面頂層急切匯入級聯、以及雙重驗證零下游引用之冗餘重匯出符號。
    - `[P2]`：模組頂層字串註解硬編碼符號數與 `__all__` 實況漂移等局部衛生問題。
  - **指定 100% 覆蓋之 11 個 E2E／RC 測試與夾具檔案清單**：
    1. `yscb/source/core/tests/_e2e_fixture.py`（59 LOC / 73L）
    2. `yscb/source/core/tests/_e2e_harness.py`（1,704 LOC / 1,893L）
    3. `yscb/source/core/tests/_cli_e2e_helpers.py`（480 LOC / 537L）
    4. `yscb/source/core/tests/test_surface_cli_e2e_bootstrap.py`（2,711 LOC / 2,863L）
    5. `yscb/source/core/tests/test_surface_cli_e2e_core_a.py`（1,887 LOC / 2,083L）
    6. `yscb/source/core/tests/test_surface_cli_e2e_core_b.py`（1,417 LOC / 1,548L）
    7. `yscb/source/core/tests/test_surface_cli_e2e_core_c.py`（758 LOC / 816L）
    8. `yscb/source/core/tests/test_surface_cli_e2e_lifecycle.py`（2,543 LOC / 2,718L）
    9. `yscb/source/core/tests/test_surface_cli_e2e_obs.py`（1,352 LOC / 1,453L）
    10. `yscb/source/core/tests/test_rc_e2e_a.py`（477 LOC / 545L）
    11. `yscb/source/core/tests/test_rc_e2e_b.py`（914 LOC / 1,035L）

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 六域單向 DAG 拓撲與跨模組邊界實證驗證

針對 `yscb/source/core/core/` 全部 123 個 `.py` 檔案進行全量 AST 匯入圖掃描（涵蓋模組頂層匯入、`if TYPE_CHECKING:` 區塊、函式內延遲匯入，以及 `import_module` / `builtins.__import__` 動態呼叫），共提取 **1,933 個匯入節點**、**408 條跨域匯入邊**：

| 來源域（Source Layer） | 允許依賴下層 | 實測跨域匯入邊數分佈 | 禁止依賴紅線驗證結果 |
| :--- | :--- | :--- | :--- |
| **`surface`（Layer 5）** | `execution`、`packaging`、`metadata`、`filesystem`、`foundation` | `execution: 46`、`filesystem: 38`、`foundation: 33`、`metadata: 32`、`packaging: 12` | **0 違規**（位於頂層門面與啟動組裝層） |
| **`execution`（Layer 4）** | `packaging`、`metadata`、`filesystem`、`foundation` | `foundation: 107`、`filesystem: 18`、`metadata: 5`、`packaging: 0` | **0 違規**（且子域紅線 `execution.runtime -> execution.daemon` 實測為 **0 條邊**，嚴格透過 `DaemonSpawner` Port 注入） |
| **`packaging`（Layer 3）** | `metadata`、`filesystem`、`foundation` | `foundation: 37`、`filesystem: 13`、`metadata: 6` | **0 違規**（完全不感知 `Task`、`Daemon` 或 `surface`） |
| **`metadata`（Layer 2）** | 僅 `foundation` 與 `filesystem.fs` | `foundation: 39`、`filesystem.fs: 9` | **0 違規**（對 `filesystem.{vfs,storage,space}` 與上層域均為 **0 條邊**，確保離線無 `project_root` 可用） |
| **`filesystem`（Layer 1）** | `foundation` | `foundation: 46` | **0 違規**（無任何向上匯入） |
| **`foundation`（Layer 0）** | 僅 Python 3.11+ 標準庫 | 上層域：`0`；第三方套件：`0` | **0 違規**（100% 純標準庫） |

- **延遲匯入與動態匯入盤點及反向反詰（Falsification）**：
  - 全域 116 處非頂層 `import` 中，109 處位於各子套件 `__init__.py` 之 `if TYPE_CHECKING:` 靜態型別守衛區塊（搭配 PEP 562 `_LAZY_EXPORTS`），6 處為跨平台條件式標準庫載入（`ctypes`、`wintypes`、`msvcrt`、`termios`）。
  - **唯一跨域函式內延遲匯入反詰通過（非缺陷）**：`yscb/source/core/core/surface/cli/notices.py:103` 於 `maybe_emit_update_notice` 內延遲執行 `from core.packaging.installer import ProviderClient, UpdateChecker`。經查證：該邊方向為 `surface -> packaging`（嚴格向下，非打破循環依賴之權宜補丁），且位於 `L80-99` 之 12 小時 `update_check.json` 快取節流閥之後，旨在避免每次熱 CLI 呼叫尾端載入整個 `packaging.installer` 子樹，屬於受測試預算保護之合法冷熱路徑隔離，**予以保留不列 `D2` 違規**。
  - **動態匯入查驗**：全數 20 處 `import_module` / `builtins.__import__` 僅分布於 13 個 PEP 562 `__init__.py` 門面及 `execution/runtime/module_loader.py` 之 `_ScopedModuleFinder` 模組沙盒載入器（另 `packaging/env/probe.py:83` 僅為字串名稱驗證函式），零暗門繞道。
- **下游第一方模組對 `core` 匯入邊界抽驗（跨分片聯動觀察）**：
  - 掃描其餘 8 個第一方模組共 **294 處** `core.*` 匯入：**正式程式碼 100%（0 繞道）** 僅匯入 `core.surface.sdk` 或 `core.surface.sdk.advanced`。
  - 惟下游 `tests/` 存在 **4 個測試檔（共 6 處匯入）** 直接穿透 `core` 私有子套件：`yscb/source/dev/tests/test_builder.py:9-10`（`core.metadata.contributes`、`core.surface.bootstrap`）、`yscb/source/dev/tests/test_release.py:13-14`（`core.foundation` 之 `ModuleId`/`SemVer4`——實已匯出於 `sdk.advanced`，以及 `core.packaging.installer.models`）、`yscb/source/gcp-support/tests/_test_helpers.py:10` 與 `yscb/source/gdrive-workspace/tests/_fake_drive.py:25`（直接匯入 `core.filesystem.vfs` 組裝測試 `VfsHub`）。此項作為跨分片聯動資訊供下游模組測試分片收斂參考。

---

### 2.2 Macro Core 跨域架構診斷清單（`D1`–`D5` × `S1`–`S6`）

| 編號 | 檔案與行號座標 | 維度 | 嚴重度 | 核心異味與根因診斷 | 處方法則 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| `[C-01]` | `yscb/source/core/core/surface/sdk/advanced/__init__.py:43-50,77-79,96-98`<br>`yscb/source/core/core/surface/sdk/client_support.py:69-132`<br>`yscb/source/core/core/surface/sdk/declarative.py:960-966` | `[D1]`<br>`[D2]`<br>`[D5]` | `[P0]` | **公開進階 SDK 門面混雜內部 IoC 啟動接線軸並外洩全域單例篡改入口**：為滿足 `test_core_architecture.py:1289-1358` 之「子套件間禁止繞過 `__all__` 直連私有檔案」規則，`surface.bootstrap` 與 `surface.sdk` 之間的 6 個純內核啟動橋接符號（`register_sdk_core_session_factory`、`register_sdk_child_dispatcher_factory`、`SdkCoreSessionHandle`、`SdkCoreSessionFactory`、`SdkChildDispatcherFactory`、`lookup_compiled_module_contracts`）被塞入下游模組可合法匯入（受 `yscb/source/dev/dev/ast_rules.py:486` 放行）之 `core.surface.sdk.advanced.__all__`。導致任何 Tier 0 業務模組皆可呼叫 `register_sdk_*_factory` 覆寫行程全域 `_SdkBootstrapRegistry` 單例工廠。全倉雙重驗證確認下游模組引用數為 **0**（其中 `SdkCoreSessionFactory` 連 `core` 內部亦無外部呼叫者）。 | `[S6]` |
| `[C-02]` | `yscb/source/core/core/surface/sdk/client_discovery.py:63,296-455`<br>對照 `yscb/source/core/core/packaging/env/spec.py:51,255-332,391-477`<br>及 `yscb/source/core/core/surface/bootstrap/provider_adapter.py:158-167` | `[D1]`<br>`[D3]`<br>`[D5]` | `[P0]` | **跨域雙份平行實作 Tier 1 `.venv` 雜湊身分、`pyvenv.cfg` 與 `.yscb_env_meta.json` 驗證協定**：`surface`（Layer 5）位於 `packaging`（Layer 3）正上方，本可直接匯入純唯讀零 `venv` 載入開銷之 `core.packaging.env`（`env_compute_spec_from_deps`、`env_probe_ready_python`），卻於 `client_discovery.py` 重新手寫約 160 行完全同構邏輯（含逐字複製之 `_ENV_GROUP_NAME_RE`、逐行一致之 `_pyvenv_cfg_enforces_isolated` vs `_pyvenv_cfg_disables_system_site`、重複 SHA-256 `hash_payload` 計算之 `_ExpectedEnvIdentity`/`_resolve_tier1_venv_pythons`，以及與 `provider_adapter.py:158-167` 100% 逐行相同之 `_build_unready_tier1_sentinel`）。一旦 `packaging.env` 演進雜湊或元資料欄位，`YscbClient` 將靜默失聯所有 Tier 1 虛擬環境。 | `[S3]` |
| `[C-03]` | `yscb/source/core/core/surface/sdk/advanced/__init__.py:6-50`<br>`yscb/source/core/tests/test_core_architecture.py:1295-1311` | `[D2]` | `[P1]` | **`core.surface.sdk.advanced` 缺乏 PEP 562 按需匯入，引發跨域頂層急切載入級聯**：主門面 `sdk/__init__.py` 與其餘 12 個子套件門面均採 PEP 562 `_LAZY_EXPORTS`，唯獨 `sdk/advanced/__init__.py` 於頂層急切匯入橫跨 5 大領域之 9 個模組（含 `YscbClient`、`client_discovery`、`client_support`、`declarative`、`filesystem.{space,storage,vfs}`、`execution.runtime`）。全倉逾 60 個下游模組檔案僅為取得 `JsonValue` 或 `TaskId` 型別即匯入 `sdk.advanced`，被迫連帶載入完整客戶端與儲存子樹，且 `test_core_architecture.py:1295` 亦漏將 `sdk_adv_pkg` 納入 `_LAZY_EXPORTS` 一致性守衛。 | `[S6]` |
| `[C-04]` | `yscb/source/core/core/surface/sdk/advanced/__init__.py:7-12,55,67-68,75-76,90` | `[D2]` | `[P1]` | **`sdk.advanced` 重複匯出 6 個零下游引用之裸 `*_EVENT_ID` 常數**：`CONFIG_CHANGED_EVENT_ID`、`MODULE_INSTALLED_EVENT_ID`、`MODULE_REMOVING_EVENT_ID`、`SPACE_REGISTRY_CHANGED_EVENT_ID`、`SPACE_UPDATED_EVENT_ID`、`WORKSPACE_RELOADED_EVENT_ID` 於下游 8 個模組（含正式碼與測試）引用數均為 **0**，且未列於 `yscb/source/core/README.md:116-120` 公開契約；主門面 `core.surface.sdk` 已匯出強型別 `*_EVENT`（其 `.event_id` 即為對應 `EventId`），雙軌並存純屬冗餘。 | `[S2]`<br>`[S6]` |
| `[C-05]` | `yscb/source/core/core/surface/sdk/client_discovery.py:66-68,172-284,664-673` | `[D1]`<br>`[D2]`<br>`[D3]` | `[P1]` | **1 行符號連結轉發殼層與同域重複之 `tasks.index.json`／依賴解析器**：(1) `is_symlink_or_reparse_path`（`L66-68`）為 100% 1 行無狀態轉發殼層（直轉 `core.foundation.is_path_symlink_or_reparse`）；(2) `_parse_single_indexed_route_spec` 與 `parse_indexed_route_specs`（`L172-284`，共 113 行）在同屬 `surface` 域內平行重寫 `core/surface/cli/index.py` 之 `ModuleTasksIndex.from_json_dict(...).to_route_specs()`；(3) `_scan_disk_descriptors`（`L664-673`）內聯重寫 `provider_adapter.py:91-101` 之 `resolve_manifest_direct_dependencies`。 | `[S2]`<br>`[S3]` |
| `[C-06]` | `yscb/source/core/core/execution/runtime/services.py:98,1001-1005`<br>`yscb/source/core/core/surface/bootstrap/provider_adapter.py:76,79-88`<br>`yscb/source/core/core/surface/sdk/client_support.py:64,297-301`<br>`yscb/source/core/core/filesystem/vfs/scoped.py:138-145`<br>`yscb/source/core/core/metadata/contributes/workspace_builtins.py:66-73`<br>`yscb/source/core/core/execution/daemon/contracts.py:272-275`<br>`yscb/source/core/core/execution/runtime/dispatcher.py:110-113`<br>`yscb/source/core/core/surface/cli/render.py:240-243` | `[D3]`<br>`[D5]` | `[P1]` | **跨域三處／雙處複製之安全策略常數與 UTC 時戳輔助函式**：(1) `_NON_READONLY_SPACE_GRANT_SCHEMES`（`{"storage", "config"}`）與過濾迴圈在 `execution.runtime.services`、`surface.bootstrap.provider_adapter`、`surface.sdk.client_support` 重複三份；(2) `_HOST_CONTROL_FILENAMES`（`{"yscb.config.json", "yscb.config.local.json", "yscb.py", ".gitignore"}`）在 `filesystem.vfs.scoped` 與 `metadata.contributes.workspace_builtins` 重複兩份；(3) `now_utc_and_epoch_ms` 在 `execution.daemon`、`execution.runtime`、`surface.cli` 重複三份（且僅 `render.py:243` 具 `max(0, ...)` 非負保護）。 | `[S3]` |
| `[C-07]` | `yscb/source/core/core/foundation/codec.py:483-493`<br>`yscb/source/core/core/surface/cli/index_compiler.py:206-228`<br>`yscb/source/core/core/surface/sdk/declarative.py:1057-1077` | `[D3]` | `[P1]` | **泛型 `TypeVar` 遞迴代換邏輯於 `foundation` 與 `surface` 三處分叉**：`index_compiler._substitute_typevars` 與 `declarative._subst_generic_typevars` 皆需保留 `Annotated` 元資料卻各自維護一套遞迴代換，且邊界不一致（`index_compiler.py:226` 要求 `isinstance(origin, type)`，`declarative.py:1077` 直接 `origin[new_args]`，兩者皆未如 `codec.py:488-493` 處理空 `tuple[()]` 與特殊泛型重建）。 | `[S3]` |
| `[C-08]` | `yscb/source/core/core/surface/sdk/__init__.py:1`<br>`yscb/source/core/README.md:116` | `[D5]` | `[P2]` | **SDK 門面模組頂層註解與文件之硬編碼符號數漂移**：`sdk/__init__.py:1` 標註「主SDK 60符號門面」（實為 **63** 符號）；`README.md:116` 標註 `core.surface.sdk.advanced (45 symbols)`（實為 **46** 符號）。 | `[S5]` |

### 2.3 雙層 SDK 門面衛生、全量雙重驗證與無損收斂處方

1. **雙層門面互斥與下游實際使用率全盤點**：
   - `core.surface.sdk.__all__`（63 符號）與 `core.surface.sdk.advanced.__all__`（46 符號）交集為空（`0` 重疊）。
   - 跨全倉 8 個下游第一方模組掃描結果：
     - **主門面 `core.surface.sdk`（63 符號）**：54 個符號已由下游正式碼直接引用；其餘 **9 個零下游正式碼引用符號**（`BlobVault`、`CompiledDag`、`ConfigSetOutput`、`MODULE_INSTALLED_EVENT`、`MigrationRequest`、`SPACE_REGISTRY_CHANGED_EVENT`、`SpacePath`、`TaskCancelledException`、`on_migrate`）經反向反詰查核：**全數屬於 `README.md:111-115` 明文承諾之核心模組開發公開契約**（例如 `ConfigSetOutput` 為已廣泛使用之 `CORE_CONFIG_SET_REF: TaskRef[ConfigSetInput, ConfigSetOutput]` 強型別回傳 DTO，`BlobVault` 與 `@on_migrate`/`MigrationRequest` 為標準儲存／遷移 DSL），**100% 予以保留，嚴禁誤刪**。
     - **進階門面 `core.surface.sdk.advanced`（46 符號）**：18 個符號已由下游正式碼引用（如 `JsonValue`、`JsonObject`、`TaskId`、`ModuleId`、`SemVer4`、`VersionConstraint`、`AggregatedContributes`、`VfsStat`、`SnapshotReader`、`WriteTransaction`、`YscbClient`、`InMemoryModule`、`ErrorDetail`、`EventId`、`LocaleCatalog`、`Profiler`、`NullProfiler`、`is_stat_symlink_or_reparse`），另 `ProvenanceGraph`（`gcp-support/tests`）與 `SnapshotGen`（`knowledge-db/tests`）由下游測試引用。其餘 **26 個零下游（正式＋測試）引用符號**嚴格區分為三類處置：
       1. **必須逐出之內部啟動／元類別私有橋接符號（6 個，`[C-01]` `[P0]`）**：`register_sdk_core_session_factory`、`register_sdk_child_dispatcher_factory`、`SdkCoreSessionHandle`、`SdkCoreSessionFactory`、`SdkChildDispatcherFactory`、`lookup_compiled_module_contracts`。處方：於 `core/surface/` 下新增僅供 `core` 內部子套件互連之私有橋接門面（如 `core.surface.sdk_bridge`，登錄於 `test_core_architecture.py` 內部 `facade_pairs`，但**不列入** `dev/ast_rules.py` 下游允許清單），或將 IoC 工廠柄下沉至 `core.execution.runtime`，徹底封堵下游模組篡改全域啟動工廠之破口。
       2. **建議於 `[Mode A]` 收斂移除之冗餘常數（6 個，`[C-04]` `[P1]`）**：6 個 `*_EVENT_ID` 常數（完全被主門面 `*_EVENT.event_id` 涵蓋）。
       3. **合法外部嵌入宿主／進階診斷契約（14 個，反詰保留）**：`ClientRoutingPolicy`、`ConsumerCursor`、`ExecutionPriority`、`HashPolicy`、`LogLevel`、`ProfilerNodeSnapshot`、`ProfilerSession`、`StorageOpenOptions`、`StructuredLogger`、`TaskMetadata`、`VfsCapabilities`、`YscbModule`、`format_output`、`render_profiler_tree`。上述符號明載於 `yscb/source/core/README.md:116-120` 供外部 Python 嵌入宿主與記憶體測試夾具使用，雖倉內業務模組暫無呼叫，仍屬公開嵌入層面契約（註：其中 `yscb/source/core/core/surface/bootstrap/contract_compiler.py:73` 應改自 `core.execution.runtime` 直接匯入 `format_output`，消除 `bootstrap -> sdk.advanced` 之反向依賴語意；且 `tests/test_surface_cli_e2e_{core_a,core_b,core_c,launcher,lifecycle,obs}.py:125-126` 頂層複製貼上卻零使用之 `format_output` 死匯入應一併清除）。

2. **強制雙重驗證表（`python yscb.py ast refs` ＋ `python yscb.py ast grep`）與同步更新呼叫端清單（Callers to Update in Sync）**：

| 目標符號／重複輔助函式 | 定義座標 | `ast refs` 靜態引用數 | `ast grep` 全倉命中檔數 | 下游模組引用 | 處置動作與必須同步更新之精確呼叫端（`file:line`） |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `register_sdk_core_session_factory` | `yscb/source/core/core/surface/sdk/client_support.py:125` | 2 檔 | 4 檔 | **0** | **自 `sdk.advanced` 逐出至內部橋接**（`[C-01]`）：同步更新 `yscb/source/core/core/surface/bootstrap/__init__.py:19,246`、`yscb/source/core/core/surface/sdk/advanced/__init__.py:49,98`、`yscb/source/core/tests/test_surface_sdk.py:745`。 |
| `register_sdk_child_dispatcher_factory` | `yscb/source/core/core/surface/sdk/client_support.py:130` | 2 檔 | 4 檔 | **0** | **自 `sdk.advanced` 逐出至內部橋接**（`[C-01]`）：同步更新 `yscb/source/core/core/surface/bootstrap/__init__.py:18,247`、`yscb/source/core/core/surface/sdk/advanced/__init__.py:48,97`、`yscb/source/core/tests/test_surface_sdk.py:744`。 |
| `SdkCoreSessionHandle` | `yscb/source/core/core/surface/sdk/client_support.py:69` | 4 檔 | 7 檔 | **0** | **自 `sdk.advanced` 逐出至內部橋接**（`[C-01]`）：同步更新 `yscb/source/core/core/surface/bootstrap/__init__.py:227-228`、`yscb/source/core/core/surface/bootstrap/factory.py:81,1538-1539,1546`、`yscb/source/core/core/surface/sdk/advanced/__init__.py:47,79`、`yscb/source/core/tests/test_surface_sdk.py:726`、`docs/core/reference.md:212`（`client.py:60` 已為同套件直連）。 |
| `SdkCoreSessionFactory` | `yscb/source/core/core/surface/sdk/client_support.py:79` | 1 檔 | 4 檔 | **0** | **自 `sdk.advanced` 移除（僅留 `client_support.py` 內部型別別名）**（`[C-01]`）：同步更新 `yscb/source/core/core/surface/sdk/advanced/__init__.py:46,78`、`yscb/source/core/tests/test_surface_sdk.py:725`。 |
| `SdkChildDispatcherFactory` | `yscb/source/core/core/surface/sdk/client_support.py:83` | 1 檔 | 4 檔 | **0** | **自 `sdk.advanced` 逐出至內部橋接**（`[C-01]`）：同步更新 `yscb/source/core/core/surface/bootstrap/__init__.py:248`、`yscb/source/core/core/surface/sdk/advanced/__init__.py:45,77`、`yscb/source/core/tests/test_surface_sdk.py:724`。 |
| `lookup_compiled_module_contracts` | `yscb/source/core/core/surface/sdk/declarative.py:960` | 7 檔 | 10 檔（不含 `plans/`） | **0** | **自 `sdk.advanced` 逐出至內部橋接**（`[C-01]`）：同步更新 `yscb/source/core/core/surface/bootstrap/contract_compiler.py:73,87,102,135,140,1346`（注意 `L87` 與 `L135` 內嵌於子進程編譯字串 `_TIER1_COMPILE_INDEX_SNIPPET` 與 `_CORE_COMPILE_CONTRACTS_SNIPPET`！）、`yscb/source/core/core/surface/bootstrap/factory.py:82,312`、`yscb/source/core/core/surface/bootstrap/lazy_sessions.py:92,590`、`yscb/source/core/core/surface/bootstrap/provider_adapter.py:71,581`、`yscb/source/core/core/surface/sdk/advanced/__init__.py:51,96`、`yscb/source/core/tests/test_surface_bootstrap.py:904`（字串模擬樁）、`yscb/source/core/tests/test_surface_sdk.py:743`、`docs/core/reference.md:212`。 |
| 6 個 `*_EVENT_ID` 常數（`CONFIG_CHANGED_EVENT_ID` 等） | `yscb/source/core/core/execution/runtime/contracts.py:105-110` | 各 4–6 檔 | 各 5–7 檔 | **0** | **自 `sdk.advanced` 移除重匯出（保留於 `core.execution.runtime`）**（`[C-04]`）：同步更新 `yscb/source/core/core/surface/sdk/advanced/__init__.py:7-12,55,67-68,75-76,90`、`yscb/source/core/tests/test_surface_sdk.py:122-127,702,714-715,722-723,737,2181-2196`、`docs/core/reference.md:212`。 |
| `is_symlink_or_reparse_path` | `yscb/source/core/core/surface/sdk/client_discovery.py:66` | 3 檔 | 3 檔（`core` 內） | **0** | **刪除 1 行轉發殼層，直連 `core.foundation.is_path_symlink_or_reparse`**（`[C-05]`）：同步更新 `yscb/source/core/core/surface/sdk/client_discovery.py:66,79,86,346,349,374,463,467,470,479,493,505,519,537,551,562,572,578,585,591,620,623,634,660`、`yscb/source/core/core/surface/sdk/client.py:53,235`、`yscb/source/core/core/surface/sdk/client_support.py:59,288`。 |
| `_NON_READONLY_SPACE_GRANT_SCHEMES` 與過濾迴圈 | `services.py:98`、`provider_adapter.py:76`、`client_support.py:64` | 3 檔 | 3 檔 | **0** | **收斂至 `core.execution.runtime.services.filter_authorized_readonly_schemes`**（`[C-06]`）：同步更新 `yscb/source/core/core/execution/runtime/services.py:98,1001-1005`、`yscb/source/core/core/surface/bootstrap/provider_adapter.py:76,79-88`、`yscb/source/core/core/surface/sdk/client_support.py:64,297-301`。 |
| `_HOST_CONTROL_FILENAMES` | `scoped.py:138`、`workspace_builtins.py:66` | 2 檔 | 2 檔 | **0** | **下沉唯一真源 `HOST_CONTROL_FILENAMES` 至 `core.foundation.primitives`**（`[C-06]`）：同步更新 `yscb/source/core/core/filesystem/vfs/scoped.py:138,251,256`、`yscb/source/core/core/metadata/contributes/workspace_builtins.py:66,78,163,232,276`（同時維持 `metadata -> foundation` 單向 DAG）。 |
| `now_utc_and_epoch_ms` / `_now_utc_and_epoch_ms` | `daemon/contracts.py:272`、`runtime/dispatcher.py:110`、`cli/render.py:240` | 3 檔 | 3 檔 | **0** | **下沉唯一真源 `now_utc_and_epoch_ms` 至 `core.foundation.primitives`（保留 `max(0, ...)`）**（`[C-06]`）：同步更新 `yscb/source/core/core/execution/daemon/contracts.py:272`、`yscb/source/core/core/execution/runtime/dispatcher.py:110`、`yscb/source/core/core/surface/cli/render.py:240`。 |

3. **`[S3]` 20% 分歧不變量保護要點（針對 `[C-02]` 與 `[C-05]`）**：
   - `client_discovery._resolve_tier1_venv_pythons`（`L401-422`）對單一損毀 `ModuleManifest` 採逐模組 `try...except ValueError` fail-open 降級至 `_build_unready_tier1_sentinel(workspace_root, fallback_tok)`，而非如 `env_resolve_manifest_specs` 整批拋出例外；收斂改呼 `core.packaging.env.env_compute_spec_from_deps` ＋ `env_probe_ready_python` 時，**必須保留逐群組／逐模組 fail-open 轉哨兵路徑之行為等價性**。
   - `client_discovery.parse_indexed_route_specs`（`L241-284`）具 4 MiB `_MAX_INDEX_FILE_BYTES` 無符號連結限額讀取與損毀時回傳空元組 `()` 之 fail-open 契約；委派 `core.surface.cli.ModuleTasksIndex.from_json_dict` 時須保留該外層限額讀取與異常吞吐轉 `()` 語意。

---

### 2.4 Core E2E 與 RC 測試套件六大異味深度審計（`T-01`–`T-06`）

#### 2.4.1 三大 E2E 夾具與輔助檔（`_e2e_fixture.py`、`_e2e_harness.py`、`_cli_e2e_helpers.py`）重疊、洩漏與效能乘法診斷

1. **`[T-05]` 子進程標準輸入管道洩漏與重複收割器（`_cli_e2e_helpers.py` vs `_e2e_harness.py`）**：
   - `yscb/source/core/tests/_cli_e2e_helpers.py:374-386` 之 `_terminate_and_close_subproc` 與 `yscb/source/core/tests/_e2e_harness.py:123-138` 之 `reap_popen_quietly` 職責重疊；且 `_terminate_and_close_subproc` 於 `L381` **僅關閉 `(proc.stdout, proc.stderr)` 而漏關 `proc.stdin`**，在 `-W error::ResourceWarning` 沙盒門檻下對開啟 `stdin=PIPE` 之子進程構成句柄洩漏風險。
   - 同檔 `_readline_subproc_with_timeout`（`L406-409`）於逾時分支直接執行 `proc.kill(); proc.wait(timeout=5.0)` 後拋出 `AssertionError`，未關閉任何 stdio 串流句柄。應統一委派 `_e2e_harness.reap_popen_quietly`。
2. **`[T-02]` Windows `tearDown` 雙倍 WMI `powershell.exe` 冷啟動乘法（`_e2e_fixture.py` ＋ `_e2e_harness.py`）**：
   - `yscb/source/core/tests/_e2e_fixture.py:29-37` 對 `roots = [self.temp_dir, *self._extra_orphan_roots]` 先逐根呼叫 `assert_zero_live_stage_orphans(root)`，再於 `finally:` **無條件對所有 `root` 再次呼叫 `force_reap_tmp_root_orphans(root)`**。
   - 在 Windows 上，`yscb/source/core/tests/_e2e_harness.py:325-364`（`_find_win32_tmp_root_orphans`）每次呼叫均啟動一個全新的 `powershell.exe -NoProfile -NonInteractive -Command Get-CimInstance Win32_Process`。即便前一步已確認 **0 孤兒進程**，每個測試方法結束仍針對 `N` 個暫存根啟動 **`2N` 次 PowerShell WMI 查詢**（例如含 `make_short_temp_dir` 時單次 `tearDown` 空轉 4–6 次 PowerShell 進程，耗時 4–8 秒）。應改為單次批次掃描全部 `roots` 標記，且僅在 `assert_zero_live_stage_orphans` 失敗或拋出例外未完成時才觸發 `force_reap_tmp_root_orphans`。
3. **`[T-02]` `core` 完整發行包重複編譯壓縮 26 次與模組打包器重疊（`_cli_e2e_helpers.py`）**：
   - `yscb/source/core/tests/_cli_e2e_helpers.py:86-129` 之 `_package_core_release_zip` 每次呼叫皆重新執行 `compile_tasks_index(CoreSystemModule)`、遞迴走訪壓縮 `core` 全部 123 個 `.py` 原始檔並計算 SHA-256；在 6 個 CLI E2E 套件中被重複呼叫逾 **20 次**（含引用計共 26 處）。以行程級記憶體／暫存範本快取按 `(version, status)` 記憶化壓縮位元組後直接複製，可省去 95% 重複 ZIP I/O。
   - 同檔 `_package_demo_module_zip`（`L133-320`）與 `_pkg_simple_module_zip`（`L487-536`）各自維護一套 `index.json` 版本登錄與 SHA-256 寫入樣板，應抽取共用 `_write_provider_release_archive` 輔助函式。
   - **反向反詰確認（無死夾具掛鉤）**：經查 `_e2e_harness.py` 之 `provision_vsc_and_dev_modules`（`L1746`）由同檔 `provision_core_tier0_modules`（`L1743`）串接呼叫，進而服務 `provision_live_workspace`（`L1858`），三大夾具檔內所有公開符號均具真實活躍呼叫者，無死函式。

#### 2.4.2 八大 E2E／RC 測試套件之 `T-01`–`T-06` 全維度證據矩陣

- **`[T-01]` 空洞、僅驗非零退出碼與條件包裹靜默放行斷言**：
  1. **條件包裹靜默通過（Silent-Pass `if isinstance` Guards）**：`yscb/source/core/tests/test_surface_cli_e2e_lifecycle.py:392-422` 將環境遮罩核心斷言層層包裹於 `if isinstance(mk_res.value, Mapping):`、`if isinstance(env_doc, Mapping) and isinstance(env_doc.get("data"), Mapping):`、`if isinstance(envs_list, list):`、`if isinstance(e_item, Mapping):`（無 `else` 失敗分支；若 `env_val` 結構缺漏或列舉非 `Mapping` 即靜默跳過內部 `env_dir`／`site_packages_uris` 斷言）。
  2. **僅斷言 `returncode != 0` 而未驗證具體退出碼與 `ErrorCode` JSON 契約（共 14 處）**：
     - `yscb/source/core/tests/test_surface_cli_e2e_bootstrap.py:989,1229,1242,1263`（`bad..tmpl` 拒絕、`@build` 三段版本不符、非法 SemVer4、`.cache/daemon` 符號連結攔截均僅驗 `returncode != 0`）；
     - `yscb/source/core/tests/test_surface_cli_e2e_core_b.py:200,278,286,349,358,394,1124,1142`（`../evil.zip` 穿越、HTTP 重新導向超限、非 HTTP 協定重新導向、落後 `.mirror` 防降級、`.build` 釘選防回退、ZIP 內符號連結、偽造 `manifest.id`、`yanked` 版本防回退均僅驗 `returncode != 0`，即使啟動器因 `TypeError`/`NameError` 崩潰退出 `1` 亦會誤判通過！）；
     - `yscb/source/core/tests/test_surface_cli_e2e_lifecycle.py:2688`（`rc != 0` 未驗 `TASK_NOT_FOUND` 退出碼 `2`）與 `yscb/source/core/tests/test_surface_cli_e2e_obs.py:1166`（`cp_boom_h.returncode != 0` 未驗 stderr 診斷與退出碼 `1`）。
  3. **僅斷言Daemon 控制回傳 `is not None` 而未驗 `ok is True`**：`yscb/source/core/tests/test_rc_e2e_b.py:347,379,593` 對 `query_daemon_control(..., FrameKind.CONTROL_RESUME / CONTROL_RELOAD / CONTROL_STOP)` 僅寫 `check(... is not None)`——當 Daemon 回傳 `{"ok": False, "error": ...}` 字典時仍非 `None`，斷言形同虛設（對照同檔 `L445,449` 正確檢查 `q_ack.get("ok") is True`）。
- **`[T-02]` 人為字母／里程碑切檔碎片化、純單元測試誤埋 `@e2e_test` 與子進程風暴**：
  1. **機械切檔與雙重隔離 `.venv` 建置開銷**：`test_surface_cli_e2e_core_{a,b,c}.py` 為無子系統語意之字母切分碎片；`test_rc_e2e_{a,b}.py` 為按發佈候選波次命名（`RC-01`–`RC-08`）之里程碑切分碎片，且分成 `TestRcE2EPartA` 與 `TestRcE2EPartB` 兩個 `_IsolatedVenvE2EFixture` 類別，導致離線 wheelhouse 被重複解壓建置 **2 套完全相同之獨立 Tier 1 `.venv` 目錄樹**。
  2. **巨型大雜燴測試方法與隱藏串接**：`test_surface_cli_e2e_bootstrap.py` 單一 `test_cli_bootstrap_and_obs_group` 塞入 **2,697 行**（`run_cli_bootstrap_and_obs_group` 2,400L ＋ `_verify_bootstrap_gate_ack_cursor_and_env_lease` 297L，逾時設達 `280,000ms`）；`test_surface_cli_e2e_lifecycle.py` 之 `_verify_synthesized_schemas_migrate_env_rollback_and_cli_edges` 單函式達 **1,489 行**，且 `test_sdk_cross_module_tasks_index_compilation` 暗中串接毫不相干之 `_verify_schema_probes_cache_and_failopen` 與 `_verify_same_ws_boundaries_and_tasks_list`（386 行）。
  3. **大量純記憶體單元測試誤埋 `@e2e_test`（導致日常預設軌 `python yscb.py dev test core -j 2` 漏跑！）**：`test_surface_cli_e2e_core_a.py` 全檔 **0 次** `_run_yscb_subproc` 子進程呼叫（100% 為 `cli_main` 記憶體串流、`HelpRenderer`、共用別名防劫持與 `WorkspaceKernel` 邏輯測試）；`core_c.py` 之 `_verify_gated_allow_rules_and_canonical_cli`（`L499-673`）亦為 0 子進程純記憶體測試；`rc_e2e_b.py` 尾端更混入純 `DataclassCodec` NaN／Union／區域泛型單元測試（`L886-911,967-992`）與純 `FileLock` 單元測試（`L732-745`）；`bootstrap.py`（`L1082-1135,1414-1444,1871-1930`）與 `core_b.py`（`L317-335,555-663,873-935,1175-1335`）亦夾雜大量 `Option`/`CliOptionSpec`/`ApprovalTokenStore`/`detect_caller_environment` 純單元案例。此外 `bootstrap.py:2572-2595` 為驗純啟動器參數閘門竟連續跑 `4 × 5 = 20` 次冷 Python 子進程迴圈（改用 `load_launcher_module().main(...)` 僅需 `<1ms`）。
- **`[T-03]` 機械複製之巨型死匯入標頭與里程碑追蹤編號殘留**：
  - 全數 8 個測試檔未見 `assertFalse(hasattr(...))` 墓碑測試或廢棄 CLI 旗標；惟 6 個 `test_surface_cli_e2e_*.py` 頂層 `L1-153` **逐字複製同一份 148 符號匯入標頭**，每檔殘留 **60 至 101 個完全未使用之死匯入**（如 `obs.py` 101 個、`core_c.py` 99 個、`core_a.py` 85 個、`core_b.py` 79 個、`lifecycle.py` 68 個、`bootstrap.py` 60 個）；`test_rc_e2e_{a,b}.py` 頂層 `L1-93` 亦逐字複製 77 符號匯入標頭（`rc_e2e_a.py` 含 30 個死匯入），且函式命名與日誌遍佈 `[RC-01]`–`[RC-08]`、`Wave 2`、`DN-13` 等歷史追蹤編號。
- **`[T-04]` 逆向跨層耦合與靜態文件字串掃描檢驗（Pass）**：
  - 11 個檔案僅匯入標準庫、`core.*`、本地測試輔助檔及合規測試框架入口 `dev.testing`（`LogicalTestFixture`、`e2e_test`、`test_timeout`）；`_e2e_harness.py` 中名為 `"ast"`、`"kdb"`、`"vsc"`、`"dev"`、`"gdrive"` 之模組均為 100% 獨立合成字串範本，對真實下游業務模組為 **0 逆向匯入**，亦無以掃描 Markdown 替代管線執行之情事。
- **`[T-05]` 工作區污染、全域環境篡改與中途失敗資源／Daemon 洩漏風險**：
  1. **未受 `try...finally` 保護之 `stop_daemon_cleanly` 與 `FileLock`**：`yscb/source/core/tests/test_rc_e2e_a.py:144` 於 10 進程風暴喚醒背景 Daemon 後直接裸跑 15 行斷言才呼叫 `stop_daemon_cleanly(ws1)`（若中途斷言失敗，殘留 Daemon 將觸發 `tearDown` 孤兒檢查拋出次生 `AssertionError` 掩蓋真因）；`yscb/source/core/tests/test_rc_e2e_b.py:733-745` 之 `holder = FileLock(...); holder.acquire(...)` 未包裹 `try...finally: holder.release()`，中途失敗將在 Windows NTFS 鎖死暫存檔並觸發 `ResourceWarning`。
  2. **直接篡改行程全域 `os.environ`**：`yscb/source/core/tests/test_surface_cli_e2e_core_a.py:1028-1051` 與 `L1297-1320` 直接執行 `os.environ.pop("YSCB_TEST_SANDBOX")`／`os.environ.pop("YSCB_OFFLINE")` 測試 `cli_main` 更新提示（儘管 `cli_main` 已接受顯式 `env=...` 參數！查 `notices.py:76` 因 `maybe_emit_update_notice` 接收 `env_map` 即可受控，若內部任何路徑誤讀全域 `os.environ` 更說明不應在多執行緒／同行程測試中直接突變全域 `os.environ`）。
- **`[T-06]` 核心 CLI 真實子進程負向安全／授權／損毀工作區 E2E 覆蓋缺口**：
  經交叉比對 `CoreSystemModule` 全數 48 個 `cli_and_sdk` 任務與 192 處真實子進程呼叫分佈（其中 `init` 獨佔 72 次，而 `purge`、`rollback`、`reload`、`gitignore` 均為 **0 次**真實子進程呼叫！），識別出 5 項關鍵負向 E2E 缺口：
  - **`ET-CLI-E2E-01`（`[CRITICAL]` `purge`／`rollback` 真實子進程硬阻斷與 Token 焚毀）**：目前僅於記憶體 `cli_main` 驗合成 `wipe` 任務；缺真實 `python yscb.py purge`／`rollback` 子進程在 `AGENT`/`CI_PIPELINE`/`NON_TTY` 下傳入 `--approve=<token>` 時強制退出 `4`（`security_gated`）且立即作廢該單次 Token 之端到端驗證，以及 `rollback` 面對缺失／損毀快照之負向錯誤碼驗證。
  - **`ET-CLI-E2E-02`（兩階段 `--approve=<token>` 跨命令／竄改參數重放與過期之真實 CLI 子進程攔截）**：`ApprovalTokenStore` 過期與跨任務重放目前僅在 `core_b.py:317-335` 以 Python 物件直呼驗證，缺真實 CLI 子進程對 `file-lock unlock`／`remove`／`install` 篡改參數重放 `--approve=<tok>` 或 `pending_approvals.json` 遭置換為符號連結／損毀 JSON 時之 Fail-Closed 退出碼 `4` 端到端測試。
  - **`ET-CLI-E2E-03`（`doctor` 面對模組健康檢查逾時、拋錯、`status="error"` 與損毀組態之負向 E2E）**：`core_c.py:690-816` 僅驗 `ok` 與 `warn` 兩條快樂／警告路徑，缺健康探針逾時／崩潰／回報 `error` 時之非零退出碼與錯誤隔離 E2E。
  - **`ET-CLI-E2E-04`（`gitignore status/sync` 與頂層 `reload` 真實 CLI 子進程正負向 E2E）**：補齊 `project_root="!undefined"` 或 `.gitignore` 為符號連結時 `gitignore sync` 之拒絕契約，以及頂層 `python yscb.py reload` 對線上 Daemon 與離線工作區之真實子進程行為。
  - **`ET-CLI-E2E-05`（安全組態損毀下之 `GATED` 白名單 Fail-Closed 真實子進程 E2E）**：當 `yscb.config.local.json` 或 `config/core/config.project.json` 含非法正規表示式／型別錯誤時，驗證原本受 `core.restore_default` 白名單豁免之 `python yscb.py restore --offline --json` 在真實子進程中自動清除白名單並退回 `security_gated`（退出碼 `4`）。

---

### 2.5 指定 11 個 E2E／RC 檔案之 1:1 檔案級與方法級整併映射表

#### 2.5.1 檔案級 1:1 處置總表（共 11 檔：`Keep: 2`、`Merge: 5`、`Delete: 4`）

| # | 現有檔案（`yscb/source/core/tests/`） | 實體行數（程式碼 LOC） | 命中異味 | 處置動作 | 目標歸屬子系統測試檔（`1:1` Canonical Target） |
| :---: | :--- | :---: | :---: | :---: | :--- |
| 1 | `_e2e_fixture.py` | 73L（59） | `[T-02]` | **`Keep`** | 原地保留 `_e2e_fixture.py`：將 `tearDown`（`L29-37`）改為單次批次掃描 `roots`，且於 `assert_zero_live_stage_orphans` 通過時跳過重複 `force_reap_tmp_root_orphans`。 |
| 2 | `_e2e_harness.py` | 1,893L（1,704） | `[T-02]` | **`Keep`** | 原地保留 `_e2e_harness.py`：為 `_collect_live_tmp_root_orphans` 支援多 `roots` 單次 WMI／`/proc` 批次查詢，並以 `reap_popen_quietly`（`L123-138`）作為全 E2E 唯一 Popen 收割器。 |
| 3 | `_cli_e2e_helpers.py` | 537L（480） | `[T-02]`<br>`[T-05]` | **`Merge`** | 原地整併淨化 `_cli_e2e_helpers.py`：刪除漏關 `stdin` 之 `_terminate_and_close_subproc`（`L374-386`）並於 `_readline_subproc_with_timeout` 逾時改呼 `reap_popen_quietly`；為 `_package_core_release_zip`（`L86-129`）加入行程級範本快取；合併 `_package_demo_module_zip` 與 `_pkg_simple_module_zip` 之 `index.json` 寫盤骨架。 |
| 4 | `test_surface_cli_e2e_bootstrap.py` | 2,863L（2,711） | `[T-01]`<br>`[T-02]`<br>`[T-03]` | **`Merge`** | 保留為正統啟動／工作區邊界 E2E 檔 **`test_surface_cli_e2e_bootstrap.py`**：拆解 2,400L 巨型函式為獨立語意 `test_*` 方法、將 20 次子進程參數閘門迴圈改為記憶體啟動器呼叫＋2 次冒煙子進程、強化 4 處 `returncode != 0` 斷言、清除 60 個死匯入，並將純記憶體單元區段遷回 `test_surface_cli.py`／`test_surface_sdk.py`。 |
| 5 | `test_surface_cli_e2e_core_a.py` | 2,083L（1,887） | `[T-02]`<br>`[T-03]`<br>`[T-05]` | **`Delete`** | **100% 零子進程之字母切分碎片檔，無損遷出後刪除**：CLI 零匯入 `--help`、解析器、共用別名防劫持與 `CallerMode` 矩陣遷回 **`test_surface_cli.py`**（預設 Logical 軌執行）；`WorkspaceKernel` 更新通知／漂移／靜默交接案例遷回 **`test_surface_bootstrap.py`**（消除 `os.environ.pop` 全域突變）。 |
| 6 | `test_surface_cli_e2e_core_b.py` | 1,548L（1,417） | `[T-01]`<br>`[T-02]`<br>`[T-03]` | **`Delete`** | **字母切分碎片檔，按子系統無損分流後刪除**：真實子進程啟動器鏡像／安全／URI 邊界併入 **`test_surface_cli_e2e_bootstrap.py`**（強化 8 處 `returncode != 0` 斷言）；`YscbClient` 熱安裝同步 E2E 併入 **`test_surface_cli_e2e_lifecycle.py`**；純記憶體 `Option`/`Module`/`ApprovalTokenStore`/`CallerMode` 單元區段遷回 **`test_surface_cli.py`** 與 **`test_surface_sdk.py`**。 |
| 7 | `test_surface_cli_e2e_core_c.py` | 816L（758） | `[T-02]`<br>`[T-03]`<br>`[T-06]` | **`Delete`** | **字母切分碎片檔，按子系統無損分流後刪除**：真實子進程釘選 `init`/`--fix`/CWD 防劫持併入 **`test_surface_cli_e2e_bootstrap.py`**；`test_core_doctor_real_e2e` 併入 **`test_surface_cli_e2e_obs.py`**（並補齊 `ET-CLI-E2E-03` 負向案例）；零子進程 `_verify_gated_allow_rules_and_canonical_cli` 與純記憶體宣告驗證遷回 **`test_surface_cli.py`** 與 **`test_surface_sdk.py`**。 |
| 8 | `test_surface_cli_e2e_lifecycle.py` | 2,718L（2,543） | `[T-01]`<br>`[T-02]`<br>`[T-03]`<br>`[T-06]` | **`Merge`** | 保留為正統模組安裝／遷移／復原／跨倉隔離 E2E 檔 **`test_surface_cli_e2e_lifecycle.py`**：拆解 1,489L 大雜燴函式、將隱藏串接之 `_verify_schema_probes_cache_and_failopen` 與 `_verify_same_ws_boundaries_and_tasks_list` 升格為顯式 `test_*` 方法、修正 `L392-422` `if isinstance` 靜默跳過與 `L2688` `rc != 0` 斷言、將純記憶體 CLI 旗標／環境規格單元斷言遷回 `test_surface_cli.py`／`test_packaging_env.py`，並補齊 `ET-CLI-E2E-01,02,04,05`。 |
| 9 | `test_surface_cli_e2e_obs.py` | 1,453L（1,352） | `[T-01]`<br>`[T-02]`<br>`[T-03]`<br>`[T-06]` | **`Merge`** | 保留為正統三進程可觀測性／Doctor／Tier 1 呈現 E2E 檔 **`test_surface_cli_e2e_obs.py`**：吸收 `core_c.py` 之 `test_core_doctor_real_e2e`、將單一 `test_cli_obs_and_greenfield_group` 拆為共享類別級 `core` ZIP 與 wheel 夾具之 6 個獨立 `test_*` 方法、強化 `L1166` 斷言並清除 101 個死匯入。 |
| 10 | `test_rc_e2e_a.py` | 545L（477） | `[T-02]`<br>`[T-03]`<br>`[T-05]` | **`Merge`** | **消除里程碑命名 `rc_e2e_a`，整併更名為正統子系統檔 `test_runtime_daemon_e2e.py`**：與 `test_rc_e2e_b.py` 合併為單一 `_IsolatedVenvE2EFixture` 類別（省去第 2 套重複離線 `.venv` 建置）、將 `L144` `stop_daemon_cleanly(ws1)` 納入 `try...finally` 保護，並移除 `[RC-01]`–`[RC-04]` 追蹤前綴與 30 個死匯入。 |
| 11 | `test_rc_e2e_b.py` | 1,035L（914） | `[T-01]`<br>`[T-02]`<br>`[T-03]`<br>`[T-05]` | **`Delete`** | **消除里程碑碎片檔 `rc_e2e_b`，無損併入後刪除**：真實多進程 PTY／Periodic／Quiesce／熱重載／子沙盒 LIFO／跨進程鎖與中毒池回收（`RC-05`–`RC-08`）併入 **`test_runtime_daemon_e2e.py`**（修正 `L347,379,593` `query_daemon_control(...).get("ok") is True` 斷言）；純記憶體 `DataclassCodec` 測試（`L886-911,967-992`）遷回 **`test_foundation.py`**；純 `FileLock` fd 安全測試（`L732-745`）加妥 `try...finally` 後遷回 **`test_fs.py`**。 |

#### 2.5.2 方法級與階段函式 1:1 細部遷移對照表

| 來源檔案 | 現有測試方法／階段函式（行號範圍） | 目標檔案與整併後方法／處置重點 |
| :--- | :--- | :--- |
| `_e2e_fixture.py` | `_OrphanAwareE2EFixture`（`L15-41`）、`_IsolatedVenvE2EFixture`（`L44-73`） | 保留於 `_e2e_fixture.py`；`tearDown` 改呼批次版 `assert_zero_live_stage_orphans(roots)`，正常無孤兒時免除二次 WMI 掃描。 |
| `_e2e_harness.py` | DTO／`TaskMetadata`（`L36-120`）、`reap_popen_quietly`..`write_module`（`L123-446`）、合成模組範本與 `provision_*`（`L449-1859`） | 保留於 `_e2e_harness.py`；`_collect_live_tmp_root_orphans` 支援 `Sequence[Path]` 單趟掃描，`reap_popen_quietly` 供 `_cli_e2e_helpers.py` 共用。 |
| `_cli_e2e_helpers.py` | `load_launcher_module`、`_MockTty*`、`_package_*`、`_build_sanitized_subproc_env`、`_readline_subproc_with_timeout`、`_run_yscb_subproc`、`_run_gated_cli_two_step*`（`L27-536`） | 保留於 `_cli_e2e_helpers.py`；刪除 `_terminate_and_close_subproc`（`L374-386`）改用 `reap_popen_quietly`；記憶化 `_package_core_release_zip`；抽取共用模組 ZIP 索引寫入器。 |
| `test_surface_cli_e2e_bootstrap.py` | `TestSurfaceCliE2EBootstrap.test_cli_bootstrap_and_obs_group`（`L2862-2863`）→ `run_cli_bootstrap_and_obs_group`（`L154-2553`）＋ `_verify_bootstrap_gate_ack_cursor_and_env_lease`（`L2557-2853`） | • **純記憶體單元拆出**：`L159-250,1082-1135,1414-1444,1871-1930`（`CliOptionSpec`/`IndexedTaskEntry` 反序列化、`format_output`、`_SeqCliMod`/`_BareDictCliMod`、方言弱參考 GC）→ `test_surface_cli.py`／`test_surface_sdk.py`。<br>• **真實子進程／多內核 E2E 留存拆分為 5 個獨立 `test_*` 方法**於 `test_surface_cli_e2e_bootstrap.py`：`test_bootstrap_init_fix_and_self_update_gates`（含 `L2572-2595` 降為記憶體矩陣＋2 次子進程冒煙，並強化 `L989,1229,1242,1263` 精確錯誤碼）、`test_hot_cold_dynamic_space_and_lock_isolation`、`test_tier0_tier1_stdout_fd_hygiene_and_midturn_reload`、`test_cold_dialect_coexistence_and_post_close_guards`、`test_space_ack_cursor_owner_and_env_lease`。 |
| `test_surface_cli_e2e_core_a.py` | `test_zero_import_help_and_parser`（`L2077`：含 `_verify_zero_import_help_and_parser` `L289-532`、`_verify_system_result_view_*` `L536-663`、`_verify_cold_lazy_import_budgets` `L667-712`、`_verify_shared_alias_*` `L1563-2068`）；`test_caller_mode_and_security_matrix`（`L2082`：含 `L716-1238` 與 `_verify_wave2_updates_list_status_and_drift` `L1242-1559`） | • **遷入 `test_surface_cli.py`（Logical 預設軌）**：零匯入 `--help` 守衛、`SystemResultView` 雙軌渲染、冷啟動懶載入預算、`CallerMode` 與 4 層安全閘門矩陣、共用別名家族與防劫持路由（移除 `os.environ.pop` 改走顯式 `env` 注入）。<br>• **遷入 `test_surface_bootstrap.py`**：`_verify_wave2_updates_list_status_and_drift`（`list --remote`、`status` 漂移快照、`restore --force` 靜默交接），隨後刪除 `test_surface_cli_e2e_core_a.py`。 |
| `test_surface_cli_e2e_core_b.py` | `test_yscb_bootstrapper_security_and_mirror_fallback`（`L174-549`）、`test_hot_sdk_sync_and_boundary_hardening`（`L553-866`）、`test_uri_scheme_provenance_and_bootstrap_edges`（`L870-1529`） | • **遷入 `test_surface_cli.py`／`test_surface_sdk.py`**：`ApprovalTokenStore` 單元驗證（`L317-335`）、CLI 命令樹核心保護（`L555-663`）、保留旗標／泛型未凍結組態／`Literal[True]`／`--no-` 衝突／`CallerMode` 大小寫防偽造（`L873-935,1175-1335`）。<br>• **併入 `test_surface_cli_e2e_bootstrap.py`**：啟動器重新導向／鏡像回退／Zip Slip／並發自動復原風暴（`L174-549` 其餘部分，補齊 8 處精確退出碼與 JSON `error.code`）與 URI 溯源／`init --fix` 停機邊界（`L936-1174,1336-1529`）。<br>• **併入 `test_surface_cli_e2e_lifecycle.py`**：`YscbClient` 跨前景 Daemon 熱安裝同步與預設 Tier 1 群組探索（`L665-866`），隨後刪除 `test_surface_cli_e2e_core_b.py`。 |
| `test_surface_cli_e2e_core_c.py` | `test_surface_convergence_regressions`（`L167-495`）、`test_gated_allow_rules_and_canonical_cli`（`L499-673`）、`test_core_doctor_real_e2e`（`L690-816`） | • **遷入 `test_surface_cli.py`／`test_surface_sdk.py`**：`_verify_gated_allow_rules_and_canonical_cli`（`L499-673`）、`CallerMode`／`cli=()`／多型別 `Union`／抽象 `TaskGroup(ABC)`／`WorkspaceTasksIndexCache`（`L248-267,309-446`）。<br>• **併入 `test_surface_cli_e2e_bootstrap.py`**：釘選版本 `init`/`--fix`／離線鏡像／本機 file 協定回環位址／汙染 CWD `./core` 防劫持子進程 E2E（`L169-307,448-495`）。<br>• **併入 `test_surface_cli_e2e_obs.py`**：`test_core_doctor_real_e2e`（`L690-816`），隨後刪除 `test_surface_cli_e2e_core_c.py`。 |
| `test_surface_cli_e2e_lifecycle.py` | `test_synthesized_schemas_migrate_env_rollback_and_cli_edges`（`L189-1677`）、`test_corrupt_host_config_restore_no_removing_event`（`L1681-1750`）、`test_expired_quiesce_followup_control_reload`（`L1754-1907`）、`test_sdk_cross_module_tasks_index_compilation`（`L1911-2038` 串接 `L2042-2118` 與 `L2297-2688`）、`test_daemon_status_recent_bg_errors_visibility_and_masking`（`L2122-2293`） | • **純記憶體單元拆出**：`extract_global_flags`/`resolve_cli_invocation`/`evaluate_security_gate` 邊界（`L297-319,1010-1225,1370-1430`）→ `test_surface_cli.py`；`collect_active_env_specs`（`L1599-1630`）→ `test_packaging_env.py`。<br>• **留存重組於 `test_surface_cli_e2e_lifecycle.py`**：將 `L189-1677` 按職責拆為獨立 `test_*` 方法（架構合成與遷移回滾、跨倉環境遮罩［移除 `L392-422` `if isinstance` 靜默防護改為硬性 `check`］、BrokenPipe 子進程與並發 `init` 鎖重驗），將 `_verify_schema_probes_cache_and_failopen` 與 `_verify_same_ws_boundaries_and_tasks_list` 拆為獨立 `test_*` 方法（強化 `L2688` `rc == 2`），並補齊 `ET-CLI-E2E-01,02,04,05`。 |
| `test_surface_cli_e2e_obs.py` | `TestSurfaceCliE2EObs.test_cli_obs_and_greenfield_group`（`L154-1453`，內含 6 大 `_verify_*` 階段） | 保留於 `test_surface_cli_e2e_obs.py`；將 `core` 發行包與測試 wheel 提升至 `setUpClass` 單次建置，拆分為 6 個顯式 `test_*` 方法＋自 `core_c.py` 併入之 `test_core_doctor_real_e2e`（補齊 `ET-CLI-E2E-03` 負向健康探針逾時／崩潰 E2E，強化 `L1166` 退出碼斷言）。 |
| `test_rc_e2e_a.py` | `TestRcE2EPartA`：`test_rc01_cold_storm_and_sandbox`（`L103-213`）、`test_rc02_and_rc03_paired`（`L216-394,511-522`）、`test_rc04_multiplex_cancel_and_ttl`（`L397-508`） | **整併更名為 `test_runtime_daemon_e2e.py`（`TestRuntimeDaemonE2E`）**：將方法重命名為子系統語意名（`test_cold_spawn_storm_warming_queue_and_restricted_sandbox`［`L144` `stop_daemon_cleanly(ws1)` 包入 `try...finally`］、`test_tier1_fault_isolation_preempt_and_priority_coalesce`、`test_rpc_multiplex_cancel_idle_ttl_and_draining`）。 |
| `test_rc_e2e_b.py` | `TestRcE2EPartB`：`test_rc05_tty_periodic_and_worker_crashes`（`L138-292`）、`test_rc06_quiesce_hot_reload_and_core_mutation`（`L295-457`）、`test_rc07_child_sandbox_and_lifo_teardown`（`L460-598`）、`test_rc08_cross_proc_locks_and_guards`（`L601-1007`） | • **純單元測試拆出**：`DataclassCodec` 泛型／Union 鍵／NaN／區域類別測試（`L94-135,886-911,967-992`）→ `test_foundation.py`；`FileLock` 句柄隔離測試（`L732-745`，補 `try...finally: holder.release()`）→ `test_fs.py`。<br>• **真實多進程 E2E 併入 `test_runtime_daemon_e2e.py`（共享單一 `_IsolatedVenvE2EFixture`）**：`test_pty_tty_periodic_ttl_and_worker_crash_recovery`、`test_quiesce_fifo_events_hot_reload_and_core_drain`（修正 `L347,379` 驗 `.get("ok") is True`）、`test_sigint_tree_child_sandbox_and_lifo_teardown`（修正 `L593` 驗 `.get("ok") is True`）、`test_cross_proc_lock_orders_poisoned_pool_and_cold_hygiene`，隨後刪除 `test_rc_e2e_b.py`。 |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **Macro Core 六域單向 DAG 與跨模組匯入邊界整體健康，惟 SDK 進階門面與 SDK 磁碟探索層存在 2 項 `[P0]` 與 5 項 `[P1]` 結構債（總計 `P0: 2`、`P1: 5`、`P2: 1`）**：
     - 六域（`surface -> execution -> packaging -> metadata -> filesystem -> foundation`）跨越 123 檔、408 條跨域匯入邊實測 **0 逆向／循環匯入**，`metadata` 僅依賴 `foundation`＋`filesystem.fs`，`execution.runtime` 對 `execution.daemon` 為 0 匯入，且下游 8 個第一方模組之正式碼 100% 透過 `core.surface.sdk{.advanced}` 互動。
     - 關鍵結構破口在於：(a) `[C-01]` `[P0]` `core.surface.sdk.advanced.__all__` 為配合內部子套件門面檢查而混入 6 個零下游引用之 `bootstrap <-> sdk` 私有 IoC／元類別橋接符號，導致全域啟動工廠篡改入口對全體業務模組外洩；(b) `[C-02]` `[P0]` `surface/sdk/client_discovery.py` 平行重寫 `packaging/env/spec.py` 約 160 行 Tier 1 `.venv` SHA-256 雜湊與元資料探針，具跨域協定分裂風險；(c) `[C-03]`–`[C-07]` `[P1]` `sdk.advanced` 缺 PEP 562 按需匯入、6 個冗餘 `*_EVENT_ID` 重匯出、`is_symlink_or_reparse_path` 1 行殼層及 `_NON_READONLY_SPACE_GRANT_SCHEMES`／`_HOST_CONTROL_FILENAMES`／`now_utc_and_epoch_ms`／`_substitute_typevars` 跨域重複。
  2. **Core 11 個 E2E／RC 測試與夾具檔（15,564 實體行）存在嚴重碎片化、預設軌盲區與啟動乘法開銷（處置結果：`Keep: 2`、`Merge: 5`、`Delete: 4`）**：
     - 透過刪除 4 個字母／里程碑切分碎片檔（`test_surface_cli_e2e_core_{a,b,c}.py` 與 `test_rc_e2e_b.py`），將上千行零子進程純記憶體單元測試遷回預設 Logical 軌（`test_surface_cli.py`、`test_surface_sdk.py`、`test_surface_bootstrap.py`、`test_foundation.py`、`test_fs.py`、`test_packaging_env.py`），並將多進程 E2E 收斂為 4 個正統子系統 E2E 檔（`test_surface_cli_e2e_bootstrap.py`、`test_surface_cli_e2e_lifecycle.py`、`test_surface_cli_e2e_obs.py`、`test_runtime_daemon_e2e.py`）。
     - 配合 `_e2e_fixture.py`／`_e2e_harness.py` 批次單趟孤兒掃描（消除 Windows `tearDown` 雙倍 PowerShell WMI 啟動）、`_package_core_release_zip` 行程級快取（消除 20+ 次重複壓縮 123 個 `core` 原始檔）、單一共享 `_IsolatedVenvE2EFixture`（省去第 2 套重複離線 `.venv` 建置）、修復 18 處 `[T-01]` 弱／條件式斷言與 4 處 `[T-05]` 管道／鎖／Daemon 洩漏風險，並補齊 `[T-06]` `ET-CLI-E2E-01`..`05`（含 `purge`/`rollback` `[CRITICAL]` 真實子進程硬阻斷），可在大幅縮減 E2E 執行時間的同時顯著提升預設軌與端到端防禦強度。
- **後續建議（選填）**：
  - 建議與 R01–R05 各子域審計結論合併進入 **`aw.batch`** 分批交付計畫：
    1. **子計畫 A（`core` 跨域公用程式下沉與 SDK 門面收斂，`code.full`）**：先於 `foundation`／`execution.runtime`／`packaging.env` 收斂 `[C-02]`、`[C-05]`–`[C-07]`，再建立 `core` 內部私有啟動橋接門面以執行 `[C-01]`、`[C-03]`、`[C-04]`、`[C-08]`（同步更新 `bootstrap`、`test_core_architecture.py`、`test_surface_sdk.py`、`docs/core/{reference,surface}.md` 與 `yscb/source/core/README.md`，並執行 `@build` 熱部署驗證全模組相容性）。
    2. **子計畫 B（Core E2E／RC 測試夾具提速、1:1 碎片整併與 `T-01`/`T-05`/`T-06` 補強，`aw.revision` 或 `code.full`）**：先行落地 `_e2e_fixture.py`／`_e2e_harness.py`／`_cli_e2e_helpers.py` 夾具修復與記憶化，再依 §2.5 映射表分批完成純單元測試回遷、4 個碎片檔刪除與 `ET-CLI-E2E-01`..`05` 補齊，最終通過 `python yscb.py dev check core --strict` 與 `python yscb.py dev test core --all-scopes -j 2` 零殘留驗收。

- [x] 確認開發者對調研結論與後續方向之拍板
