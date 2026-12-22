# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 與 AST 2.0 零預設空間收斂與運行時 P0 真蟲加固  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `ast` 零預設空間收斂 | 移除 `ast/contributes/core.json`（不註冊 `ast/source`）與 `ast/contributes/ast.json` 之預設 `spaces`；`AstContributesSpec.spaces`、`AstConfig.default_spaces`、`normalize_space_ids` 預設回退與 `config.project.json.tmpl` 全數收斂為空元組 `()`／`[]`；母倉 `core_v2/yscb/config/ast/config.project.json` 對齊 `["project/module_source"]`。 | P0 | [P00:DR-01] |
| **FR-02** | `core/workspace` 關閉預設監聽 | `core/filesystem/space/registry.py` 內建 `core/workspace` 改設 `watch=False`，僅由下游模組或專案顯式宣告 `watch=True` 之具名空間納入 `core.watcher` 監聽。 | P0 | [P00:DR-01] |
| **FR-03** | 根治 `ast.bg_sync` 事件因果閉環 | `sync_index` 支援 `skip_scan: bool = False`，`ast.bg_sync` 改以 `skip_scan=True` 呼叫，絕不於 `core.space_updated` 事件回合內再度呼叫 `ctx.spaces.scan` 發射同名事件。 | P0 | [P00:DR-03] |
| **FR-04** | 大倉空庫前景非阻塞與無空間優雅降級 | `_ensure_snapshot_ready` 於 `target_spaces == ()` 直接回傳 `((), False, 0)`；當有空間且 `space_gen == 0` 先行輕量 `ctx.spaces.scan` 取得真實 `pending_dirty`（常駐 Daemon 同步觸發 `ast.bg_sync`）；除 `force_sync=True` 外僅於 `1 <= pending_dirty <= cfg.auto_sync_max_dirty_files` 執行前景同步，超過門檻立即回報 `is_stale=True` 且不觸發阻塞或建空 DB 崩潰。 | P0 | [P00:DR-02] |
| **FR-05** | `ast` 解析迴圈合作取消防 `transport_lost` | `sync_index`、`_parse_dirty_files` 與 `L0Service.parse_files` 於每檔與每批解析前呼叫 `ctx.cancel_token.raise_if_cancelled()`，遭 `ast:db` 搶占時優雅退出並回報 `TASK_PREEMPTED`，不觸發 `worker_pool` 強殺 worker socket。 | P0 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 專案未貢獻任何 L1 空間時呼叫 `ast status`/`sync`/`find`/`callers`/`outline`/`slice` | L0（`outline`/`slice`/`query_regions`）零影響正常工作；`status` 回傳 `stale=False, spaces=()` 與設定指引；`sync` 回傳 `noop`；`find`/`traverse`/`resolve` 回傳 0 結果且不建空 DB 或報 `SPACE_NOT_FOUND`。 |
| **EC-02** | 空庫大倉（`db_on_disk=False`, `pending_dirty > auto_sync_max_dirty_files`）執行 `ast find`/`callers` | 不呼叫前景 `AST_SYNC_REF`、不建空 DB；立即回傳 `ast_generation=0, is_stale=True, pending_dirty_files=N` 與 `--sync` 提示；若帶 `--sync` 則正常同步建庫。 |
| **EC-03** | `ast.bg_sync` 執行中途遭前景 `ast.sync` 搶占 `ast:db` | `cancel_token.raise_if_cancelled()` 立即中斷當前批次並釋放 `ast:db`，前景 `ast.sync` 正常取得鎖並完成（零 `transport_lost`）。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 合規與測試品質 | `dev check --all --strict` 0 fails / 0 warns；`core`、`ast` 全量測試 `-O -B -W error::ResourceWarning` 100% 通過；`verify_repo_meta.py` 2/2 通過；零觸碰 1.x 主線。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`**：既有多支 `ast` 單元/整合測試依賴預設 `ast/source` 空間，移除後測試沙盒須比照真實下游顯式於 `config/core/contribute.json` + `config/ast/contribute.json`（或測試 fixture）貢獻測試專用空間，並新增專門測試驗證「零空間配置」與「大倉空庫非阻塞」。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core.watcher (only explicit watch=True spaces; core/workspace watch=False)
   └─ emit core.space_updated ─▶ ast.bg_sync (skip_scan=True, cancel_token cooperative)
                                      └─ diff -> _parse_dirty_files -> WAL commit

Foreground ast find/callers/resolve:
   └─ _ensure_snapshot_ready:
        spaces==()               ─▶ ((), False, 0) [no DB touch]
        space_gen==0             ─▶ lightweight ctx.spaces.scan (reveals dirty + wakes bg_sync)
        1<=dirty<=max or --sync  ─▶ foreground AST_SYNC_REF
        dirty > max (not --sync) ─▶ fast return (is_stale=True, pending=dirty) [non-blocking]
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/filesystem/space/registry.py` | Modify | 內建 `core/workspace` 改設 `watch=False` |
| `core_v2/yscb/source/core/tests/test_vfs_storage_space.py` | Modify | 補齊 `core/workspace` `watch=False` 斷言 |
| `core_v2/yscb/source/ast/contributes/core.json` | Delete | 移除預設 `ast/source` 空間宣告 |
| `core_v2/yscb/source/ast/contributes/ast.json` | Modify | 移除 `"spaces": ["ast/source"]` 預設貢獻 |
| `core_v2/yscb/source/ast/sdk.py` | Modify | `AstContributesSpec.spaces=()`、`AstConfig.default_spaces=()`、`StatusOutput.render_text` 補無空間提示 |
| `core_v2/yscb/source/ast/configurable/config.project.json.tmpl` | Modify | `"default_spaces": []` |
| `core_v2/yscb/source/ast/ast_engine/grammar_registry.py` | Modify | `normalize_space_ids` / `extract_contributes_spec` / `GrammarRegistry` 預設 `fallback=()` |
| `core_v2/yscb/source/ast/ast_engine/sync_engine.py` | Modify | 支援 `skip_scan`、零空間 `noop`、無空間 `status` 非 stale、解析迴圈合作取消 |
| `core_v2/yscb/source/ast/ast_engine/l0_service.py` | Modify | `parse_files` 批次迴圈合作取消檢查 |
| `core_v2/yscb/source/ast/ast_engine/engine.py` | Modify | `_ensure_snapshot_ready` 統一門檻與空庫/無空間安全查詢路徑 |
| `core_v2/yscb/source/ast/module_entry.py` | Modify | `ast.bg_sync` 改傳 `skip_scan=True` |
| `core_v2/yscb/source/ast/README.md` | Modify | 同步更新零預設空間說明 |
| `core_v2/yscb/source/ast/tests/*.py` | Modify | 測試沙盒顯式貢獻空間，補齊零空間、因果閉環防回歸、大倉非阻塞與合作取消測試 |
| `core_v2/yscb/config/ast/config.project.json` | Modify | `default_spaces` 對齊 `["project/module_source"]` |
| `core_v2/_meta/sub_module_design/ast/ast.md` | Modify | 同步規格：`AstContributesSpec.spaces=()`、`AstConfig.default_spaces=()` 與空庫非阻塞契約 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `ast` 本體不貢獻任何空間（刪 `contributes/core.json`），L1 空間完全由下游專案或模組以 `core.spaces` + `ast.spaces` 顯式貢獻；L0 維持零配置直讀。
- **[P02:DR-02]** `sync_index(..., skip_scan: bool = False)` 將「主動前景補掃」與「事件驅動背景消費」解耦，根絕事件因果自循環。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(frozen=True, slots=True)
class AstContributesSpec:
    spaces: tuple[str, ...] = ()
    languages: Mapping[str, LanguageSpec] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class AstConfig:
    default_spaces: tuple[str, ...] = ()
    auto_sync_max_dirty_files: int = 5
    max_batch_size: int = 256
    max_traverse_depth: int = 16
    max_traverse_nodes: int = 2000

def sync_index(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    l0: L0Service,
    cfg: AstConfig,
    req: SyncInput,
    *,
    skip_scan: bool = False,
) -> SyncOutput: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：合作取消時由 `ctx.cancel_token.raise_if_cancelled()` 拋出取消例外並由 Core 映射為 `ErrorCode.TASK_PREEMPTED` / `TASK_CANCELLED`；零空間查詢不拋錯。
- **階段決策紀錄**：`[P03:DR-01]` 維持所有現有 `yscb.ast.sdk` 任務 ID 與 DTO 欄位結構不變，僅收斂預設空間值與內部 `skip_scan` 參數。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 皆已於介面簽名與實作中完整對齊
- [x] **邊界防護**：EC-01 ~ EC-03 皆有具體錯誤攔截與降級策略
- [x] **依賴純淨**：100% 符合 NFR 指標約束
- **靈魂拷問與防護解法**：若首次空庫 `space_gen == 0` 呼叫輕量 `ctx.spaces.scan` 會觸發 `core.space_updated`，會不會與前景立即執行的 `AST_SYNC_REF`（小倉 `<= 5` 檔）相撞？解法：事件為非同步排隊執行且 `ast:db` 具搶占/序列化保護，小倉前景 `AST_SYNC_REF` 完成並 ack 游標後，後續 `ast.bg_sync` 進入即見 0 dirty 立即 `noop`；大倉則前景直接秒回 `stale=True` 讓背景 `ast.bg_sync` 接手建立索引。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/yscb/source/ast/README.md` | Modify | 更新零預設空間與 L1 按需貢獻說明 |
| **專題手冊** | `core_v2/_meta/sub_module_design/ast/ast.md` | Modify | 同步 `default_spaces=()`、非阻塞冷查詢與 `skip_scan` 契約 |
| **設計決策** | `N/A`（1.x `docs/` 零觸碰） | N/A | 嚴守 1.x 主線零觸碰邊界 |
| **微觀註解** | `core` / `ast` 變更模組 Docstrings | Modify | 同步更新函式與型別註解 |
| **發布日誌** | `N/A`（2.0 依計畫帳本追溯） | N/A | 依計畫 `changelog.md` 留痕 |

- **決策定稿**：**[P04:DR-01]** 零觸碰 1.x 主線，於 `core_v2/` 艙內完成 `core` + `ast` 加固與全量測試驗證。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：調整 `core/workspace` `watch=False` 與對應單元測試斷言
- [x] **TASK-02**：收斂 `ast` 零預設空間（移除 `contributes/core.json`、`ast.json` 預設空間、SDK/Registry/Config 預設 `()` 與母倉組態對齊）
- [x] **TASK-03**：實作 `ast.bg_sync` `skip_scan=True`、`_ensure_snapshot_ready` 大倉空庫非阻塞與無空間優雅降級、解析迴圈合作取消
- [x] **TASK-04**：更新與擴充 `ast` / `core` 自動化回歸測試並同步更新 `ast/README.md` 與 `ast.md` 規格

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | Windows 實機跑 `test_core_architecture.py` 時揭露 `SpaceRegistry` 既有 `_ACTIVE_LOCK`/`_ACTIVE_REGISTRIES` 可變 `ClassVar` 與 `_peek_in_process_dynamic_specs` 跨類別私有存取違規；於 `registry.py` 抽離私有協調器 `_ActiveSpaceRegistries` 搭配模組級友元函式 `_peek_registry_open_dynamic_specs()` 根治（維持 `SpaceRegistry` 公開介面與 `filesystem/space.md` 1:1 零漂移）。 | 原地修復並驗證 `verify_repo_meta` 與核心架構測試 PASS |
| TASK-04 | Minor | Windows 共用沙盒下 `test_s07_s08_tristate_catchup_audit_refs_and_clean` 繼承前案 8 個原始檔觸發非阻塞冷查詢守門；補掛 `@requires(TestRequirement.ISOLATED_SANDBOX)` 確保獨立測試邊界。 | 原地修正並複測 PASS |
