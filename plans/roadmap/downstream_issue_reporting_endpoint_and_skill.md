# 長期路線圖技術儲備提案 (Roadmap Proposal)

> **提案主題**：`downstream-issue-reporting-endpoint-and-skill` — 下游問題回報端點（個人網域 + GCS）與 `agents-workflow` 配套回報 Skill（未調研）  
> **建立日期**：2026-12-29  
> **儲備狀態**：Backlog（未調研）  
> **目標範疇**：上游個人網域輕量收件端點（代理寫入私有 GCS）、`agents-workflow` 顯式觸發回報 Skill，以及上游本機收件／落地工具（可復用 `gcp-support`）  
> **前置解鎖條件**：尚未進行技術調研；需先完成端點託管架構、鑑權防濫用與隱私脫敏邊界之可行性調研  

> **路線圖流轉提示**：本檔存放於 `plans/roadmap/downstream_issue_reporting_endpoint_and_skill.md`；待前置條件成熟時，執行 `python yscb.py aw roadmap promote downstream_issue_reporting_endpoint_and_skill` 將提案晉升為正式開發計畫（建議先掛接 `aw.research` 或 `aw.discuss` 進行調研）。

---

## 1. 願景與解決痛點 (Vision & Motivation)

- **核心痛點與動機**：目前下游專案（如獨立業務倉）在升級或日常使用 YS-Codebase 2.0 遇錯時，須人工整理環境表、最小重現範例與受影響驗收結果，再手動複製貼上交給上游並人工落檔進計畫目錄，溝通成本高且回報格式不易一致。
- **長期願景與目標定位**：建立「**下游標準化採集與送出 → 個人網域輕量端點寫入私有 GCS → 上游本機拉取分流與計畫落檔**」的單向低摩擦回報閉環；下游不需安裝或配置 GCP OAuth，上游則直接復用現有 `gcp-support` 讀取私有儲存桶。
- **範疇與邊界約束**：
  - **涵蓋**：下游標準回報格式規範與顯式 Skill、可選遠端回報端點協定（含本地草稿降級）、上游端點只寫不讀的私有 GCS 落盤機制，以及上游本機拉取／歸檔流程構想。
  - **不涵蓋**：不將特定個人網域或雲端憑證硬編碼進 `agents-workflow` 微內核、不要求下游配置 GCP OAuth、不允許未經人工核准的背景靜默上報，亦不取代正式版本控制或公開 Issue Tracker。

---

## 2. 前置依賴與啟動成熟度條件 (Prerequisites & Readiness)

- **前置解鎖條件與觸發時機**：
  1. 本提案目前為**未調研（Unresearched）**構想；啟動實作前須先完成獨立技術調研，確認個人網域前端代理選型（例如 Cloudflare Worker vs. Cloud Run）、寫入鑑權／限流／單筆大小上限，以及私有 GCS 目錄與生命週期規則。
  2. 釐清 Skill 歸屬邊界（放於 `agents-workflow` 作為通用顯式 Skill，或拆分可選擴充模組）與組態鍵設計。
- **成熟度就緒判準**：
  - 完成調研報告並鎖定「端點安全協定、隱私脫敏清單、CLI 失效時之純原生降級採集路徑、上游 `gcp-support` 拉取規格」四項核心決策後，即可晉升立項。

---

## 3. 初步方案輪廓與風險備忘 (Initial Sketch & Risks)

- **核心設計不變量 (Core Invariants)**：
  1. **`agents-workflow` 零耦合不變量**：端點 URL 與啟用狀態須完全組態驅動；未設定端點或處於離線環境時，Skill 仍可正常產出標準化本地草稿檔。
  2. **故障自存降級不變量**：當 `yscb` / `core` 自身因執行期錯誤而無法運作時，回報採集與送出流程必須可退回原生 shell / Python 標準庫路徑，不得因被回報對象掛掉而完全失效。
  3. **零靜默外洩與人工核准門禁**：送出前強制執行專案路徑／環境變數／憑證脫敏檢查，並完整展示預定外送內容，獲開發者明確核准後方可發起網路寫入。
  4. **GCS 私有只寫隔離**：下游端點一律透過伺服器端代理以 append-only（防覆寫）寫入私有 GCS Bucket，嚴禁開放匿名直寫 Bucket。
- **概念機制與階段演進構想（待調研細化）**：
  - **Phase A（草稿與格式標準化）**：在 `agents-workflow` 設計顯式 Skill（如 `/report-issue`），統一產出含環境表、重現命令、最小 repro 與脫敏自檢的結構化報告。
  - **Phase B（收件端點與私有 GCS 寫入）**：於個人網域部署輕量代理端點接收報告、驗證配額並回傳追蹤編號（`issue_id`）。
  - **Phase C（上游分流與計畫接軌）**：於上游以 `gcp-support` 拉取未處理回報、標記分流狀態並一鍵落檔為計畫附件或轉入 `TODO` / `roadmap`。
  - **主要風險備忘（待調研驗證）**：下游私有業務程式碼／內部網域誤曝風險、公開端點遭垃圾流量灌爆與儲存成本控制、以及重送／補件追蹤機制設計。
