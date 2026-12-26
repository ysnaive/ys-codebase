# 效能優化閉環實驗日誌 (Performance Experiment Log)

> **建立日期**：[YYYY-MM-DD]  
> **計畫帳本**：[plan.md](./plan.md)  

> **閉環紀律**：每輪／波僅落地經實證與@{if.begin}(config="agents-workflow-coding:subagents", value="off")內聯反詰自檢@{if.else}()假陽性反詰複審@{if.end}()通過之項目；達 KEEP 門檻建立獨立原子 Commit，未達標則 `REVERT` 代碼並保留本檔紀錄；若觸及底層業務邏輯、語意契約、Public API 或須放寬既有測試，立即觸發 Exit B 零改碼轉記至 `deferred_audit.md`。實驗進行期間 §3 留待收官時填寫具體停機原因。

---

## 0. Step 0 基線盤點與熱點表 (Baseline & Hotspot Inventory)

- **實驗隔離分支與基準 Commit**：[待填寫：隔離分支名稱、切出點 Commit SHA 與暫態目標錨點狀態]
- **量測環境與組態**：[待填寫：量測指令、建置組態、預熱與多輪中位數口徑（含 `item_count` 吞吐計數）]
- **Step 0 基線數據與 Top 熱點排序**：[待填寫：關鍵效能指標基線值、工作量計數與剖析器測得之熱點／黑盒區段排序]

---

## 1. 迭代紀錄總表 (Iteration Summary Table)

| 輪次 | UTC 時間 | 類型 | 目標模組 / 符號 | 假設摘要 | 關鍵指標 (Before -> After) | 回歸守門 | 裁決 | Commit |
| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| R01 | [待填寫：HH:MM] | [待填寫：Exit A / Profiling / BUG / Hygiene] | [待填寫：模組與符號] | [待填寫：單一聚焦假設] | [待填寫：中位數 Before -> After] | [待填寫：Passed (N/N)] | [待填寫：KEEP 或 REVERT] | [待填寫：short sha 或 —] |

---

## 2. 逐輪／逐波詳細紀錄 (Per-Round / Per-Wave Detailed Notes)

> 每輪實驗（或每個 Wave 之探路 → @{if.begin}(config="agents-workflow-coding:subagents", value="off")內聯反詰自檢@{if.else}()假陽性反詰@{if.end}() → 落地遙測）依下列格式追加紀錄：
>
> ```markdown
> ### R01 / Wave 1：<假設或波次標題>
> - **剖析依據／反詰結論與變更內容**：說明熱點證據（含@{if.begin}(config="agents-workflow-coding:subagents", value="off")內聯反詰自檢濾除結果@{if.else}()反方複審過濾結果@{if.end}()）與合規改動範圍
> - **量測數據（多輪中位數＋`item_count`）**：Before / After 數據與變異幅度
> - **回歸驗證**：完整或受影響子系統測試指令與通過計數（含底座靶向 E2E）
> - **裁決理由**：KEEP（附 Commit SHA）或 REVERT（說明回退與洞察）
> ```

[待填寫：依輪次或波次補充剖析依據、反詰摘要、多輪量測數據與裁決洞察]

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

[待填寫：實驗收官時填寫觸發之契約停止條件、累計輪次／波次與 KEEP／REVERT 統計及交接 code.perf-review 宣告]
