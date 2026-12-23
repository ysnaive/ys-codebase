# 成果展示與結案報告 (Walkthrough)

> 功能名稱：sub_15_layer_a_perf_db_and_docs_check_fixes  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能與缺陷根治**：
  1. **F1 (`core` 空間熱掃描加速 11.7×)**：`filter_caller_diff_batch` 於 `not batch.has_changes` 時完成空間層級權限校驗即短路回傳（`1,865 -> 5.25 ms`），有異動時僅針對變更路徑驗權並消除 `>500` 分支歧異；`registry.py` 引入預計算字串前綴、零 `Path.relative_to()` 走訪與保守 `neg_compose` 目錄剪枝（並修補盲審檢出之 Windows `.git` 斜線分割、嚴格祖先與巢狀 `.git` 探測），`yslib.net` 6 空間熱掃描由 `2,811 ms` 降至 `239.8 ms`。
  2. **F2 (`knowledge-db` Schema v3 + `ast` Migration v4 體積縮減 59.3%)**：`kdb` Schema v3 將 `symbols` 升級為 `VACUUM` 安全之顯式 `sym_rowid INTEGER PRIMARY KEY` + `symbol_id TEXT NOT NULL UNIQUE`、`postings(term, sym_rowid) WITHOUT ROWID`（`478 -> 56.9 MB`）、`symbol_vectors` 預設寫入正規化 `float16` BLOB 並相容混讀舊 `float32` 與非有限值防禦（`192 -> 73.9 MB`），`kdb/index.db` 由 `740.8 MB` 縮減至 `203.3 MB`（`-72.6%`）；`ast` Migration v4 移除 3 個冗餘邊索引並將 `idx_edges_out` 改為部分覆蓋索引（`WHERE target_id IS NOT NULL`），`ast/index.db` 由 `279.7 MB` 降至 `211.9 MB`（`-24.2%`），總 DB 縮減 `605.3 MB`。
  3. **F3 (C# `enum` 成員抽取 + `D4` 檔名過濾 + `target` 契約徹底退役)**：`ast` `csharp.scm` 補齊 `enum_member_declaration` 抽取（+1,263 個符號）並修復 `ts_helpers.py` 單行 `/// <summary>...</summary>` 清理；`kdb` 與 `standards-docs` 徹底退役 `target` 欄位（`D1` 僅要求 `doc_type` + `status`）；`D4` 僅對純小寫／純大寫非歧義副檔名跳過檔名檢查；`yslib.net` 172 份真實文檔 `kdb docs check` 由 `172 errors / 504 warns` 降至 **`0 errors / 45 warns` (`rc=0`, stamped)**。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/surface/bootstrap/system_access.py` + `core/filesystem/space/registry.py` + `tests/{test_surface_sdk,test_vfs_storage_space}.py` | Modify | `filter_caller_diff_batch` 0 異動短路＋變更集驗權、`registry.py` 前綴預計算與 `neg_compose` 目錄剪枝、Windows `.git` 與嚴格祖先防禦及測試 |
| `core_v2/yscb/source/ast/assets/queries/csharp.scm` + `ast_engine/{store,engine,parsers/ts_helpers}.py` + `tests/{test_l0_treesitter_and_regions,test_l1_store_and_linker,test_l1_queries_and_cli}.py` | Modify | C# `enum_member_declaration` 提取、單行 XML `<summary>` 清理、Migration v4 邊索引瘦身、`_query_unresolved_edges_for_seeds` `source_file` 限縮與測試（含 `@test_timeout(90_000)`） |
| `core_v2/yscb/source/knowledge-db/knowledge_db/{store,embedding,retrieval,governance}/` + `sdk.py` + `contributes/*.json` + `assets/skills/manual-kdb/references/doc-governance-guide.md` + `tests/test_governance_and_e2e.py` | Modify | Schema v3（`VACUUM` 安全 `sym_rowid` + `float16` + 移除 `target`）、`D4` 檔名副檔名過濾、`float16` 非有限值防禦與單元／遷移／`VACUUM` 存活測試 |
| `core_v2/yscb/source/agents-workflow/assets/skills/standards-docs/references/author_guide_and_checklist.md` + `tests/test_foundation_and_markdown.py` | Modify | 移除 `standards-docs` `target:` 欄位規範與補齊多會話沙盒測試 `@test_timeout(90_000)` |
| `core_v2/_meta/sub_module_design/knowledge-db/{kdb,kdb_scenarios}.md` | Modify | 同步活規格（Schema v3 `sym_rowid`/`float16`、`D4` 檔名跳過、移除 `target`） |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：ext4 5 模組 193/193 PASS（`core` 88/88、`ast` 39/39、`knowledge-db` 25/25、`agents-workflow` 33/33、`agents-workflow-coding` 8/8）；`dev check --all --strict` 6/6；`verify_repo_meta.py` 2/2；`aw compile` 0 warnings；Pre-UX 盲眼預審 2 P0 + 4 P1 全數清零。
- **大倉基準與實機 UX 驗證**：`yslib.net` Layer A 重測 `core.space.scan` `11.7×` 提速、熱搜尋中位數 `4,197 -> 1,704 ms`（`DaemonRPC=1,032 ms`）、總 DB `1,020.5 -> 415.2 MB`（`-59.3%`）、`docs check` `D1` `172 -> 0 errors` / `D4` `504 -> 45 warns`、Recall@5 `100.0%` / MRR `0.9133` 零退化；Windows 原生驗收 `UX-01`（`snap_20261223T043208891409Z_0059`）確認 `[測試通過]`。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 免更（零觸碰 1.x 主線） | 遵循 `core_v2` 艙內隔離與零觸碰 1.x 規範 |
| **中觀 (Meso)** | `core_v2/_meta/sub_module_design/knowledge-db/{kdb,kdb_scenarios}.md` | 已更新 | 同步 Schema v3 `sym_rowid`/`float16`、移除 `target` 與 `D4` 規則 |
| **中觀 (Meso)** | `docs/<Category>/[topic].md` | 免更（零觸碰 1.x 主線） | 1.x 文檔區零修改 |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更（零觸碰 1.x 主線） | 無新增 1.x 設計妥協 |
| **微觀 (Micro)** | 源碼 Public API / 函式註解 | 已更新 | 維護 `core`/`ast`/`knowledge-db` 優化與契約 Docstrings |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有單元測試、遷移測試與整合回歸 100% 覆蓋，無破壞既有斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
perf(core_v2): optimize space.scan 11.7x, shrink kdb/ast DBs 59% (v3 sym_rowid+float16 / v4 partial idx), add C# enum members, fix D4 filenames & retire doc target (sub_15)
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_22_0556_knowledge_db_v2/sub_15_layer_a_perf_db_and_docs_check_fixes` 驗證 100% Passed。
