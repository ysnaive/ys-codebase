# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Wave 3 (L2 `metadata` 14 檔) 四層繁中意圖標註與過度防禦精簡評估 (sub_03)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依主計畫拓樸順序執行 Wave 3 (L2 `metadata` 14 檔)：`config/*` 與 `contributes/*` 全數檔案之 Agent-First 四層繁體中文無歧義標註，以及 Step 2《過度設計與冗餘防禦裁決清單》盤點。
- **核心目標**：
  1. **Step 1（已完成）**：完成 `core_v2/source/core/core/metadata/` 旗下 14 個 `.py` 檔案（`14` 份模組級 Docstring + `382` 個類別／函式／方法符號 = **`396` 個符號 100% 覆蓋**，總行數 `11,156 -> 11,512` LOC）之四層繁體中文無歧義意圖標註，經 `strip_docstrings` AST 比對驗證 **100% 執行語意零變更**，且 `Gate 0` 禁用詞彙正則 **0 命中**。
  2. **Step 2（待開發者拍板）**：結合 Wave 1 (`foundation`) 強型別值物件／`DataclassCodec` 與 Wave 2 (`filesystem`) 無連結原子 I/O 不變量、全庫跨領域呼叫點統計（`ext` 外部領域引用、`meta` 領域內引用、`tst` 測試引用）及兩份活規格（`config.md`、`contributes.md`），提交結構化裁決清單供開發者審閱拍板後再進入 Step 3。
- **既有組件復用與查重 (Reuse Discovery)**：對齊 `sub_module_design/metadata/{config,contributes}.md` 與 `tests/test_gate0.py`（包含 `_assert_no_cross_collaborator_private_calls` 禁止跨類別存取 `obj._private`、`_assert_class_full_parity` 公開方法 1:1 對齊與執行期 `get_type_hints()` 檢查）。
- **邊界排除 (Explicitly Excluded)**：Step 1 階段 100% 不變更任何執行期 AST 行為；未獲開發者對 Step 2 清單拍板前，絕不提前執行 Step 3 程式碼刪減。
- **架構影響範圍**：`core_v2/source/core/core/metadata/{__init__.py, config/*, contributes/*}` 共 14 檔。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] Step 1 四層繁體中文無歧義標註驗收結果**：
  - 涵蓋 `__init__.py`、`config/{__init__,infill,manifest,matrix,snapshot}.py`、`contributes/{__init__,aggregator,compiler,provenance,spec,surface_helpers,validator,workspace_builtins}.py` 共 14 檔、`396/396` 個符號 100% 繁中標註覆蓋。
  - 明確標註 `ConfigStore` 雙層組態優先序與寫鎖序（`_guard RLock -> config_store.lock FileLock`）、`SnapshotVault` 雙鎖序（`_guard RLock -> .vault.lock FileLock`）、`_RxAnalyzer` 正則 ReDoS 靜態守門、`ContributesAggregator` 零持鎖磁碟 I/O 與前後 `stat` + `_reload_gen` 防 TOCTOU 快取協議，以及跨層弱引用註冊表（`_CompiledModuleSurfaceRegistry`、`_LocaleGetterDialectRegistry`、`_SdkCoreSessionRegistry`）遵守 `Gate 0` 禁跨類別私有存取之設計意圖。
- **[P00:DR-02] Step 2《Wave 3 (`metadata`) 過度設計與冗餘防禦裁決清單》（待開發者拍板）**：

### A. `【內部瘦身】` 候選項目（共 22 項：100% 保留公開 API 簽章與 `config.md` / `contributes.md` 活規格，符合 `Gate 0` 規範）

| 編號 | 檔案與行號 (Step 1 後) | 目標符號 | 冗餘／過度設計現況 | 具體收斂處方與預期效益 |
| :--- | :--- | :--- | :--- | :--- |
| `META-01` | `config/infill.py:L28-L85` | `cfg_clone_json_value` / `_cfg_merge_cloned_dicts` / `_cfg_infill_missing_into` | 單值拷貝無論純量或容器皆包裝 `{"v": value}` 多配置一層 dict 且造成深度上限偏移 1；兩支內部遞迴函式對已通過 `cfg_clone_json_object` 深度驗證之輸入重複執行不可達之 `depth > MAX_USER_JSON_DEPTH` 分支。 | 純量快速路徑免建包裝 dict，直接對容器委派嚴格拷貝並移除兩處不可達深度重驗分支。 |
| `META-02` | `config/manifest.py:L251-L285, L506-L524, L614-L685` | `parse_manifest_dict` / `_cfg_parse_raw_pip_dependencies` / `_cfg_validate_pip_version_spec` | 解析層預檢保留 `ModuleId`、pip `-` 旗標與 `venv_group` 後，`ModuleManifest.__post_init__` 對同批欄位再次完整重驗；`L253` 歸檔後綴預檢完全被 `L267` 涵蓋。 | 解析層專責鍵白名單與原始型別轉換，單一不變量收斂由 `ModuleManifest.__post_init__` 執行並移除重複後綴預檢。 |
| `META-03` | `config/snapshot.py:L562-L618` | `_cfg_verify_and_load_snapshot_payload` | 還原核驗期間已逐檔算出宿主檔與各備份區檔案之 SHA-256，隨後驗證總指紋時又對記憶體中同一批 `bytes` 重算第二次 SHA-256。 | 直接復用首輪已驗證之各檔 SHA-256 hex digest 計算總狀態指紋，使快照還原雜湊開銷減半。 |
| `META-04` | `config/snapshot.py:L328-L357, L377-L383, L509-L559, L621-L635` | `_cfg_capture_live_workspace` / `_cfg_write_snapshot_staging` / `_cfg_materialize_restore_staging_dir` / `_cfg_is_safe_snap_segment` | `include_bytes=False` 去重探針仍將宿主檔全文讀入記憶體；建立快照與還原暫存重複實作「無連結建目錄骨架 + 原子寫檔」迴圈；`_cfg_is_safe_snap_segment` 為單處呼叫之 5 行薄殼。 | 去重探針改用 `hash_nofollow_regular_sha256` 串流雜湊；提煉共用暫存目錄物化輔助函式並內聯單處薄殼。 |
| `META-05` | `config/matrix.py:L2647-L2680` | `ConfigStore.get_module_value` | `len(parts) > 1` 時 `L2658-L2668` 已走訪 `merged` 巢狀區段，未命中且字面點號鍵亦不存在後，`L2673-L2679` 又對同一個 `merged` 重跑完全相同的第二次死迴圈。 | 移除 `L2671-L2679` 恆未命中之重複迴圈，字面鍵未命中後直接回傳 `clean_default`。 |
| `META-06` | `config/matrix.py:L2563-L2599` | `ConfigStore.load_host_config` | 先呼叫 `DataclassCodec.decode(HostConfig, base_doc)` 驗證卻丟棄回傳實例，當無 `yscb.config.local.json` 時又對同一份 `base_doc` 重複執行第二次完整解碼與映射凍結。 | 保留首次解碼之 `base_cfg`，於 `local_doc is None` 常態路徑直接回傳，省去雙重解碼開銷。 |
| `META-07` | `config/matrix.py:L2688-L2809` | `ConfigStore.set_value` / `ConfigStore.unset_value` | `local=False` 寫入／刪除路徑在單次寫鎖內重複自磁碟讀取並解析同一份 `config.schema.json` 達 2 至 3 次（提取字面點號鍵、機密路徑判定、合併預設值驗證）。 | 於寫鎖內單次讀取磁碟 `config.schema.json` 並將已解析 Schema 字典傳遞予字面鍵提取、機密檢查與寫入前驗證共用。 |
| `META-08` | `config/matrix.py:L1617-L1634` | `_cfg_chmod_private_dir` / `_cfg_ensure_private_local_dirs` | 底層 `ensure_private_dir` 已內建建立目錄並強制套用 POSIX `0o700` 與 Win32 擁有者專屬 DACL，`_cfg_chmod_private_dir` 屬重複之 `os.chmod(..., 0o700)` 樣板。 | 移除 `_cfg_chmod_private_dir`，統一交由 `ensure_private_dir` 守門私有目錄權限。 |
| `META-09` | `config/matrix.py:L1211, L2331-L2362, L3010-L3042` | `_cfg_has_nested_quantifier_redos` / `_cfg_hash_single_config_file` / `parse_locale_chain_tokens` | 同檔定義別名 `_cfg_has_nested_quantifier_redos` 並於呼叫處重複檢查 `len > 512`；單檔指紋拆為兩支僅單處串接之輔助函式；`parse_locale_chain_tokens` 三個分支重複切分、補 `'en'` 與去重樣板。 | 直接呼叫 `has_regex_redos_risk`、合併單檔指紋函式，並收斂語系鏈切分與補齊 `'en'` 共用流程。 |
| `META-10` | `contributes/spec.py:L100-L192` | `ContributesSchemaBundle.from_json` / `__post_init__` / `_ctb_validate_points_schema_structure` | `from_json` 先對整包 `_schema.json` 執行 `clone_strict_json_object`，隨即 `__post_init__` 又對佔主體之 `points_schema` 重複第二次全樹深拷貝；結構檢查重複驗證已保證為純 `str` 之字典鍵型別。 | `from_json` 僅做頂層白名單與純量欄位驗證，將單次深拷貝交由 `__post_init__` 完成並移除重疊之 `type(k) is not str` 判斷。 |
| `META-11` | `contributes/compiler.py:L312-L418, L493-L564` | `compile_extension_points` / `_ctb_enrich_schema_node` | `compile_extension_points` 預先無條件 `copy.deepcopy(local_defs)` 傳入 `pristine_defs`，使 `_ctb_enrich_schema_node` 內建之延遲快照邏輯成為死碼，且在無 `$defs` 分身需求時白做全表深拷貝。 | 初始傳入空 `pristine_defs`，交由首次修改共用 `$defs` 前按需延遲快照原始定義。 |
| `META-12` | `contributes/compiler.py:L127-L179, L454-L490` | `_ctb_strip_all_annotated` / `_ctb_substitute_tv` / `_ctb_hoist_point_defs` | 兩支型別轉換函式尾端重組泛型與 `UnionType` 之 16 行反射退回樣板完全重複；`_ctb_hoist_point_defs` 於首個擴充點匯入空 `merged_defs` 時仍執行無謂的不動點迴圈與兩趟 `$ref` 掃描。 | 提煉 `_ctb_rebuild_generic_alias` 共用反射重組，並於 `merged_defs` 為空時走 `O(1)` 直接匯入快速路徑。 |
| `META-13` | `contributes/provenance.py:L21-L29, L152-L161` | `CtbProvenanceTracker.build` / `ctb_escape_pointer_token` | `Tracker.build()` 先對全量指標排序，緊接著 `ProvenanceGraph.__init__` 又對同批鍵重複排序一次；`ctb_escape_pointer_token` 僅同檔 `ctb_join_pointer` 單處呼叫。 | 移除 `build()` 重複排序，並將單行 RFC 6901 轉義直接內聯收斂至 `ctb_join_pointer`。 |
| `META-14` | `contributes/validator.py:L440-L511, L931-L1098` | `_ctb_validate_schema_value_uncached` / `_ctb_validate_any_of` | `_ctb_validate_schema_value_uncached` 重複執行唯一呼叫端已做完之深度守門、`ctb_deref_schema` 二次解參照與 `replace` 判斷；`_ctb_validate_any_of` 對每分支預先解參照後，進入遞迴又解參照第二次（於 `Optional[T]` 首支命中時完全浪費）。 | `_uncached` 直接接收已解參照之綱要與對齊舊節點；`_ctb_validate_any_of` 改於全分支失敗需挑選診斷時才按需解參照讀取 `type`。 |
| `META-15` | `contributes/validator.py:L290, L514-L669, L1154-L1403` | `ctb_validate_donor_payload` / `_ctb_has_nested_quantifier_redos` / `_ctb_validate_array_node` | 每輪擴充點驗證以 `sum(...)` 掃描全量 `issues` 兩次計算錯誤增量（在僅 `strict=True` 產出 `ERROR` 下等價於 `O(1)` 長度差），且重複查詢 `existing_merged` 與集合差集；陣列 `prefixItems` 與 `items` 重複實作 `uniqueItems` 去重樣板；`L290` 定義無狀態單行別名。 | 改以 `len(issues)` 增量 `O(1)` 判定、合併分桶提取、抽出共用陣列去重輔助函式並移除 `L290` 別名。 |
| `META-16` | `contributes/validator.py:L1435-L1535` | `_ctb_load_contained_locale_json` | 呼叫 `is_valid_relative_segment` 前手寫重驗 `'.'`/`'..'`、`':'` 與 `'\x00'`；且在 `resolve_contained_subpath` 與 `read_nofollow_regular_bytes` 之間重複執行兩次獨立 `lstat`。 | 區段合法性統一委由 `is_valid_relative_segment` 守門，並在保留診斷訊息語意下合併單次 `os.lstat` 預檢。 |
| `META-17` | `contributes/aggregator.py:L368-L506` | `_ctb_branch_matches_value` | 與 `validator.ctb_schema_branch_matches_strict` 重複 138 行 JSON Schema 遞迴匹配狀態機（僅差是否檢查 `required`），且 `L484` 巢狀物件屬性遞迴漏傳 `eff_budget`。 | 於 `validator.py` 提煉帶 `check_required: bool` 參數之共用匹配核心（一併補齊 `eff_budget` 傳遞），`aggregator.py` 僅留薄委派。 |
| `META-18` | `contributes/aggregator.py:L557-L591, L837-L926, L1996-L2145` | `ContributesAggregator.validate_donor_file` / `_ctb_merge_node` / `_ctb_resolve_child_schema` | `validate_donor_file` 於專案覆寫模式重寫與 `_run_target_pipeline` 相同之第一階模組拓撲讀取合併迴圈（且非專案分支未持鎖讀 `_yscb_root`）；`_ctb_merge_node` 重複 6 次子樹替換與溯源／唯一鍵修剪樣板；`_ctb_resolve_child_schema` 重複兩段策略解析。 | 提煉第一階模組聚合共用輔助方法並統一入口持鎖快照；提煉 `_ctb_replace_subtree` 與子節點策略解析輔助函式。 |
| `META-19` | `contributes/aggregator.py:L81-L100, L1726-L1785` | `ContributesAggregator._compute_target_stat_sig` / `AggregatedContributes.__post_init__` | `_compute_target_stat_sig` 對 `core` 語系檔以 `os.scandir` 驗過非連結後，又對每檔重跑完整祖先鏈 `has_symlink_raw_path` 與第二次 `lstat`；`AggregatedContributes.__post_init__` 先建整棵可變 dict/list 副本再由 `ctb_deep_freeze_json` 二次走訪丟棄。 | 單次驗證模組語系目錄無連結後直接取 `DirEntry.stat(follow_symlinks=False)`；以單趟「純 JSON 深度檢查 + 直接建構唯讀代理／元組」取代雙重走訪。 |
| `META-20` | `contributes/surface_helpers.py:L309-L338, L454-L474, L491-L693` | `is_permitted_contributed_mount_root` / `probe_workspace_host_dir` / `resolve_workspace_project_root` / `extract_validated_uri_schemes` | `is_permitted_contributed_mount_root` 前半段祖先攔截與 3 次子路徑探測已被其緊接呼叫之 `is_control_plane_reserved_path` 100% 涵蓋；三處重複手寫路徑 trim／根錨點攔截／無連結正規化；`extract_validated_uri_schemes` 於迴圈內重算 `project_root` 並手寫 `~0`/`~1` 轉義。 | `is_permitted_contributed_mount_root` 直接委派 `not is_control_plane_reserved_path(...)`；提煉 `_try_resolve_nonsymlink_host_path` 共用輔助；將 `project_root` 解析移出迴圈並改用 `ctb_join_pointer`。 |
| `META-21` | `contributes/surface_helpers.py:L99-L103`、`contributes/workspace_builtins.py:L260-L272` | `_LocaleGetterDialectRegistry._cold_stacks_locked` / `_CrossWorkspaceCallHolder` | 原疑為多餘惰性容器，經 `Gate 0` 靜態規則核驗屬 `_audit_scoped_globals_classes_and_imports`（嚴禁模組級／類別級可變屬性 `{}` 或自訂 `threading.local()` 建構呼叫）之必留合規守門設計。 | 轉列第 3.3 節必留安全防線，保留惰性持有器並補齊 `# Why:` 防誤刪註解。 |
| `META-22` | `contributes/workspace_builtins.py:L334-L436, L545-L633` | `is_control_plane_reserved_path` / `scan_workspace_locale_dictionaries` | `is_control_plane_reserved_path` 每次呼叫皆動態重建常數之 `casefold()` 集合與元組；`scan_workspace_locale_dictionaries` 對未宣告語系綁定之模組仍預先建構 `HostPath` 觸發 `realpath` 系統呼叫。 | 將保留名稱 `casefold` 集合提升為模組級不可變常數，並僅於 `mod_id in bound_locale_files` 時才建構比對路徑。 |

### B. `【契約級調整】` 候選項目（共 4 項：涉及公開 `__all__` 或 `config.md` / `contributes.md` 活規格，請開發者拍板）

| 編號 | 檔案與行號 (Step 1 後) | 公開符號與全庫引用統計 | 契約重疊／零跨域引用現況與選項分析 |
| :--- | :--- | :--- | :--- |
| `META-C01` | `config/infill.py:L88-L101`、`config/matrix.py:L1194-L1208` | `DeepInfiller` (`ext=0, meta=11, tst=7`)、`has_regex_redos_risk` (`ext=0, meta=6, tst=7`) | 兩者皆列於 `config/__init__.py` 之 `__all__` 與 `config.md`，惟全庫跨領域直接引用皆為 **`0`**：`DeepInfiller` 僅單一無狀態 `infill` 靜態方法且僅 `ConfigStore.deploy_configurable` 呼叫；`has_regex_redos_risk` 僅 `matrix.py` 與 `validator.py` 內部呼叫。<br>- **選項 1（刪減公開門面）**：自 `config/__init__.py` 與 `config.md` 移除，收斂為 `metadata` 領域內部共用輔助並同步更新單元測試匯入路徑。<br>- **選項 2（保留公開 API，僅做內部收斂）**：維持公開匯出與 `config.md` 不變，搭配 `META-01` / `META-09` 精簡內部實作。 |
| `META-C02` | `contributes/surface_helpers.py:L341-L370`、`contributes/validator.py:L1619-L1772` | `hash_json_dir_shallow` (`ext=0, meta=6, tst=0`)、`validate_locale_bundle` (`ext=0, meta=9, tst=3`) | 兩者皆列於 `contributes/__init__.py` 之 `__all__` 與 `contributes.md`，惟全庫跨領域直接引用皆為 **`0`**：`hash_json_dir_shallow` 僅同檔 `hash_workspace_surface_trees` 內部呼叫（連測試皆零直引）；`validate_locale_bundle` 僅 `aggregator.py` 內部呼叫。<br>- **選項 1（刪減公開門面）**：自 `contributes/__init__.py` 與 `contributes.md` 移除轉為內部輔助函式。<br>- **選項 2（保留公開 API，僅做內部收斂）**：維持公開門面不變，搭配 `META-16` 精簡內部檢查。 |
| `META-C03` | `config/manifest.py:L604-L611`、`contributes/aggregator.py:L1688-L1708` | `lookup_compiled_module_surface_meta` + `lookup_compiled_module_root_default_tasks` (`ext=2` 各處)；`ContributesAggregator.list_extension_points(target_module=...)` (`ext=20`) | (1) 表面註冊寫入單筆三元組，讀取卻拆成兩支各自加鎖查表之公開函式；(2) `list_extension_points` 之單模組參數分支僅將 `get_schema_bundle` 包成單鍵唯讀映射。<br>- **選項 1（整併公開簽章）**：合併表面查詢為單一凍結值物件回傳，並將 `list_extension_points()` 收斂為無參數全量列舉（同步修訂下游 `surface` 呼叫點與活規格）。<br>- **選項 2（保留公開 API）**：維持現有公開簽章與 `Gate 0` 方法對等性不變。 |
| `META-C04` | `config/{manifest,snapshot}.py`、`contributes/{spec,provenance,validator,surface_helpers}.py` | 結構化回傳值物件群：`OptionalDependencySpec`、`ReleaseMeta`、`SnapshotMeta`、`SnapshotRetentionPolicy`、`ContributesSchemaBundle`、`ProvenanceEntry`、`ValidationSeverity`、`ValidationIssue`、`ValidationReport`、`ColdWorkspaceDialectState`、`ValidatedUriSchemeSpec`、`ParsedSpaceContribution`（直接匯入 `ext=0`） | 上述 12 個公開凍結值物件／列舉雖無外部領域直接點名 `import`，但均為高頻公開 API（`ModuleManifest`、`SnapshotVault`、`ContributesAggregator`、`ProvenanceGraph`、`extract_*`）之欄位或回傳值型別契約。<br>- **建議處置**：**全數保留於公開 `__all__` 與活規格**，確保外部呼叫端靜態型別標註與結構化屬性存取完整無缺。 |

### C. `【必留保命】` 關鍵防線清單（已於 Step 1 寫入契約與 `# Why:` 註解，Step 3 嚴禁誤刪）

- **正則 ReDoS 靜態複雜度守門與 Schema 展開預算**：`matrix._RxAnalyzer` / `has_regex_redos_risk`（攔截可空重複群組、巢狀量詞與重疊分支前綴）、`matrix._CfgSchemaDefinitionError`（防止 `not`/`anyOf`/`oneOf` 吞沒損毀 Schema 或危險正則錯誤）以及 `validator._CtbSchemaEvalCtx` / `aggregator._ctb_iter_candidate_branches` 之深度上限、節點預算與 `pinned_refs`（防止 GC 重用 `id()` 造成記憶化快取 ABA 污染）嚴禁刪減。
- **組態機密縱深遮罩與私有目錄權限隔離**：`matrix._cfg_redact_merged_node`（凡 `.config.local` 覆寫、`writeOnly`/`x-yscb-secret`、點號私密鍵或敏感詞路徑一律遮罩為 `'[REDACTED]'`）、`.config.local` 強制 `0o700`/`0o600` 權限，以及 `SnapshotVault` 嚴格排除 `.config.local/` 永不入庫之安全邊界嚴禁弱化。
- **工作區與模組控制平面越權防護**：`aggregator._ctb_validate_project_space_spec_entry` / `_ctb_validate_core_builtin_extras`、`validator.ctb_validate_donor_payload`（阻擋專案 `contribute.json` 覆寫 `core/*` 或模組 `readonly` 空間、禁止掛載控制面保留協議與 `@/` 佔位符、強制忽略 `contribute.local.json`）、`surface_helpers.extract_validated_uri_schemes`（第三方專案外 `config_binding` 必須源自本地 `.config.local`）與 `workspace_builtins.is_control_plane_reserved_path` 全程 `casefold` 比對嚴禁放寬。
- **零持鎖磁碟 I/O、雙鎖序與快取不可變性**：`ConfigStore`（`_guard RLock -> config_store.lock FileLock`）與 `SnapshotVault`（`_guard RLock -> .vault.lock FileLock`）之固定鎖序、`ContributesAggregator` 鎖外讀檔搭配前後 `stat` + `_reload_gen` 雙重核對防 TOCTOU，以及 `ContributesSchemaBundle` / `AggregatedContributes` 之 `ctb_deep_freeze_json` 深層唯讀凍結與 `Gate 0` 弱引用旁路註冊表（`_CompiledModuleSurfaceRegistry`、`_LocaleGetterDialectRegistry`、`_SdkCoreSessionRegistry`）均屬核心架構不變量，嚴禁移除。

## 3. 開放議題與確認紀錄

- [x] 完成 Wave 3 (`metadata` 14 檔 / `396` 個符號) Step 1 四層繁體中文無歧義標註與 AST 100% 執行語意等價驗證。
- [x] 開發者已於 2026-12-04 明確拍板：「後續皆直接收斂確定性，非確定性皆先以保留門面收斂內部，先把所有模塊都跑一遍」——故 `META-01`～`META-22` 全數執行確定性內部收斂，`META-C01`～`META-C04` 100% 保留公開門面與活規格契約。
