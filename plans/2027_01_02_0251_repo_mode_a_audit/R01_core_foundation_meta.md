# 專題調研與分析報告：Core 基礎底座與元資料引擎全量靜態審計（Shard R01）

> **調研主題**：YS-Codebase 2.0 `core.foundation`、`core.metadata`、套件根清單與對應測試套件之 `Mode A` 程式碼與測試雙軌靜態審計（Shard R01）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  - 本報告為全倉靜態健康度總體檢之 **Shard R01**，針對微核心最底層零依賴底座（`core.foundation`）、靜態組態與宣告式擴充引擎（`core.metadata`）、套件根清單／內建貢獻宣告，以及對應之 8 個核心單元與架構守護測試檔案，執行 100% 檔案覆蓋之微觀（Micro）與中觀（Meso）雙軌唯讀審計。
  - 演進模式鎖定為 **`[Mode A]`（允許破壞性清理與單一正準收斂）**：不保留無外部實質契約價值之歷史相容別名、單行轉發空殼、模組級動態轉發鉤子或孤兒死碼；所有建議移除或搬遷之符號均須通過全倉 `python yscb.py ast refs` 與 `python yscb.py ast grep` 雙重驗證，並附上同步更新呼叫端清單。
- **調研範疇與約束條件**：
  - **唯讀紅線**：審計期間 100% 唯讀，嚴禁修改任何生產碼、測試碼、組態檔或帳本。
  - **反過度設計與禁拆三紅線（Three No-Split Gates）**：嚴格遵守行為與錯誤語意 100% 等價；絕不以行數（LOC）為由強拆共享鎖與快取不變量之高內聚狀態機（如 `DataclassCodec`/`SchemaExporter`、`ManagedProcessTree`、`ConfigStore`、`SnapshotVault`）或線性單向管線；僅於存在正交變更軸（SRP/CCP 違規）或跨模組重複骨架時開立拆分與收斂處方。
  - **受審範圍全量清冊（生產碼 43 檔 + 測試碼 8 檔 = 51 檔，100% 逐行審畢）**：
    - **套件根與內建宣告（4 檔）**：`yscb/source/core/core/__init__.py`（7L）、`yscb/source/core/manifest.json`（17L）、`yscb/source/core/contributes/core.json`（8L）、`yscb/source/core/contributes/knowledge-db.json`（28L）。
    - **`core.foundation` 全部 17 個 `.py` 檔（10,518L）**：`__init__.py`（494L）、`codec.py`（2,870L）、`primitives.py`（2,086L）、`proc.py`（1,909L）、`dag.py`（479L）、`errors.py`（230L）、`health.py`（70L）、`observability/__init__.py`（60L）、`observability/cancel.py`（281L）、`observability/locale.py`（199L）、`observability/rotator.py`（600L）、`observability/streams.py`（256L）、`profiler/__init__.py`（52L）、`profiler/flight_log.py`（774L）、`profiler/redaction.py`（459L）、`profiler/rss.py`（108L）、`profiler/session.py`（790L）。
    - **`core.metadata` 全部 22 個 `.py` 檔（11,838L）**：`__init__.py`（6L）、`config/__init__.py`（106L）、`config/infill.py`（90L）、`config/installed_probe.py`（175L）、`config/locale_chain.py`（212L）、`config/manifest.py`（769L）、`config/matrix.py`（1,343L）、`config/schema_validator.py`（663L）、`config/secrets.py`（456L）、`config/snapshot.py`（1,140L）、`config/templates.py`（176L）、`contributes/__init__.py`（130L）、`contributes/aggregator.py`（955L）、`contributes/compiler.py`（562L）、`contributes/core_policy.py`（1,105L）、`contributes/locale_validator.py`（412L）、`contributes/merger.py`（890L）、`contributes/provenance.py`（158L）、`contributes/spec.py`（190L）、`contributes/surface_helpers.py`（616L）、`contributes/validator.py`（1,394L）、`contributes/workspace_builtins.py`（546L）。
    - **`core/tests` 指定 8 個測試與輔助檔（6,079L）**：`__init__.py`（1L）、`_paths.py`（47L）、`_unit_helpers.py`（202L）、`_ast_audit_helpers.py`（348L）、`test_core_architecture.py`（1,737L）、`test_foundation.py`（1,996L）、`test_metadata_config.py`（645L）、`test_metadata_contributes.py`（1,103L）。
  - **嚴重度與測試氣味分級準則**：
    - 生產碼依 `D1`（模組職責與扇出）–`D5`（命名註解與抽象越界）對應 `S1`–`S6` 重構法則，分為 `` `[P0]` ``（層級倒置、正交變更軸混雜、錯誤碼契約失真）、`` `[P1]` ``（相容空殼、死碼、跨模組邏輯三重複、`>3` 層深巢狀、`>6` 散裝參數簇）與 `` `[P2]` ``（過期文件字串、魔術常數、排版殘留）。
    - 測試碼依 `/test-audit` 六大壞味道（`` `[T-01]` `` 斷言空洞、`` `[T-02]` `` 碎片化與重複佈置、`` `[T-03]` `` 墓碑與死碼測試、`` `[T-04]` `` 向上越界與私有耦合、`` `[T-05]` `` 工作區汙染、`` `[T-06]` `` 負向與邊界測試缺口）建立 1:1 整併映射。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 領域公開契約邊界與 43 檔全量健康度盤點

- **六域單向 DAG 與 PEP 562 懶載入門面健康度**：
  - `core.foundation` 嚴格保持零上層依賴（僅依賴 Python 標準庫與按需 `ctypes` 平台 API），`core/foundation/__init__.py` 以 `_LAZY_EXPORTS` + `globals()[name] = val` 快取回填實作零冷啟動稅門面；`core/metadata/config/__init__.py` 與 `core/metadata/contributes/__init__.py` 同樣維持無副作用 PEP 562 懶載入，僅依賴 `core.foundation` 與 `core.filesystem`。
  - **套件根與潔淨通過檔案（共 18 檔 `Pass`，`D1`–`D5` 零結構性缺失）**：
    - 根與宣告檔：`yscb/source/core/core/__init__.py`、`yscb/source/core/manifest.json`（符合 `ManifestSchema` 四段版號與內建貢獻宣告）、`yscb/source/core/contributes/core.json`、`yscb/source/core/contributes/knowledge-db.json`（嚴格對應 `knowledge-db` 詞彙表貢獻點）。
    - `core.foundation` 潔淨子模組：`__init__.py`、`codec.py`（除 1 處跨模組私有匯入列於 `P1-06` 外，整體單一 Schema/Type 快取核心高內聚）、`dag.py`、`errors.py`、`health.py`、`observability/cancel.py`（除 1 處私有匯入列於 `P1-06`）、`observability/locale.py`、`observability/streams.py`、`profiler/__init__.py`。
    - `core.metadata` 潔淨子模組：`__init__.py`、`config/infill.py`、`config/locale_chain.py`、`config/templates.py`、`contributes/__init__.py`（僅缺漏 1 項 DTO 轉匯出列於 `P1-02`）、`contributes/compiler.py`、`contributes/locale_validator.py`（除 1 處與 `foundation` 共用正規表示式列於 `P1-07`）、`contributes/provenance.py`、`contributes/spec.py`。

### 2.2 生產程式碼五維度診斷矩陣（`D1`–`D5` × `S1`–`S6`）

| 編號 | 檔案與精確行號 (`file:line`) | 維度 | 嚴重度 | 核心壞味道實證摘要 | 重構法則與收斂方向 |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **P0-01** | `yscb/source/core/core/foundation/profiler/redaction.py:L179-459` | `D5`/`D1`/`D3` | `` `[P0]` `` | `CliRedactionFlagSpec` 宣告底座零硬編碼上層旗標，但 `_scan_config_set_has_secret_key` 與 `redact_cli_args` 直接硬編碼 `core.config.set`、`config set`、`--module/--key/--value/--local` 等 `surface.cli` 命令槽位語意，且雙遍狀態機與迴圈內未預編譯 Regex 重複 2–3 次 | `` `[S6]` `` + `` `[S1]` `` + `` `[S3]` ``：將命令槽位遮敏規格抽象入 `CliRedactionFlagSpec` 由 `surface.cli` 注入；預編譯 `_CLI_FLAG_TOKEN_RE` 並收斂單一權杖掃描器 |
| **P0-02** | `yscb/source/core/core/foundation/primitives.py:L1-2086` | `D1` | `` `[P0]` `` | 單檔混載 4 條完全正交之變更軸：(1) 領域值物件與純型別／路徑守衛；(2) 宿主／工具鏈／AI Agent 環境白名單與 `CallerMode` 方言偵測；(3) 嚴格 JSON 解析與深拷貝；(4) 線性 DP POSIX Glob 編譯器（218L 獨立演算法） | `` `[S6]` ``：拆分為 `primitives.py`、`env_policy.py`、`json_strict.py`、`glob_matcher.py`，由 `core.foundation` 懶載入門面統一維持公開契約 |
| **P0-03** | `yscb/source/core/core/metadata/config/matrix.py:L487-508` | `D4` | `` `[P0]` `` | `_config_write_lock` 寫作 `if not cand_lock.acquire(shared=False, blocking=True, timeout_sec=15.0): raise YscbError(ILLEGAL_LOCK_REENTRANCY)`；經查 `FileLock.acquire(blocking=True)` 逾時直接拋 `TASK_TIMEOUT` 絕不回傳 `False`，導致 `L497` 為 100% 死分支且文件字串錯誤宣稱錯誤碼 | `` `[S3]` ``：移除永不可達之 `if not` 分支並修正文件字串對齊 `SnapshotVault._acquire_vault_file_lock` 之 `ErrorCode.TASK_TIMEOUT` 真實契約 |
| **P1-01** | `yscb/source/core/core/metadata/contributes/aggregator.py:L46,L65-70` | `D2` | `` `[P1]` `` | 模組級 `__getattr__` 僅為相容歷史測試匯入而動態轉發 `ctb_check_contributed_target_uri` 至 `core_policy`，且繞過 `test_core_architecture` 門面檢查 | `` `[S2]` `` / `` `[S6]` ``（`Mode A`）：更新唯一測試呼叫端後直接刪除 `__getattr__` 與 `_core_policy` 匯入 |
| **P1-02** | `yscb/source/core/core/metadata/contributes/workspace_builtins.py:L328-335,L537-546`、`config/matrix.py:L509-515`、`config/__init__.py:L21-106` | `D2`/`D4` | `` `[P1]` `` | `CoreHealthCheckContribution` 已載入架構文件卻漏列於 `__all__` 與 `contributes` 門面，全倉 0 呼叫（`system_pkg_ops.py:L1182` 竟手刻解析裸 `dict`）；`ModuleConfigLayersSnapshot` 為 `inspect_module_layers` 公開回傳型別卻漏列於 `core.metadata.config.__all__` | `` `[S6]` `` / `` `[S3]` ``：補齊兩項公開 DTO 門面匯出，並提供型別化 `extract_validated_health_checks` 供 `doctor` 消費以消除裸 `dict` 解析 |
| **P1-03** | `yscb/source/core/core/foundation/observability/rotator.py:L107-114`、`observability/__init__.py:L25,L33-37,L51`、`profiler/flight_log.py:L22` | `D2` | `` `[P1]` `` | `_is_symlink_stat` 與 `_is_symlink_path` 為 100% 單行轉發 `primitives` 函式之私有空殼，且 `observability/__init__.__all__` 跨子套件公開匯出私有 `_is_symlink_path` 並重複轉發 `primitives` 等待截斷函式 | `` `[S2]` `` / `` `[S6]` ``（`Mode A`）：刪除單行私有空殼，改直接匯入 `core.foundation.primitives` 正準函式，清理 `observability` 越界轉匯出 |
| **P1-04** | `yscb/source/core/core/foundation/profiler/flight_log.py:L47,L50,L363-367,L518,L568-571`、`proc.py:L1833-1870` | `D2`/`D3` | `` `[P1]` `` | `FlightLogRouter.module_log_path` 全倉 0 生產呼叫（`3+1` 規格中未接線之 `+1` 預留口）；`_LEGACY_TEST_SANDBOX_ENV_KEY = PUBLIC_TEST_SANDBOX_ENV_KEY` 命名顛倒之單行別名；`_is_env_truthy` 重複實作嚴格真值表且與 `proc.is_test_sandbox_active` 重疊 | `` `[S3]` `` / `` `[S6]` ``（`Mode A`）：刪除顛倒別名、複用統一沙盒／嚴格真值輔助函式；拍板將 `module_log_path` 接線或連同文件同步裁撤，並評估收斂舊 `_YSCB_TEST_SANDBOX` |
| **P1-05** | `yscb/source/core/core/foundation/profiler/rss.py:L17-108`、`foundation/proc.py:L164-198,L273-312` | `D3` | `` `[P1]` `` | `_WinProcessMemoryCounters` C ABI 結構體、`K32GetProcessMemoryInfo` 綁定與 Linux `/proc/.../status` `VmRSS:` 解析於兩檔逐行重複；且 macOS 下 `proc.py` 取即時駐留記憶體（`proc_pidinfo`）而 `rss.py` 退回峰值（`ru_maxrss`）語意不一致 | `` `[S3]` ``：抽離底層共用 `_rss_abi.py`（維持 `profiler` 不反向依賴 `proc`），統一 Win32/Linux/Darwin 即時 RSS 探測實作 |
| **P1-06** | `yscb/source/core/core/foundation/proc.py:L49-50,L1873-1909`、`codec.py:L83-84,L358-359`、`observability/cancel.py:L28,L235` | `D2`/`D3` | `` `[P1]` `` | 跨模組直接匯入 `primitives` 底線私有符號（`_HIJACK_ENV_UPPER`、`_scrub_inline_url_credentials`、`_TrustedCanonicalHostPath`、`_validate_and_canonicalize_host_path_str`、`_validate_min_sec`），且 `build_isolated_python_env` 重複 `extract_toolchain_env` 清洗迴圈 | `` `[S3]` ``：`codec.py` 改呼叫公開 `make_trusted_host_path`；將共用環境清洗迴圈與下限校驗升格為 `foundation` 內部模組契約函式 |
| **P1-07** | `yscb/source/core/core/metadata/config/schema_validator.py`、`contributes/validator.py`、`contributes/locale_validator.py`、`foundation/codec.py` | `D3` | `` `[P1]` `` | JSON 數值正規化與唯一鍵序列化於 `config` 與 `contributes` 100% 逐行重複；嚴格 Base64 校驗與 `_CANONICAL_INT_KEY_RE` 三重重複；`_ctb_validate_vo_string` 用 12 分支 `if/elif` 重寫 `_CFG_VO_VALIDATORS` 查表；`_LOCALE_TOKEN_RE` 雙重定義 | `` `[S3]` `` + `` `[S4]` ``：下沉或於 `metadata` 共用 JSON Schema 基礎校驗原語與 VO 派發表，並複用 `observability.locale` 佔位符規則 |
| **P1-08** | `yscb/source/core/core/metadata/config/schema_validator.py:L218-487` | `D3`/`D4` | `` `[P1]` `` | `_cfg_validate_json_schema_node_body` 單函式長達 218L、接收 **10 個位置參數**、巢狀達 5 層，混雜組合器、Decimal 倍數、字串格式與物件/陣列校驗 | `` `[S1]` `` + `` `[S5]` ``：引入 `@dataclass(slots=True) class _CfgSchemaEvalCtx` 封裝遞迴狀態，依型別分派拆為 5 個平鋪階段函式 |
| **P1-09** | `yscb/source/core/core/metadata/config/manifest.py:L192-323,L620-696` | `D1`/`D3` | `` `[P1]` `` | `parse_pip_package_and_extras` / `parse_pip_constraint_clauses` 與私有 `_cfg_normalize_pip_package_key` / `_cfg_validate_pip_version_spec` 重複解析 PEP 503/440；另將執行期可變全域鎖表 `_CompiledModuleSurfaceRegistry` 混入靜態 `manifest.json` 模型檔 | `` `[S3]` `` + `` `[S6]` ``：以參數化旗標收斂單一 PEP 503/440 解析核心；將 `_CompiledModuleSurfaceRegistry` 拆出至 `config/surface_registry.py` |
| **P1-10** | `yscb/source/core/core/metadata/config/secrets.py:L286-425` | `D3`/`D4` | `` `[P1]` `` | `_cfg_redact_merged_node`（6 參數）與 `_cfg_strip_local_secrets`（7 參數）重複實作 Schema 屬性推進、點號字面鍵拒絕與私密葉節點判定骨架 | `` `[S3]` `` + `` `[S5]` ``：封裝 `_CfgSecretWalkCtx` 並提煉共用 `_cfg_classify_secret_child` 節點步進輔助函式 |
| **P1-11** | `yscb/source/core/core/metadata/contributes/workspace_builtins.py:L186-289` | `D3`/`D4` | `` `[P1]` `` | `is_control_plane_reserved_path`（104L、8 參數）以 `if os.name != "nt":` 將完全相同之 45 行控制面保留路徑決策樹於 POSIX 字串與 Windows `Path` 重寫兩遍 | `` `[S3]` `` + `` `[S5]` ``：將 `HostPath.comparison_key` 統一正規化為 `/` 分隔比較鍵，收斂為單一跨平台純字串前綴判定演算法 |
| **P1-12** | `yscb/source/core/core/metadata/config/installed_probe.py:L31-58,L109-169`、`contributes/surface_helpers.py:L40-53,L70-94` | `D3` | `` `[P1]` `` | 兩處各自手寫 64 層向上祖先目錄巡訪 `yscb.config.json`、Symlink 攔截與 `yscb_root` 解析（且 `surface_helpers` 額外攔截 UNC 前綴而 `installed_probe` 檢查 `..`，邊界防護分歧） | `` `[S3]` ``：提煉共用之無狀態工作區組態檔向上探測原語，統一 UNC 與 `..`／Symlink Fail-Closed 邊界 |
| **P1-13** | `yscb/source/core/core/metadata/contributes/validator.py:L519-837,L1145-1392`、`surface_helpers.py:L259-408,L456-602` | `D3` | `` `[P1]` `` | `ctb_validate_donor_payload`（248L）內嵌 6 層巢狀之專案覆寫分桶區塊；陣列／物件校驗器各約 160L 混載雙模式；`extract_validated_uri_schemes` 與 `extract_parsed_space_contributions` 達 5–6 層金字塔巢狀且於迴圈內重建閉包 | `` `[S1]` `` + `` `[S4]` ``：抽離專案分桶拆分器、Tuple vs List 陣列校驗、單筆 URI/Space 條目衛句轉換函式並外提無狀態邊界輔助函式 |
| **P1-14** | `yscb/source/core/core/metadata/contributes/core_policy.py:L989-1105`、`merger.py:L574-890`、`aggregator.py:L576-658,L810-955` | `D3`/`D4` | `` `[P1]` `` | 過長參數列：`ctb_validate_core_builtin_extras`（12 參數）、`ctb_apply_validated_donor_points`（11 參數）、`_merge_module_donors`（11 參數）、`_ctb_merge_node`（9 參數，部分上下文散落 `_CtbMergeCtx` 外）；`aggregator` 檔案指紋與標籤反推達 5–6 層巢狀 | `` `[S1]` `` + `` `[S5]` ``：引入 `_CtbCorePolicyCtx` 並擴充 `_CtbMergeCtx` 收納 `defs/donor/prov`；提煉 `_ctb_stat_module_json_tree` 與 `_ctb_infer_donor_from_label` |
| **P2-01** | `yscb/source/core/core/metadata/config/__init__.py:L1` | `D5` | `` `[P2]` `` | 模組頂部文件字串仍宣稱「匯出 18 項公開符號」，實際 `__all__` 已匯出 24 項（補入 `ModuleConfigLayersSnapshot` 後為 25 項） | 移除易腐敗之硬編碼數字，改述職責契約 |
| **P2-02** | `yscb/source/core/core/metadata/config/matrix.py:L184-192,L229-238,L1343`（及 `metadata` 5 檔） | `D5`/`D3` | `` `[P2]` `` | `matrix.py` 殘留兩處連續 9–10 行空白抽取疤痕；`_CFG_CORE_ID = ModuleId("core")` 置於檔尾 `L1343`（晚於呼叫處）且於 `metadata` 6 個檔案重複建構 | 清理多餘空行，於 `metadata` 內部共用單一 `CORE_MODULE_ID` 常數並置於檔案頂部常數區 |
| **P2-03** | `yscb/source/core/core/foundation/observability/rotator.py:L162-347`、`config/snapshot.py:L110-166`、`foundation/proc.py:L282,L1651` | `D5` | `` `[P2]` `` | Windows 檔案鎖／置換重試次數與退避秒數（`8`、`0.005`、`0.01`、`0.015`）及 `proc.py` 部分 Win32 旗標（`0x1000`、`0x0010`、`0x01000000`）以裸字面量散落 | 外提具名模組級 `Final` 常數並標註平台語意 |
| **P2-04** | `yscb/source/core/core/foundation/profiler/session.py:L116` | `D5` | `` `[P2]` `` | `_decode_snapshot_node` 以裸字面量 `len(raw_callers) > 64` 限制反序列化呼叫端數，與檔頭 `_MAX_CALLERS_PER_NODE = 16` 不對稱且未命名 | 外提 `_MAX_SNAPSHOT_DECODE_CALLERS: Final[int] = 64` 具名常數 |

### 2.3 關鍵架構處方、雙重驗證（`ast refs` + `ast grep`）與同步更新清單

1. **`[P0-01]` `core.foundation.profiler.redaction` 解除上層 CLI 領域倒置與雙遍權杖狀態機收斂（`S6` + `S1` + `S3`）**：
   - **實證剖析**：`docs/core/foundation.md:L130` 與 `redaction.py:L85-86` 明文規定「底座零硬編碼上層 CLI 旗標」，然而 `_is_truthy_local_flag_tokens`（`L179-197`）、`_next_unfilled_cfg_slot`（`L200-205`）、`_scan_config_set_has_secret_key`（`L208-292`）與 `redact_cli_args`（`L295-459`）直接寫死 `"core.config.set"`、`"config"` + `"set"`、`"--module"`、`"--key"`、`"--value"`、`"--local"`、`"--no-local"` 與位置槽位 `("module", "key", "value")` 脫敏策略；且第一遍預掃描與第二遍遮罩完整複製同一套權杖狀態機，敏感旗標三段判定式於 `L267-271`、`L356-360`、`L427-431` 重複 3 次，`re.fullmatch(r"^--?[A-Za-z][A-Za-z0-9_-]*$", ...)` 於迴圈內反覆未編譯呼叫（`L226`、`L354`）。
   - **重構處方**：於 `CliRedactionFlagSpec` 新增宣告式命令槽位遮敏描述（如 `ConditionalValueRedactionRule`：觸發命令詞序列、鍵名旗標／槽位、待遮罩值旗標／槽位、條件布林旗標），由 `yscb/source/core/core/surface/cli/` 組裝注入；於模組頂層預編譯 `_CLI_FLAG_TOKEN_RE`，並提煉單一無狀態權杖分類走訪器統一驅動條件判定與遮罩輸出。
   - **雙重驗證同步更新呼叫端**：`yscb/source/core/core/foundation/profiler/flight_log.py:L259,L463`、`yscb/source/core/core/surface/cli/dispatcher.py`（組裝 `CliRedactionFlagSpec` 注入點）及 `yscb/source/core/tests/test_foundation.py:L745-780,L1515-1565`。

2. **`[P0-02]` `core.foundation.primitives` 四條正交變更軸按 SRP/CCP 垂直拆分（`S6`）**：
   - **正交軸切分方案**：
     - `core/foundation/primitives.py`：保留純型別斷言（`require_pure_*`、`safe_real_to_float`、`clamp_wait_sec`）、領域值物件（`ModuleId`、`TaskId`、`EventId`、`HostPath`、`SemVer4`、`VersionConstraint`、`SemanticUri`、`SpaceId`、`SpacePath`、`SnapshotGen`、`EnvHash`）、Symlink/Reparse 檢查與引用計數／觀察者隔離工具。
     - `core/foundation/env_policy.py`：承接 `PUBLIC_ENV_ALLOWLIST`、`TOOLCHAIN_ENV_ALLOWLIST`、AI IDE/CLI 環境鍵集合、`EXPLICIT_CALLER_MODE_ALIASES`、`extract_toolchain_env`（與 `proc.build_isolated_python_env` 共用底層環境清洗器，一併解決 `P1-06`）、`normalize_upper_env`、`resolve_explicit_caller_mode_token`、`detect_host_dialect_from_env`、`matches_ci_env`、`matches_agent_env`。
     - `core/foundation/json_strict.py`：承接 `JsonPrimitive`、`JsonValue`、`JsonObject`、`validate_json_primitive`、`validate_wire_json_object`、`clone_strict_json_object`、`strict_parse_json_value`、`strict_parse_json_object`。
     - `core/foundation/glob_matcher.py`：承接 `_compile_single_glob_segment_matcher` 與 `compile_posix_glob_matcher`（218L 獨立線性 DP 演算法）。
   - **雙重驗證同步更新呼叫端**：`core/foundation/__init__.py`（更新 `_LAZY_EXPORTS` 指向新子模組，所有經 `from core.foundation import ...` 之外部呼叫端 100% 零變動）、直接匯入 `from core.foundation.primitives import ...` 之核心內部檔案，以及 `yscb/source/core/tests/test_core_architecture.py:L492-545`（`_ALLOWED_CORE_IMPORTS_BY_PREFIX` 白名單同步登錄 3 個新底座子模組）。

3. **`[P0-03]` `ConfigStore._config_write_lock` 死分支清除與錯誤碼契約校準（`S3`）**：
   - **實證剖析**：對照 `yscb/source/core/core/filesystem/fs/lock.py:L277-348`（`FileLock.acquire`），僅當 `blocking=False` 時鎖競爭才會回傳 `False`；當 `blocking=True` 時，逾時於 `L333` 與 `L347` 直接拋出 `YscbError(ErrorCode.TASK_TIMEOUT, ...)`，成功則回傳 `True`。因此 `matrix.py:L496-497` 之 `if not cand_lock.acquire(shared=False, blocking=True, timeout_sec=15.0): raise YscbError(ErrorCode.ILLEGAL_LOCK_REENTRANCY, ...)` 永不可達，且與 `snapshot.py:L784`（`v_lock.acquire(shared=False, blocking=True, timeout_sec=30.0)` 直接透傳 `TASK_TIMEOUT`）契約不一致（跨進程寫鎖等待逾時本就屬於 `TASK_TIMEOUT`，而非同執行緒重入 `ILLEGAL_LOCK_REENTRANCY`）。
   - **重構處方**：改為直接呼叫 `cand_lock.acquire(shared=False, blocking=True, timeout_sec=15.0)` 並更新文件字串載明逾時拋出 `ErrorCode.TASK_TIMEOUT`。

4. **`[Mode A]` 相容空殼、未接線死碼與漏匯出 DTO 之全倉雙重驗證清單（`ast refs` + `ast grep` 跨 685 檔實測）**：
   - **`aggregator.py:L46,L65-70`（`__getattr__` 轉發 `ctb_check_contributed_target_uri`）**：
     - `ast refs` = 0 靜態邊；`ast grep` 全倉 685 檔僅命中 **1 處外部呼叫端**：`yscb/source/core/tests/test_surface_bootstrap.py:L1124`（`from core.metadata.contributes.aggregator import ctb_check_contributed_target_uri`）。
     - **處方**：將 `test_surface_bootstrap.py:L1124` 改由正準模組 `core.metadata.contributes.core_policy`（或公開門面 `core.metadata.contributes`）匯入，刪除 `aggregator.py:L46,L65-70`，並於 `test_core_architecture.py` 補上「禁止非 `_ALLOWED_PEP562_FACADE_INITS` 模組定義模組級 `__getattr__`」之靜態守衛。
   - **`rotator.py:L107-114` 與 `observability/__init__.py:L25,L33-37,L51`（`_is_symlink_stat` / `_is_symlink_path` 單行私有空殼及等待截斷重匯出）**：
     - `_is_symlink_stat` 全倉僅 `rotator.py:L127,L145` 呼叫 -> 直接改呼 `is_stat_symlink_or_reparse` 後刪除。
     - `_is_symlink_path` 全倉僅 `rotator.py:L293`、`observability/__init__.py:L25,L51` 及 `yscb/source/core/core/foundation/profiler/flight_log.py:L22,L393,L403,L414,L417,L428,L448,L482` 命中 -> `rotator.py` 與 `flight_log.py` 直接自 `core.foundation.primitives` 匯入公開 `is_path_symlink_or_reparse`，並自 `observability/__init__.__all__` 移除私有符號。
     - `observability/__init__.py:L33-37` 重匯出之 `MAX_SAFE_WAIT_SEC` / `clamp_wait_sec` / `safe_real_to_float`：若一併於 `Mode A` 清理跨子模組多餘轉發，同步更新匯入來源為 `core.foundation.primitives` 之檔案共 **15 檔**：`core/execution/daemon/{contracts.py:L22, scheduler.py:L21-29, service.py:L88-91, spawn_probe.py:L28-35}`、`core/execution/rpc/{channel.py:L36-39, session.py:L39}`、`core/execution/runtime/{gates.py:L32, module_slot.py:L53, step_host.py:L52, worker_handle.py:L34, worker_pool.py:L59}`、`core/filesystem/fs/{lock.py:L25, watcher.py:L23}`、`core/packaging/env/{pool.py:L29, probe.py:L13}`（保留 `test_core_architecture.py:L1245` 負向測試字串）。
   - **`workspace_builtins.py:L328-335`（`CoreHealthCheckContribution`）與 `config/matrix.py:L509-515`（`ModuleConfigLayersSnapshot`）**：
     - `CoreHealthCheckContribution`：`ast refs` = 0，`ast grep` 僅命中 `workspace_builtins.py:L328,L367`、`docs/core/metadata.md:L141` 與 `docs/core/reference.md:L190`；實際消費者 `yscb/source/core/core/surface/bootstrap/system_pkg_ops.py:L1182-1244`（`PackageTaskGroup.doctor`）竟繞過 DTO 直接對 `core_agg.raw_merged.get("health_checks")` 做無型別 `Mapping` 拆解！處方：將 `CoreHealthCheckContribution` 補入 `workspace_builtins.__all__` 與 `core.metadata.contributes` 門面，於 `surface_helpers.py` 新增 `extract_validated_health_checks` 並讓 `system_pkg_ops.py:L1182` 改消費強型別 DTO。
     - `ModuleConfigLayersSnapshot`：`ast grep` 命中 `matrix.py:L509,L1005,L1043` 與 `docs/core/metadata.md:L76`，補入 `core/metadata/config/__init__.py` 之 `_LAZY_EXPORTS` 與 `__all__`。
   - **`flight_log.py:L47,L568-571`（`_LEGACY_TEST_SANDBOX_ENV_KEY`、`module_log_path` 與 `_YSCB_TEST_SANDBOX` 雙軌變數）**：
     - `_LEGACY_TEST_SANDBOX_ENV_KEY`（`L47`）僅 `flight_log.py:L518` 使用且實際指向 `PUBLIC_TEST_SANDBOX_ENV_KEY`（命名完全顛倒），直接移除。
     - `FlightLogRouter.module_log_path`（`L568-571`）：`ast refs` = 0，`ast grep` 生產碼 0 命中、測試僅 `test_foundation.py:L950` 1 處，對應 `docs/core/foundation.md:L131` 所載 `3+1` 飛行日誌之 `+1` 模組日誌路徑預留口，但全倉尚無任何模組日誌寫入路由。下游須二選一拍板：(A) 於 `Mode A` 裁撤未落地之 `+1` 方法並同步更新 `docs/core/foundation.md:L131` 與 `test_foundation.py:L950`；或 (B) 保留公開預留契約但將參數型別由裸 `str` 收緊為 `ModuleId | str` 並複用 `ModuleId` 校驗器取代私有 `_validate_module_id_segment`。
     - 若進一步收斂舊私用沙盒變數 `TEST_SANDBOX_ENV_KEY`（`_YSCB_TEST_SANDBOX`）至單一 `PUBLIC_TEST_SANDBOX_ENV_KEY`（`YSCB_TEST_SANDBOX`），雙重驗證需同步更新清單為：`primitives.py:L182`、`proc.py:L54,L1840-1870`、`flight_log.py:L40,L518`、`core/execution/runtime/worker_entry.py:L117`、`core/foundation/__init__.py:L95` 及測試檔 `test_foundation.py:L904`、`test_execution_core.py`、`test_packaging_installer.py`、`test_surface_cli_e2e_*.py`。

5. **跨模組收斂之 `20% 隱性語意分歧` 防護清單（嚴禁盲目合併破壞不變量）**：
   - **環境變數真值判定**：`primitives.is_env_token_truthy` 採**負向表決**（非 `{"", "0", "false", "no", "off"}` 即真，用於寬鬆偵測 `CI=1` / `CI=anything`），而 `proc.is_test_sandbox_active` 與 `flight_log._is_env_truthy` 採**正向白名單**（僅小寫化或原樣命中 `{"1", "true", "yes", "on"}` 為真）；收斂時必須明確區分 `is_strict_truthy_env_token` 與寬鬆非假判定，嚴禁混用。
   - **macOS 記憶體探測語意**：`proc.read_pid_rss_kb` 透過 `libSystem.proc_pidinfo(PROC_PIDTASKINFO)` 取得**當前即時駐留記憶體（Current RSS）**，而 `profiler/rss.py` 在 Darwin 分支退回 `resource.getrusage(RUSAGE_SELF).ru_maxrss`（**歷史峰值 RSS**，會導致卸載後記憶體下降無法反映於剖析差值）；共用底層 ABI 時應統一採用 `proc_pidinfo(os.getpid())` 即時值並以 `getrusage` 為最終保底。
   - **PEP 503 Extras 與版本限制式嚴格度**：`manifest.py` 中 `_cfg_normalize_pip_package_key` 額外禁止重複 extras（如 `pkg[a,a]`），`_cfg_validate_pip_version_spec` 額外攔截 `-` CLI 旗標注入與 `.whl`/`.tar.gz` 歸檔路徑；共用底層解析器時須以顯式布林參數保留 `manifest.json` 嚴格模式。

### 2.4 反向反詰與禁拆紅線驗證（Adversarial Falsification & No-Split Gates）

- **`foundation/codec.py`（2,870L）— 禁拆判定（No-Split Gate 1 & 2）**：雖行數居首，但 `DataclassCodec` 與 `SchemaExporter` 深度共享 `_CodecMetadataCache`、執行緒局部防環備忘錄 `_ActiveCodecMemo`、`_get_dc_meta`、`_get_enum_table`、`_unwrap_ref_leaf` 與 `SECRET_FIELD_METADATA_KEY`；每新增一種受支援型別或值物件，Schema 校驗、解碼、編碼與匯出四階段必須同步演進（同一變更軸），硬按行數拆檔只會迫使大量快取內部結構跨檔裸露。
- **`foundation/proc.py`（1,909L）— 禁拆判定（No-Split Gate 1）**：`ManagedProcessTree`、`spawn_detached` 與 `SignalWakeupGuard` 共享 Win32 Job Object／POSIX PGID 生命週期鎖、啟動時間防 PID 重用校驗與底層 `ctypes` 句柄，屬單一跨平台進程監管子系統。
- **`metadata/config/matrix.py`（1,343L）與 `snapshot.py`（1,140L）— 禁拆判定（No-Split Gate 1）**：`ConfigStore`（先前已將 `infill`、`schema_validator`、`secrets`、`templates` 乾淨外拆，現存本體純屬共享 `self._guard` 與 `config_store.lock` 之 2×2 雙層快取／寫盤狀態機）與 `SnapshotVault`（共享 `.vault.lock` 之原子暫存、指紋驗證與雙向置換交易引擎）皆嚴格禁止再按 LOC 強拆。
- **`metadata/config/manifest.py:L576-583`（`release` 區塊同時接受 `"type"` 與 `"release_type"`）— 偽陽性排除**：實證查驗 `yscb/source/core/manifest.json:L13` 磁碟正準格式為 `"release": {"type": "major"}`，而 Python dataclass 欄位命名為 `ReleaseMeta.release_type` 以避免遮蔽內建 `type` 並支援 `DataclassCodec` 往返序列化（見 `test_metadata_config.py:L101`），兩鍵並存為必要雙向協定而非廢棄別名（且程式碼已對兩鍵同時出現拋錯拒絕）。

### 2.5 測試套件六大壞味道審計（`T-01`–`T-06`）與 1:1 整併映射表

- **整體健康度與檔案級拓撲結論**：受審之 8 個測試檔案皆已對齊正準 `1:1` 子系統命名（4 個套件與共用輔助模組 + 4 個 `test_<subsystem>.py` 主套件，且全部在沙盒 `TemporaryDirectory` 內執行、`` `[T-05]` `` 工作區汙染為 **0 件**），因此**檔案路徑層級維持 `Keep: 8, Merge: 0, Delete: 0`**；但方法層級檢出跨檔子系統錯置、批次波次歷史命名碎片、向上模組命名越界及多處關鍵公開 API 之負向測試缺口（`` `[T-01]` ``、`` `[T-02]` ``、`` `[T-03]` ``、`` `[T-04]` ``、`` `[T-06]` ``），須於下游進行**跨檔方法歸位與內部方法級整併**。

| 現有測試／輔助檔案 | 目標正準子系統檔 | 檢出氣味 | 檔案處置 | 方法級整併、純化與 `T-06` 補強處方 |
| :--- | :--- | :---: | :---: | :--- |
| `yscb/source/core/tests/__init__.py` | `yscb/source/core/tests/__init__.py` | 無 | **Keep** | 單行套件標記檔，原樣保留。 |
| `yscb/source/core/tests/_paths.py` | `yscb/source/core/tests/_paths.py` | `` `[T-04]` `` | **Keep（純化）** | `create_isolated_venvs`（`L42-46`）於微核心底層路徑輔助檔硬編碼上層選裝模組名稱 `"dedicated_gdrive_venv"`（與 `yscb/source/core/tests/_boot.py:L269` 耦合）；須同步更名為領域中立之 `"dedicated_tier1_venv"`。 |
| `yscb/source/core/tests/_unit_helpers.py` | `yscb/source/core/tests/_unit_helpers.py` | `` `[T-01]` `` | **Keep（純化）** | 全 14 個輔助函式皆有活躍呼叫端（零 `T-03` 死輔助碼）；惟 `jint`、`jfloat`、`jlist`（`L76-100`）在 `mapping is None`、缺鍵或型別錯誤時靜默回傳 `0`/`0.0`/`[]`，易掩蓋損毀 JSON 回應，應新增嚴格缺鍵／型別斷言模式並消除 `_boot.py:L65` 重複定義之 `_jint`。 |
| `yscb/source/core/tests/_ast_audit_helpers.py` | `yscb/source/core/tests/_ast_audit_helpers.py` | 無重大氣味 | **Keep（強化）** | 由 `test_core_architecture.py` 與 `test_launcher_audit.py` 乾淨共用；建議於 AST 檢查補入「禁止非 `_ALLOWED_PEP562_FACADE_INITS` 定義模組級 `def __getattr__`」（防堵 `P1-01` 漏網）並擴充無狀態方法掃描涵蓋公開方法。 |
| `yscb/source/core/tests/test_core_architecture.py` | `yscb/source/core/tests/test_core_architecture.py` | `` `[T-02]` ``、`` `[T-04]` `` | **Keep（純化遷移）** | `_verify_workspace_contribute_sync_guard`（`L1378-1573`，196L）混入純靜態 AST 架構套件中，卻執行 `shutil.copytree(CORE_SRC_ROOT, ...)` 複製整棵核心原始碼樹並啟動 `VfsHub`、`ModuleDatabase`（SQLite）、`SpaceRegistry` 與 `GitignoreMaterializer` 實戰整合測試；應遷出至 `filesystem`/`surface` 整合測試檔，使架構審計檔恢復 100% 純記憶體靜態 AST 檢查。 |
| `yscb/source/core/tests/test_foundation.py` | `yscb/source/core/tests/test_foundation.py` | `` `[T-02]` ``、`` `[T-03]` ``、`` `[T-06]` `` | **Keep（方法整併＋補強）** | **1. `T-02` 波次命名與大雜燴拆併**：重命名歷史波次方法 `test_wave12_value_objects_and_env` / `_verify_wave12_value_objects_and_env`（`L335-483`、`ws_obs_wave12`）；將散落於 `test_managed_process_tree_capture_output`（`L1304-1310` 混測 `secret_field`）、`test_foundation_glob_and_prefreeze_regressions` 與 `test_cli_slot_redaction_and_map_schema`（`L1472-1648` 單函式混測 Glob + CLI 脫敏 + `SchemaExporter` + `FlightLogRouter` + `MemoryTrackingGuard`）之斷言按子模組（`primitives`、`codec`、`observability`、`profiler`、`proc`）內聚歸併。；**2. `T-03` 同步清理**：隨 `P1-04` 拍板同步更新或移除 `L904`（`_YSCB_TEST_SANDBOX` 舊相容）與 `L950`（零生產呼叫之 `module_log_path`）。；**3. `T-06` 缺口補強**：見下方清單。 |
| `yscb/source/core/tests/test_metadata_config.py` | `yscb/source/core/tests/test_metadata_config.py` | `` `[T-02]` ``、`` `[T-04]` ``、`` `[T-06]` `` | **Keep（方法整併＋補強）** | **1. `T-02` 票號命名與跨檔吸納**：重命名 `_verify_task04_secret_only_redaction_schema_defaults_and_os_locale`（`L414` 殘留 `task04` 編號），並吸納自 `test_metadata_contributes.py` 遷回之純 `ConfigStore` 測試區塊。；**2. `T-04` 消除跨模組私有匯入**：`test_config_matrix_not_schema_cycle_rejected`（`L604`）竟由 `core.metadata.config.matrix` 匯入內部私有 `_cfg_validate_json_schema_node`；應改透過公開 `ConfigStore.set_value` 搭配含 `not` `$ref` 環之 `config.schema.json` 驗證 `ErrorCode.CONFIG_INVALID`。；**3. `T-06` 缺口補強**：見下方清單。 |
| `yscb/source/core/tests/test_metadata_contributes.py` | `yscb/source/core/tests/test_metadata_contributes.py` | `` `[T-02]` ``、`` `[T-06]` `` | **Keep（跨檔歸位＋補強）** | **1. `T-02` 跨子系統洩漏遷出**：`_verify_schema_fail_closed_aggregator_and_binding_guards`（`L603-664`）與 `_verify_recursive_secret_redaction_bucket_override_and_mirror_override`（`L777-818`）內建置 `ConfigStore` 僅為測試 `ConfigStore` `patternProperties`/遞迴私密遮罩與點號鍵，應完整遷回 `test_metadata_config.py`。；**2. `T-06` 缺口補強**：見下方清單。 |

- **`[T-06]` 核心公開 API 零覆蓋與負向／錯誤碼測試缺口明細（供下游 `P06` 測試計畫逐項驗收）**：
  1. **`core.foundation.observability.streams`（目前於 `test_foundation.py` 直接單元覆蓋為 0%）**：補齊 `guard_standard_streams` 多執行緒局部隔離、巢狀 `allow_interactive_tty=True` 引用計數升降、攔截期間存取 `fileno()`/`buffer` 拋出 `io.UnsupportedOperation`、非 `bool` 參數拋 `ValueError`，以及 `tty_write_stdout` / `tty_read_stdin_line` / `tty_read_stdin_secret` 單元測試。
  2. **`core.foundation.errors` 與 `observability.cancel` 負向邊界**：補齊 `is_fatal_error_code`、`EventCycleError` / `CallCycleError` 預設修復建議與 `ErrorDetail.raise_as_exception()` 四種子類別完整往返還原、非法欄位型別 `ValueError`；`ProgressEvent` 布林／溢位整數拒絕、`clamp_positive_sec`（`min_sec > max_sec` 與 `default_sec` 分支）、`DeadlineGuard` 到期拋 `ErrorCode.TASK_TIMEOUT`。
  3. **`core.foundation.primitives` 方言／呼叫模式與安全回呼**：於 `test_foundation.py` 補齊 `normalize_upper_env`、`resolve_explicit_caller_mode_token`（優先序與不可降級比較）、`detect_host_dialect_from_env`、`matches_ci_env`、`matches_agent_env`、`decrement_ref_count` 下溢保護與 `invoke_observer_safely`（吞吐 `SystemExit` 但放行 `KeyboardInterrupt`）之直接單元斷言。
  4. **`core.metadata.config` 三大未測公開能力與損毀負向測試**：
     - `ConfigStore.inspect_module_layers`（驗證 `ModuleConfigLayersSnapshot` 中 `local_layer` 徹底剝離私密鍵、`configured_local_secrets` 精準收集與 `project_layer` 遮罩行為）；
     - `ConfigStore.detect_installed_module_drift`（覆蓋 `missing`、`version_mismatch`、`.build` 三元組比對與 `untracked_on_disk`）；
     - `installed_probe.py`（`extract_registered_module_ids_strict` 與 `discover_installed_modules_with_fingerprint` 遇 Symlink／損毀 JSON 時 Fail-Closed 退回 `{core}`）；
     - `manifest.py`（`parse_pip_package_and_extras`、`parse_pip_constraint_clauses`、PEP 503 正規化碰撞 `foo_bar` vs `foo-bar`、`-flag`/`.whl` 注入拒絕、`release` 同時宣告 `type` 與 `release_type` 衝突，以及 `register_compiled_module_surface_meta` 弱引用註冊表）；
     - `SnapshotVault.restore_snapshot` 竄改檔案 SHA-256、`state_fingerprint` 不符與未知 `snapshot_id` 拋出 `ErrorCode.CONFIG_INVALID` 之負向測試。
  5. **`core.metadata.contributes` 內建策略與表面輔助負向測試**：
     - `core_policy.py`：`health_checks` 跨模組偽造 `task_id`、`timeout_sec` 越界（`<0.1` 或 `>60.0`）、非布林欄位拒絕；`gated_allow_rules` 非法正規表示式／缺 `pattern` 拒絕；`ctb_audit_readonly_closure_nodes` 組合環路、混入外部或 `union` 空間、鎖定禁制 Scheme（`module://`、`config://`、`yscb.host://`）之直接負向測試；
     - `surface_helpers.py` 與 `workspace_builtins.py`：`probe_workspace_host_dir`、`resolve_workspace_project_root`（含 `!undefined`）、`hash_workspace_surface_trees`、`discover_installed_manifests_map` 與 `load_workspace_locale_catalog` 直接單元測試。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **生產碼審計總計（43 檔 100% 覆蓋）**：共檢出 **`` `[P0]` `` 3 項、`` `[P1]` `` 14 項、`` `[P2]` `` 4 項**（合計 21 項診斷發現；另有 18 檔潔淨通過，4 個大型高內聚狀態機／編解碼核心經禁拆三紅線驗證維持單檔內聚）。微核心六域單向 DAG 與 PEP 562 懶載入門面整體架構穩健，最關鍵之結構債集中於：(1) `foundation/profiler/redaction.py` 硬編碼上層 `core.config.set` CLI 槽位語意之層級倒置（`P0-01`）；(2) `foundation/primitives.py` 混載值物件、AI/工具鏈環境策略、嚴格 JSON 與 POSIX Glob 四條正交變更軸（`P0-02`）；(3) `ConfigStore._config_write_lock` 誤判 `FileLock.acquire(blocking=True)` 回傳值導致之死分支與錯誤碼文件失真（`P0-03`）；以及 `Mode A` 下可徹底收斂之 `__getattr__` 轉發空殼、漏匯出且未接線之 `CoreHealthCheckContribution`（致 `doctor` 手刻拆解裸 `dict`）、跨模組 JSON Schema／RSS ctypes／環境清洗重複骨架。
  2. **測試碼審計總計（8 檔 100% 覆蓋）**：檔案路徑層級為 **`Keep: 8, Merge: 0, Delete: 0`**（零工作區汙染、零孤兒輔助函式），但其中 **6 檔須執行內部純化與跨檔方法級歸位**（消除 `_paths.py` 上層 `"dedicated_gdrive_venv"` 耦合、將重型磁碟複製整合測試遷出 `test_core_architecture.py`、將 `ConfigStore` 測試由 `test_metadata_contributes.py` 遷回 `test_metadata_config.py`、整併 `wave12`/`task04` 碎片方法，並補齊 `observability/streams`、`inspect_module_layers`、`detect_installed_module_drift`、`health_checks` 負向邊界等 `` `[T-06]` `` 缺口）。
- **後續建議（選填）**：
  - 建議於全倉審計彙整拍板後，將本分片處方納入 **`aw.batch` 分波次 `code.full` 交付計畫**，嚴格依底向上順序推進：
    - **Wave 1（`core.foundation` 正交拆分與層級純化）**：執行 `P0-02`（`primitives` 四軸拆分與門面映射）、`P0-01`（`CliRedactionFlagSpec` 宣告式命令槽位注入）、`P1-03`～`P1-06` 與 `P2-03`～`P2-04`，同步整併 `test_foundation.py`、`test_core_architecture.py`、`_paths.py`、`_unit_helpers.py` 並補齊 `foundation` 之 `T-06` 單元測試。
    - **Wave 2（`core.metadata` 重複骨架收斂、DTO 接線與錯誤契約修正）**：執行 `P0-03`（`_config_write_lock` 契約修正）、`P1-01`～`P1-02`（移除 `aggregator.__getattr__`、匯出並接線 `CoreHealthCheckContribution` 與 `ModuleConfigLayersSnapshot`）、`P1-07`～`P1-14` 與 `P2-01`～`P2-02`，同步完成 `test_metadata_config.py` 與 `test_metadata_contributes.py` 跨檔方法歸位與 `T-06` 負向測試閉環。
  - **待開發者拍板之 1 項 `Mode A` 契約決策**：`FlightLogRouter.module_log_path`（`P1-04`，全倉 0 生產呼叫，對應 `docs/core/foundation.md:L131` 之 `+1` 預留口）應於 `Mode A` 連同文件一併裁撤為純 3 軌路由，或保留預留口並收緊為 `ModuleId` 強型別參數。

- [x] 確認開發者對調研結論與後續方向之拍板
