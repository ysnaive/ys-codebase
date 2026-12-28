# 目標對齊與決策討論 (Discussion & Decisions)

> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與問題定義 (Context & Problem Statement)

- **原始需求與核心目標**：
  1. 將前次 2.0 量化跑測（`2026_12_23_1716_yscb_v2_quant_eval_platform`）驗證成熟的 Clean-Room 跨變體／跨工作流跑測流程與細節規範，沉澱為 `ys-codebase` 母倉特化的顯式技能 `eval-ab-benchmark`（`yscb/config/agents-workflow/skills/eval-ab-benchmark/`）。
  2. 立即依循該新技能，沿用既有的 `/workspace/_yscb_ABTest_ultra/` `conan_2015`（Ultra-Hard 964 `.py` / Bundle A 241 F2P + Reg-53）`v0`/`v1`/`v2 (ba27caf)` 歷史對照組，實跑最新精修版 `v2-polish`（`ys-codebase @ a06af155`：純 stdlib `knowledge-db` + `ast grep` + 英文精簡 30 技能 + 1:1 觸發分級 + 嚴格 YAML）之 3-Way 平行評測（`v2_t1_neon`、`v2_t2_neon`、`v2_t2_helium`），客觀量化本輪全倉技能精修的淨效應與退化邊界。
- **既有資產復用與查重 (Reuse Discovery)**：復用既有外置沙盒 `/workspace/_yscb_ABTest_ultra/` 之 `mirror.git`、`oracle_card.md`、`prompt_t1_auto.md`、`prompt_t2_issue.md`、`grade_run.py`、`extract_telemetry.py` 及 27 場歷史 `v0`/`v1`/`v2` 數據（不重跑舊變體、不更動歷史跑測紀錄）。
- **明確排除邊界 (Explicitly Excluded)**：
  - `eval-ab-benchmark` 技能內 **禁止收錄任何硬編碼外置沙盒路徑清冊**（僅保留通用可複用之跑測流程、隔離紅線與協議規範）。
  - 本次僅實測 `conan_2015` Ultra-Hard 3-Way；不修改任何歷史跑測紀錄、`ys-codebase` 模組 Python 源碼，也不將外置大倉題庫或 `mirror.git` 納入 `ys-codebase` git 倉。
  - C# 雙軌（`_yscb_ABTest_csharp`）留待本次結果評估後再決定是否加測。
- **影響範圍與依賴邊界**：倉內僅新增 `yscb/config/agents-workflow/skills/eval-ab-benchmark/**`、更新 `yscb/config/agents-workflow/contribute.json` 並透過 `aw compile && aw release` 同步至 `.agents/skills/eval-ab-benchmark/`；外置 `/workspace/_yscb_ABTest_ultra/harness/scripts/` 僅做純 stdlib `kdb`／`ast grep`／`disable-model-invocation` 相容適配。

---

## 2. 決策紀錄與確認清單 (Decision Records)

- **DR-01（先測 `conan_2015` Ultra-Hard 3-Way）**：沿用既有 `v0`/`v1`/`v2 (ba27caf)` 歷史對照組，本輪實跑 3 個獨立平行槽位：`v2_t1_neon`（`Gemini Neon (Medium)`, Track 1 `/auto`）、`v2_t2_neon`（`Gemini Neon (Medium)`, Track 2 互動 `discuss → /auto`）、`v2_t2_helium`（`Gemini Helium (Medium)`, Track 2 互動 `discuss → /auto`）。
- **DR-02（`eval-ab-benchmark` 技能設計與無環境依賴邊界）**：落地於 `yscb/config/agents-workflow/skills/eval-ab-benchmark/`，採 `trigger: "explicit"`（B-Strict 硬鎖 `disable-model-invocation: true`、`description ≤ 100c`、純英文）、1 樞紐 `SKILL.md`（`≤ 70L`）＋ 2 單層參考（`references/sandbox-and-harness-spec.md`、`references/orchestrator-protocol.md`），零外置沙盒清單寫死。
- **DR-03（三階段執行順序）**：① 落地並發行 `eval-ab-benchmark` 技能（`aw.revision`）→ ② 適配外置 `_yscb_ABTest_ultra/harness/scripts/` 並重建 `v2` 乾淨基線 → ③ 依新技能實跑 3-Way 評測並輸出歷史橫評報告（`aw.research`）。
- **開放議題與待確認項**：無。

- [x] 確認核心目標、驗收準則與排除邊界皆已與開發者對齊
