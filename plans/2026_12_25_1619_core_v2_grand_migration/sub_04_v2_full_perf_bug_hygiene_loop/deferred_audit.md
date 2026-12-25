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
