# 快速迭代紀錄書 (Revision Log)

> **建立日期**：2026-12-28 10:44  
> **狀態帳本**：[plan.md](./plan.md)  

> **快速迭代守門**：每次 `aw.revision` 對應一筆遞增 `### [REV-XX]` 區段；所有欄位皆須填寫具體事實不得留空，完成變更、相關 `docs/` 同步與回歸驗證後勾選 `- [x]`，並執行 `python yscb.py aw plan check` 通關。若修改超出單步可控範圍或涉及公開契約變更，請改以 `python yscb.py aw plan add` 升級標準流程。

---

## 1. 迭代紀錄清單 (Revision Entries)

### [REV-01] eval_ab_benchmark_skill
- **異動檔案**：`yscb/config/agents-workflow/skills/eval-ab-benchmark/{SKILL.md,references/{sandbox-and-harness-spec.md,orchestrator-protocol.md}}`、`yscb/config/agents-workflow/contribute.json`、`.agents/skills/eval-ab-benchmark/**`（物化產物）
- **變更摘要**：建立母倉特化 Clean-Room 量化跑測技能 `eval-ab-benchmark`（`kind: "specialist"`、`trigger: "explicit"` B-Strict 硬鎖、自動投影 `disable-model-invocation: true`、`description` 86c 嚴格 YAML 單引號）；依 DR-02 採零硬編碼外置沙盒路徑之純通用流程設計（1 樞紐 41L ＋ 2 單層參考 `sandbox-and-harness-spec.md`、`orchestrator-protocol.md`）。
- **驗證結果**：`python yscb.py aw compile && python yscb.py aw release` PASS（`artifacts=109, skills=31, warnings=0`）；實測 `.agents/skills/eval-ab-benchmark/SKILL.md` 含 `disable-model-invocation: true`、86c `≤ 100c`、0 孤兒參考。
- [x] 完成變更與回歸驗證

### [REV-02] eval_skill_and_telemetry_polish
- **異動檔案**：`yscb/config/agents-workflow/skills/eval-ab-benchmark/references/{sandbox-and-harness-spec.md,orchestrator-protocol.md}`、`.agents/skills/eval-ab-benchmark/references/*`（物化產物）、`/workspace/_yscb_ABTest_ultra/harness/scripts/extract_telemetry.py`（外置腳本）
- **變更摘要**：① 於 `eval-ab-benchmark` 補入 **Step 1 測試執行器與工具鏈預檢硬規**（開跑前必驗 `venv_pytest`／`dotnet`／快取存在且可於基線實跑，防範重演無測試環境干擾）；② 修正 Track 2 Q&A 上限規範為 **`max_rounds >= N_topics`**（防範逐項討論被硬截斷）；③ 修補外置 `extract_telemetry.py` 支援 `ast grep` 位置引數多字面量批次計數。
- **驗證結果**：`python yscb.py aw compile && python yscb.py aw release` PASS（`artifacts=109, skills=31, warnings=0`）；重跑 `extract_telemetry.py` 驗證 `20261228_ultra_v2_polish_3way` 正確計出 `34(9b)`、`32(9b)`、`27(7b)`。
- [x] 完成變更與回歸驗證
