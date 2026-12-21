# 需求討論與共識紀錄 (Discuss)

> 功能名稱：sub_06_aw_engine_gates_hardening  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 模板版本：v1.3  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 v1 vs v2 差異對照審計後，確認軸 A（引擎與門禁）3 顆 P0 + 7 組 P1 + 全量 P2 應優先加固，與軸 B/C（資產血肉回填）正交切分為 `sub_06` 與 `sub_07`。
- **核心目標**：徹底修復軸 A 全數 P0 + P1 + P2 問題，達成引擎、編譯器、發布器、門禁與 Plan/Backlog CLI 無退化對等且優於 v1。
- **邊界排除**：不觸碰 1.x 主線與 `.vscode/settings.json`；Standards/Templates/Skills 內文回填歸屬 `sub_07`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **DR-01**：附掛於 `agents_workflow_v2` 傘計畫擴充 `sub_06`（引擎加固）與 `sub_07`（資產回填）雙子計畫。
- **DR-02**：軸 A 全部 3 P0 + 7 P1 + P2 DX 補齊項全數納入 `sub_06`。
- **DR-03**：`sub_06` 獲開發者批次預授權免單步人工驗收（自測全綠 `[跳過/免測]` 直通），統一併入 `sub_07` Windows 總驗收。

---

## 3. 開放議題與確認紀錄

- [x] 已獲開發者確認分流方案、全量 P0/P1/P2 納管範圍與連續推進節奏。
