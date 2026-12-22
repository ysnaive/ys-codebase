# 計畫前置待辦來源清單 (Promoted TODOs)

> 主題：sub_13_perf_loop_and_dev_core_todos  
> 建立日期：2026-12-22  
> 狀態：Active  
> 模型：Unknown  

---

## 立項待辦條目 (Promoted Items)

### [TODO-33] Core 2.0 Daemon 活體執行現場檢視 (in-flight tasks/locks/waiters)
- **建立日期**：2026-11-25
- **目標範疇**：`core_v2/execution/daemon, core_v2/execution/runtime`
- **備忘與解法要點**：擴充 DaemonStatusSnapshot 與控制查詢，讓線上卡住或慢跑時可即時看到進行中 trace_id/task_id/耗時、resource_key 持有者與 SERIALIZE/PREEMPT/QUIESCE 佇列等候明細（註：COALESCE 已於 2026_12_12_1032 退役；近期背景錯誤明細已於 2026_12_11_1048 落地）

### [TODO-41] dev test -k 支援 pytest 風格布林篩選語法 (or / and / not / 括號)
- **建立日期**：2026-12-22
- **目標範疇**：`core_v2/yscb/source/dev/dev/testing/worker.py`
- **備忘與解法要點**：將 _case_matches_filter 升級為純 stdlib 遞迴下降布林解析器（不用 eval），支援 or/and/not/() 與大小寫不敏感子字串比對、獨立 token 防誤傷關鍵字，語法錯誤明確報錯且 100% 向下相容單一關鍵字
