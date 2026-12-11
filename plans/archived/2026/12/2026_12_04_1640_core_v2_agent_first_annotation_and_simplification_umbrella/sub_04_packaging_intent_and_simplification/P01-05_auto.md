# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Wave 4 (L3 `packaging` 14 檔) 四層繁中意圖標註與確定性內部收斂 (sub_04)  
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
| **FR-01** | `core.packaging` 全 14 檔 100% 四層繁中無歧義標註 | 完整覆蓋 `env/*` 與 `installer/*` 全數模組頂層、類別與函式／方法之繁中契約標註與 `# Why:` 防坑註解，零觸發 `Gate 0` 禁用詞彙。 | P0 | [P00:DR-01] |
| **FR-02** | `PKG-01`～`PKG-06` 確定性內部冗餘收斂 | 完成 `models.py` 泛型唯讀模組映射收斂與刪樹分支精簡、`engine.py` 暫存 PID 解析合一、`provider.py` 與 `solver.py` 1 行無狀態轉發殼移除、以及 `update_checker.py` 單點方法內聯與無用匯入清理。 | P0 | [P00:DR-02] |
| **FR-03** | `PKG-C01`～`PKG-C04` 公開門面與活規格 100% 保留 | 保留 `packaging/env/__init__.py`、`packaging/installer/__init__.py` 與 `sub_module_design/packaging/{env,installer}.md` 全部公開符號與類別方法 1:1 對等。 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `Gate 0` 零 `Any` 與跨子套件門面匯入約束 | `_freeze_typed_module_map` 採用 `TypeVar("_TMapVal")` 嚴守零 `Any`；`installer` 僅經 `core.packaging.env` 公開門面匯入 `EnvSpec`，不跨子套件直連私有子模組。 |
| **EC-02** | 內聯單點方法後遺留未使用型別匯入 | 移除 `UpdateChecker._read_state_doc` 後同步移除不再被標註引用之 `JsonObject` 匯入，確保 `_assert_no_unused_top_imports` 與 `get_type_hints()` 雙雙通過。 |

### 1.3 非功能需求 (Non-Functional Requirements)

- **零資源洩漏**：雙模 (`-B` 與 `-O -B`) 執行全程維持 `0 ResourceWarning`，子進程樹與暫存檔零殘留。
- **架構對齊**：100% 通過 `Gate 0` 單向依賴、類別方法與活規格對等性及禁用詞彙掃描。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- `_SharedSslContextHolder` 與 `_EnvPoolRegistry` / `_InsDeployerRegistry` / `_InsOfflineProviderRegistry` 屬 `Gate 0` 禁止模組／類別可變全域屬性與禁止跨類別碰觸 `_private` 之合規守門設計，全數完整保留。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

- `packaging.env` 負責以 PEP 503/440 規格計算決定性 `EnvHash`、管理離線純 wheel 虛擬環境池 (`ImmutableVenvPool`)、健康探針 (`EnvHealthProbe`) 與非阻塞回收 (`EnvGarbageCollector`)。
- `packaging.installer` 負責防 SSRF / 無連結來源拉取 (`ProviderClient`)、鏡像驗簽快取 (`MirrorStore`)、回溯相依求解 (`DependencySolver`)、五空間原子部署 (`AtomicPackageDeployer`)、交易回滾編排 (`OfflinePackageEngine`) 與更新漂移檢查 (`UpdateChecker`)。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 變更類型 | 職責與變更摘要 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/packaging/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/packaging/env/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/packaging/env/gc.py` | Modify | 四層繁中標註與非阻塞三鎖／TOCTOU 防坑註解 |
| `core_v2/source/core/core/packaging/env/pool.py` | Modify | 四層繁中標註與純 wheel 建置／鎖順序註解 |
| `core_v2/source/core/core/packaging/env/probe.py` | Modify | 四層繁中標註與子進程隔離探測註解 |
| `core_v2/source/core/core/packaging/env/spec.py` | Modify | 四層繁中標註與防連結刪樹權限回退強化 |
| `core_v2/source/core/core/packaging/installer/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/packaging/installer/deployer.py` | Modify | 四層繁中標註與鎖檔就地同步回滾註解 |
| `core_v2/source/core/core/packaging/installer/engine.py` | Modify | 四層繁中標註與 `PKG-03` 暫存 PID 解析收斂 |
| `core_v2/source/core/core/packaging/installer/mirror.py` | Modify | 四層繁中標註與本機舊紀錄保留註解 |
| `core_v2/source/core/core/packaging/installer/models.py` | Modify | 四層繁中標註與 `PKG-01`、`PKG-02` 內部收斂 |
| `core_v2/source/core/core/packaging/installer/provider.py` | Modify | 四層繁中標註與 `PKG-04` 1 行轉發殼清理 |
| `core_v2/source/core/core/packaging/installer/solver.py` | Modify | 四層繁中標註與 `PKG-05` 1 行包裝器清理 |
| `core_v2/source/core/core/packaging/installer/update_checker.py` | Modify | 四層繁中標註與 `PKG-06` 單點方法內聯及匯入清理 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **ADR-01**：採用泛型 `TypeVar("_TMapVal")` 實作 `_freeze_typed_module_map`，在不引入任何 `Any` 型別的前提下收斂三組唯讀映射建構邏輯。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# 公開 API 100% 維持不變；新增內部收斂核心輔助簽名代表：
def _freeze_typed_module_map(
    raw: Mapping[ModuleId, _TMapVal],
    val_type: type[_TMapVal],
    *,
    label: str,
) -> Mapping[ModuleId, _TMapVal]: ...

def _extract_prefixed_temp_pid(
    entry_name: str, prefixes: tuple[str, ...], min_parts: int
) -> Optional[int]: ...
```

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- 已核驗移除之私有輔助（`_freeze_dependency_map`、`_freeze_version_map`、`_freeze_env_spec_map`、`_extract_tx_temp_pid`、`_extract_root_tx_stage_pid`、`_get_ssrf_special_networks`、`_get_shared_default_ssl_ctx`、`_derive_yscb_root_from_mirror`、`_read_state_doc`）於 `tests/` 均為零直接引用，且 `symtable` 無殘留死匯入。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- `sub_module_design/packaging/{env,installer}.md` 公開介面零變動，無需修改活規格。

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **Task 1**: 完成 `packaging` 全 14 檔 Step 1 四層繁中標註與 100% AST 等價驗收
- [x] **Task 2**: 實作 `PKG-01`～`PKG-06` 確定性內部收斂並保留公開門面
- [x] **Task 3**: 執行雙模 `gate0` 與 `metadata_packaging` 套件驗證通過

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 偏離項目 | 原計畫設計 | 實際實作調整 | 偏離原因 |
| :--- | :--- | :--- | :--- |
| `ins_robust_rmtree` 跨子套件複用 | 原評估委派 `env.spec.env_robust_rmtree` | 於 `models.py` 本地精簡 `_iterative_rmtree_once` 分支 | `Gate 0` 強制跨子套件僅能透過 `core.packaging.env.__all__` 匯入，而 `env_robust_rmtree` 並非 `env` 公開門面符號，保留門面下於本檔內部精簡最合規。 |
