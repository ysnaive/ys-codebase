# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_17_kdb_cold_cursor_fast_reverify_and_plan_notes  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Bug Fix  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：開立精簡收尾子計畫 `sub_17` 一次修完 `sub_06` Layer B Round 2 實戰排查揭露之 Bug A / B / C，結案後再進入 Skill 提示詞優化專題討論。
- **核心目標**：
  1. **Bug A**：消除 `knowledge-db` 於冷游標（`batch.from_gen == 0`）時無條件重解析全倉 2,714 檔之 250s 耗時，改以既有 `file_spaces` 去重並補齊刪檔與零異動 `ack_cursor`。
  2. **Bug B**：消除 `plan check` 防篡改迴圈對已通過 `[x]` 的 `kdb.sync-docs` 每次重複重跑全量 `sync_workspace` + `run_docs_check(172 篇)` 之 21s 開銷，導入含 `merkle_root` 之非純 `/plans` 空間簽章快通。
  3. **Bug C**：讓 `PlanCheckOutput.render_text()` 透出過關步階動態摘要（`passed_notes`），使 Agent 於終端直觀看到 `kdb.sync-docs` 的「受波及託管文檔候選(N)」清單。
- **既有組件復用與查重 (Reuse Discovery)**：沿用 `KdbRepository` SQLite WAL 水位機制、`SpaceDiffBatch.from_gen/to_gen/merkle_root`、`resolve_effective_spaces` 與 `PlanCheckOutput` 既有 DTO 渲染管線。
- **邊界排除 (Explicitly Excluded)**：嚴禁觸碰 1.x 主線與 `.vscode/settings.json`；Skill 提示詞優化留待 `sub_17` 結案後另行討論。
- **架構影響範圍**：僅限 `core_v2/yscb/source/knowledge-db/` 與 `core_v2/yscb/source/agents-workflow/` 及其測試集。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 範疇鎖定為 `knowledge-db` 與 `agents-workflow` 2 模組源碼與測試，零新增跨模組依賴。
- **[P00:DR-02]** 零敷衍守門：Bug A 須守門 `to_gen > 0` 防未掃描空間誤清空並補齊零異動 `ack_cursor`；Bug B 以 `config_hash + (space_gen, merkle_root)` 驗證非純 `/plans` 空間，確保任何 `docs/` 或 `src/` 異動皆強制實檢；Bug C 僅透出與靜態 `spec.title` 相異之動態摘要。
- **[P00:DR-03]** 經 Linux ext4 全棧驗證與 Pre-UX 盲審收斂後，交由開發者於 Windows 原生驗收後結案。

---

## 3. 開放議題與確認紀錄

- 開發者已顯式授權立即開立 `sub_17` 一次修完 Bug A / B / C，無未決開放議題。
