# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Wave 3 (L2 `metadata` 14 檔) 四層繁中意圖標註與確定性內部收斂 (sub_03)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `core.metadata` 全 14 檔 100% 四層繁中無歧義標註 | 完整覆蓋 `config/*` 與 `contributes/*` 全數模組頂層、類別與非 `@overload` 函式／方法之繁中契約標註與 `# Why:` 防坑註解，零觸發 `Gate 0` 禁用詞彙。 | P0 | [P00:DR-01] |
| **FR-02** | `META-01`～`META-22` 確定性內部冗餘收斂 | 拔除單值拷貝包裝與不可達深度重驗、解析層與 `__post_init__` 雙重驗證、快照還原重複 SHA-256、`ConfigStore` 死迴圈／雙重解碼／寫鎖內重複三次讀磁碟 Schema、`ContributesSchemaBundle` 雙重全樹拷貝、`compiler` 無條件 `$defs` 深拷貝與重複反射樣板、`validator` 重複解參照與 `O(P*I)` 錯誤統計、`aggregator` 漏傳預算與重複第一階迴圈／重複 `has_symlink_raw_path`、以及 `surface_helpers`/`workspace_builtins` 重複掛載祖先探測與熱路徑雙重檢查鎖。 | P0 | [P00:DR-02] |
| **FR-03** | `META-C01`～`META-C04` 公開門面與活規格 100% 保留 | 依開發者「非確定性皆先以保留門面收斂內部」之全域裁決，100% 保留 `config/__init__.py`、`contributes/__init__.py` 與 `sub_module_design/metadata/{config,contributes}.md` 全部公開符號與方法對等性。 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `_ctb_branch_matches_value` 與 `ctb_schema_branch_matches_strict` 嚴格度語意差異 | 保留 `_ctb_branch_matches_value` 寬鬆結構相容語意（不強制檢驗字串值物件與 `required` 以容許寬容合併分支選擇），並補齊巢狀物件屬性遞迴之 `eff_budget` 預算傳遞防止深層複雜度逃逸。 |
| **EC-02** | `SnapshotVault` 去重探針（`include_bytes=False`）遭遇符號連結或非一般宿主組態檔 | 串流雜湊前顯式保留 `has_symlink_raw_path`（拋 `SECURITY_GATED`）與 `S_ISREG`／`MAX_JSON_FILE_BYTES` 驗證（拋 `CONFIG_INVALID`），維持錯誤碼契約 100% 一致。 |

### 1.3 非功能需求 (Non-Functional Requirements)

- **NFR-01（靜態契約與資源紀律）**：通過 `gate0`（含 `symtable` 零未定義／零死匯入檢查）與雙模 `metadata_packaging` 全量測試，`0 ResourceWarning`。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- 遵守 `Gate 0` 禁止跨類別存取 `obj._private` 規則，保留 `_CompiledModuleSurfaceRegistry`、`_LocaleGetterDialectRegistry` 與 `_SdkCoreSessionRegistry` 弱引用旁路表。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

- 維持 `foundation -> filesystem -> metadata.{config,contributes}` 單向依賴拓撲，所有收斂均封閉於模組私有輔助與方法實作內部。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 異動類型 | 職責與變更摘要 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/metadata/{__init__.py, config/*, contributes/*}` | Modify | 完成全 14 檔四層繁中標註與 `META-01`～`META-22` 確定性內部收斂 |
| `core_v2/source/core/core/__init__.py` | Modify | 補齊微內核根套件四層繁中模組契約標註 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[ADR-01] 寫鎖內單次讀取磁碟 Schema 共用**：`ConfigStore.set_value` 與 `unset_value` 於持鎖期間僅讀取一次 `config.schema.json`，同時供應字面點號鍵提取與候選組態驗證，消除單次寫入重複三次磁碟讀取與預設值提取。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# 公開 API 100% 維持不變；新增內部收斂核心輔助簽名代表：
def _cfg_materialize_area_tree(area_root: HostPath, dirs: tuple[str, ...], files: tuple[tuple[str, bytes], ...]) -> None: ...
def _cfg_validate_against_loaded_schema(schema_doc: Optional[JsonObject], candidate_doc: JsonObject, *, defaults_doc: Optional[JsonObject] = None) -> None: ...
def _ctb_rebuild_generic_alias(tp: object, origin: object, new_args: tuple[object, ...]) -> object: ...
def _ctb_replace_subtree(incoming: JsonValue, ptr: str, schema: JsonObject, defs: JsonObject, donor: str, prov: CtbProvenanceTracker, ctx: _CtbMergeCtx) -> JsonValue: ...
def _try_resolve_nonsymlink_host_path(base_dir: Path, raw_text: str) -> Optional[HostPath]: ...
```

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- 已核驗移除之私有別名與輔助（`_cfg_chmod_private_dir`、`_cfg_is_safe_snap_segment`、`_cfg_hash_existing_config_file`、`ctb_escape_pointer_token`）於 `tests/` 均為零直接引用，且 `symtable` 無殘留死匯入。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- 保留 `sub_module_design/metadata/{config,contributes}.md` 100% 不變，`META-C01`～`META-C04` 留存於 `P00_discuss.md` 供全模組掃描完成後統一評估。

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] 完成 `core.metadata` 14 檔與 `core/__init__.py` 四層繁中無歧義標註
- [x] 實作 `META-01`～`META-22` 確定性內部收斂並清理衍生未用匯入
- [x] 通過 `-B` 與 `-O -B` 雙模 `gate0` 及 `metadata_packaging` 驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

- 無偏差；完全依開發者全域裁決保留公開門面並完成全部確定性內部收斂。
