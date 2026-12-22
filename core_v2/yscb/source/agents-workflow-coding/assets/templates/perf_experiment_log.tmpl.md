# 效能優化閉環實驗日誌 (Performance Experiment Log)

> **建立日期**：[YYYY-MM-DD]  
> **計畫帳本**：[plan.md](./plan.md)  

> **閉環紀律**：每輪僅聚焦單一剖析熱點假設；達 KEEP 門檻建立獨立原子 Commit，未達標則 `REVERT` 代碼並保留本檔紀錄；若觸及底層業務邏輯、語意契約、Public API 或既有測試，立即觸發 Exit B 零改碼轉記至 `deferred_audit.md`。實驗進行期間 §3 留待收官時填寫具體停機原因。

---

## 0. Step 0 基線盤點與熱點表 (Baseline & Hotspot Inventory)

- **實驗隔離分支與基準 Commit**：[待填寫：隔離分支名稱與切出點 Commit SHA]
- **量測環境與組態**：[待填寫：量測指令、建置組態、預熱與多輪中位數口徑]
- **Step 0 基線數據與 Top 熱點排序**：[待填寫：關鍵效能指標基線值與剖析器測得之熱點符號排序]

---

## 1. 迭代紀錄總表 (Iteration Summary Table)

| 輪次 | UTC 時間 | 類型 | 目標模組 / 符號 | 假設摘要 | 關鍵指標 (Before -> After) | 回歸守門 | 裁決 | Commit |
| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| R01 | [待填寫：HH:MM] | [待填寫：Exit A / Profiling] | [待填寫：模組與符號] | [待填寫：單一聚焦假設] | [待填寫：中位數 Before -> After] | [待填寫：Passed (N/N)] | [待填寫：KEEP 或 REVERT] | [待填寫：short sha 或 —] |

---

## 2. 逐輪詳細紀錄 (Per-Round Detailed Notes)

> 每輪實驗依下列格式追加紀錄：
>
> ```markdown
> ### R01：<假設標題>
> - **剖析依據與變更內容**：說明熱點證據與內部等價改動範圍
> - **量測數據（多輪中位數）**：Before / After 數據與變異幅度
> - **回歸驗證**：完整或受影響子系統測試指令與通過計數
> - **裁決理由**：KEEP（附 Commit SHA）或 REVERT（說明回退與洞察）
> ```

[待填寫：依輪次補充各輪實驗剖析依據、多輪量測數據與裁決洞察]

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

[待填寫：實驗收官時填寫觸發之契約停止條件、累計輪次／KEEP／REVERT 統計與交接 code.perf-review 宣告]
