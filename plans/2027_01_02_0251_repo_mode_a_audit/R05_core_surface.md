# 專題調研與分析報告：Core Surface 領域（SDK / CLI / Bootstrap）Mode A 程式碼與測試審計 (R05)

> **調研主題**：YS-Codebase 2.0 `core/surface/`（`sdk`、`cli`、`bootstrap` 共 32 檔）與對應測試套件（4 檔）之 `Mode A` 唯讀程式碼與測試審計  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：`core.surface` 為 YS-Codebase 2.0 Core 六大領域之最頂層（Domain 6），同時承擔三大關鍵邊界：(1) **純 SDK 對外契約門面**（`core.surface.sdk` 主門面 63 符號與 `core.surface.sdk.advanced` 進階門面 46 符號，供第一方與第三方業務模組作為唯一合法匯入入口）；(2) **零熱路徑阻塞 CLI 管線**（`core.surface.cli`，負責全域旗標解析、五層防降級 `CallerMode`、`4×3` 安全守門與 `ApprovalTokenStore` 即焚權杖、`tasks.index.json` v2 索引快取及 `FastHotCliSession` 短連線熱派發）；(3) **組合根與系統內建模組**（`core.surface.bootstrap`，負責 `WorkspaceKernel` 資源組裝、`CoreSystemModule` 系統任務群、Tier-0/Tier-1 契約編譯器與 `LazyCliKernelSession` / `LazySdkKernelPort` 延遲載入）。本分片（Shard R05）於 `Mode A`（允許破除歷史相容包袱、收斂多餘匯出門面與同步更新倉內呼叫端）授權下，執行 100% 檔案覆蓋之唯讀 `/code-audit`（`D1–D5` × `S1–S6`）與 `/test-audit`（`T-01–T-06` 暨 1:1 整併藍圖）。
- **調研範疇與約束條件**：
  - **生產程式碼範疇（32 檔，共 22,553 LOC，100% 逐行審計完畢）**：
    - 頂層包門面（1 檔）：`yscb/source/core/core/surface/__init__.py`（6L）。
    - `sdk/` 子包（6 檔，3,983L）：`sdk/__init__.py`（223L）、`sdk/advanced/__init__.py`（100L）、`sdk/client.py`（772L）、`sdk/client_discovery.py`（705L）、`sdk/client_support.py`（535L）、`sdk/declarative.py`（1,648L）。
    - `cli/` 子包（13 檔，7,448L）：`cli/__init__.py`（157L）、`cli/approval.py`（470L）、`cli/caller_mode.py`（151L）、`cli/entrypoint.py`（1,128L）、`cli/fast_session.py`（668L）、`cli/help_renderer.py`（308L）、`cli/index.py`（1,032L）、`cli/index_compiler.py`（429L）、`cli/notices.py`（339L）、`cli/parser.py`（1,485L）、`cli/progress.py`（361L）、`cli/render.py`（485L）、`cli/security_policy.py`（435L）。
    - `bootstrap/` 子包（12 檔，12,647L）：`bootstrap/__init__.py`（327L）、`bootstrap/contract_compiler.py`（1,438L）、`bootstrap/factory.py`（1,573L）、`bootstrap/lazy_sessions.py`（1,359L）、`bootstrap/provider_adapter.py`（675L）、`bootstrap/space_sync.py`（1,066L）、`bootstrap/system_access.py`（890L）、`bootstrap/system_contracts.py`（880L）、`bootstrap/system_groups.py`（1,312L）、`bootstrap/system_module.py`（762L）、`bootstrap/system_pkg_ops.py`（1,574L）、`bootstrap/system_render.py`（791L）。
  - **測試程式碼範疇（4 檔，共 7,113 LOC，100% 逐行審計完畢）**：
    - `yscb/source/core/tests/_boot.py`（536L）
    - `yscb/source/core/tests/test_surface_bootstrap.py`（2,557L，19 個 `test_*` 方法）
    - `yscb/source/core/tests/test_surface_cli.py`（1,224L，14 個 `test_*` 方法）
    - `yscb/source/core/tests/test_surface_sdk.py`（2,796L，14 個 `test_*` 方法）
  - **硬性紀律**：100% 唯讀審計（零修改生產檔、測試檔與帳本）；所有 `D2` 死碼刪除與 `Mode A` 門面收斂處方皆通過全倉 `python yscb.py ast refs` 與 `python yscb.py ast grep` 雙重驗證；嚴格遵守 `S6` 三大禁拆閘門（Three No-Split Gates）與 `Honest-but-Buggy` 威脅模型紅線。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 子系統分層拓撲、公開契約與架構不變量盤點

1. **領域內單向無環 DAG（`bootstrap -> cli -> sdk`）實證**：
   - `core.surface.sdk`（含 `sdk.advanced`）對 `cli` 與 `bootstrap` 為 **零反向靜態匯入與零函式內延遲匯入**；與 `bootstrap` 之組合根橋接透過 `client_support.py` 之執行緒安全 DI 註冊表（`register_sdk_core_session_factory`、`register_sdk_child_dispatcher_factory`）完成。
   - `core.surface.cli` 對 `bootstrap` 為 **零匯入**（透過 `register_cli_kernel_factory` 接受 `bootstrap/__init__.py` 注入 `LazyCliKernelSession.open`），且僅於 `cli/index_compiler.py` 單向匯入 `core.surface.sdk` 與 `core.surface.sdk.advanced.lookup_compiled_module_contracts`。
   - 全 32 檔中唯一位於方法內部之延遲匯入為 `yscb/source/core/core/surface/cli/notices.py:L103` 之 `from core.packaging.installer import ProviderClient, UpdateChecker`（列於 `test_core_architecture.py:L766-L770` `_CLI_LAZY_IMPORT_ALLOWLIST`，確保 12 小時節流視窗內之熱路徑 CLI 呼叫完全不載入 `packaging.installer`）。
2. **跨子包匯入契約與啟動器協定邊界（`test_core_architecture.py` & `yscb.py`）**：
   - `yscb/source/core/tests/test_core_architecture.py:L1272-L1358` 強制規定：任何跨 `core.*` 子包邊界之匯入（如 `bootstrap` 匯入 `cli` 或 `sdk.advanced`）**必須透過目標子包 `__init__.py` 之 `__all__` 公開門面**，禁止直接跨子包匯入私有子模組（如 `core.surface.sdk.client_support`）；同時規定列管之 PEP 562 門面必須維持 `set(_LAZY_EXPORTS.keys()) == set(__all__)`。因此，`sdk.advanced` 承載給 `bootstrap` 與 `cli` 使用之跨子包橋接符號屬架構守衛要求，不可盲目刪除，但須修復其未實作 PEP 562 導致之飢餓載入漏洞（見 `` `[P0-01]` ``）。
   - 根啟動器 `yscb.py:L2380-L2435` 綁定 `CORE_BOOTSTRAP_PROTOCOL_VERSION == 2`，並由 `core.surface.cli` 匯入 `CliRouteKind`、`HelpRenderer`、`WorkspaceTasksIndexCache`、`detect_caller_environment`、`extract_global_flags`、`resolve_cli_invocation`、`main`、`register_cli_kernel_factory`，以及由 `core.surface.bootstrap` 匯入 `WorkspaceKernelFactory`。此組握手符號為根啟動器跨層不變量，須完整保留。
3. **32 檔 100% 審計覆蓋率矩陣**：

| 子包 | 檔案路徑（相對於 `yscb/source/core/core/surface/`） | 行數 | 審計判定與命中編號 |
| :--- | :--- | ---: | :--- |
| `.` | `__init__.py` | 6 | 乾淨空命名空間門面（零邏輯、零匯漏） |
| `sdk` | `sdk/__init__.py` | 223 | PEP 562 63 符號門面健全；命中 `` `[P2-01]` ``（docstring 誤寫 60 符號） |
| `sdk` | `sdk/advanced/__init__.py` | 100 | 命中 `` `[P0-01]` ``（非 PEP 562 飢餓匯入破壞 `bootstrap` 冷啟動惰性隔離） |
| `sdk` | `sdk/client.py` | 772 | 雙鎖狀態機命中 No-Split Gate #1 保留單檔；命中 `` `[P1-01]` ``、`` `[P1-06]` `` |
| `sdk` | `sdk/client_discovery.py` | 705 | 命中 `` `[P0-03]` ``（三正交變更軸混雜＋重造底層契約）、`` `[P1-01]` ``、`` `[P1-06]` `` |
| `sdk` | `sdk/client_support.py` | 535 | 命中 `` `[P1-01]` ``、`` `[P1-06]` ``；`FallbackSdkChildDispatcherPool` 缺負向測試 `` `[T-06]` `` |
| `sdk` | `sdk/declarative.py` | 1,648 | 元類別 DSL 命中 No-Split Gate #2；命中 `` `[P0-02]` ``、`` `[P1-05]` `` |
| `cli` | `cli/__init__.py` | 157 | 命中 `` `[P1-02]` ``（7 個零外部引用符號過度匯出＋預設 URL 常數雙重別名） |
| `cli` | `cli/approval.py` | 470 | 命中 `` `[P1-08]` ``（13 參數簇＋重複 `FileLock` `try...finally` 樣板） |
| `cli` | `cli/caller_mode.py` | 151 | 五層防降級邏輯健全；命中 `` `[P1-01]` ``（與 `progress.stream_is_tty` 重複） |
| `cli` | `cli/entrypoint.py` | 1,128 | 命中 `` `[P1-01]` ``、`` `[P1-07]` ``（263L `main` 重複錯誤收尾）、`` `[P1-08]` ``（15/12 參數簇） |
| `cli` | `cli/fast_session.py` | 668 | 命中 `` `[P1-04]` ``（與 `LazyCliKernelSession` 雙層熱 RPC 代理重複）、`` `[P1-06]` `` |
| `cli` | `cli/help_renderer.py` | 308 | 內聚無狀態雙欄對齊排版器，零結構缺陷 |
| `cli` | `cli/index.py` | 1,032 | 命中 `` `[P0-03]` ``（與 `client_discovery` 路由解析雙軌）、`` `[P1-05]` ``、`` `[P1-06]` ``、`` `[P2-02]` `` |
| `cli` | `cli/index_compiler.py` | 429 | 命中 `` `[P1-05]` ``（與 `sdk/declarative.py` 重複 ~180L 型別標註拆解與驗證骨架） |
| `cli` | `cli/notices.py` | 339 | 命中 `` `[P1-02]` ``、`` `[P1-06]` ``（`detect_module_drift_fast` 與 `ConfigStore` 雙軌漂移偵測） |
| `cli` | `cli/parser.py` | 1,485 | 零匯入解析管線命中 No-Split Gate #2；命中 `` `[P1-03]` ``（13L 不可達死碼）、`` `[P1-07]` ``、`` `[P2-02]` `` |
| `cli` | `cli/progress.py` | 361 | 命中 `` `[P1-01]` ``（`stream_is_tty` 重複包裝） |
| `cli` | `cli/render.py` | 485 | 命中 `` `[P1-06]` ``（`load_cli_flight_log_config` 三軌重複）、`` `[P1-08]` ``（14/11 參數簇） |
| `cli` | `cli/security_policy.py` | 435 | 命中 `` `[P1-06]` ``、`` `[P1-08]` ``（手寫 10 參數可變 `__init__` 而非 `frozen dataclass`） |
| `bootstrap` | `bootstrap/__init__.py` | 327 | 命中 `` `[P0-01]` ``、`` `[P1-01]` ``、`` `[P1-02]` ``（60 個匯出中 46 個零外部引用） |
| `bootstrap` | `bootstrap/contract_compiler.py` | 1,438 | 命中 `` `[P0-02]` ``（傳入類別致契約查表恆空）、`` `[P1-01]` ``、`` `[P1-06]` ``、`` `[P1-07]` ``、`` `[P2-02]` `` |
| `bootstrap` | `bootstrap/factory.py` | 1,573 | 共享鎖核心命中 No-Split Gate #1；命中 `` `[P0-02]` ``、`` `[P1-01]` ``、`` `[P1-07]` ``（268L `__init__`）、`` `[P2-02]` `` |
| `bootstrap` | `bootstrap/lazy_sessions.py` | 1,359 | 命中 `` `[P1-01]` ``、`` `[P1-04]` ``、`` `[P1-07]` ``（192L 5 層巢狀 `resolve_child`）、`` `[P1-08]` ``、`` `[P2-02]` `` |
| `bootstrap` | `bootstrap/provider_adapter.py` | 675 | 命中 `` `[P1-02]` ``、`` `[P1-06]` ``（同檔內嵌重複 `load_valid_disk_tasks_index`＋跨層重複解碼器） |
| `bootstrap` | `bootstrap/space_sync.py` | 1,066 | 命中 `` `[P1-06]` ``（與 `system_pkg_ops` 重複 daemon 恢復／停止狀態機）、`` `[P1-08]` ``（15/11/10 參數簇） |
| `bootstrap` | `bootstrap/system_access.py` | 890 | 命中 `` `[P1-06]` ``、`` `[P1-07]` ``（5 層箭頭巢狀）、`` `[P2-03]` ``（`list.pop(0)` 佇列） |
| `bootstrap` | `bootstrap/system_contracts.py` | 880 | 命中 `` `[P1-01]` ``（3 個 1 行轉發殼函式）、`` `[P1-02]` `` |
| `bootstrap` | `bootstrap/system_groups.py` | 1,312 | 系統 `TaskGroup` 職責清晰，無違規跨層耦合 |
| `bootstrap` | `bootstrap/system_module.py` | 762 | 命中 `` `[P0-02]` ``（`_CustomizedYscbModule` 剝除編譯契約屬性）、`` `[P1-03]` ``（2 處不可達死分支）、`` `[P2-03]` `` |
| `bootstrap` | `bootstrap/system_pkg_ops.py` | 1,574 | 命中 `` `[P1-06]` ``、`` `[P1-07]` ``（300L `doctor`＋179L 5 層交易鎖與 6 連吞錯回滾）、`` `[P2-02]` `` |
| `bootstrap` | `bootstrap/system_render.py` | 791 | 無狀態人類可讀表格渲染分派器，命中 No-Split Gate #2 保持現狀 |

### 2.2 靜態診斷總表（D1–D5 × P0/P1/P2）

| 編號 | 定位 (`file:line`) | 維度 | 級別 | 異味現象與根因剖析 | 無損重構處方 (`S1–S6`) |
| :--- | :--- | :---: | :---: | :--- | :--- |
| `` `[P0-01]` `` | `yscb/source/core/core/surface/sdk/advanced/__init__.py:L1-L100`、`bootstrap/__init__.py:L16-L20` | `D2` / `D1` | `` `[P0]` `` | **`sdk.advanced` 飢餓匯入擊穿 `bootstrap` PEP 562 冷啟動惰性隔離**：`bootstrap/__init__.py:L16` 頂層執行 `import core.surface.sdk.advanced as _sdk_adv` 以註冊兩個 DI 工廠；惟 `sdk/advanced/__init__.py` 未採 PEP 562 `_LAZY_EXPORTS`，而在頂層一次性載入 `core.filesystem.{space,storage,vfs}`（含 `sqlite3`）、`core.metadata.contributes`、`core.execution.rpc`、`sdk.client` 與 `sdk.declarative`（1,648L）。`test_core_architecture.py:L1641-L1663` 僅檢查 `factory`/`installer`/`daemon` 未進 `sys.modules`，漏檢上述重量級子系統已被連帶拖入。 | **`S6`（PEP 562 惰性門面統一）**：將 `sdk/advanced/__init__.py` 改寫為與 `sdk/__init__.py` 一致之 `TYPE_CHECKING` + `_LAZY_EXPORTS` + `__getattr__` + `__dir__` 門面，並將 `sdk_adv_pkg` 納入 `test_core_architecture.py:L1296` 門面一致性與冷匯入斷言清單。 |
| `` `[P0-02]` `` | `yscb/source/core/core/surface/bootstrap/contract_compiler.py:L133-L141,L1129`、`bootstrap/system_module.py:L167-L197,L739-L762`、`sdk/declarative.py:L960-L966` | `D4` / `D1` | `` `[P0]` `` | **`CoreSystemModule` 契約查表型別錯置與包裝器剝除漏洞**：`contract_compiler.py:L140` 呼叫 `lookup_compiled_module_contracts(CoreSystemModule)` 傳入 **類別**（`type[Module]`），但 `sdk/declarative.py:L960-L966` 僅檢查 `isinstance(yscb_module, _SdkYscbModule)`，對 `type[Module]`、`Module` 實例，乃至 `CoreSystemModule().to_yscb_module()` 回傳之 `_CustomizedYscbModule` 包裝器恆回傳 `(None, ())`；且 `contract_compiler.py:L1129` 硬編碼 `config_schema=None`。一旦 `CoreSystemModule` 或任何客製化包裝模組宣告 `config_type` 或 `extension_points`，編譯器與 `WorkspaceKernel.__init__`（`factory.py:L312`）皆會靜默丟失契約。 | **`S3` / `S5`（多態契約查表收斂）**：擴充 `lookup_compiled_module_contracts` 同時支援 `type[Module]`（讀取 `_YSCB_MODULE_SPEC_ATTR`）、`Module`、`_SdkYscbModule` 及實作 `inner_yscb_module` 協定之 `_CustomizedYscbModule`，並於 `contract_compiler.py:L1129` 補齊 `core` 之 `config_schema` 編譯路徑。 |
| `` `[P0-03]` `` | `yscb/source/core/core/surface/sdk/client_discovery.py:L66-L455`、`cli/index.py:L302-L708`、`bootstrap/provider_adapter.py:L313-L355` | `D1` / `D3` | `` `[P0]` `` | **`sdk/client_discovery.py` 混雜三條正交變更軸並重造 ~350 行底層核心契約**：單檔同時耦合 (1) 檔案系統防符號連結／`O_NOFOLLOW` 原語（`L66-L96`，重造 `core.filesystem.fs`）；(2) `tasks.index.json` v2 路由規格解析器（`L99-L293` 共 195 行，與 `cli/index.py` `ModuleTasksIndex.from_json_dict` + `to_route_specs` 雙軌維護）；(3) Tier-1 `.venv` SHA-256 身分雜湊與 `pyvenv.cfg` 隔離探測（`L296-L455` 共 160 行，手動重算 `{"canonical_pip_specs", "machine", "platform", "py_tag"}` 雜湊，重造 `core.packaging.env` 之 `env_resolve_manifest_specs` + `env_probe_ready_python`）。任一底層雜湊或索引欄位演進均會造成 `YscbClient` 與 `WorkspaceKernel` 行為靜默分裂。 | **`S6` + `S3`（正交軸拆解與單一 SSOT 下沉）**：(1) 於 `test_core_architecture.py` 允許已匯入 `vfs/storage/space` 之 `core.surface.sdk` 直接匯入同域底層 `core.filesystem.fs`；(2) 將純資料 `tasks.index.json -> tuple[TaskRouteSpec, ...]` 解析器與唯讀 Tier-1 `.venv` 就緒探測下沉至 `core.execution.runtime`／`core.packaging.env`（或共享純函式），使 `SdkWorkspaceModuleProvider` 與 `ModuleProviderAdapter` 共用唯一實作。 |
| `` `[P1-01]` `` | `sdk/client_discovery.py:L66-L68`、`bootstrap/contract_compiler.py:L489-L504`、`bootstrap/system_contracts.py:L409-L421`、`cli/progress.py:L36-L41` | `D2` | `` `[P1]` `` | **零增值 1 行轉發殼與重複微小包裝（`` `[Mode A]` `` 雙重驗證通過）**：(1) `is_symlink_or_reparse_path` 1 行直轉 `core.foundation.is_path_symlink_or_reparse`；(2) `_compile_tier1_tasks_index` 僅 1 呼叫端且只丟棄 `_run_contract_compile_subprocess` 後兩回傳值；(3) `bind_system_kernel` / `unbind_system_kernel` / `lookup_active_system_kernel` 為 `_SystemKernelRegistry` 1 行轉發殼且零跨子包呼叫；(4) `progress.stream_is_tty` 與 `caller_mode._safe_isatty` 完全重複。 | **`S2`（移除純轉發包裝並同步更新呼叫端）**：直接呼叫底層原語／公開 `SystemKernelRegistry` 與 `caller_mode.safe_stream_isatty`，同步更新 §2.3 所列呼叫端。 |
| `` `[P1-02]` `` | `bootstrap/__init__.py:L25-L327`、`cli/__init__.py:L11-L157`、`cli/notices.py:L41-L42`、`bootstrap/provider_adapter.py:L74-L75` | `D2` | `` `[P1]` `` | **子包門面過度匯出與預設 URL 雙重別名（`` `[Mode A]` `` 雙重驗證通過）**：(1) `bootstrap/__init__.py` 匯出之 60 個符號中有 **46 個**（含 `SystemKernelPort`、`ModuleProviderAdapter`、6 個 `*TaskGroup`、3 個註冊表函式、3 個貢獻／事件型別與 32 個 `*Input` DTO；且新增之 `DoctorInput` 亦未匯出，印證內部 DTO 無需掛上門面）全倉零跨子包引用；(2) `cli/__init__.py` 中 `PendingApprovalRecord`、`SecurityGateResult`、`CliKernelFactoryFn`、`CliInputStream`、`CliOutputStream`、`cli_redaction_flag_spec`、`compute_approval_args_hash` 共 **7 個**符號全倉零外部引用；(3) `CLI_DEFAULT_PROVIDER_URL` / `DEFAULT_PROVIDER_URL` 與 `CLI_DEFAULT_SELF_UPDATE_URL` / `DEFAULT_SELF_UPDATE_URL` 雙重別名並存。 | **`S6` / `S2`（門面精簡與常數單一化）**：於 `Mode A` 將 `bootstrap/__init__.py` 收斂至實際跨子包／測試使用之 14 個符號、自 `cli/__init__.py` 移除 7 個零外部引用符號，並將 `DEFAULT_PROVIDER_URL` 與 `DEFAULT_SELF_UPDATE_URL` 統一為單一正準常數（同步清理測試檔殘留未使用匯入）。 |
| `` `[P1-03]` `` | `yscb/source/core/core/surface/cli/parser.py:L925-L937`、`bootstrap/system_module.py:L258-L259,L286-L287` | `D2` / `D3` | `` `[P1]` `` | **不可達死碼分支（Unreachable Branches）**：(1) `parser.py` `_is_non_value_flag_token` 於 `L925-L937` 再次迴圈掃描 `task_entry.options` 之長短旗標，但 `explicit_choice_match=False` 時 `L891-L903` 已命中回傳，`explicit_choice_match=True` 時 `str`/`list[str]`（`L910`）與負數數值（`L917`）已提前回傳 `False`，而 `bool` 選項值不含前導 `-`，致 `L925-L937` 100% 不可達（僅 `L922-L923` 之 `-y`/`--yes` 可達）；(2) `system_module.py` 之 `set_dynamic_space`（`L258`）與 `clear_dynamic_space`（`L286`）在 `caller_mod != CORE_MODULE_ID and caller_mod != req.owner` 攔截後又重複檢查 `req.owner == CORE_MODULE_ID and caller_mod != CORE_MODULE_ID`，100% 不可達。 | **`S2` / `S3`（刪除死分支並提煉守衛）**：刪除 `parser.py:L925-L937` 重複迴圈；將動態空間擁有者權限檢查提煉為 `system_access.verify_dynamic_space_owner_access(req.owner)` 並刪除兩處不可達判斷。 |
| `` `[P1-04]` `` | `yscb/source/core/core/surface/cli/fast_session.py:L327-L668`、`bootstrap/lazy_sessions.py:L889-L1359` | `D3` | `` `[P1]` `` | **`FastHotCliSession` 與 `LazyCliKernelSession` 雙層熱 RPC 代理疊床架屋**：`cli/entrypoint.py:L1012` 將 `LazyCliKernelSession` 包在 `FastHotCliSession` 內；兩者各自維護一套 `CliDispatcherPort` 代理類別、各自實作 ~90 行 `try_fast_hot_invoke`（重複檢查環境傳播旗標、`daemon.json`、`daemon.enabled`、`validate_wire_json_object` 與 `invoke_ephemeral_daemon_rpc_for_entry`）、`_config_store_cache` 與 `_dialect` 狀態。當外層 `FastHotCliSession` 熱派發未命中而退回內層時，`LazyCliKernelSession` 竟會把同一套 `try_fast_hot_invoke` **重複執行第二次** 才實例化 `WorkspaceKernel`。 | **`S3`（單一熱路徑職責收斂）**：將 CLI 短連線熱 RPC 快速路徑唯一收斂於 `FastHotCliSession`（維持熱命中零 `bootstrap` 匯入），將 `LazyCliKernelSession` 瘦身為純粹的「前景 `core.daemon.start` 延遲接管＋`CoreSystemModule` 呈現層解析＋`WorkspaceKernel` 惰性建構器」。 |
| `` `[P1-05]` `` | `yscb/source/core/core/surface/sdk/declarative.py:L557-L702,L1057-L1142`、`cli/index_compiler.py:L90-L345`、`cli/index.py:L349-L388` | `D3` | `` `[P1]` `` | **SDK 宣告式標註拆解與 CLI 索引編譯器跨子包重複 ~180 行（外加同檔泛型／具象分支重複）**：`cli/index_compiler.py` 已匯入 `core.surface.sdk`，卻重新實作 `_unwrap_field_type_and_marker`（同 `declarative._unwrap_cli_dto_field`）、`_substitute_typevars`（同 `_subst_generic_typevars`）及 Choice 同質性與旗標碰撞檢查（連同 `IndexedTaskEntry.__post_init__` 形成三處重複驗證）；且 `declarative.py:L1094-L1142` `_assert_frozen_slots_dataclass_tree` 之泛型分支與具象分支逐行重複 `frozen`/`__slots__`/`__dictoffset__` 遞迴檢查。 | **`S3`（型別內省管線去重）**：於 `declarative.py` 合併 `_assert_frozen_slots_dataclass_tree` 為單一 `(dc_cls, subst_map)` 流程，並由 `sdk.advanced` 暴露正規化 CLI DTO 欄位規格提取器供 `cli/index_compiler.py` 直接複用，消除雙軌同步風險。 |
| `` `[P1-06]` `` | `sdk/client_support.py`、`cli/render.py`、`cli/fast_session.py`、`cli/index.py`、`cli/notices.py`、`cli/security_policy.py`、`bootstrap/provider_adapter.py`、`bootstrap/space_sync.py`、`bootstrap/system_pkg_ops.py`、`bootstrap/contract_compiler.py` | `D3` | `` `[P1]` `` | **跨子包組態解碼、索引快取、漂移偵測與子行程協定樣板重複**：(1) `FlightLogConfig` 解碼重複 3 次（`client_support.py:L181`、`render.py:L310`、`provider_adapter.py:L503`）；(2) `DaemonConnectionConfig` 啟用判定重複 2 次（`fast_session.py:L297` vs `provider_adapter.py:L517`）；(3) 未就緒 Tier-1 哨兵路徑與 `{"storage","config"}` 唯讀授權過濾各重複 2 次；(4) `provider_adapter.py:L327-L340` 內嵌重複同檔 `L182` 之 `load_valid_disk_tasks_index`；(5) `space_sync.py:L502-L550` 與 `system_pkg_ops.py:L417-L448` 重複 daemon 靜止後 `CONTROL_STOP/RESUME/RELOAD` 狀態機；(6) `contract_compiler.py:L394-L455` 與 `system_pkg_ops.py:L262-L376` 重複 `os.dup(1)/os.dup2(2,1)` 子行程 JSON 協定執行器；(7) `cli/index.py` `load_all`（`L748`）與 `load_for_argv`（`L885`）重複 45 行快取指紋與集合互斥驗證；(8) `cli/notices.py:L148-L258` `detect_module_drift_fast`（111L）與 `ConfigStore.detect_installed_module_drift` 雙軌實作；(9) 點分組態鍵查表與 `TRUTHY_ENV_VALUES` 重複散落於 `security_policy.py`、`client.py`、`system_access.py`。 | **`S3`（共用純函式下沉與內部提取）**：將 `FlightLogConfig`／點分鍵查表／`TRUTHY_ENV_VALUES` 下沉至 `core.foundation`，將無狀態 `detect_installed_module_drift_from_docs` 下沉至 `core.metadata.config`，於 `cli/index.py` 提煉 `_read_verified_index_cache_doc`，於 `provider_adapter.py:L327` 直接呼叫 `load_valid_disk_tasks_index`，並於 `bootstrap` 共用單一 daemon 靜止恢復輔助函式與子行程 JSON 執行器。 |
| `` `[P1-07]` `` | `bootstrap/factory.py:L256-L523`、`lazy_sessions.py:L238-L429`、`system_pkg_ops.py:L503-L681,L1079-L1378`、`contract_compiler.py:L1039-L1438`、`system_access.py:L112-L167,L438-L578`、`cli/parser.py:L476-L593,L1000-L1173,L1291-L1415`、`cli/entrypoint.py:L866-L1128` | `D3` / `D1` | `` `[P1]` `` | **超長多階段程序與 `>3` 層深層箭頭巢狀（違反 SLAP）**：(1) `WorkspaceKernel.__init__`（268L）混雜欄位初始化、組態/VFS、SQLite、索引探測、派發器組裝與手寫多層回滾；(2) `ChildKernelPool.resolve_child`（192L，5 層巢狀，且 `L323` 與 `L370` 兩度重複 2.0s 退役／驅逐分支）；(3) `PackageTaskGroup.doctor`（300L）與 `_execute_package_transaction_locked`（179L，5 層巢狀＋`L630-L658` 連續 6 段 `try...except Exception: pass` 回滾吞錯）；(4) `compile_module_source_contracts_impl`（207L）與 `ensure_installed_tasks_indices_impl`（171L，5 層巢狀）；(5) `verify_file_lock_target_access` 與 `filter_caller_diff_batch`（5 層巢狀）；(6) `parser.py` `_parse_task_tokens`（174L）與 `build_cli_command_tree`（5 層巢狀）；(7) `entrypoint.main`（263L，重複 3 段例外退出格式化）。 | **`S1` + `S4`（依抽象層級垂直拆段與衛句攤平）**：嚴守 No-Split Gate #1 不跨檔拆散共享鎖類別，改於同類別／同模組內按階段提煉具名私有方法（如 `WorkspaceKernel` 結合 `LifoResourceStack` 分段初始化、`doctor` 拆分為核心靜態檢查與並行模組探針、`_execute_package_transaction_locked` 提煉 `_rollback_failed_migration` 並彙整回滾診斷、`system_access` 與 `parser` 以早退衛句壓平至 `<=3` 層）。 |
| `` `[P1-08]` `` | `cli/entrypoint.py:L614,L812`、`cli/render.py:L389,L435`、`cli/approval.py:L188-L265,L336`、`cli/security_policy.py:L38-L77`、`bootstrap/space_sync.py:L377,L716,L860`、`bootstrap/lazy_sessions.py:L238` | `D4` / `D3` | `` `[P1]` `` | **10–15 參數巨型函式簽章、手寫非 Dataclass 快照與重複鎖樣板**：`_finalize_cli_flight_logs`（15 參數）、`build_space_and_services_bundle`（15 參數）、`emit_pre_dispatch_error`（14 參數）、`evaluate_security_gate`（13 參數）、`_seed_bootstrap_profiler_and_daily_in`（12 參數）、`record_pre_dispatch_failure`（11 參數）、`sync_gitignore_and_readonly_impl`（11 參數）、`ChildKernelPool.resolve_child`（11 參數）、`teardown_kernel_resources`（10 參數）；另 `CliSecurityPolicySnapshot` 手寫 10 參數可變 `__init__`，且 `ApprovalTokenStore` 於 `issue_token`/`consume_token` 重複 `FileLock.acquire -> try/finally release`。 | **`S5` + `S3`（結構化上下文封裝與鎖資源管理）**：引入 `@dataclass(frozen=True, slots=True)` 上下文值物件（`_CliFlightSession`、`PreDispatchFailureContext`、`SecurityGateContext`、`SpaceBundleDeps`）；將 `CliSecurityPolicySnapshot` 改為 `frozen=True, slots=True` dataclass；於 `ApprovalTokenStore` 提煉 `@contextmanager def _acquire_store_lock(self)`。 |
| `` `[P2-01]` `` | `yscb/source/core/core/surface/sdk/__init__.py:L1` | `D5` | `` `[P2]` `` | **門面 Docstring 符號計數過時**：首行寫「主SDK 60符號門面」，實際 `__all__` 已擴充為 **63** 符號（見 `test_surface_sdk.py:L751`）。 | 更新 docstring 為「主 SDK 門面」（不硬編碼易過時數字或同步改為 63）。 |
| `` `[P2-02]` `` | `lazy_sessions.py:L211,L327,L376`、`factory.py:L318-L322,L555,L560`、`contract_compiler.py:L415`、`system_pkg_ops.py:L341`、`cli/index.py:L939`、`cli/parser.py:L480` | `D5` | `` `[P2]` `` | **散落魔術常數與雙處硬編碼保留命令集合**：`2.0` 秒退役冷卻期、`120.0`/`30.0` 秒鎖逾時、`32`/`64` 退役掛載上限、`15.0`/`120.0` 秒子行程逾時，以及 `{"init", "self-update"}` 於 `cli/index.py` 與 `cli/parser.py` 兩處硬編碼。 | 提煉具名 `Final` 常數（如 `_RETIRED_KERNEL_COOLDOWN_SEC: Final[float] = 2.0`、`LAUNCHER_RESERVED_ROOT_COMMANDS: Final[frozenset[str]]`）。 |
| `` `[P2-03]` `` | `bootstrap/system_module.py:L432-L563`、`bootstrap/system_access.py:L455,L671` | `D3` | `` `[P2]` `` | **單筆與批次系統任務微小重複及 `list.pop(0)` 佇列**：`list_space_files`/`_batch`、`diff_space`/`_batch`、`resolve_space_uri`/`s` 單筆與批次核心步驟重複；`system_access.py` 兩處 BFS 以 `list.pop(0)`（$O(N)$）作為佇列。 | 提煉共用單空間解析輔助函式（保留空輸入與跨工作區邊界語意），並將 BFS 佇列改為 `collections.deque.popleft()`。 |

### 2.3 Mode A 雙重驗證（`ast refs` + `ast grep`）與同步更新清單 (Callers to Update in Sync)

依據 `Mode A` 與死碼雙重驗證門檻，所有建議刪除或收斂之符號均已完成全倉（685 檔）`python yscb.py ast refs` 與 `python yscb.py ast grep` 交叉清點，應同步更新之精確呼叫端（Callers to Update in Sync）如下：

1. **`sdk/client_discovery.py:L66-L68` `is_symlink_or_reparse_path`（1 行轉發殼，`` `[P1-01]` ``）**：
   - **雙重驗證**：`ast refs` 命中 12 個符號（3 檔）；`ast grep` 命中 3 個 `sdk` 檔（另 `yscb/source/dev/dev/testing/sandbox.py` 之同名私有 `_is_symlink_or_reparse_path` 互不相干）。
   - **Callers to Update in Sync**：改為直接呼叫 `core.foundation.is_path_symlink_or_reparse`，並更新 `yscb/source/core/core/surface/sdk/client_discovery.py:L79,L86,L346,L349,L374,L463,L467,L470,L479,L493,L505,L519,L537,L551,L562,L572,L578,L587,L595,L620,L623,L634,L660`、`yscb/source/core/core/surface/sdk/client.py:L53,L235`、`yscb/source/core/core/surface/sdk/client_support.py:L59,L288`。
2. **`bootstrap/contract_compiler.py:L489-L504` `_compile_tier1_tasks_index`（1 行丟值轉發殼，`` `[P1-01]` ``）**：
   - **雙重驗證**：`ast refs` 僅 1 呼叫端，`ast grep` 全倉僅同檔 2 處命中。
   - **Callers to Update in Sync**：於 `yscb/source/core/core/surface/bootstrap/contract_compiler.py:L1388` 直接解構 `probed, _, _ = _run_contract_compile_subprocess(...)` 後刪除 `_compile_tier1_tasks_index`。
3. **`bootstrap/system_contracts.py:L409-L421` `bind_system_kernel` / `unbind_system_kernel` / `lookup_active_system_kernel`（1 行轉發殼，`` `[P1-01]` ``）**：
   - **雙重驗證**：`ast refs` 與 `ast grep` 均證實全倉零跨子包呼叫（僅 `bootstrap/` 內部 4 檔引用）。
   - **Callers to Update in Sync**：將 `system_contracts.py:L311` `_SystemKernelRegistry` 公開為 `SystemKernelRegistry`，更新 `yscb/source/core/core/surface/bootstrap/factory.py:L133-L134,L491,L496,L1457`、`yscb/source/core/core/surface/bootstrap/lazy_sessions.py:L102-L103,L164,L331,L383`，並自 `yscb/source/core/core/surface/bootstrap/__init__.py:L97-L99,L187-L189,L324-L326` 移除該 3 函式。
4. **`cli/progress.py:L36-L41` `stream_is_tty`（與 `caller_mode._safe_isatty` 重複，`` `[P1-01]` ``）**：
   - **雙重驗證**：`ast refs` 與 `ast grep` 全倉僅 3 檔命中。
   - **Callers to Update in Sync**：於 `yscb/source/core/core/surface/cli/caller_mode.py:L81` 公開 `safe_stream_isatty`，並更新 `yscb/source/core/core/surface/cli/progress.py:L36,L199`、`yscb/source/core/core/surface/cli/entrypoint.py:L81,L403` 及 `yscb/source/core/tests/test_surface_cli.py:L50,L511`。
5. **`cli/__init__.py` 7 個零外部引用匯出（`` `[P1-02]` ``）**：
   - **雙重驗證**：`PendingApprovalRecord`、`SecurityGateResult`、`CliKernelFactoryFn`、`CliInputStream`、`CliOutputStream`、`cli_redaction_flag_spec`、`compute_approval_args_hash` 經 `ast refs` 與 `ast grep` 驗證在 `cli/` 子包外 **零程式碼引用**（`cli/` 內部皆直接由 `core.surface.cli.<submod>` 匯入；僅 `docs/core/surface.md:L82` 文字提及 `compute_approval_args_hash`）。
   - **Callers to Update in Sync**：自 `yscb/source/core/core/surface/cli/__init__.py` 之 `TYPE_CHECKING`、`_LAZY_EXPORTS` 與 `__all__` 三處同步移除（零外部程式碼需修改）。
6. **`bootstrap/__init__.py` 46 個零外部引用匯出與預設 URL 雙重別名收斂（`` `[P1-02]` ``）**：
   - **雙重驗證**：全倉 `ast grep "from core.surface.bootstrap import"` 僅命中 14 檔（`bootstrap` 內部子行程片段 2 檔、`core/tests/` 11 檔、`dev/tests/test_builder.py:L10` 1 檔）。扣除實際被跨檔引用之 14 個符號（`WorkspaceKernel`、`WorkspaceKernelFactory`、`CoreSystemModule`、`SystemResultView`、`DEFAULT_PROVIDER_URL`、`DEFAULT_SELF_UPDATE_URL`、`CompileContractsOutput`、`DaemonStartInput`、`TasksListInput`、`ConfigGetInput`、`ConfigSetInput`、`ClearDynamicSpaceInput`、`SetDynamicSpaceInput`、`SpaceAckCursorInput`、`SpaceScanInput`），其餘 **45–46 個** `*TaskGroup`、`SystemKernelPort`、`ModuleProviderAdapter`、貢獻／事件 Payload 與 `*Input` DTO 全倉零外部匯入。
   - **Callers to Update in Sync**：
     - 精簡 `yscb/source/core/core/surface/bootstrap/__init__.py` 之 `TYPE_CHECKING`、`_LAZY_EXPORTS` 與 `__all__`；
     - 清理 `yscb/source/core/tests/test_surface_sdk.py:L56-L65`（整塊未使用之 `from core.surface.bootstrap import ...` 殘留匯入）；
     - 統一預設 URL 常數為 `DEFAULT_PROVIDER_URL` 與 `DEFAULT_SELF_UPDATE_URL`（下沉至 `core.foundation` 或保留單一名稱），同步更新 `yscb/source/core/core/surface/cli/notices.py:L41-L42,L63,L107`、`yscb/source/core/core/surface/cli/__init__.py:L32-L33,L67-L68,L120-L121`、`yscb/source/core/core/surface/bootstrap/provider_adapter.py:L66-L67,L74-L75`、`yscb/source/core/core/surface/bootstrap/system_pkg_ops.py:L79,L910` 及 `yscb/source/core/tests/test_launcher_audit.py:L179-L191`。

### 2.4 三大禁拆閘門遵循與候選問題反證排除 (Three No-Split Gates & Falsification)

為防止無效碎裂重構（Over-Splitting），本審計對高行數模組與特殊機制逐一執行反證檢驗：

1. **命中 `S6` No-Split Gate #1（共享鎖狀態機禁拆）**：
   - `bootstrap/factory.py` `WorkspaceKernel`（類別長 1,226L）：所有熱重載、套件交易、空間同步與關閉方法皆共享 `_reload_lock`、`_installer_lock_guard`、`_space_sync_lock_guard` 及退役資源清單（`_retired_storage_factories` / `_retired_vfs_mounts`）。跨檔拆分將迫使私有鎖與半初始化狀態外洩，故嚴禁跨檔拆類別，僅以 `S1` 於類別內提煉分段初始化與輔助方法。
   - `sdk/client.py` `YscbClient`（772L）：所有連線、重試與背景磁碟重掃嚴格圍繞 `_disk_sync_lock -> _lifecycle_cond` 雙層鎖階層運轉，屬單一連線狀態機，應維持單檔。
2. **命中 `S6` No-Split Gate #2（單一累積器／內聚純管線禁拆）**：
   - `cli/parser.py`（1,485L，圍繞 `CliCommandTree` 與選項規格之零匯入上下文解析管線）、`sdk/declarative.py`（1,648L，圍繞 `_ModuleMeta` 與 `_SdkStateRegistry` 之宣告式編譯 DSL）、`bootstrap/system_render.py`（791L，無狀態系統任務人類可讀表格分派器）：各自僅隨單一規格軸演進，純因行數超過千行而拆檔只會製造跨檔私有符號傳遞，故維持現有檔案邊界。
3. **候選問題反證排除（Falsified Candidates）**：
   - **`sdk/declarative.py:L472-L488` `_resolve_method_hints` 之 `inspect.currentframe()` 走訪**：非 `DN-01` 呼叫端堆疊攔截黑魔法；其僅於 `from __future__ import annotations` 搭配函式區域內部類別引發 `NameError` 時作為 `typing.get_type_hints` 之區域命名空間補救（限 64 幀且比對 `f_file == target_file`，絕不用於權限判定），確認合規。
   - **`cli/notices.py:L103` 方法內延遲匯入 `core.packaging.installer`**：屬 `test_core_architecture.py:L766` 明文列管之 12 小時更新檢查冷路徑隔離設計，非循環依賴遮羞布，確認合規。
   - **`tests/_boot.py:L435-L485` `cli_oneshot_main`**：靜態 `ast refs` 雖僅見 `_boot.py:L522` 引用，但經雙重驗證 `ast grep -g "--cli-oneshot"` 實證命中 `yscb/source/core/tests/_e2e_harness.py:L230` 與 `yscb/source/core/tests/test_rc_e2e_b.py:L149,L473` 之子行程 CLI 呼叫，**反證排除死碼誤判**（不得直接刪除，應隨 E2E 測試底座整併處理）。

### 2.5 測試套件審計（`T-01–T-06`）與 1:1 檔案／方法級整併藍圖

#### 2.5.1 檔案級 1:1 整併對照表（4 檔：`Keep: 4`、`Merge: 0`、`Delete: 0`）

| 既有測試檔案 | 行數 / 方法數 | 處置動作 | 目標歸屬檔案（1:1 擁有權） | 核心診斷摘要 (`T-01–T-06`) |
| :--- | ---: | :---: | :--- | :--- |
| `yscb/source/core/tests/_boot.py` | 536L（共享子行程底座） | **Keep** | `yscb/source/core/tests/_boot.py` | 實際上零匯入 `core.surface.*`，純供 `test_runtime_daemon_*` 與 `test_rc_e2e_*` 啟動 `WorkspaceDaemon`/`RuntimeDispatcher` 子行程。命中 `` `[T-04]` ``（`L266` 硬編碼下游 `dedicated_gdrive_venv`）、`` `[T-02]` ``（自建私有 `routes.json` 路由規格與正式 `tasks.index.json` 雙軌）及 `` `[T-01]` ``（4 處 `except Exception: pass` 靜默吞沒損毀 JSON）。 |
| `yscb/source/core/tests/test_surface_bootstrap.py` | 2,557L / 19 `test_*` | **Keep** | `yscb/source/core/tests/test_surface_bootstrap.py`（跨層案例遷出至對應 1:1 測試檔） | 命中 `` `[T-02]` ``（`L16,L1119,L1390` 三度重複匯入 `LogicalTestFixture`；`L109` 跨測試檔匯入私有 `test_vfs._provision_vfs_hub`；`_verify_business_module_host_surface_reentry_guard` 混塞 7 個跨 `cli`/`sdk`/`execution`/`bootstrap` 主題；殘留 `_a3_a4`/`_c1`/`_p1`/`_r1b`/`w11_bug_ws` 票號命名）與跨層錯置（2 個純底層測試未經 `WorkspaceKernel` 卻放此檔）。 |
| `yscb/source/core/tests/test_surface_cli.py` | 1,224L / 14 `test_*` | **Keep** | `yscb/source/core/tests/test_surface_cli.py`（啟動器案例遷往 `test_launcher_audit.py`） | 命中 `` `[T-02]` ``（`CliProgressRenderer` 被拆為 6 個微型測試方法；頂層殘留 `SemVer4`/`extract_global_flags`/`resolve_cli_invocation`/`Arg`/`Option` 未使用匯入與 `w12_shared_alias_ws`/`w16_sec_ws` 波次命名）、`` `[T-04]` ``（`L880-L989` 動態載入根目錄 `yscb.py` 測啟動器，越界耦合）及嚴重 `` `[T-06]` ``（`caller_mode`、`approval`、`parser` 負向邊界在單元測試檔零直接覆蓋，過度依賴慢速子行程 E2E）。 |
| `yscb/source/core/tests/test_surface_sdk.py` | 2,796L / 14 `test_*` | **Keep** | `yscb/source/core/tests/test_surface_sdk.py`（`codec` 底層斷言遷往 `test_foundation.py`） | 命中 `` `[T-02]` ``（`L23-L68,L129` 殘留約 35 個早期拆檔遺留之未使用 `cli`/`bootstrap`/`execution` 匯入；殘留 `test_wave12_sdk_extensions`/`_Wave12StorageAndMigrateModule` 波次命名；`L2570-L2748` 直接測 `core.foundation.codec._*` 私有函式）及 `` `[T-03]` ``（`L752` 硬編碼 `len(sdk_adv.__all__) == 46` 與 `L2200` 測試 `bootstrap` `Space*Input` DTO，需與 `Mode A` 門面清理同步）。 |

#### 2.5.2 方法／元件級 1:1 整併與遷移明細表（Part A：`_boot.py` 與 `test_surface_bootstrap.py`）

| 檔案與方法／元件 (`symbol [lines]`) | 異味標籤 | 處置動作 | 目標歸屬與整併說明 |
| :--- | :---: | :---: | :--- |
| `_boot.py::FileConfigView` / `FileEchoLedger` / `ManifestModuleProvider` `[L74-L250]` | `` `[T-01]` `` / `` `[T-02]` `` | **Keep & Tighten** | 保留於 `_boot.py`；移除 `L108,L125,L229` 吞沒 JSON 解析錯誤之 `except Exception: pass`，避免測試夾具拼寫錯誤被靜默掩蓋。 |
| `_boot.py::resolve_dedicated_venv_py` `[L266-L272]` | `` `[T-04]` `` | **Decouple** | 解除對下游業務模組名稱 `dedicated_gdrive_venv` 之反向硬編碼耦合（與 `_paths.py` 同步改為通用測試沙箱 venv 探測）。 |
| `_boot.py::build_dispatcher_for_workspace` / `daemon_process_main` / `cli_oneshot_main` / `_main` `[L311-L532]` | `` `[T-02]` `` | **Keep** | 保留供 `SingleFlightDaemonSpawner`（`--daemon-entry`）與 `_e2e_harness.py:L230` / `test_rc_e2e_b.py`（`--cli-oneshot`）呼叫；移除 `L380` 吞錯樣板。 |
| `test_surface_bootstrap.py::test_business_module_host_surface_reentry_guard`（委派 `_verify_business_module_host_surface_reentry_guard` `[L146-L471,L1489]`） | `` `[T-02]` `` | **Split by Domain** | 拆解 7 合 1 大雜燴：(1) `extract_global_flags` `WeakKeyDictionary` 測試遷入 `test_surface_cli.py`；(2) `@task` async 拒絕與 `@on_migrate` 反轉簽章測試遷入 `test_surface_sdk.py`；(3) `DeferredBackgroundSubscriberBatch` 單元測試遷入 `test_execution_core.py`；(4) 跨工作區 `YscbClient` 與 `core.contributes.check` 隔離測試留於本檔並去除 `w11_bug_ws` 波次命名。 |
| `test_surface_bootstrap.py::test_space_scan_and_diff_deleted_space_path` `[L476-L523,L1492]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證已刪除空間路徑之 `space.scan`/`diff` 契約）。 |
| `test_surface_bootstrap.py::test_union_config_visibility_and_scan` `[L526-L851,L1495]` | `` `[T-02]` `` | **Keep & Rename** | 留於本檔；將輔助函式 `_verify_a3_a4_union_config_visibility_and_scan` 去除票號前綴 `_a3_a4_`。 |
| `test_surface_bootstrap.py::test_core_compile_contracts_from_disk_source` `[L854-L955,L1498]` | `` `[T-02]` `` | **Keep & Extend** | 留於本檔；去除 `_c1_` 票號前綴，並擴充驗證 `` `[P0-02]` `` 修復後 `CoreSystemModule` / `_CustomizedYscbModule` 之契約提取非空。 |
| `test_surface_bootstrap.py::test_daemon_ttl_protocol_check_and_core_self_migrate` `[L958-L1115,L1501]` | `` `[T-02]` `` | **Keep & Rename** | 留於本檔；去除 `_p1_` 票號前綴與 `L1119` 重複之 `from dev.testing import LogicalTestFixture`。 |
| `test_surface_bootstrap.py::test_authorized_readonly_and_contributed_yscb_subpath` `[L1123-L1227,L1504]` | `` `[T-02]` `` / `` `[T-04]` `` | **Relocate** | 全程僅測 `ctb_check_contributed_target_uri` 與 `SpaceRegistry.build_stateless_readonly_matcher`（零 `bootstrap` 呼叫）→ 遷回底層 `test_metadata_contributes.py` / `test_space.py` 並去除 `_r1b_` 票號前綴。 |
| `test_surface_bootstrap.py::test_storage_grant_core_protection_and_readonly_filter` `[L1232-L1387,L1507]` | `` `[T-02]` `` | **Keep** | 留於本檔；將 `_provision_vfs_hub` 改由共用測試夾具提供並移除 `L1390` 重複 `LogicalTestFixture` 匯入。 |
| `test_surface_bootstrap.py::test_vfs_access_policy_config_driven` `[L1394-L1483,L1510]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證 `WorkspaceKernel` 組態驅動 VFS 存取策略與熱重載）。 |
| `test_surface_bootstrap.py::test_corrupt_security_layer_fail_closed_and_space_sync_none_rpc` `[L1513-L1547]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證損毀安全組態層 fail-closed 與 `space_sync` 空 RPC 回應）。 |
| `test_surface_bootstrap.py::test_config_inspect_dual_layer_provenance_and_isolation` `[L1550-L1608]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證雙層組態溯源、密鑰遮罩與跨模組隔離）。 |
| `test_surface_bootstrap.py::test_core_config_set_ref_and_controlled_tty_io` `[L1610-L1682]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證 `core.config.set` 強型別寫入與受控 TTY I/O 守衛）。 |
| `test_surface_bootstrap.py::test_cross_workspace_compile_contracts_doctor_and_diff_deleted_visibility` `[L1684-L1837]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證跨工作區 `compile_contracts`、`doctor` 與刪除差異可見性）。 |
| `test_surface_bootstrap.py::test_runtime_envelope_enrichment_and_sdk_clean_decode` `[L1839-L1905]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證系統任務 `_presentation` 封裝與 SDK 呼叫端純淨解碼）。 |
| `test_surface_bootstrap.py::test_core_space_scan_and_reload_emit_structured_progress` `[L1907-L1958]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證 `space.scan`、`reload` 與巢狀子任務進度事件流）。 |
| `test_surface_bootstrap.py::test_core_status_cold_only_and_three_state_daemon_render` `[L1960-L2079]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證 `core.status` `COLD_ONLY` 與三態 daemon 狀態渲染）。 |
| `test_surface_bootstrap.py::test_health_checks_extension_and_doctor_two_phase` `[L2081-L2161]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證 `core.health_checks` 擴充點與兩階段 `doctor`）。 |
| `test_surface_bootstrap.py::test_run_process_normal_exit_drains_full_output_without_truncation` `[L2163-L2234]` | `` `[T-02]` `` | **Relocate** | 測試標的為 `TaskContext.run_process` 大輸出管道排空，屬 `core.execution.runtime` 職責 → 遷入 `test_execution_core.py`（改用 `InMemoryModule` 免除 `WorkspaceKernelFactory` 開銷）。 |
| `test_surface_bootstrap.py::test_contract_compiler_bounded_cache_locked_and_unlocked_equivalence` `[L2236-L2433]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證 `contract_compiler` 有界快取與鎖狀態等價性）。 |
| `test_surface_bootstrap.py::test_doctor_parallel_probes_deterministic_order_and_tls_propagation` `[L2435-L2555]` | — | **Keep** | 留於 `test_surface_bootstrap.py`（驗證 `doctor` 並行探針決定性排序與 TLS 追蹤上下文傳遞）。 |

#### 2.5.3 方法級 1:1 整併與遷移明細表（Part B：`test_surface_cli.py` 與 `test_surface_sdk.py`）

| 檔案與測試方法 (`symbol [lines]`) | 異味標籤 | 處置動作 | 目標歸屬與整併說明 |
| :--- | :---: | :---: | :--- |
| `test_surface_cli.py::test_group_summaries_and_help_rendering` `[L255-L256]`（委派 `_verify_group_summaries_and_help_rendering` `[L90-L249]`） | — | **Keep** | 留於 `test_surface_cli.py`（驗證 `group_summaries` 編譯與 `HelpRenderer` 渲染）；一併清理頂層未使用匯入（`SemVer4`、`extract_global_flags`、`resolve_cli_invocation`、`Arg`、`Option`）。 |
| `test_surface_cli.py::test_workspace_tasks_index_load_for_argv_precedence_and_alias_collision` `[L258-L330]` | — | **Keep** | 留於 `test_surface_cli.py`（驗證 `load_for_argv` 正準優先序與共享別名回退）。 |
| `test_surface_cli.py::test_shared_alias_gated_command_uses_canonical_module_id` `[L333-L432]` | `` `[T-02]` `` | **Keep & Clean** | 留於本檔；將臨時工作區目錄 `w12_shared_alias_ws` 去波次命名。 |
| `test_surface_cli.py::test_cli_security_policy_type_corruption_fail_closed_and_ci_message` `[L435-L506]` | `` `[T-02]` `` | **Keep & Clean** | 留於本檔；將臨時工作區目錄 `w16_sec_ws` 去波次命名。 |
| `test_surface_cli.py::test_human_tty_anti_flicker_delay_produces_empty_stream` `[L509-L533]`、`test_human_tty_single_line_overwrite_breadcrumb_bar_and_clear_on_close` `[L535-L616]`、`test_human_tty_silent_heartbeat_and_width_truncation` `[L618-L646]` | `` `[T-02]` `` | **Merge (3 -> 1)** | 合併為 `test_surface_cli.py::test_progress_renderer_human_tty_lifecycle`（共享 `_SignalingStream` 夾具驗證防閃爍延遲、單行 `\r\x1b[2K` 覆寫、心跳節流與寬度截斷）。 |
| `test_surface_cli.py::test_non_tty_modes_latest_wins_zero_cr_and_zero_spam` `[L648-L690]`、`test_non_tty_short_task_silent_fallback_and_disabled` `[L692-L729]`、`test_broken_stream_never_raises` `[L731-L750]` | `` `[T-02]` `` | **Merge (3 -> 1)** | 合併為 `test_surface_cli.py::test_progress_renderer_non_tty_and_broken_stream_isolation`（集中驗證非 TTY 節流靜默與斷管容錯）。 |
| `test_surface_cli.py::test_downstream_ux_restore_default_drift_and_diagnostics` `[L752-L877]` | `` `[T-02]` `` | **Split by Layer** | `L752-L826`（`HelpRenderer` + `compile_tasks_index` 驗證）留於本檔；`L827-L877` 直接測試 `bootstrap.system_render` 之 `_render_workspace_status` / `_render_daemon_status` 遷入 `test_surface_bootstrap.py`。 |
| `test_surface_cli.py::test_lazy_env_verify_stamp_and_auto_restore` `[L880-L989]` | `` `[T-04]` `` | **Relocate** | 透過 `importlib.util.spec_from_file_location` 載入根啟動器 `yscb.py` 測試 `_maybe_lazy_verify_and_auto_restore`，零 `core.surface.cli` 覆蓋 → 遷入 `yscb/source/core/tests/test_launcher_audit.py`。 |
| `test_surface_cli.py::test_detect_module_drift_fast_and_emit_notice` `[L991-L1057]` | — | **Keep** | 留於 `test_surface_cli.py`（驗證快速漂移偵測與 stderr 一次性提示）。 |
| `test_surface_cli.py::test_fast_hot_cli_session_and_wrapper` `[L1059-L1224]` | — | **Keep** | 留於 `test_surface_cli.py`（驗證 `FastHotCliSession` 旁路、傳播回退與 `close()` 清理）。 |
| `test_surface_sdk.py::test_facade_and_zero_leak` `[L653-L781,L2756]` | `` `[T-02]` `` / `` `[T-03]` `` | **Keep & Sync** | 留於 `test_surface_sdk.py`；清理頂層 `L23-L68,L129` 共 ~35 個拆檔殘留未使用匯入，並隨 `` `[P0-01]` `` 擴充斷言 `sdk.advanced` 之 PEP 562 冷匯入零副作用。 |
| `test_surface_sdk.py::test_secret_field_and_presentation_ssot` `[L2424-L2460,L2759]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證 `SecretField` 不可選預設值拒絕與遮罩渲染契約）。 |
| `test_surface_sdk.py::test_declarative_metadata_and_stacking` `[L784-L868,L2762]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證 `@task` / `@on_event` / `@periodic` 元資料編譯與疊加）。 |
| `test_surface_sdk.py::test_compile_time_validation` `[L871-L1035,L2765]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證宣告期 DTO 凍結、旗標衝突與保留字攔截）。 |
| `test_surface_sdk.py::test_dual_track_rendering` `[L1038-L1101,L2768]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證雙軌人類／JSON 呈現契約）。 |
| `test_surface_sdk.py::test_lifecycle_and_lifo_isolation` `[L1104-L1203,L2771]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證 `on_init`/`on_warmup`/`on_close` 與 LIFO 資源隔離）。 |
| `test_surface_sdk.py::test_in_memory_and_client_e2e` `[L1206-L1579,L2774]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證 `InMemoryModule` 與 `YscbClient` 本地／熱／冷路由）。 |
| `test_surface_sdk.py::test_wave12_sdk_extensions` `[L1630-L2091,L2777]` | `` `[T-02]` `` | **Keep & Rename** | 留於本檔；將方法與模組 `_Wave12StorageAndMigrateModule`（`w12mod`）更名為領域語意名稱 `test_sdk_storage_migrate_and_cli_dto_constraints`。 |
| `test_surface_sdk.py::test_taskgroup_parent_module_and_new_contracts` `[L2163-L2234,L2780]` | `` `[T-02]` `` / `` `[T-03]` `` | **Split Tail** | `TaskGroup` 父模組共享狀態測試留於本檔；末尾 `L2200-L2234` 對 `bootstrap` `Space*Input` DTO 預設值之斷言遷回 `test_surface_bootstrap.py`。 |
| `test_surface_sdk.py::test_sdk_profiler_contracts` `[L2283-L2306,L2783]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證 `TaskContext.profiler` 與生命週期 span 階層）。 |
| `test_surface_sdk.py::test_sdk_ergonomics_taskref_group_and_equivalence` `[L2371-L2421,L2786]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證強型別 `TaskRef`、`TaskGroup[M]` 與無 mapper 事件訂閱）。 |
| `test_surface_sdk.py::test_standalone_module_env_context_lifo` `[L2463-L2501,L2789]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證 `open_standalone_module_env` 獨立 LIFO 關閉與跨工作區防呆）。 |
| `test_surface_sdk.py::test_bare_task_overload_and_concurrent_core_bind` `[L2504-L2564,L2792]` | — | **Keep** | 留於 `test_surface_sdk.py`（驗證無括號 `@task` 與多執行緒並行 `YscbClient` 綁定）。 |
| `test_surface_sdk.py::test_py314_jsonvalue_typealias_and_pep649_annotations` `[L2570-L2748,L2795]` | `` `[T-02]` `` | **Split by Domain** | `L2626-L2748`（SDK `@task` 拒絕裸 `JsonValue` 與 PEP 649 延遲標註相容性）留於本檔；`L2575-L2625` 直接呼叫 `core.foundation.codec._*` 私有內部函式之單元斷言遷入 `test_foundation.py`。 |

#### 2.5.4 缺失負向與邊界測試補強規格（`` `[T-06]` `` Negative & Boundary Gaps）

1. **`ET-SURF-01`（`test_surface_cli.py` — `caller_mode.py` 五層防降級單元測試）**：補齊 `detect_caller_environment` 在 `AI_AGENT` 環境變數、CI 環境、`TERM=dumb`、單側 stdin/stdout 非 TTY 下強制覆寫 `YSCB_CALLER_MODE=human` 之防偽造矩陣，以及未知 `YSCB_CALLER_MODE` 回退探測。
2. **`ET-SURF-02`（`test_surface_cli.py` — `ApprovalTokenStore` 與 `evaluate_security_gate` 即焚契約）**：直接驗證單次消費即焚、TTL 逾期失效、`args_hash` 參數竄改時立即銷毀原權杖、`CRITICAL` 等級於非 `HUMAN_TTY` 傳入 `--approve` 時仍強制銷毀權杖並阻斷，以及 `allow_noninteractive_approve=False` 攔截。
3. **`ET-SURF-03`（`test_surface_cli.py` — `parser.py` 與 `render.py` 邊界與脫敏）**：補齊 `-y`/`--yes` 明確拒絕、`Option(group=...)` 互斥旗標碰撞、`INT64` 溢位與 `nan`/`inf` 浮點數拒絕、負數位置參數與未知短旗標消歧義、`--` 雙橫線截斷，以及 `render.py` `scrub_log_text` 對失敗飛行日誌中 `--approve=<token>` 之遮罩測試。
4. **`ET-SURF-04`（`test_surface_sdk.py` — `sdk.advanced` PEP 562 冷匯入與 `FallbackSdkChildDispatcherPool`）**：驗證子行程 `import core.surface.bootstrap` 與 `import core.surface.sdk.advanced` 不載入 `storage`/`space`/`vfs`/`rpc`/`declarative`；補齊 `FallbackSdkChildDispatcherPool`（未載入 `bootstrap` 時）`close()` 後呼叫拒絕（`DAEMON_UNAVAILABLE`）、組態 token 熱重載與模組 token 退役關閉。
5. **`ET-SURF-05`（`test_surface_sdk.py` — `ModuleEnv` 儲存相對名稱與 `-> None` 回傳值契約）**：補齊 `open_database` / `open_blob_vault` 拒絕 `..`、`@` 前綴區段、`://` 與反斜線之負向測試，以及 `@task` 標註 `-> None` 卻於執行期回傳非 `None` 時觸發 `CODEC_VALIDATION_FAILED`。
6. **`ET-SURF-06`（`test_surface_bootstrap.py` — `ChildKernelPool`、`LazySdkKernelPort` 與 `system_access` 負向邊界）**：補齊 `ChildKernelPool.resolve_child` 2.0 秒退役寬限視窗、`rebuild_on_reload_error=True` 重建回退、`LazySdkKernelPort` 關閉後呼叫拒絕、`build_validated_raw_cli_local_path` 拒絕 Windows 半限定磁碟機路徑（`C:foo`）與 NTFS ADS 冒號路徑（`foo:bar`），以及 `verify_file_lock_target_access` 拒絕跨模組鎖定非自有 `storage/cache` 路徑。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  - **生產程式碼審計總計（32 檔，22,553 LOC）**：共識別 **`` `[P0]` ``：3 項、`` `[P1]` ``：8 項、`` `[P2]` ``：3 項**。`core/surface` 之領域內單向分層（`bootstrap -> cli -> sdk`）與啟動器協定握手整體穩固，無循環匯入與執行緒安全鎖序反轉；惟存在三項必須優先收斂之 `` `[P0]` `` 結構性風險：(1) `sdk/advanced/__init__.py` 未採 PEP 562 惰性門面，導致 `import core.surface.bootstrap` 連帶飢餓載入 `sqlite3`/`vfs`/`space`/`rpc`/`declarative`（`` `[P0-01]` ``）；(2) `lookup_compiled_module_contracts` 與 `_CustomizedYscbModule` 對 `CoreSystemModule` 類別／包裝器恆回傳空契約（`` `[P0-02]` ``）；(3) `sdk/client_discovery.py` 混雜三條正交變更軸並重造 ~350 行 `fs`、`tasks.index.json` 與 `.venv` 身分雜湊驗證邏輯（`` `[P0-03]` ``）。此外透過 `Mode A` 雙重驗證可安全移除 4 組 1 行轉發殼、精簡 `bootstrap/__init__.py`（46 個）與 `cli/__init__.py`（7 個）零外部引用匯出，並消除 `FastHotCliSession`/`LazyCliKernelSession` 及 `declarative`/`index_compiler` 跨層重複骨架。
  - **測試套件審計總計（4 檔，7,113 LOC，47 個測試方法＋1 個子行程底座）**：檔案級處置為 **Keep：4、Merge：0、Delete：0**。四檔 1:1 模組歸屬邊界清晰，無需刪除或跨檔整併檔案本身；但須執行方法級純化（將 `test_surface_cli.py` 6 個進度條微測試整併為 2 個、將越界之 `yscb.py` 啟動器／`codec._*`／`contributes`／`run_process` 案例遷回各自 1:1 測試檔、解除 `_boot.py` 對 `dedicated_gdrive_venv` 之反向命名耦合、清除拆檔殘留匯入與波次命名）並補齊 `ET-SURF-01`–`ET-SURF-06` 快速單元負向測試。
- **後續建議（選填）**：建議於全倉審計收斂後納入 `aw.batch` / `code.full` 分波執行——第一波優先修復 `` `[P0-01]` ``–`` `[P0-03]` `` 並同步落地 `ET-SURF-04`/`ET-SURF-06` 架構守衛；第二波執行 `` `[P1-01]` ``–`` `[P1-06]` `` `Mode A` 門面瘦身與跨子包 SSOT 去重（連同 `test_core_architecture.py` 匯入白名單同步更新）；第三波執行 `` `[P1-07]` ``–`` `[P1-08]` `` SLAP 分段、參數簇封裝、`` `[P2]` `` 常數收斂與 4 個測試檔之 1:1 純化補強。

- [x] 確認開發者對調研結論與後續方向之拍板
