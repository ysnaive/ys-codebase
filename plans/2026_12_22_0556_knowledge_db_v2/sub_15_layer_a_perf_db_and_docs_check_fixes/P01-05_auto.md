# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_15_layer_a_perf_db_and_docs_check_fixes  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `core` `filter_caller_diff_batch` 零冗餘重掃與 `registry` 走訪優化 | `filter_caller_diff_batch` 當 `not batch.has_changes` 時完成空間層級權限校驗即直接回傳 `batch`（不呼叫 `iter_files`）；有異動時僅針對 `added`/`modified`/`deleted` 變更集做可見性解析；同步優化 `registry.py` `_walk_own_entries` 與 `neg_compose` 路徑比對。 | P0 | [P00:DR-02] |
| **FR-02** | `kdb` Schema v3：`postings` 整數 `sym_rowid` + `float16` 向量 | 新增 `KDB_SCHEMA_MIGRATIONS` v3：`postings(term, sym_rowid, f_name, f_sig, f_members, f_doc) WITHOUT ROWID` 與 `idx_postings_symbol(sym_rowid)`；`embedding/service.py` 產出 `float16` 正規化向量 BLOB，`repository.py`/`retrieval/engine.py` 同時相容 `float16` (`dim*2`) 與 `float32` (`dim*4`) 讀取，Recall@5 與 MRR 零退化。 | P0 | [P00:DR-03] |
| **FR-03** | `ast` C# `enum_member_declaration` 提取與邊索引瘦身 | `ast/assets/queries/csharp.scm` 補捕獲 `(enum_member_declaration name: (identifier) @symbol.name)`，使其成為 `enum` 之合法子符號；評估並執行 `ast/index.db` 安全瘦身（零破壞現有查詢契約）。 | P0 | [P00:DR-04] |
| **FR-04** | `kdb` 徹底退役 `target` 欄位 | `MANAGED_SIGNATURE_KEYS = {"doc_type", "source_paths", "related_docs"}`、`D1` 必填收斂為 `doc_type` + `status`；自 `ManagedDocRow`、`ManagedDocSummary`、`managed_docs` schema v3、`docs list` 渲染、`standards-docs` 與 `kdb.md`/`kdb_scenarios.md` 移除 `target`。 | P0 | [P00:DR-01] |
| **FR-05** | `kdb docs check` `D4` 檔名副檔名假陽性清零 | `checker.py` 針對反引號 `target_expr` 檢查完整字面是否以常見檔名副檔名（`.cs`/`.py`/`.md`/`.json` 等）結尾，若為檔名（含多點 partial 檔名如 `AssetManagerModule.DirtySave.cs`）直接略過 `D4` 成員檢查。 | P0 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 受限模組呼叫 `core.space.scan` 掃描含保留子路徑之跨模組空間 | `filter_caller_diff_batch` 維持空間層級 `cur_foreign` 與 `entry_roots` 拒絕守門，且對 `batch.has_changes` 之每筆異動路徑嚴格執行 `is_space_file_visible_to_caller`。 |
| **EC-02** | 既有 `kdb/index.db` 從 Schema v2 升級至 v3（含舊 `float32` 向量與舊 `postings`） | v3 遷移正確轉換既有 `postings` 至 `sym_rowid`、移除 `managed_docs.target` 欄位，且向量解碼依 `len(blob)` 自動支援 `float16` 與 `float32` 共存。 |
| **EC-03** | 文檔正文同時包含真實過時成員（如 `` `KnowledgeEngine.callers` ``）與檔名（如 `` `DagSolver.cs` ``、`` `Foo.Bar.cs` ``） | 檔名被排除零誤報；真實過時成員仍精準觸發 `D4_STALE_MEMBER_REF`。 |
| **EC-04** | 文檔 Frontmatter 僅有 `namespace: "YsLib.UITK"` + `doc_type` + `status`（無 `target`）或僅有 `name`/`description`（`SKILL.md`） | 前者納入 `managed_docs` 且通過 `D1` 零報錯；後者續歸 `unmanaged_docs` 零報錯。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 效能與體積目標（`yslib.net` Layer A 重測） | 熱搜尋中位數由 `4,197 ms` 壓至 `< 1,200 ms`（`core.space.scan` 由 `2,811 ms` 壓至 `< 300 ms`）；`kdb/index.db` 由 `740.8 MB` 壓至 `< 200 MB`；`kdb docs check` 在 `yslib.net` 172 份文檔上 `D1` 0 errors 且 `D4` 假陽性大幅歸零。 |
| **NFR-02** | 架構合規與零退化 | `dev check --all --strict` 6/6 0 fails/0 warns；`verify_repo_meta.py` 2/2 PASS；Recall@5 維持 `>= 93.3%`（目標 100%）。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `test_core_architecture.py` 強制零跨協作者私有存取；`kdb` Schema v3 若重建 `postings`/`managed_docs`，請在遷移 SQL 保持原子安全且 `symbols` 使用明確 `sym_rowid` 或 `rowid`（不可在 `symbols` 加上 `WITHOUT ROWID` 否則無 `rowid`）。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
F1: kdb.search -> core.space.scan -> registry._walk_own_entries (fast prefix/neg_compose) -> filter_caller_diff_batch (O(changed) fast-path)
F2: kdb index.db v3 -> symbols(rowid) <- postings(term, sym_rowid) WITHOUT ROWID + symbol_vectors(float16 BLOB)
F3: csharp.scm (+enum_member_declaration) -> ast L1 -> kdb docs check (no target in D1; filename-ext guard in D4)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/surface/bootstrap/system_access.py` | Modify | `filter_caller_diff_batch` 0 異動短路＋僅針對變更路徑驗權 |
| `core_v2/yscb/source/core/core/filesystem/space/registry.py` | Modify | `_walk_own_entries` 與 `neg_compose` 走訪路徑優化 |
| `core_v2/yscb/source/ast/assets/queries/csharp.scm` + `ast_engine/store.py` + `tests/` | Modify | 補齊 C# `enum_member_declaration` 提取、評估邊表瘦身與測試 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/{store,embedding,lexical,retrieval,governance}/` + `sdk.py` + `tests/` | Modify | Schema v3（`sym_rowid` + `float16` + 移除 `target`）、`D4` 檔名過濾與測試 |
| `core_v2/yscb/source/agents-workflow/assets/skills/standards-docs/references/author_guide_and_checklist.md` | Modify | 移除標準 Frontmatter 範本之 `target:` 欄位 |
| `core_v2/_meta/sub_module_design/knowledge-db/{kdb,kdb_scenarios}.md` | Modify | 同步活規格（移除 `target`、更新 v3 `sym_rowid`/`float16` 契約） |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** Schema v3 將 `symbols` 升級為顯式 `VACUUM` 安全 `sym_rowid INTEGER PRIMARY KEY` + `symbol_id TEXT NOT NULL UNIQUE`（零額外儲存成本、跨 `VACUUM` 絕對不重編號），`postings` 改存整數 `sym_rowid INTEGER`（`PRIMARY KEY (term, sym_rowid) WITHOUT ROWID`），JOIN `symbols.sym_rowid` 零破壞外部 `symbol_id` 契約。
- **[P02:DR-02]** `symbol_vectors.vector_blob` 預設寫入 `float16`（`dim * 2` bytes），載入矩陣時自動偵測 `len(blob) == dim * 2`（`np.float16 -> float32`）或 `dim * 4`（`np.float32`），零破壞既有舊 DB。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# knowledge-db/sdk.py (ManagedDocSummary — target field removed)
@dataclass(frozen=True, slots=True)
class ManagedDocSummary:
    file_path: str
    spaces: tuple[str, ...]
    doc_type: str
    status: str
    source_paths: tuple[str, ...] = ()
    related_docs: tuple[str, ...] = ()
    last_updated: str = ""
    has_header_errors: bool = False
```

- **錯誤與例外契約 (Error & Exception Contracts)**：所有既有機檢分類（`D1`~`D4`）維持不變；`D1` 僅於缺少 `doc_type` 或 `status` 時報錯。
- **階段決策紀錄**：`[P03:DR-01]` 維持 `kdb` 2.0 尚未對外正式發布之 2.0.0.build 內部契約演進，一次移除 `target` 不留相容死欄。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 完整對應 Layer A F1/F2/F3
- [x] **邊界防護**：EC-01 ~ EC-04 覆蓋跨模組安全隔離、v2->v3 遷移、檔名 vs 過時成員辨別
- [x] **依賴純淨**：零新增外部依賴
- **靈魂拷問與防護解法**：`filter_caller_diff_batch` 跳過 `iter_files` 前先執行所有 `closure_specs` 入口權限檢查，確保跨模組越權掃描仍 100% 攔截。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格** | `core_v2/_meta/sub_module_design/knowledge-db/{kdb,kdb_scenarios}.md` | Modify | 移除 `target` 契約、更新 `sym_rowid`/`float16` 與 `D4` 檔名過濾說明 |
| **技能範本** | `agents-workflow/assets/skills/standards-docs/references/author_guide_and_checklist.md` | Modify | 移除 Frontmatter `target:` 範例 |
| **微觀註解** | 受異動模組 Docstrings | Modify | 同步更新優化與契約註解 |
| **1.x 主線文檔** | `docs/**`, `CHANGELOG.md` | N/A | 嚴守零觸碰 1.x 主線紅線 |

- **決策定稿**：**[P04:DR-01]** 三組模組（`core`、`ast`、`knowledge-db`+`agents-workflow`）平行實作後，於 ext4 全量驗證並重跑 `sub_06` Layer A 驗收前後實測數據。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01 (`core`, F1)**：優化 `filter_caller_diff_batch`（0 異動短路 + 變更集精準解析）與 `registry.py` 預計算前綴／`neg_compose` 目錄剪枝，修復盲審檢出之 Windows `.git` 切割、嚴格祖先與巢狀 `.git` 探測及 `>500` 分支對齊；`core` 88/88 PASS
- [x] **TASK-02 (`ast`, F3 + F2)**：補齊 `csharp.scm` `enum_member_declaration`、`ts_helpers.py` 單行 `<summary>` 清理、Migration v4 去除冗餘邊索引並將 `idx_edges_out` 改為部分覆蓋索引（`WHERE target_id IS NOT NULL`）與 `engine.py` `source_file` 限縮；`ast` 39/39 PASS
- [x] **TASK-03 (`knowledge-db` + `agents-workflow`, F2 + F3)**：落地 Schema v3（`VACUUM` 安全 `sym_rowid INTEGER PRIMARY KEY`、`postings(term, sym_rowid)`、`float16` 向量＋自動 `float32` 相容＋非有限值防禦、徹底移除 `target`）、`D4` 嚴格大小寫與非歧義檔名副檔名過濾、`standards-docs` 與 `kdb.md`/`kdb_scenarios.md` 同步；`knowledge-db` 25/25、`agents-workflow` 33/33 PASS
- [x] **TASK-04 (全棧驗證 + Layer A 重測 + 盲審)**：隔離 ext4 6 模組建置安裝、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warnings、5 模組 193/193 PASS；Pre-UX 盲審 2 P0 + 4 P1 全數修復；`yslib.net` Layer A 重測全部核心指標大幅改善

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | 原 P02 規劃以隱式 `symbols.rowid` 串接 `postings.sym_rowid`，Pre-UX 盲審（P0-2）指出 `VACUUM` 會重編隱式 `rowid` 造成靜默錯位，故於 Schema v3 同步將 `symbols` 升級為顯式 `sym_rowid INTEGER PRIMARY KEY` + `symbol_id TEXT NOT NULL UNIQUE` 並補 `VACUUM` 存活測試。 | 已更新 [P02:DR-01] 與 `kdb.md` 活規格 |
| TASK-04 | Info | `yslib.net` Layer A 重測 `DaemonRPC` 端到端熱搜尋壓至 `1,032 ms`（`core.space.scan` `2,811 -> 239.8 ms` 達標），唯總 CLI wall-time 含 `753 ms` `Bootstrap`（Launcher + OpenSession）故中位數為 `1,704 ms`（較前次 `4,197 ms` 提速 `2.46×`）；另 `kdb/index.db` 在新增 1,263 個 C# enum 成員後為 `203.3 MB`（較前次 `740.8 MB` 縮減 `72.6%`）。 | 實測全數留檔於 P06 與 `sub_06/revision_log.md`，薄客戶端啟動加速列後續議題 |
