# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：套件交易回滾原子收斂與跨倉/Agent 信任邊界閉環 (sub_02)  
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
| **FR-01** | 單一大小寫感知目錄同步原語與交易鎖全跨度保護 (`S1`) | 於 `filesystem/fs/atomic.py` 實作 `sync_tree_from_manifest` 與 `ensure_private_dir`（含 Windows 受保護 DACL `TODO-29`）；`migration_rollback_scope` 全程持有 `_engine_tx_lock`、攔截失效控制代碼呼叫、補傳 `.storage.local` `private_mode=True` 並保護 `@build` 鏡像回滾。 | P0 | [P00:DR-01] |
| **FR-02** | 跨倉 `GATED` 阻斷與容器化 CI 相容之 Agent 降權閉環 (`S2`) | `gates.py` 阻斷跨倉 `SecurityTier.GATED` 且跨倉轉發清空 `approval_scope`；`caller_mode.py` 強制 `not is_agent_env or is_ci_env` 方可進入 `CI_PIPELINE`；`entrypoint.py` 配置異常採 Fail-Closed 且尊重顯式 `ci_approve_gated: false`。 | P0 | [P00:DR-01] |
| **FR-03** | 控制面隔離、Token 即時作廢與單一有界 Schema 驗證核心 (`S2`+`S4`) | 修補 `system_module.py` `_verify_config_write_access(None)` 短路、`.casefold()` 控制面保護與 `.temp` 納入保護、第三方外部 `config_binding` 限 `.config.local`、`ApprovalTokenStore` 失敗即銷毀、NAT64/CGNAT SSRF 防護及 `matrix.py` `depth > 32` Fail-Closed + `4096` 節點預算。 | P1 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | NTFS/APFS 不區分大小寫卷軸上回滾 `Data.json` -> `data.json` | 先經同目錄 `.tmp_case_*` 兩段式正名並比對 `os.path.samefile` 防止誤刪還原檔。 |
| **EC-02** | 短選項 `-q -h` 傳遞字面字串值與長全域旗標 `--version --help` 區分 | `parser.py` 僅將 `--` 開頭之長全域保留旗標前置優先，100% 相容既有 `-q -h` 短旗標參數契約。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 公開規格零漂移 | `MigrationRollbackHandle`、`ApprovalTokenStore` 與 `sdk.__all__` (53) / `sdk.advanced.__all__` (38) 維持 100% 相容，並同步更新 `fs.md`、`config.md`、`sdk.md`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!CAUTION]` Gate 0 靜態 AST 紀律**：核心與測試 `.py` 檔案嚴禁出現追蹤編號字面量、`Any`、`getattr`、函式內局部 `import`、裸 `assert` 與未對齊 Living Spec 之簽名變更。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

嚴格遵循六大領域單向 Poset DAG（`foundation` -> `filesystem` -> `metadata` -> `packaging` -> `execution` -> `surface`），所有共用原語下沉至允許依賴之底層領域並同步更新對應 Living Spec。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core/filesystem/fs/atomic.py`, `core/metadata/config/{manifest,matrix,snapshot}.py`, `core/metadata/contributes/{workspace_builtins,surface_helpers,aggregator}.py`, `core/packaging/env/pool.py`, `core/packaging/installer/{models,deployer,engine,solver,provider,update_checker}.py`, `core/execution/runtime/{gates,dispatcher}.py`, `core/surface/cli/{caller_mode,entrypoint,approval,parser}.py`, `core/surface/sdk/declarative.py`, `core/surface/bootstrap/{system_module,factory}.py`, `core_v2/yscb.py` | Modify | 落實本子計畫架構手術與邊界防禦修補 |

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
