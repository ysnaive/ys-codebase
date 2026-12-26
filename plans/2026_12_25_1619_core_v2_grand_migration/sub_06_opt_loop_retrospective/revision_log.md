# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件受開發者顯式授權啟動 `code.iterate` 高頻短循環源碼開發流程：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行（`<= 100 LOC`）修訂上限。
- **強制底線**：全程維持「零臆測（Zero Speculation）」、「零敷衍修補（Zero Shallow Patches）」、第一方架構邊界隔離與實機回歸測試紀律；高頻迭代結束後直通 `code.p06`（全量 `REV-XX` 追溯測試與開發者簽核）及 `code.p07`（雙層文檔對齊結案）。
- **授權範圍與目標**：承接 [R01_opt_loop_retrospective.md](./R01_opt_loop_retrospective.md) 實證結論，升級 `yscb/source/agents-workflow-coding/` 之 `workflow-code-perf-loop` 技能薄卡、三階段手冊、三份模板與 `gate_perf_review` 守門（導入五拍 Wave 閉環、三軸策略矩陣含 `no-ast-kdb` 防探索閉路與「Profiling 埋點完善」、`agents-workflow-coding:subagents` 三態條件編譯、以及 `AGENTS.md` `YSCB_TEMP_LOOP_GOAL` 暫態目標錨定＋殘留硬阻斷）；不跨出 `agents-workflow-coding` 與投影物化範圍。

---

## 1. 短循環迭代紀錄 (Short-Cycle Iterations)

### [REV-01] 升級 `workflow-code-perf-loop` 多波次 Wave 閉環、三軸策略矩陣、三態子代理條件編譯與暫態錨點硬守門

- **異動檔案**：
  - `yscb/source/agents-workflow-coding/assets/skills/workflow-code-perf-loop/SKILL.md`
  - `yscb/source/agents-workflow-coding/assets/references/plan/code_perf_preflight.md`
  - `yscb/source/agents-workflow-coding/assets/references/plan/code_perf_run.md`
  - `yscb/source/agents-workflow-coding/assets/references/plan/code_perf_review.md`
  - `yscb/source/agents-workflow-coding/assets/templates/perf_charter.tmpl.md`
  - `yscb/source/agents-workflow-coding/assets/templates/perf_experiment_log.tmpl.md`
  - `yscb/source/agents-workflow-coding/assets/templates/perf_summary.tmpl.md`
  - `yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py`
  - `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py`
- **變更摘要**：
  1. **雙模式執行與五拍 Wave 閉環**：正式化 `wave-subagent`（剖析基線＋`item_count` 吞吐計數 → 1～3 路平行盲眼探路 → 獨立盲眼假陽性反詰 → 逐項實證落地與 Exit A/B 分流 → 波後遙測與底座靶向 E2E）與 `single-loop`，並納入連 2 波收斂軸自動縮編停派。
  2. **前置三軸策略矩陣（`code.perf-preflight` & `perf_charter.tmpl.md`）**：新增**探索策略**（`profiling-hotspot` / `module-deep-audit` / `repo-wave-audit`）、**探路工具模式**（`ast-kdb-fast` / `no-ast-kdb` 禁用索引防工具自指閉路 / `hybrid-cross-check`）、**審計維度**（必選「效能優化」＋可複選「Profiling 埋點完善（併入效能軸兼查、僅針對實測黑盒補零開銷 Span，專屬 KEEP 門檻為解除黑盒＋非剖析零退化）／BUG 修復／程式碼潔淨度」）與**測試異動口徑**（`tests-readonly` vs. `tests-strengthen-only`）。
  3. **`agents-workflow-coding:subagents` 三態條件編譯**：於 `SKILL.md`、`code_perf_preflight.md`、`code_perf_run.md`、`perf_charter.tmpl.md`、`perf_experiment_log.tmpl.md` 全面套用 `auto`（完整 `wave-subagent`＋`BlindSubagentStandards.md`）／`manual`（預設內聯、顯式指定或呼叫 `blind-subagent` 才委派）／`off`（完全裁剪 `wave-subagent`、`子代理` 與 `BlindSubagentStandards.md`，轉為純主視窗 `wave-inline`＋內聯反詰自檢清單）。
  4. **長任務暫態目標錨定與程式化硬守門**：規範長任務於隔離分支將 <=15 行 `<!-- === YSCB_TEMP_LOOP_GOAL BEGIN/END === -->` 寫於宿主入口檔 `<!-- === YSCB_AGENTS END === -->` 之後；於 `gates.py::run_gate_perf_review` 新增 `_find_residual_temp_loop_goal_files`，偵測 `project://AGENTS.md`、`CLAUDE.md`、`GEMINI.md` 殘留標記即回傳 `FAIL`（`TEMP_GOAL_RESIDUAL`）。
  5. **自動化測試覆蓋**：於 `test_aw_coding_gates_and_e2e.py` 補測 `subagents` 三態（`auto`/`manual`/`off`）編譯投影斷言零不匹配殘留，以及 `AGENTS.md` 殘留 `YSCB_TEMP_LOOP_GOAL` 遭 `TEMP_GOAL_RESIDUAL` 阻斷與清除後放行 `PASS`。
- **實機驗證結果**：
  - `python yscb.py dev check agents-workflow-coding --strict --cold` → `[PASS] agents-workflow-coding (files=5, contract=ok, fails=0, warns=0)`
  - `python yscb.py dev test agents-workflow-coding --all-scopes -j 2 --cold` → `[PASS] agents-workflow-coding (passed=11, failed=0, errors=0, skipped=0, 139177.4ms)`
  - `python yscb.py dev build agents-workflow-coding --cold && python yscb.py install agents-workflow-coding@build --force --cold && python yscb.py aw release --force --cold` → 熱部署 `agents-workflow-coding@2.0.0.0.build` 成功，二層投影 `written=91, warnings=0`，實讀 `.agents/skills/workflow-code-perf-loop/SKILL.md` 與 `code_perf_{preflight,run,review}.md` 確認 0 未展開宏且內容完整。

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

> **停靠守門**：高頻迭代進行中請保持下方核取方框為未勾選 `- [ ]`，可持續於 `§1` 遞增追加 `### [REV-XX]` 紀錄；待開發者明確確認高頻迭代結束後再勾選 `- [x]`，並執行 `python yscb.py aw plan check` 推進至 `code.p06` 進行全量 `REV-XX` 追溯驗收。

- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收（2026-12-26 開發者拍板先收尾結案 `sub_06` 並提交）
