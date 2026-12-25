# 延後審計清單 (Deferred Audit — Exit B)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

> **Exit B 分流紀律**：凡於 `code.perf-run` 多 Wave 閉環中發現之優化／修補候選，若觸及 Public API 簽名變更、外部破壞性契約、規格模糊需開發者拍板或超出不變性邊界，一律零改碼登記於本文件，留待 `code.perf-review` 統一裁決。

---

## 1. 待審計總覽表 (Deferred Audit Summary)

| 編號 | 類別 | 目標模組 / 符號 | 實測熱點 / 缺陷摘要 | 觸及不變性原因 | 預估效益 / 風險 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **DA-01** | API 擴展 | `core.SpaceClient` / `ast.QueryNodesInput` | 批次 `resolve_uris` RPC 與 `QueryNodesInput` 欄位投影（`include_detail` / `fields`） | 變更 Public SDK 方法／凍結 DTO 簽名 | 低風險；Exit A (`P2`/`P5`) 已涵蓋 85–90% 收益 |
| **DA-02** | Public 介面瘦身 | `core.packaging.env.pool.ImmutableVenvPool` | `compute_env_spec` 與 `resolve_group_specs` 為 1 行轉發靜態方法 | 列於 `core.packaging.env.__all__` 公開介面並為測試與 `contract_compiler.py` 呼叫 | 零效能收益；移除屬破壞性 API 變更 |
| **DA-03** | 跨模組 SDK 共享 | `core` ↔ `dev` PEP 503/440 pip 解析、`space` ↔ `contributes` URI 提取、`cli` ↔ `sdk` 欄位解包 | 跨模組／跨鎖定 DAG 邊界之重複小工具（模組內已於 Exit A 去重） | 跨模組共享須擴充 `core.surface.sdk.__all__`（57/44 鎖定）或跨越 `filesystem`↔`metadata` DAG 邊界 | 模組內去重後已消除主要維護風險 |
| **DA-04** | 啟動效能 (`W2-B1`) | `core/foundation/__init__.py` | 允許 `core.foundation` 使用 PEP 562 延遲載入 `proc`/`profiler`（消除每次 CLI 預載 `subprocess`/`tracemalloc`/`pickle`） | `test_core_architecture.py` 刻意將 `core/foundation/__init__.py` 排除於 `_ALLOWED_PEP562_FACADE_INITS` 之外 | 高收益（每次 CLI -55~65ms / -13–15%）；須開發者拍板放寬門面規則 |
| **DA-05** | 公開介面清理 (`W2-H-03`) | `core.surface.cli.detect_caller_mode` | `detect_caller_mode` 在全倉 0 呼叫者，但匯出於 `core.surface.cli.__all__` | 移除公開門面符號屬潛在外部相容性異動 | 零效能收益；低風險但屬公開符號移除 |
| **DA-06** | 跨子包微克隆 (`W2-H-10`) | `profiler.py`↔`wire.py`、`fs/atomic.py`↔`config/snapshot.py`、`env/pool.py`↔`provider_adapter.py` | 3 組 9–20 行跨子包小輔助函式重複（其中 `atomic.py` 與 `snapshot.py` 重試參數不同） | 跨子包共享須擴充 `core.foundation`/`fs`/`env` 之 `__all__`（其中 `foundation.__all__` 與 `docs/core/foundation.md` 對齊） | 低收益 vs 擴張公開門面表面積，建議維持現狀 |

---

## 2. 詳細條目 (Detailed Entries)

### DA-01：批次 `SpaceClient.resolve_uris` 與 `QueryNodesInput` 欄位投影
- **目標模組 / 符號**：`yscb/source/core/core/execution/runtime/contracts.py::SpaceClient`、`yscb/source/ast/ast_engine/models.py::QueryNodesInput`
- **實測瓶頸證據**：Wave 1 基線中 `ast.grep` / `ast.catch_up_sync` 出現 N+1 `core.space.resolve_uri` IPC，且 `kdb docs check` 呼叫 `ast.query_nodes` 分配 +12.76 MB。
- **為何觸及不變性（Exit B 依據）**：擴充 `SpaceClient` 公開方法或變更凍結 DTO `QueryNodesInput` 欄位屬 Public SDK 契約異動。
- **建議後續處置**：Wave 1 已由 Exit A（`P2` 本地 `ctx.resolve_uri` + `P5` 兩階段 `kinds` 過濾）吃下主要收益；若未來有第三方 Tier 1 模組重度需要再另立 `code.full`。

### DA-02：`ImmutableVenvPool.compute_env_spec` / `resolve_group_specs` 薄轉發
- **目標模組 / 符號**：`yscb/source/core/core/packaging/env/pool.py:495-503`
- **實測瓶頸證據**：兩靜態方法直接轉發至 `env_compute_spec_from_deps` / `env_resolve_manifest_specs`。
- **為何觸及不變性（Exit B 依據）**：屬 `core.packaging.env.__all__` 公開類別方法並被多處測試直接呼叫，刪除會破壞相容性。
- **建議後續處置**：維持現狀（公開門面便利方法）。

### DA-03：跨模組與跨 DAG 邊界小工具重複
- **目標模組 / 符號**：`dev` ↔ `core` PEP 503/440 解析、`space/rules.py:964` ↔ `contributes/aggregator.py:1014`、`cli/index.py:198` ↔ `sdk/declarative.py:517`
- **實測瓶頸證據**：同模組內部副本已於 Exit A（`H-03`/`H-07`）收斂，僅餘跨模組或受 `sdk.__all__`（57/44）與 `test_core_architecture.py` DAG 鎖定之跨層副本。
- **為何觸及不變性（Exit B 依據）**：強行抽離須更動公開 SDK 符號數或調整核心子包 DAG 依賴拓撲。
- **建議後續處置**：維持模組與 DAG 邊界純淨，或於未來大版本 SDK 擴容時再統一匯出。

### DA-04：`core/foundation/__init__.py` 啟用 PEP 562 惰性匯入 (`W2-B1`)
- **目標模組 / 符號**：`yscb/source/core/core/foundation/__init__.py`
- **實測瓶頸證據**：Wave 2 `-X importtime` 實測顯示每次 CLI 呼叫（`01`/`05`–`10`）有 55–65ms 耗於 `core.foundation.proc`（30.5ms：`subprocess`/`uuid`/`platform`）與 `core.foundation.profiler`（23.6ms：`tracemalloc`/`pickle`）之預先匯入。
- **為何觸及不變性（Exit B 依據）**：`test_core_architecture.py` `_ALLOWED_PEP562_FACADE_INITS` 與 `foundation/__init__.py` 文件契約明確禁止於 `core.foundation` 啟用 `__getattr__`。
- **建議後續處置**：強烈推薦開發者於結案審批後另立小型計畫放行 `core.foundation` PEP 562，可讓全生態每次 CLI 再降 13–15%。

### DA-05：零引用公開門面函式 `core.surface.cli.detect_caller_mode` (`W2-H-03`)
- **目標模組 / 符號**：`yscb/source/core/core/surface/cli/caller_mode.py:319-332`、`core/surface/cli/__init__.py`
- **實測瓶頸證據**：全倉（含測試）零呼叫者，均改用 `detect_caller_environment`。
- **為何觸及不變性（Exit B 依據）**：列於 `core.surface.cli.__all__` 公開門面清單。
- **建議後續處置**：可於下個次版本棄用或保留作為便利函式。

### DA-06：跨子包微克隆（9–20 行小輔助） (`W2-H-10`)
- **目標模組 / 符號**：`foundation/profiler.py:621`↔`runtime/wire.py:39`、`fs/atomic.py:407`↔`config/snapshot.py:118`、`env/pool.py:807`↔`bootstrap/provider_adapter.py:134`
- **實測瓶頸證據**：每組僅 9–20 行（`atomic.py` 6×10ms 與 `snapshot.py` 8×15ms 參數本就不同）。
- **為何觸及不變性（Exit B 依據）**：`_verify_cross_package_public_exports` 要求跨子包引用必須擴充目標子包 `__all__`（含受文檔鎖定之 `core.foundation.__all__`）。
- **建議後續處置**：收益遠小於公開門面膨脹成本，建議維持現狀。
