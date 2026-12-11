# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Wave 1 (L0 `foundation` 7 檔) 四層繁中意圖標註與過度防禦精簡評估 (sub_01)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：針對拓樸根節點 Wave 1 `core.foundation`（`__init__.py`、`primitives.py`、`errors.py`、`codec.py`、`observability.py`、`profiler.py`、`proc.py` 共 7 檔）先完成 Step 1 四層繁體中文無歧義意圖標註，再交出 Step 2《過度設計與冗餘防禦裁決清單》供開發者拍板後執行 Step 3 簡化遷移。
- **核心目標**：100% 覆蓋 `foundation` 全部 7 份模組頂層、67 個類別與 439 個非 `@overload` 函式／方法（合計 506 個符號）之繁中契約標註，確立強型別建構不變量（Post-init Invariants），並盤點出可無損拔除之內部重複檢查、死狀態與冗餘系統呼叫。
- **既有組件復用與查重 (Reuse Discovery)**：對齊 `core_v2/sub_module_design/foundation/foundation.md` 活規格與 `tests/test_gate0.py` AST 守門規則。
- **邊界排除 (Explicitly Excluded)**：第一段（Step 1 + Step 2）嚴格保持執行期語法樹 100% 零行為變更（已通過剝除 Docstring 後之 `ast.dump` 完全等價證明）；未獲拍板前不修改任何執行邏輯。
- **架構影響範圍**：`core_v2/source/core/core/foundation/*.py`（Step 1 已完成標註：`8,659 -> 9,213` 行，`506/506` 符號 100% 覆蓋）。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] Step 1 完成狀態與建構不變量確立**：已完成 `foundation` 全 7 檔四層繁中標註與 45 處區段／`# Why:` 防坑註解，確立 `ModuleId`、`TaskId`、`EventId`、`HostPath`、`SemVer4`、`VersionConstraint`、`SemanticUri`、`SpaceId`、`SpacePath`、`SnapshotGen`、`EnvHash`、`ErrorDetail`、`ProfilerNodeSnapshot` 等值物件於建構完成後即 100% 保證型別純度、UTF-8 合法性與數值區間，作為本波及後續 Wave 2～Wave 6 拔除二次重驗之基準。
- **[P00:DR-02] Step 2《Wave 1 (`foundation`) 過度設計與冗餘防禦裁決清單》（待拍板）**：

### A. `【內部瘦身】` 候選項目（共 14 項：100% 不改公開 API 簽章與 `foundation.md` 規格，建議全數執行精簡）

| 編號 | 檔案與精確行號 | 目標符號 | 現況過度防禦／重複設計問題 | Step 3 具體精簡處方 | 預估淨減／效益 |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **FND-01** | `primitives.py` (L605–L642) | `VersionConstraint` | `__post_init__` 已逐句執行 `_parse_single_constraint_clause` 驗證卻丟棄結果，導致每次 `satisfies()` 都重新切分字串並重跑正則與 `SemVer4.parse`。 | 於凍結實例保存私有快取欄位 `_clauses: tuple[_FndConstraintClause, ...]`（`init=False, repr=False, compare=False`），`satisfies()` 直接評估預解析子句。 | 消除求解器熱路徑重複正則解析 |
| **FND-02** | `primitives.py` (L729–L749) | `SemanticUri.join` / `parent` / `bind_module` | `join()` 手動檢查完新增區段後呼叫 `SemanticUri(...)`，觸發 `__post_init__` 對已知合法的 `self.scheme` 與既有前綴區段再次重跑全套正則與 `validate_relative_segment`。 | 新增內部受信任建構輔助（或僅驗證新增 `parts` 後直接組裝），免除對既有合法前綴與 `scheme` 的二次驗證。 | 約 `-12` 行，消除二次驗證 |
| **FND-03** | `primitives.py` (L1063–L1067) | `require_typed_frozenset` | 先檢查一次 `str/bytes/bytearray/memoryview` 並轉 `tuple(items)`，傳入 `require_typed_tuple` 後又重複檢查一次相同容器黑名單並二次呼叫 `tuple(...)`。 | 合併容器型別前置檢查並單次迭代收斂為 `frozenset`。 | 約 `-5` 行，少一次容器配置 |
| **FND-04** | `codec.py` (L866–L885, L1366–L1410, L1448–L1469) | `_canonical_map_key_str` / `_encode_untyped_value` / `_encode_scalar_typed` | 對已保證建構不變量的 `SnapshotGen` 寫出 `type(val) is SnapshotGen and isinstance(val, SnapshotGen)` 並重跑 `_assert_int64_range`；對 `_STR_VO_TYPES` 值物件重複呼叫 `_check_str_valid_utf8(str(val))`。 | 依賴值物件建構後不變量，移除多餘 `isinstance`、二次 int64 檢查與二次 UTF-8 編碼測試，直接讀取 `val.value` 或 `str(val)`。 | 約 `-15` 行，加速編碼熱路徑 |
| **FND-05** | `codec.py` (L968–L1027) | `_validate_schema` | 解包 `_unwrap_ref_leaf` 前後重複檢查兩次 `_is_forbidden_any_type` / `ClassVar`，且第 980 行無鎖讀取 `cache.valid_type_schemas`（與 `_ensure_schema_valid_once` 持鎖規範不一致）。 | 收斂重複禁用型別斷言，並統一透過持鎖或執行緒局部 `valid_schemas` 查詢快取。 | 約 `-8` 行，消除無鎖競態 |
| **FND-06** | `codec.py` (L2164–L2224) | `SchemaExporter.export` | `_export_schema_node` 全程由內部新建純字典與已編碼預設值組裝，出口卻對整棵輸出樹再跑一次全遞迴 `clone_strict_json_object`（當根自引用時更對 `root_obj` 連續深拷貝兩次）。 | 僅於根自引用分支做必要複本隔離，拔除出口對全新內部字典的整樹重複深拷貝驗證。 | 約 `-10` 行，省去整樹二次深拷貝 |
| **FND-07** | `observability.py` (L650–L652) | `_obs_is_allowed_posix_root_link` | 僅 1 行無狀態轉發殼 `return is_allowed_posix_root_symlink(anc)`。 | 拔除 1 行私有轉發殼，呼叫端直接呼叫 `is_allowed_posix_root_symlink`。 | `-5` 行 |
| **FND-08** | `observability.py` (L1034–L1075) | `LogRotator._append_internal` | 單次寫入一行日誌期間，因 `_obs_verify_regular_or_missing`、`_cross_process_log_lock` 與 `_file_needs_newline_repair` 各自重驗祖先鏈，導致同一父目錄鏈被連續重複執行 **5 趟**自根至葉的 `os.lstat` 掃描。 | 於 `_append_internal` 取鎖前後合併祖先鏈檢查（內部子步驟增設 `ancestors_verified=True` 快徑），維持同等防 Symlink 強度下消除 4 趟冗餘系統呼叫。 | 約 `-12` 行，減少約 80% `lstat` 次數 |
| **FND-09** | `observability.py` (L503–L514, L516–L529, L532–L545) | `_ThreadLocalStdoutProxy` (`isatty` / `fileno` / `buffer`) | 三個方法複製貼上完全相同的 9 行 `_StdoutProxyState.instance()` 三元判斷式（單次呼叫重複取 3 次單例）。 | 提取單一私有輔助方法 `_active_capture_buf()` 共用。 | 約 `-20` 行 |
| **FND-10** | `profiler.py` (L1027–L1065) | `_ScopeGuard` (`_relative`) | `__slots__` 與 `__init__` 保存 `self._relative = relative`，但全類別與全模組 `0` 處讀取該欄位（死狀態）。 | 移除無用之 `_relative` 參數與 slot。 | `-5` 行 |
| **FND-11** | `profiler.py` (L633–L672, L1480–L1527) | `_decode_snapshot_node` / `_parse_execution_trace_dict` | 呼叫 `ProfilerNodeSnapshot(...)` 與 `ExecutionTraceRecord(...)` 前，手動執行一整套 `require_pure_*`、`safe_real_to_float`、`require_typed_tuple` 與 `clone_strict_json_object`，進入建構子 `__post_init__` 後立刻 100% 原樣重跑第二遍。 | 保留前置容器型別與 DoS 長度上限檢查，將純量範圍、字串元組與字典深拷貝統一交由目標 `dataclass.__post_init__` 單次完成。 | 約 `-35` 行，消除雙重深拷貝 |
| **FND-12** | `profiler.py` (L1770–L1809, L1858–L1893, L1994–L2025) | `FlightLogRouter` | ① `self._daemon_path` 於 `__init__` 預解析、`record_daemon` 覆寫，但全類別 `0` 處讀取（`daemon_log_path` 每次重算）；② `record_*` 組裝已脫敏乾淨字典後呼叫 `append_jsonl` 又重跑整樹深拷貝；③ `read_recent_perf` 未將 `limit` 下傳或避免唯讀時觸發陳舊暫存檔掃描。 | 移除死欄位 `self._daemon_path`；為 `LogRotator` 提供內部受信任單行序列化寫入快徑（保留公開 `append_jsonl` 嚴格檢查不變）與唯讀開啟模式。 | 約 `-20` 行，消除寫日誌三次拷貝 |
| **FND-13** | `proc.py` (L670–L672, L1209–L1287, L931–L957) | `_has_posix_proc_stat` / `ManagedProcessTree.__init__` / `_SignalRegState.handle_os_signal` | ① `_has_posix_proc_stat()` 為回傳常數 `_HAS_POSIX_PROC_STAT` 之 1 行轉發殼；② `ManagedProcessTree.__init__` 異常回滾區手寫重複三管道關閉迴圈（與 `close_pipes` 重複）；③ `handle_os_signal` 與 `SignalWakeupGuard._restore_if_owned` 重複相同之 handler 還原樣板。 | 內聯 `_HAS_POSIX_PROC_STAT` 常數，並共用管道關閉與 handler 還原輔助函式。 | 約 `-22` 行 |
| **FND-14** | `proc.py` (L1631–L1658) | `build_isolated_python_env` | ① 每次呼叫重建 `hijack_upper` 集合（已存在模組常數 `_MANAGED_HIJACK_ENV_UPPER`）；② 重複宣告 `_ISOLATED_ENV_PROXY_CRED_RE` 與含已被前段擋掉之 `PIP_*` 鍵集合，且對 `extract_toolchain_env` 已脫敏過的輸出又重複執行第二次正則脫敏。 | 復用 `_MANAGED_HIJACK_ENV_UPPER` 與 `primitives` 統一 URL 憑證脫敏輔助，移除對 `extract_toolchain_env` 結果的二次正則替換與無效 `PIP_*` 鍵。 | 約 `-20` 行 |

### B. `【契約級調整】` 候選項目（共 2 項：涉及公開 `__all__` 或 `foundation.md` 簽章，請開發者裁決留或調整）

| 編號 | 檔案與精確行號 | 目標符號 | 全庫引用事實與設計重疊說明 | 選項建議（請拍板） |
| :---: | :--- | :--- | :--- | :--- |
| **FND-C01** | `primitives.py` (L103–L131, L1228–L1233) | `extract_toolchain_env`、`validate_min_sec` | 經全庫 94 檔掃描，這兩個符號在 `foundation/` 以外之外部生產代碼引用數皆為 **`0`**（`extract_toolchain_env` 僅 `proc.py` 呼叫 1 次；`validate_min_sec` 僅 `clamp_wait_sec` 與 `ms_to_safe_sec` 呼叫），但目前列於 `core.foundation.__all__` 與 `foundation.md` 公開契約中。 | **選項 1（建議保守維持公開）**：保留於 `foundation` 公開門面供未來 `dev 2.0` 子進程工具鏈使用，零規格異動。<br>**選項 2（收斂公開門面）**：自 `foundation.__init__.__all__` 與 `foundation.md` 移出，降為 `foundation` 子模組內部輔助（需同步調整測試匯入）。 |
| **FND-C02** | `primitives.py` + `observability.py` | 等待秒數驗證函式群（`clamp_wait_sec`、`validate_min_sec`、`validate_non_negative_sec`、`require_non_negative_sec`、`clamp_positive_sec`、`ms_to_safe_sec`） | 兩個模組共暴露 6 個秒數校驗公開函式，其中 `validate_non_negative_sec` 與 `clamp_wait_sec` 僅差在對 `+inf` 的處理（前者拋錯、後者夾限至 `MAX_SAFE_WAIT_SEC`）。 | **選項 1（建議僅合併內部實作）**：維持公開函式名稱與語意不變，僅將底層浮點數驗證邏輯收斂共用。<br>**選項 2（公開 API 整併）**：刪減公開秒數輔助函式並同步修改跨領域呼叫點與 `foundation.md`。 |

### C. `【必留保命】` 關鍵防線清單（已於 Step 1 加上 `# Why:` 或契約標註，Step 3 嚴禁誤刪）

1. **`primitives.py` `_resolve_canonical_host_path` `.venv` 頂層啟動器符號連結豁免**：保留 `.venv/{bin,Scripts}/python*` 符號連結本身不穿透，否則虛擬環境直譯器無法定位 `pyvenv.cfg`。
2. **`primitives.py` `strict_parse_json_object` 解碼後二次走訪**：`json.loads` 會將合法 ASCII 文本 `\uD800` 解碼出孤立 UTF-16 Surrogate 字元，無法單靠輸入前 `raw_text.encode("utf-8")` 攔截，必須保留解碼後字串與深度檢查。
3. **`observability.py` `CancellationToken.cancel_deferred` 鎖外回呼與 `_open_non_inheritable_fd` `O_NONBLOCK`**：分別防範回呼反查外部業務鎖引發 ABBA 死鎖，以及防範日誌路徑遭替換為 FIFO 命名管道造成進程永久阻塞。
4. **`codec.py` `DataclassCodec.evict_module_prefix` 觸發 `typing._cleanups`**：防止插件熱卸載後 Python 標準庫泛型快取殘留舊類別引用造成記憶體洩漏。
5. **`proc.py` `_is_process_alive_windows` `WaitForSingleObject(0)` 與 POSIX `waitid(..., WNOWAIT)`**：分別防範 Windows 退出碼 `259` 偽裝存活，以及防止 POSIX 根進程過早收割導致 PGID 被重用而誤殺或漏殺殘留子進程群組。

## 3. 開放議題與確認紀錄

- [x] Step 1：`foundation` 全 7 檔（506 個符號）四層繁中無歧義標註已完成並通過雙模驗證。
- [x] Step 2 開發者已拍板：`FND-C01`（`extract_toolchain_env`）保留公開供下游 `dev` 使用；`FND-C02` 連公開 API 一併刪減整併（由 6 個秒數驗證函式收斂為 `clamp_wait_sec`、`clamp_positive_sec`、`ms_to_safe_sec` 3 個正交公開原語，拔除 `validate_min_sec`、`validate_non_negative_sec`、`require_non_negative_sec` 並同步更新跨領域呼叫點與 Living Specs）；其餘 `FND-01`～`FND-14` 內部瘦身全數納入執行。
