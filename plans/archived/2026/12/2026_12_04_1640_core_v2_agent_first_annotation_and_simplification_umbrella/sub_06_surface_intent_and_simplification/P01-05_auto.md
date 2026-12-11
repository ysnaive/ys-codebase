# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Wave 6 (L5 `surface` 15 檔 + `core_v2/yscb.py`) 四層繁中意圖標註與確定性內部收斂 (sub_06)  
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
| **FR-01** | `core.surface` 15 檔與 `yscb.py` 100% 四層繁中無歧義標註 | 完整覆蓋 `sdk`、`cli`、`bootstrap` 與啟動腳本 `yscb.py` 全數模組頂層、類別與非 `@overload` 函式／方法之繁中契約標註與 `# Why:` 防坑註解。 | P0 | [P00:DR-01] |
| **FR-02** | `SRF-01`～`SRF-08` 確定性內部冗餘收斂 | 完成 `sdk/client.py` 單行環境包裝內聯、`cli/parser.py` 拼寫建議內聯、`cli/entrypoint.py` 標準流重設去重、`bootstrap/factory.py` 語系分支與惰性建核去重、`bootstrap/system_module.py` 游標權限驗證復用及 `yscb.py` 死分支與重複區塊清理。 | P0 | [P00:DR-02] |
| **FR-03** | `SRF-C01`～`SRF-C05` 公開門面與四大活規格 100% 保留 | 保留 `sdk.md`、`sdk_advanced.md`、`cli.md`、`composition_and_bootstrap.md` 與各 `__init__.py` 全部公開符號與類別方法對等性。 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `Gate 0` 對 `yscb.py` 延遲匯入與無未用私有符號之靜態審計 | 保留 `_BOOT_DELEGATE_FNS` 白名單結構，移除單點內聯後之私有輔助函式確保 `symtable` 與私有符號審計零死碼。 |
| **EC-02** | CLI 零匯入說明與 `--json` 單物件輸出純淨度 | `_LazyCliKernelSession.ensure_kernel` 以 `nullcontext()` 合併建構路徑，不改變零匯入路徑延遲物化時機與剖析樹區間階層。 |

### 1.3 非功能需求 (Non-Functional Requirements)

- **雙模端到端穩定性**：`-B` 與 `-O -B` 雙模下通過 `gate0`、`surface_sdk`、`surface_cli_e2e`、`unplug` 與 `rc_e2e` 全量測試且維持 `0 ResourceWarning`。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- `core.surface.sdk` 嚴禁匯入 `cli`、`bootstrap`、`packaging`、`daemon` 或 `filesystem.fs`；`core.surface.cli` 嚴禁匯入 `bootstrap` 或 `daemon`，所有收斂均嚴格封閉於各自子模組內部。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

- L5 外部接觸面與啟動層：`yscb.py`（純標準庫自舉、SSRF 防護與確定性 `core` 復原）-> `surface.cli`（零匯入索引路由、4x3 審批閘門與雙軌渲染）+ `surface.sdk`（宣告式 `@task`/`Module` 與 `YscbClient`）-> `surface.bootstrap`（`WorkspaceKernel` 六域組裝根與 `CoreSystemModule` 內建系統任務）。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 變更類型 | 職責與變更摘要 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/__init__.py` | Modify | 補齊根套件四層繁中模組契約標註 |
| `core_v2/source/core/core/surface/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/surface/sdk/{__init__,declarative}.py` | Modify | 四層繁中標註與裝飾器／匯入隔離防坑註解 |
| `core_v2/source/core/core/surface/sdk/advanced/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/surface/sdk/client.py` | Modify | 四層繁中標註與 `SRF-01` 單行環境包裝內聯 |
| `core_v2/source/core/core/surface/cli/{__init__,approval,caller_mode,help_renderer,index}.py` | Modify | 四層繁中標註與安全審批／呼叫者防降級／指紋快取註解 |
| `core_v2/source/core/core/surface/cli/parser.py` | Modify | 四層繁中標註與 `SRF-02` 拼寫建議輔助內聯 |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | 四層繁中標註與 `SRF-03` 標準流重設去重 |
| `core_v2/source/core/core/surface/bootstrap/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 四層繁中標註與 `SRF-04`、`SRF-05` 分支與建核去重 |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | 四層繁中標註與 `SRF-06` 游標擁有權檢查復用與內聯 |
| `core_v2/yscb.py` | Modify | 四層繁中標註與 `SRF-07`、`SRF-08` 啟動器內部收斂 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **ADR-01**：保留 `system_module.py` 之 `_bind_system_kernel_internal` / `_unbind_system_kernel_internal` / `_lookup_active_system_kernel_internal` 供同套件 `factory.py` 跨檔內部接線，僅收斂無外部呼叫者之重複實作與單行包裝。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# 四大公開門面（sdk, sdk.advanced, cli, bootstrap）與 yscb.main 簽名 100% 維持不變；
# 內部收斂代表：
def _verify_space_cursor_owner_access(consumer: str, *, action: str) -> None: ...
# 內部直接複用 _is_caller_owned_cursor_name(caller_mod.value, consumer)
```

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- 已完成全倉（含 `core_v2/tests/**`）符號引用交叉比對，確認 `SRF-01`～`SRF-08` 零外部與測試白箱耦合，且全倉 95 個 Python 檔案達 100% 模組／類別／函式繁中標註覆蓋。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- `sub_module_design/surface/{sdk,sdk_advanced,cli,composition_and_bootstrap}.md` 公開契約零變動，無需修改活規格。

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **Task 1**: 完成 `surface` 15 檔與 `core_v2/yscb.py` Step 1 四層繁中標註與 100% AST 等價驗收
- [x] **Task 2**: 實作 `SRF-01`～`SRF-08` 確定性內部收斂並保留四大公開門面契約
- [x] **Task 3**: 完成全倉 9 大測試套件雙模（`-B` / `-O -B`）終局驗證與主計畫結案對齊

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 偏離項目 | 原計畫設計 | 實際實作調整 | 偏離原因 |
| :--- | :--- | :--- | :--- |
| 無實質偏離 | 確定性內部收斂並保留公開門面 | 100% 按規範執行 | 完全遵循開發者連續推進授權與 `Gate 0` 規範。 |
