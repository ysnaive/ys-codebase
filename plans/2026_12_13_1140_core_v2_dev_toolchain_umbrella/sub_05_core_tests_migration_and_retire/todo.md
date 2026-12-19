# 計畫前置待辦來源清單 (Promoted TODOs)

> 主題：sub_05_core_tests_migration_and_retire  
> 建立日期：2026-12-19  
> 狀態：Completed  
> 模型：Unknown  

---

## 立項待辦條目 (Promoted Items)

### [TODO-38] 修復 LogRotator 於 Windows 跨進程並發輪替之競態
- **建立日期**：2026-12-19
- **目標範疇**：`core_v2/source/core/core/foundation/observability.py`
- **備忘與解法要點**：test_foundation_fs.py:1128/1134 _verify_flight_log_router_and_concurrent_rotator 於 Windows 偶發 JSONDecodeError 空行或 worker exit fail，係移除跨進程 .lock 側車鎖後之既有競態；須評估輕量跨進程保護或調整測試不變量
- **核銷狀態**：`Resolved`（2026-12-19 於 `sub_05` FR-01 以純標準庫 `_advisory_log_lock` `<log>.rot.lock` 修復並通過 15/15 跨進程壓測與 `test_foundation_fs` 11/11）
