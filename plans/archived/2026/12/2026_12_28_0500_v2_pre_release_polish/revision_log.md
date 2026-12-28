# 快速迭代紀錄書 (Revision Log)

> 建立日期：2026-12-28 06:25
> 狀態帳本：[plan.md](./plan.md)

## 1. 迭代紀錄清單

### [REV-01] multi_plan_parallel_isolation
- **異動檔案**：
  - `yscb/source/agents-workflow/agents_workflow/_cli_dtos.py`
  - `yscb/source/agents-workflow/agents_workflow/backlog.py`
  - `yscb/source/agents-workflow/agents_workflow/plan_engine.py`
  - `yscb/source/agents-workflow/assets/skills/{plan,auto,pause,continue}/SKILL.md`
  - `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py`
  - `docs/agents-workflow/reference.md`
- **變更摘要**：
  - 為 `todo promote` 與 `roadmap promote` 補齊 `--no-active` 旗標並透傳至 `PlanNewInput`，避免副 Session 晉升待辦／路線圖時覆寫全域 `active_plan.json`。
  - `run_plan_new` 未帶 `--no-active` 且覆寫既有存在之 `active_plan` 時，於輸出附加焦點切換提示（引導 `--no-active`）。
  - 於 `plan`、`auto`、`pause`、`continue` 四顆技能補齊「多計畫／多 Session／多子代理隔離紀律」（非主計畫新建附 `--no-active`、禁搶 `plan set-active`、多計畫並存時一律顯式帶 `-p <plan_rel>`、同計畫內子代理不直接改寫 `plan.md`），並同步更新 `docs/agents-workflow/reference.md`。
- **驗證結果**：
  - `python yscb.py dev check agents-workflow --strict`：PASS（files=30, fails=0, warns=0）
  - `python yscb.py dev test agents-workflow -j 2`：46/46 PASS（含新增 `test_promote_no_active_and_plan_new_focus_switch_note`）
  - `dev build agents-workflow` + `install agents-workflow@build --force` + `aw compile` / `aw release`（0 warnings）+ `kdb docs check --strict`（48 篇託管文檔 0 errors / 0 warns）
- [x] 完成變更與回歸驗證
