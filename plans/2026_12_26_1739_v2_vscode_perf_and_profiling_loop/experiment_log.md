# 效能優化閉環實驗日誌 (Performance Experiment Log)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

> **閉環紀律**：每輪／波僅落地經實證與假陽性反詰複審通過之項目；達 KEEP 門檻建立獨立原子 Commit，未達標則 `REVERT` 代碼並保留本檔紀錄；若觸及底層業務邏輯、語意契約、Public API 或須放寬既有測試，立即觸發 Exit B 零改碼轉記至 `deferred_audit.md`。實驗進行期間 §3 留待收官時填寫具體停機原因。

---

## 0. Step 0 基線盤點與熱點表 (Baseline & Hotspot Inventory)

- **實驗隔離分支與基準 Commit**：分支 `perf/v2-vscode-profiling-loop`（切自 `core_v2` `2ee89b1b`；已於 `AGENTS.md` 受託管區之後寫入 `YSCB_TEMP_LOOP_GOAL` 暫態錨點；UTC 啟動時間 `2026-12-26T17:42:12Z`，總上限 6.5h／6.0h 停開新 Wave）。
- **量測環境與組態**：Linux 容器 `/workspace/ys-codebase`（`virtiofs`），常駐 Daemon 熱態；每項 CLI 基準採 `1 次暖身 + 5 輪中位數 (P50)` 端到端耗時，輔以 `--profile` 拆解 Daemon 內部純任務耗時與 `item_count`（`sdks=6, schemas=14, views=1, managed_docs=44, ast_files=689, ast_symbols=44040`）。
- **Step 0 基線數據與 Top 熱點排序**：
  - `yscb vscode status --json`：端到端 `P50=216.3ms`（`min=205.7ms, max=263.0ms`）；Daemon 純任務 `53.60ms`（其中未分段黑盒 `Self ms = 40.18ms (75.0%)`、`10x core.uri.resolve = 7.64ms`、`1x core.env.check = 5.52ms`）。
  - `yscb vscode sync --dry-run --json`：端到端 `P50=249.0ms`（`min=246.8ms, max=308.8ms`）；Daemon 純任務 `96.75ms`（其中未分段黑盒 `Self ms = 66.57ms (68.8%)`、`26x core.uri.resolve = 13.75ms`、`1x core.schema.inspect = 10.28ms`、`1x core.env.check = 4.34ms`）。
  - `yscb aw plan status`：端到端 `P50=187.7ms`（`min=186.9ms, max=200.1ms`）。
  - `yscb kdb docs check`（`44 managed docs`）：端到端 `P50=309.2ms`（`min=307.7ms, max=360.8ms`）。
  - `yscb ast status`（`689 files / 44,040 symbols`）：端到端 `P50=192.2ms`（`min=191.2ms, max=198.0ms`）。
  - `yscb dev check vscode-support --strict`（`13 files`）：端到端 `P50=263.3ms`（`min=257.0ms, max=362.8ms`）。
  - TS bundle 體積與測試：`dist/extension.js = 78,788 B (< 200 KiB)`、`9/9 PASS (578.5ms)`；Python `vscode-support` `17/17 PASS (13.1s)`。

---

## 1. 迭代紀錄總表 (Iteration Summary Table)

| 輪次 | UTC 時間 | 類型 | 目標模組 / 符號 | 假設摘要 | 關鍵指標 (Before -> After) | 回歸守門 | 裁決 | Commit |
| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| — | — | — | 待 Wave 1 開始填寫 | — | — | — | — | — |

---

## 2. 逐輪／逐波詳細紀錄 (Per-Round / Per-Wave Detailed Notes)

*(依每個 Wave 實測與反詰結果持續追加)*

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

Pending（閉環進行中，將於觸發停機條件後填寫收官宣告）
