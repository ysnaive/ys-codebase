# 批次延後問題帳本 (Deferred Issues Ledger)

> **所屬母計畫**：[plan.md](./plan.md)  
> **批次藍圖**：[batch_blueprint.md](./batch_blueprint.md)  

---

## 非阻斷性延後項清單 (Non-Blocking Deferred Issues)

| 編號 | 來源子計畫 | 異常事實與位置 | 非阻斷依據 | 建議處置 |
| :--- | :--- | :--- | :--- | :--- |
| **DI-01** | `sub_02_gcp_support_v2` | `yscb/source/dev/dev/checker.py:1338` (`_schema_content_sig`) 在檢查「尚未安裝」且宣告 `extension_points` 又自帶 `contributes/<self>.json` 之模組時，對 `core.compile_contracts` 回傳之凍結 `MappingProxyType` 直接呼叫 `json.dumps(schema)` 拋 `TypeError: Object of type mappingproxy is not JSON serializable` | 僅影響未安裝模組之空自貢獻；不阻斷下游模組交付 | **已於 `[REV-01] dev_schema_sig` 修復並通過 `test_checker` 回歸與 `dev@build` 熱部署** |
