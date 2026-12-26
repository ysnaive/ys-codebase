# 長期路線圖技術儲備提案 (Roadmap Proposal)

> **提案主題**：`vscode-daemon-live-stream` — Core Daemon 即時活動事件與輸出串流推播（方案 B）  
> **建立日期**：2026-12-26  
> **儲備狀態**：Proposed  
> **目標範疇**：`core`（RPC v2 即時推播協定與 Dispatcher 事件鉤子）× `vscode-support`（`YSCB Console & Live Activity Stream` 串流訂閱端）  
> **前置解鎖條件**：`vscode-support` 2.0 遷移（含方案 A：`perf/*.jsonl` 增量 tail 終端）穩定上線並進入實戰使用後，依實際長任務監控需求擇期立項  

> **路線圖流轉提示**：本檔存放於 `plans/roadmap/vscode_daemon_live_stream.md`；待前置條件成熟時，執行 `python yscb.py aw roadmap promote vscode_daemon_live_stream` 將提案晉升為正式開發計畫。

---

## 1. 願景與解決痛點 (Vision & Motivation)

- **核心痛點與動機**：方案 A 透過 `vscode.Pseudoterminal` 增量讀取 `cache://logs/perf/*.jsonl`，可在零修改 `core` 與零 Daemon Idle TTL 污染下，於跨進程指令完成瞬間顯示完整 `yscb <args>`、來源（`[AGENT]`/`[HUMAN]`/`[EVENT]`）、成敗與耗時；但在長耗時任務（如數分鐘的 `dev test` 或大型 `ast sync`）進行期間，尚未結束前僅能在側邊欄看到 `In-Flight` 的 `task_id`，無法於 Console 即時看到 `▶ START <args>`、進度回報（`[progress]`）與即時輸出摘要。
- **長期願景與目標定位**：於 Core Daemon RPC v2 提供純觀測、零 Idle TTL 刷新之實時活動訂閱通道（如 `CONTROL_SUBSCRIBE_ACTIVITY`），讓 `YSCB Console` 在不干擾執行效能與機密邊界的前提下，即時顯示跨進程指令開始（`START`）、進度（`PROGRESS`）與結束（`DONE`）事件。
- **範疇與邊界約束**：涵蓋 Core RPC v2 訂閱幀、Dispatcher 輕量非阻塞廣播、以及 `vscode-support` Console 串流消費者（斷線／休眠時自動無縫降級回方案 A 之 `perf/*.jsonl` tail）；不改動 `--cold` 冷執行路徑（冷啟動仍由 `perf/*.jsonl` 補齊），且嚴禁將機密欄位或未脫敏 `config.local` 值推播至訂閱端。

---

## 2. 前置依賴與啟動成熟度條件 (Prerequisites & Readiness)

- **前置解鎖條件與觸發時機**：完成 `vscode-support` 2.0 遷移、`gdrive-support` 重構與 `core_v2` 併入 `main`；在日常搭配 AI Agents 使用方案 A Console 後，確認確有「指令進行中即需即時查看 `args`／progress」的高頻痛點時啟動。
- **成熟度就緒判準**：① 明確界定推播粒度（僅 `START`/`PROGRESS`/`DONE` 控制摘要 vs. 選配截斷 stdout 片段）；② 確立背壓與慢消費者丟棄策略（避免卡死 Daemon 熱路徑）；③ 確立機密遮罩單一真理複用既有 `perf` logger 脫敏規則。

---

## 3. 初步方案輪廓與風險備忘 (Initial Sketch & Risks)

- **核心設計不變量 (Core Invariants)**：
  1. **零 Idle TTL 污染**：訂閱通道屬於背景觀測，絕不可重置 Daemon Idle Timeout，亦不可阻止 Daemon 休眠或優雅退出。
  2. **非阻塞背壓保護**：訂閱者佇列設有界上限（bounded ring/queue）；若 IDE 端暫停消費直接丟棄舊事件並標記 `dropped_count`，絕不可阻塞任何前景/背景任務執行緒。
  3. **機密零洩漏**：推播之 `args` 與錯誤訊息一律複用 Core 既有脫敏管線，嚴禁傳送 `config.local` 機密或原始 auth token。
