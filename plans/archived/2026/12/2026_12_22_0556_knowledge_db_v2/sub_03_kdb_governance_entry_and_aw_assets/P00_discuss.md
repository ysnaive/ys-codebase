# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_03_kdb_governance_entry_and_aw_assets  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：實作零目錄假設文檔雙表 `D1`~`D4` 檢核器（`knowledge_db/governance/`）、13 支 CLI `@task` 宣告式模組入口（`module_entry.py`）與 `agents-workflow` 2.0 正交資產及貢獻設定。
- **核心目標**：完成 `knowledge-db` 2.0 全量生產代碼與資產，支援 `D1`~`D4` 零誤報檢核、無 `agents-workflow` 孤立載入、兩段防活鎖 `bg_sync -> bg_sync_exec`、`kdb.sync_docs` 停駐提醒＋防偽重驗零死鎖，以及與 `code-exploration` 嚴格正交之 `knowledge-db` 技能與 `CODE_EXPLORATION_TOOLS` 插槽。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `sub_01`/`sub_02` 全部內部子系統、`yscb.ast.sdk`（`AST_QUERY_NODES_REF` + `AST_TRAVERSE_EDGES_REF`）與選配 `yscb.agents_workflow.sdk`。
- **邊界排除 (Explicitly Excluded)**：本子計畫不編寫 `tests/`（歸 `sub_04`）且不修改外部 `agents-workflow` / `core_v2/yscb/config/`（歸 `sub_05`）。
- **架構影響範圍**：僅新建 `knowledge_db/governance/*`、`module_entry.py`、`contributes/agents-workflow.json`、`assets/*`、`README.md`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `D3` 過濾 Frontmatter 行內雜訊邊，並同時檢視 `edge.target_expr` 與 `edge.snippet` 攔截 `file:///` 與主機絕對路徑。
- **[P00:DR-02]** `D4_STALE_MEMBER_REF` 僅針對 `source_paths` 顯式單檔綁定型別與目錄唯一非歧義型別，並透過 `AST_TRAVERSE_EDGES_REF(OUT, INHERITS|IMPLEMENTS|MERGES_WITH)` 展開祖先鏈後以 `AST_QUERY_NODES_REF(files=...)` 核驗成員。
- **[P00:DR-03]** `module_entry.py` 以 `try/except ImportError` 保護選配 `yscb.agents_workflow.sdk` 匯入並提供結構等價 Fallback DTO；`gate_sync_docs` 首次抵達回 `IN_PROGRESS` + `status_label="WAITING_DOCS_SYNC"` + `INFO` `PlanGateIssue`。
- **[P00:DR-04]** `contributes/agents-workflow.json` 採頂層 `wires`、正交 `knowledge-db` 技能、`CODE_EXPLORATION_TOOLS` 插槽與 100% `@{task}("knowledge-db.*")` 巨集。

---

## 3. 開放議題與確認紀錄

- 均已於 `kdb.md` v2.2 確認拍板。
