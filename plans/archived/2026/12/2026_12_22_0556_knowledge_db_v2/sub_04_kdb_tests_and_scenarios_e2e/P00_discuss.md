# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_04_kdb_tests_and_scenarios_e2e  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：為 `core_v2/yscb/source/knowledge-db/tests/` 建立完整 1:1 子系統歸戶測試集（覆蓋 `kdb.md` §7 七條紅線與 `kdb_scenarios.md` `S01`~`S06` 端到端場景），完成 `dev check --strict`、本機 `knowledge-db@build` 安裝、Linux 沙盒驗證與 Pre-UX 盲眼審查，並停駐 `P06` 等待開發者於 Windows 端執行原生驗收。
- **核心目標**：確保 `knowledge-db` 2.0 單模組功能、邊界、負向攔截、無 `agents-workflow` 孤立載入與全棧整合皆 100% 經過實機測試驗證，0 假斷言、0 碎片檔、0 沙盒污染。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `dev.testing`（`YSCBTestCase`, `TestTrack`, `TestScope`, `assert_outcome_ok`, `assert_outcome_error`）與 `core_v2/yscb/source/ast/tests/` 沙盒夾具範式。
- **邊界排除 (Explicitly Excluded)**：不修改 `agents-workflow` 或 `core_v2/yscb/config/`（歸 `sub_05`）；不執行未授權 `plan archive` / `git commit` / `git push`。
- **架構影響範圍**：僅新建 `core_v2/yscb/source/knowledge-db/tests/` 與熱部署 `knowledge-db@build` 至 `core_v2/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 測試檔案依子系統 1:1 歸戶為 4 支精實檔案：`test_lexical_and_lexicon.py`、`test_store_and_sync.py`、`test_embedding_and_retrieval.py`、`test_governance_and_e2e.py`。
- **[P00:DR-02]** 向量測試以確定性本地假嵌入器（`custom_embedder`）驗證真實餘弦、`0.5/0.5` RRF、`fqn` 繼承、10 符號探針熔斷、心跳 TTL 與 `DN-32` 降級，全程離線零網路依賴。

---

## 3. 開放議題與確認紀錄

- 停靠於 `sub_04` `P06` 待開發者於 Windows 端執行 `dev test knowledge-db --all-scopes` 原生驗收後再推進 `sub_05`。
