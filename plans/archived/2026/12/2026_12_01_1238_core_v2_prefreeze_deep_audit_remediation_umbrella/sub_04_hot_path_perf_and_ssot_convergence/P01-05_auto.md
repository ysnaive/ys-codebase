# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：熱路徑零冗餘組裝、增量快取與 SSOT 收斂手術 (sub_04)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Gemini 3.1 Pro  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `_LazyCliDispatcherProxy` 熱 RPC 直通車與 Tier 1 注入快取 (`S3` / `TODO-34`) | 當非 `--cold` 且常駐 Daemon 存活時，CLI 直接經輕量 RPC 通道送出熱請求免建構冷 `WorkspaceKernel`（失敗自動無縫回退）；為 `is_hot=True` 之 Tier 1 Worker 啟用世代快取消除每步全樹雜湊；`InvokeRequest` 加入 `_FrozenJsonDict` $O(1)$ 凍結短路。 | P1 | [P00:DR-01] |
| **FR-02** | Daemon Racy-Clean 雙時間戳與 VFS/Space 真實增量 (`S3`) | `core_sig_cache.json` 改存 `scan_started_ns` 並推進 `_boot_core_snapshot_ns`；`UriMountTable.iter_covering_mounts` 加入 `comparison_key` 詞法前綴預篩；`SpaceScanner.patch_paths` 支援單檔新增直接計算相對路徑局部寫入 SQLite。 | P1 | [P00:DR-01] |
| **FR-03** | 線性 DP Glob SSOT 與 `P2/P3` 衛生收斂及雙盲驗收 (`S4`) | 將非回溯線性 DP Glob 匹配器下沉至 `foundation/primitives.py` 供 `vfs/scoped.py` 與 `space/{rules,registry}.py` 共用（根治指數級 ReDoS），完成 Before/After 微基準實測與無記憶雙盲子代理複審。 | P1 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 常駐 Daemon 恰於熱直通車連線瞬間關閉或 `boot_id` 變更 | 捕獲 `DAEMON_UNAVAILABLE` / 握手不符後自動透明回退至 `ensure_kernel()` 標準冷啟動或自動拉起流程。 |
| **EC-02** | 深層惡意路徑匹配 `**/a/**/a/**/b` 萬用字元組合 | DP 雙指標演算法保證時間複雜度嚴格受限於 $O(P \cdot S)$，消除指數回溯。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 可量化延遲下降 | `PERF_01` CLI 熱轉發、`PERF_02` Tier 1 每步服務存取、`PERF_03` 掛載表反向查詢與 `PERF_06a` 深層 Glob 延遲皆顯著下降並附實測數據。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!CAUTION]` Gate 0 靜態 AST 紀律**：核心與測試 `.py` 檔案嚴禁出現追蹤編號字面量、`Any`、`getattr`、函式內局部 `import`、裸 `assert` 與未對齊 Living Spec 之簽名變更。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

嚴格遵循六大領域單向 Poset DAG（`foundation` -> `filesystem` -> `metadata` -> `packaging` -> `execution` -> `surface`），所有共用原語下沉至允許依賴之底層領域並同步更新對應 Living Spec。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core/foundation/primitives.py`, `core/filesystem/vfs/mount.py`, `core/filesystem/space/{rules,registry,scanner}.py`, `core/execution/daemon/service.py`, `core/execution/runtime/{contracts,services,dispatcher}.py`, `core/surface/bootstrap/factory.py`, `core/surface/sdk/client.py`, `core_v2/tests/*` | Modify | 落實本子計畫架構手術與邊界防禦修補 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] 1:1 Living Spec 同步**：任何跨子套件公開輔助原語或生命週期協定擴充，均同輪更新 `core_v2/sub_module_design/` 並通過 `test_gate0.py` 雙向對位驗證。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

維持 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）公開匯出集合 100% 不變；內部跨子套件原語透過各自領域 `__init__.__all__` 正規匯出。

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：所有功能需求均對齊根因手術處方
- [x] **邊界防護**：所有異常路徑具備確定性結構化錯誤碼或安全回退
- [x] **依賴純淨**：100% 通過 `test_gate0.py` 與 15 階段 `test_unplug.py`

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **子模組規格** | `core_v2/sub_module_design/**` | Modify | 維持實作與 Living Specs 1:1 對齊 |
| **交接與路線圖** | `core_v2/handoff.md`, `core_v2/ROADMAP.md`, `plans/roadmap/TODO.md` | Modify | 結案時同步更新完成狀態與技術債清償紀錄 |

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：完成核心源碼根因手術與 Living Spec 對齊
- [x] **TASK-02**：完成專項單元/整合回歸測試並通過 `verify_execution_live.py` 實機守門

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
