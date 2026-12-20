# 計畫前置待辦來源清單 (Promoted TODOs)

> 主題：2026_12_20_1701_core_v2_cabin_bootstrap  
> 建立日期：2026-12-20  
> 狀態：Active  
> 模型：Unknown  

---

## 立項待辦條目 (Promoted Items)

### [TODO-39] 移除 Core 2.0 殘留之 @task equivalence_fn 與 compute_normalized_equivalence 死碼契約
- **建立日期**：2026-12-20
- **目標範疇**：`core (surface/sdk, execution/runtime, surface/bootstrap, living specs)`
- **備忘與解法要點**：COALESCE 狀態機已拔除，RuntimeDispatcher/ResourceCoordinator 對 equivalence_fn 與 compute_normalized_equivalence 執行期零消費；Wave 4 封版前移除 declarative.py / contracts.py / client.py / system_module.py 與 sdk.md / runtime.md 殘留簽名與對應測試，避免誤導下游模組以為具單飛合併效果
