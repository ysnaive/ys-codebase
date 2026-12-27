# 結案總覽與變更交付報告 (`P07`)

> **計畫目錄**：`plans/2026_12_27_1332_downstream_ux_improvements/sub_04_ast_and_kdb_downstream_ux/`  
> **完成日期**：2026-12-27  

---

## 1. 變更概述 (Executive Summary)

本子計畫完成 `ast` 與 `knowledge-db` 之下游狀態可觀測性、錯誤修復提示與 `core` `health_checks` 唯讀探針接入：
- **`ast`**：維持 `auto_sync_max_dirty_files = 5` 與零空間不建庫契約；冷空庫改印 `[INDEX NOT BUILT: <M> files; run 'python yscb.py ast sync' or pass --sync]`；`StatusOutput` 增補未建庫／過期修復提示；`AstStore.get_or_open` 於 `STORAGE_CORRUPT` 補附 `python yscb.py ast clean` 建議；新增純唯讀無鎖 `ast.health_check` 並於 `contributes/core.json`（嚴格僅含 `health_checks`，零空間侵入）註冊至 `doctor`。
- **`knowledge-db`**：`sync_docs_workspace` 於 `AST_CATCH_UP_SYNC_REF` 失敗時輸出顯式警告至 `DocsCheckOutput.warnings`（消除靜默退回）；`KdbStatusOutput` 補齊 `unwatched_spaces`（未納管於 `ast` 之文檔空間提示）與過期修復提示；新增純唯讀無鎖 `knowledge-db.health_check`（缺庫不建 DB）並註冊至 `contributes/core.json`。

---

## 2. 核心變更清單

| 類別 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `ast` | `yscb/source/ast/{sdk.py,module_entry.py,ast_engine/store.py,contributes/core.json}` | `[INDEX NOT BUILT]` 橫幅、`StatusOutput` 提示、`STORAGE_CORRUPT` remediation、純唯讀 `ast.health_check` |
| `knowledge-db` | `yscb/source/knowledge-db/{sdk.py,module_entry.py,contributes/core.json,knowledge_db/sync/coordinator.py}` | `DocsCheckOutput.warnings`、`KdbStatusOutput.unwatched_spaces` 與提示、純唯讀 `knowledge-db.health_check` |
| 測試與雙層文檔 | `ast/tests/`、`knowledge-db/tests/`、`docs/{ast,knowledge-db}/reference.md`、隨包 `README.md` | 更新憲法審計與冷空庫測試、新增探針與告警測試並同步雙層手冊 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

- `dev check --strict` 雙模組皆 0 fails / 0 warns；`ast` 58/58、`knowledge-db` 17/17 預設 scope 回歸全數通過。
- 雙模組 `@build` 熱部署完成，`python yscb.py doctor --cold` 實機驗證兩探針皆正常運作。
- `docs/{ast,knowledge-db}/reference.md` 與隨包 `README.md` 已同步更新並通過 `kdb docs check --strict`。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(ast,kdb): add read-only doctor health probes, unbuilt banner, and sync warnings

- Distinguish [INDEX NOT BUILT] from [STALE SNAPSHOT] in ast find/traverse and add status/STORAGE_CORRUPT hints
- Register pure read-only ast.health_check and knowledge-db.health_check probes for core doctor
- Surface explicit AST catch-up sync warnings in kdb docs check and unwatched doc space hints in kdb status
```
