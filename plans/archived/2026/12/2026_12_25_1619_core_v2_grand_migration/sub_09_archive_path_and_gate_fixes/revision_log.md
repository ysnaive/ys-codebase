# 快速迭代紀錄書 (Revision Log)

> **建立日期**：2026-12-26  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 迭代紀錄清單

### [REV-01] 修正 `aw plan archive` 年月分層路徑與失敗原子回滾、收緊 `gate_perf_review` 錨點正則

- **異動檔案**：
  - `yscb/source/agents-workflow/agents_workflow/plan_engine.py`
  - `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`
  - `yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py`
  - `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py`
  - `docs/agents-workflow/spec.md`、`docs/agents-workflow/reference.md`、`docs/agents-workflow/coding_pack_spec.md`
- **變更摘要**：
  1. `plan_engine.py` 新增 `_resolve_archive_ym`，將 `aw plan archive` 目標路徑改為 `aw.archived://<YYYY>/<MM>/<plan_rel>`（優先解析 `<plan_rel>` 前綴 `^(\d{4})_(\d{2})_`，非日期前綴退回當月），避免 `plans/archived/` 扁平目錄膨脹；並將 `ctx.vfs.delete(top_u, recursive=True)` 納入 `try...except` 回滾區塊，於刪除失敗時同步以 `delete_through_readonly` 清理半套目標並還原來源 `plan.md`。
  2. `gates.py` 將 `gate_perf_review` 暫態目標錨點掃描收緊為正則 `<!--\s*===\s*YSCB_TEMP_LOOP_GOAL\b`，防止 `AGENTS.md` 路由表或說明文字誤觸 `TEMP_GOAL_RESIDUAL`。
  3. 同步更新 `docs/agents-workflow/{spec,reference,coding_pack_spec}.md`。
- **驗證結果**：
  - `dev check agents-workflow --strict` & `dev check agents-workflow-coding --strict`：PASS (0 fails, 0 warns)
  - `dev test agents-workflow --all-scopes -j 2`：48/48 PASS（含 `YYYY/MM` E2E 與刪除失敗原子回滾單測）
  - `dev test agents-workflow-coding --all-scopes -j 2`：12/12 PASS（含說明文提及 `YSCB_TEMP_LOOP_GOAL` 不誤報、註解錨點仍阻斷之雙向測試）
  - 熱部署 `agents-workflow@build`、`agents-workflow-coding@build` 後，`aw release --force` 0 warnings、`kdb docs check --strict` 39 篇託管 0 errors / 0 warns。
- [x] 完成變更與回歸驗證
