# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-29  
> **上游討論**：無（已於對話確認採用完整方案與 `/workflow-code-full` + `/auto`）  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `JsonValue` 跨模組型別解析相容 Python 3.11–3.14+ | 於 Python 3.12+ 以 `typing.TypeAliasType` 定義 `core.foundation.primitives.JsonValue`（Python 3.11 保留既有 `__forward_module__` 路徑，靜態檢查保留 `if TYPE_CHECKING:` 別名），使任何僅匯入 `JsonObject` / `MutableJsonObject` 的類別（含 `SystemResultView`）於 `typing.get_type_hints(..., include_extras=True)` 與 `DataclassCodec` 皆無 `NameError`。 | DR-01 | P0 |
| **FR-02** | `is_valid_type_annotation` 與 `codec`/`declarative`/`cli` 契約對齊 | `is_valid_type_annotation()` 接受 `TypeAliasType`；`codec.py` 的 `_type_satisfies_bound` 與 `_obj_in_module_prefix`/`_node_mentions_module_prefix` 正確處理 `TypeAliasType`；`declarative.py` 與 `cli/index_compiler.py` 對 CLI DTO 的 `JsonValue` 欄位維持拋出 `ValueError`（不靜默降級為 `str`）。 | DR-01 | P0 |
| **FR-03** | 全倉遞迴別名消除重複與同源隱患 | `core.foundation.dag` 的 `DagSortKey`/`_TaggedSortAtom` 於 Python 3.12+ 同步改用 `TypeAliasType`；移除 `dev/sdk.py` 重複定義的遞迴 `JsonValue`，改由 `core.surface.sdk.advanced` 匯入單一真理來源。 | DR-01 | P0 |
| **FR-04** | Python 3.14 PEP 649 延遲註記防護 | `codec.py` 之 `_resolve_single_class_hints` 與 `infer_sequence_element_dataclass` 於 Python 3.14+ 改透過 `annotationlib.get_annotations` 讀取註記；`test_core_architecture.py` 與 `dev/dev/ast_rules.py` 之 `symtable` 走訪支援類別下 `"annotation"` 子作用域。 | DR-01 | P1 |
| **EC-01** | 異常與邊界驗證 | `infer_sequence_element_dataclass(..., strict_unresolved=True)` 於無法解析註記（含 PEP 649 延遲失敗）時必拋 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)`；CLI DTO 使用 `JsonValue` 欄位必拋 `ValueError`；模組熱卸載 `evict_module_prefix` 正確清除所屬 `TypeAliasType`。 | DR-01 | P0 |
| **NFR-01** | 隔離、零依賴與靜態門禁相容 | `core` 維持 100% Python 3.11+ 標準庫零外部依賴；不更動 `core.surface.sdk.__all__` / `advanced.__all__` 符號清冊；通過 `dev check core --strict`、`dev check dev --strict`、`dev check --all --strict` 及完整子系統回歸。 | DR-01 | P0 |

- **既有踩坑與限制備忘**：
  - `yscb/source/core/tests/_ast_audit_helpers.py` 與 `test_core_architecture.py` 對全域呼叫、條件匯入與 `getattr`/`hasattr` 有嚴格 AST 門禁，須同步擴充 `_IMMUTABLE_GLOBAL_CALLS`（`"TypeAliasType"`）與 `sys.version_info` 條件標準庫匯入白名單（`typing`、`annotationlib`）。
  - `dev/sdk.py` 須維持 `SDK_PURITY_VIOLATION` 零內部依賴（僅允許 `core.surface.sdk(.advanced)`）。
  - 本容器環境為 Python 3.12.3，本地以實機 3.12 驗證無迴歸並針對 `TypeAliasType` 不可展開語意與 PEP 649 讀取路徑補齊單元測試，Python 3.14 實機由下游覆核。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  - `Domain 1 (core.foundation)`：`primitives.py` 定義跨版本 `JsonValue`（3.12+ 為 `TypeAliasType`）與 `_TYPE_ALIAS_TYPES` / `is_valid_type_annotation`；`dag.py` 同步採用 `TypeAliasType`；`codec.py` 提供 `_get_own_annotations` 抽象（3.14+ 走 `annotationlib.get_annotations`）並支援 `TypeAliasType` 上界檢查與熱卸載清理。
  - `Domain 6 (core.surface)`：`declarative.py` 與 `cli/index_compiler.py` 讀取 `primitives._TYPE_ALIAS_TYPES` 攔截 `JsonValue` 等非純量別名進入 CLI 選項。
  - 下游 `dev` 模組：`dev/sdk.py` 消除重複 `JsonValue` 改匯入 `core.surface.sdk.advanced.JsonValue`；`dev/dev/ast_rules.py` 與 `core/tests/_ast_audit_helpers.py`、`test_core_architecture.py` 同步支援 Python 3.12+ `TypeAliasType` 與 Python 3.14 `annotation` 作用域。
- **測試策略歸類**：Bug 修正 → 擴充既有 `yscb/source/core/tests/test_foundation_fs.py`（`TestFoundationFs`）與 `yscb/source/dev/tests/test_sdk.py`（`TestDevSdkPureContract`），覆蓋跨模組 `get_type_hints`、`SystemResultView`、`is_valid_type_annotation`、CLI 拒絕、TypeVar 上界、熱卸載、`DagSortKey`、`codec` PEP 649 路徑與 `dev.sdk.JsonValue` 同一性。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/primitives.py` | Modify | 3.12+ `TypeAliasType` 定義 `JsonValue`、`_TYPE_ALIAS_TYPES` 與 `is_valid_type_annotation` 放行。 |
| `yscb/source/core/core/foundation/dag.py` | Modify | 3.12+ `TypeAliasType` 定義 `DagSortKey` 與 `_TaggedSortAtom`。 |
| `yscb/source/core/core/foundation/codec.py` | Modify | `_get_own_annotations`（3.14+ `annotationlib`）、`_obj_in_module_prefix`/`_node_mentions_module_prefix` 與 `_type_satisfies_bound` 支援 `TypeAliasType`。 |
| `yscb/source/core/core/surface/sdk/declarative.py` | Modify | `_check_cli_choice_homogeneity_and_is_bool` 顯式展開／攔截 `TypeAliasType`（拒絕 `JsonValue`）。 |
| `yscb/source/core/core/surface/cli/index_compiler.py` | Modify | `_extract_choices_and_type_name` 顯式展開／攔截 `TypeAliasType`（拒絕 `JsonValue`）。 |
| `yscb/source/core/tests/_ast_audit_helpers.py` | Modify | 放行 `"TypeAliasType"` 全域不可變呼叫與 `sys.version_info` 條件匯入 `typing`/`annotationlib`。 |
| `yscb/source/core/tests/test_core_architecture.py` | Modify | `symtable` 走訪支援 Python 3.14 類別 `"annotation"` 子作用域。 |
| `yscb/source/core/tests/test_foundation_fs.py` | Modify | 補齊 `JsonValue`/`DagSortKey`/`TypeAliasType`/PEP 649 回歸與負向測試。 |
| `yscb/source/dev/sdk.py` | Modify | 移除重複 `JsonValue`，改由 `core.surface.sdk.advanced` 匯入。 |
| `yscb/source/dev/dev/ast_rules.py` | Modify | `_STDLIB_TOP_NAMES` 納入 Python 3.14 標準庫 `annotationlib`，且 `symtable` 走訪支援類別 `"annotation"` 子作用域。 |
| `yscb/source/dev/tests/test_sdk.py` | Modify | 補齊 `dev.sdk.JsonValue` 單一身分、`CheckValidatorInput` 跨模組型別解析回歸，並對齊 `ast_rules.py` 允許 `core.surface.sdk.advanced`。 |

- **ADR-01**：採用 Python 3.12+ 標準庫 `typing.TypeAliasType` 作為執行期遞迴別名載體（而非在所有消費端補 `import JsonValue` 或僅在 `codec.py` 塞入 `localns={"JsonValue": JsonValue}`），原因為：(1) 連帶修復任意外部程式碼直接呼叫 `typing.get_type_hints(SystemResultView)`；(2) 維持 Python 3.11 零破壞回退與零外部依賴；(3) 符合 PEP 695 設計本意，避免依賴脆弱的 `ForwardRef.__forward_module__` 內部實作細節。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
# core/foundation/primitives.py
_TYPE_ALIAS_TYPES: Final[tuple[type[object], ...]]
JsonPrimitive: TypeAlias = None | bool | int | float | str
# Runtime: TypeAliasType("JsonValue", ...) on Python >= 3.12; TypeAlias + __forward_module__ on Python 3.11
JsonObject: TypeAlias = Mapping[str, JsonValue]
MutableJsonObject: TypeAlias = dict[str, JsonValue]
def is_valid_type_annotation(tp_val: object) -> bool: ...

# core/foundation/codec.py (internal helpers preserving public signatures)
def _get_own_annotations(owner: object, *, as_string: bool = False) -> Mapping[str, object]: ...
def resolve_dataclass_init_hints(dc_cls: type[object]) -> dict[str, object]: ...
def infer_sequence_element_dataclass(fn: object, *, strict_unresolved: bool = False) -> tuple[bool, Optional[object]]: ...

# yscb/source/dev/sdk.py
from core.surface.sdk.advanced import JsonValue
```

- **錯誤與例外契約**：
  - `resolve_dataclass_init_hints`：無法解析註記拋 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`；非 dataclass 拋 `ValueError`。
  - `infer_sequence_element_dataclass(..., strict_unresolved=True)`：無法解析首參數註記時必拋 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`，不逃逸原始 `NameError`。
  - `_check_cli_choice_homogeneity_and_is_bool` / `_extract_choices_and_type_name`：遇到 `JsonValue` 或多型別 `Union` 展開結果時拋 `ValueError`。
- **Bottom-Up 實作順序**：1. `primitives.py` & `dag.py` -> 2. `codec.py` -> 3. `declarative.py` & `cli/index_compiler.py` -> 4. `dev/sdk.py` & `dev/ast_rules.py` -> 5. `core/tests/_ast_audit_helpers.py` & `test_core_architecture.py` -> 6. 單元回歸測試與全套驗證 -> 7. Track A `@build` 熱部署驗證。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：將 `JsonValue` 從 `UnionType` 改為 `TypeAliasType` 後，所有依賴 `get_origin(tp) is not None` 或 `isinstance(tp, type)` 的邊界守衛皆可能行為偏移；已透過獨立盲審子代理全掃 307 個 Python 檔，逐一鎖定 `is_valid_type_annotation`、`declarative.py`、`cli/index_compiler.py`、`codec._type_satisfies_bound`、`codec._node_mentions_module_prefix` 與 `dev/sdk.py` 等全部 6 個連動點。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/foundation.md` | Modify | 於 `code.p07` 補充 `JsonValue` / `DagSortKey` Python 3.12+ `TypeAliasType` 與 `codec.py` PEP 649 相容不變量。 |
| **微觀 (Docstrings)** | `primitives.py`、`codec.py`、`dag.py`、`dev/sdk.py` | Modify | 同步更新 `is_valid_type_annotation`、`_get_own_annotations` 等函式 Docstring 與 Why-Driven 註解。 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `primitives.py`、`dag.py`、`codec.py`、`declarative.py`、`cli/index_compiler.py` 的 `TypeAliasType` 與 Python 3.14 PEP 649 相容修復
- [x] **TASK-02**：更新 `dev/sdk.py`、`dev/dev/ast_rules.py`、`core/tests/_ast_audit_helpers.py`、`core/tests/test_core_architecture.py` 對齊單一 `JsonValue` 與 AST/symtable 門禁
- [x] **TASK-03**：於 `core/tests/test_foundation_fs.py` 與 `dev/tests/test_sdk.py` 補齊跨模組 `get_type_hints`、`SystemResultView`、`TypeAliasType` 與 PEP 649 回歸測試並跑完驗證與 `@build` 熱部署
- [x] **TASK-DOC**：同步更新異動公開／內部介面 Docstrings 與 Why-Driven 註解（中觀 `docs/` 留待 `code.p07` 對齊）

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 在 Python 3.12 宿主執行 `dev check core --strict` 時 `sys.stdlib_module_names` 尚未含 Python 3.14 `annotationlib`，因此同步於 `dev/dev/ast_rules.py` `_STDLIB_TOP_NAMES` 納入 `"annotationlib"`。 | 已回寫 §2，並完成 `dev@build` 熱部署與 `--strict` 零警告驗證。 |
| TASK-03 | Minor | `dev/sdk.py` 既有 1:1 子系統測試檔為 `yscb/source/dev/tests/test_sdk.py`（非 `test_checker.py`），依測試規範就地擴充 `TestDevSdkPureContract` 並放行 `core.surface.sdk.advanced`（與 `ast_rules.py:495` 對齊）。 | 已回寫 §2 與 §5，81/81 通過。 |
