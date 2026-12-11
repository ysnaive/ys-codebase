# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：下游對接 DX 正交窄門解鎖與 18 份活規格對齊 (sub_06)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `ScopedVfs` 擁有者唯讀穿隧寫刪與無連結目錄匯入 | `ReadonlyPolicy` 新增 `owner_matcher` / `can_owner_tunnel` 並於冷熱服務雙端接線；`ScopedVfs` 實作 `write_bytes_through_readonly`、`write_text_through_readonly`、`write_json_through_readonly`、`delete_through_readonly` 與 `import_tree_dereferencing_symlinks`。 | P0 | [P00:DR-01], [P00:DR-03] |
| **FR-02** | 公開 `core.schema.inspect` 與 `core.env.list` 現役環境資訊 | 新增 `core.schema.inspect` 安全暴露全模組公開組態／擴充點 JSON Schema（零機密／生效值外洩）；`core.env.list` 補齊 `active`、`bound_modules` 與 `site_packages_dirs`。 | P1 | [P00:DR-02] |
| **FR-03** | `SpaceClient.reset_cursor`、`TaskContext.has_foreground_waiters` 與事件／工具鏈補齊 | 實作 `core.space.reset_cursor` + `SpaceClient.reset_cursor`、`TaskContext.has_foreground_waiters()`、`HF_ENDPOINT`/`HF_HUB_OFFLINE` 工具鏈白名單、`rollback`/`restore` `MODULE_REMOVING_EVENT` 與 `env.repair` `WORKSPACE_RELOADED_EVENT`，並 1:1 同步 Living Specs。 | P1 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 模組 A 呼叫 `write_text_through_readonly` 企圖覆寫模組 B 或 `core` 共同保護之 `/readonly` 檔案 | `can_owner_tunnel` 偵測存在非自身擁有者之 `/readonly` 規則命中，立即拋出 `YscbError(ErrorCode.READONLY_VIOLATION)`。 |
| **EC-02** | `import_tree_dereferencing_symlinks` 來源目錄內含指向 `src_dir` 外部宿主機密檔之惡意符號連結 | `safe_realpath` 包含性檢核攔截越界目標並拋出 `YscbError(ErrorCode.SECURITY_GATED)`，目標 VFS 零寫入。 |
| **EC-03** | 模組 A 呼叫 `ctx.spaces.reset_cursor("project", consumer="mod_b")` 企圖重置他模組游標 | `core.space.reset_cursor` 驗證消費者前綴不屬於呼叫模組，拋出 `YscbError(ErrorCode.ACCESS_DENIED)`。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 門面穩定與零 IPC 探針 | `sdk.__all__`（53）與 `sdk.advanced.__all__`（38）維持不變；`ctx.has_foreground_waiters()` 於同進程記憶體 $O(1)$ 完成判定，零跨進程 Socket 往返。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **[!NOTE]**：凡於公開類別新增方法或於 `CoreSystemModule` 新增任務輸入／方法，必須同步更新對應之 `vfs.md`、`runtime.md`、`foundation.md`、`space.md`、`composition_and_bootstrap.md` 以通過 `test_gate0` 1:1 AST 校驗。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

所有新增能力均沿既有單向分層注入：`ReadonlyPolicy` 於 Domain 2.vfs 暴露純機制 callback，`SpaceRegistry` 於 Domain 2.space 提供無狀態擁有者匹配建構器，`TaskContext` 於 Domain 5.runtime 提供無鎖記憶體探針與 `SpaceClient` 轉發，最終由 Domain 6.bootstrap 統一接線。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | `TOOLCHAIN_ENV_ALLOWLIST` 納入 `HF_ENDPOINT`（含憑證脫敏）與 `HF_HUB_OFFLINE` |
| `core_v2/source/core/core/filesystem/vfs/readonly.py`、`scoped.py`、`space/registry.py` | Modify | 擁有者唯讀穿隧、`*_through_readonly`、`import_tree_dereferencing_symlinks` 與無狀態擁有者匹配器 |
| `core_v2/source/core/core/execution/runtime/` 相關模組 | Modify | `SpaceClient.reset_cursor`、`TaskContext.has_foreground_waiters` 與 Worker `AccessPolicy`/唯讀擁有者接線 |
| `core_v2/source/core/core/surface/bootstrap/factory.py`、`system_module.py` | Modify | `core.schema.inspect`、`core.space.reset_cursor`、`core.env.list` 擴充及 `rollback`/`restore`/`env.repair` 事件 |
| `core_v2/sub_module_design/` 5 份 Active Living Specs | Modify | 1:1 同步公開類別方法簽名與系統任務清冊 |
| `core_v2/tests/` 4 套測試套件 | Modify | 補齊 5 組下游 DX 能力與安全邊界之端到端測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]**：以顯式 `*_through_readonly` 方法取代預設 `write_*` 隱式穿隧，同時兼顧防呆安全性與空間擁有者自主維護能力。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/filesystem/vfs/readonly.py & scoped.py
class ReadonlyPolicy:
    def __init__(self, matcher: Optional[Callable[[HostPath], bool]] = None, *, owner_matcher: Optional[Callable[[HostPath, str], bool]] = None) -> None: ...
    def update_matcher(self, matcher: Callable[[HostPath], bool], *, owner_matcher: Optional[Callable[[HostPath, str], bool]] = None) -> None: ...
    def can_owner_tunnel(self, path: HostPath, owner: str) -> bool: ...

class ScopedVfs:
    def write_bytes_through_readonly(self, uri: SemanticUri | str, data: bytes) -> None: ...
    def write_text_through_readonly(self, uri: SemanticUri | str, text: str, *, encoding: str = 'utf-8', normalize_lf: bool = True) -> None: ...
    def write_json_through_readonly(self, uri: SemanticUri | str, payload: JsonObject, *, indent: int = 2) -> None: ...
    def delete_through_readonly(self, uri: SemanticUri | str, *, recursive: bool = False) -> bool: ...
    def import_tree_dereferencing_symlinks(self, src_dir: HostPath, dst_uri: SemanticUri | str) -> int: ...

# core/execution/runtime/contracts.py
class SpaceClient:
    def reset_cursor(self, space_id: SpaceId | str, *, consumer: Optional[str] = None) -> int: ...

class TaskContext(ABC):
    def has_foreground_waiters(self) -> bool: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：非唯一擁有者穿隧拋 `READONLY_VIOLATION`；越界連結匯入拋 `SECURITY_GATED`；越權重置游標拋 `ACCESS_DENIED`。
- **階段決策紀錄**：[P03:DR-01] 所有預設參數維持向下相容，既有呼叫端零破壞。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- **需求對齊**：FR-01 ~ FR-03 完整對應 `R03` 定案之 5 組下游解鎖處方。
- **邊界防護**：EC-01 ~ EC-03 嚴格阻斷跨模組越權穿隧、符號連結逃逸與跨模組游標破壞。
- **依賴純淨**：100% 符合 NFR-01 零第三方依賴與 53+38 符號集約束。
- **靈魂拷問與防護解法**：`KernelVfs` 繼承 `ScopedVfs` 後自動共用 `write_*_through_readonly` 簽名，確保冷熱雙端與測試治具完全一致。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/ROADMAP.md`、`core_v2/handoff.md` | Modify | 登記封版前下游 DX 解鎖能力，銜接 Wave 2/3 移植 |
| **專題手冊** | `core_v2/sub_module_design/` 5 份規格書 | Modify | 1:1 同步新方法簽名與 `core.schema.inspect` / `core.space.reset_cursor` 契約 |
| **設計決策** | `core_v2/sub_module_design/surface/sdk.md` | Modify | 補充說明 `@on_migrate` 先於 `on_init` 執行時應使用局部 `ModuleEnv(ctx.workspace_root)` 之慣例 |
| **微觀註解** | 相關 `.py` 源碼檔案 Docstrings | Modify | 補齊新公開方法與安全邊界說明 |
| **發布日誌** | `CHANGELOG.md` | Modify | 彙整下游 DX 解鎖交付摘要 |

- **決策定稿**：**[P04:DR-01]** 核准與 `sub_05` 同步實作與盲審驗收。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `ReadonlyPolicy` 擁有者穿隧、`ScopedVfs.*_through_readonly`、`import_tree_dereferencing_symlinks`、`AccessPolicy` 接線與 `HF_*` 白名單
- [x] **TASK-02**：實作 `SpaceClient.reset_cursor`、`core.schema.inspect`、`core.env.list` 擴充、`TaskContext.has_foreground_waiters` 與 `rollback`/`restore`/`env.repair` 事件
- [x] **TASK-03**：於對應測試套件補齊 `vscode-support`、`ast`、`knowledge-db` 擬真場景與負向越權回歸測試
- [x] **TASK-DOC**：1:1 同步 5 份 Active Living Specs 與 `sdk.md` 遷移指引並通過 `Gate 0`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
