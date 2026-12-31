# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-30  
> **上游討論**：[../R01_code-audit.md](../R01_code-audit.md)、[../R02_test-audit.md](../R02_test-audit.md)、[../batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `ast` 全部 6 項生產 P0、P1、`D2` 與 `S6` 拆檔 | 修 `grammar_registry.py` `id(ts_language)` ABA 污染與無上限快取、`l0_service.py` 無鎖 `_region_cache` 並發逐出、`store.py` `is_pure_non_code_delta` 1,000 SQLite 綁參超限（改 `SQLITE_IN_CHUNK_SIZE // 2`）、`grep_service.py` 多空間同名相對路徑覆蓋、`custom_parsers.py` `b"\n"` vs `splitlines()` 錯位、`treesitter_driver`/`sync_engine`/`hashing` P1 與 `D2` 清理；拆檔 `store.py`（消 19 假方法）與 `engine.py`（守 No-Split Gate 保留 `sdk.py`/`linker.py`）。 | R01 §2.5 | P0 |
| **FR-02** | `ast/tests/` 4 項 P0 修復與 1:1 拆分 | 修 4 處 `if isinstance` 漏 `assertIsInstance` 假綠、外部 donor 未實跑 `L0Service`、活躍 WAL 連線直呼 `sqlite3.connect`；將 2,782L `test_l1_store_and_linker.py` 1:1 拆為 `test_l1_linker.py` + `test_l1_store_and_sync.py`（錯置測試歸位）並補 `T-06`。 | R02 §2.3 | P0 |
| **FR-03** | `knowledge-db` 全部 6 項生產 P0、P1、310L 死路徑與 `S6` 拆檔 | 修 `coordinator.py` 吞 `list_files`/`read_bytes` 錯致清庫與永久陳舊、`module_entry.py` `ast_sync_ok=False` 仍落 watermark 與聯集空間盲取 `scan_batches[0]`、`checker.py` D4 單檔同名型別覆寫（FP）與重複目錄未以 `n.id` 去重（FN）；刪 ~310L Schema v4 遺留死路徑（保留活體 `list_indexed_files`）；拆檔 `checker.py` 與 `module_entry.py` 並修 P1/`D2`。 | R01 §2.5 | P0 |
| **FR-04** | `knowledge-db/tests/` P0 修復與 1:1 淨化 | 修 `_ProbeMod.on_init` 漏 `on_close()` 釋放 SQLite handle；mock `time.time_ns` 消 racy-clean 抖動；拆 `test_governance_and_e2e.py` 為 `test_governance_unit.py` + `test_kdb_e2e.py`、更名 `test_lexicon.py`；清 10 處 `sys.modules` 污染、3 處無條件匯入選配 `aw` 與 6 條 v1 墓碑（保留 v4 migration 與 `frontmatter_kind="other"`）；補齊 `T-06`。 | R02 §2.3 | P0 |
| **NFR-01** | 零行為退化與全倉檢核通過 | `dev check --all --strict` 10/10 `[PASS]`、`dev test ast -j 2` 與 `dev test knowledge-db -j 2` 100% 通過、`kdb docs check` 0 errors/0 warns、`doctor` `[OK]`、`ast@build` & `knowledge-db@build` 熱部署通過。 | R01 §2.5 | P0 |

- **既有踩坑與限制備忘**：`ast` `sdk.py` 與 `linker.py` 遵守 No-Split Gate 不拆檔；`knowledge-db` 保留活體 `KdbRepository.list_indexed_files()`；刪除 6 條 v1 墓碑若與 `dev-mod-guardrails` 靜態檔描述有關，僅修改一線源碼/資產，不手改 `.agents/skills/` 編譯產物。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：`ast` `store.py` 抽出連結器 SQL 規劃器與 DDL/Codec 模組、`engine.py` 抽出查詢/圖遍歷/清理模組；`knowledge-db` `checker.py` 拆為 D1–D4 規則 / AST 轉接 / 探針快取、`module_entry.py` 抽出 `gate_sync_docs` 與 `bg_sync` 編排。
- **測試策略歸類**：Bug 修正 ＋ 重構淨化 → 拆解並補強 `yscb/source/ast/tests/`（7→8 檔）與 `yscb/source/knowledge-db/tests/`（3→4 檔）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/ast/ast_engine/**` & `yscb/source/ast/tests/**` | New / Modify / Delete | 修復 `ast` 6 P0 + P1 + `D2`、`store`/`engine` `S6` 拆檔與測試 1:1 淨化 |
| `yscb/source/knowledge-db/{module_entry.py,sdk.py,knowledge_db/**,tests/**}` | New / Modify / Delete | 修復 `kdb` 6 P0 + P1 + 310L 死路徑、`checker`/`module_entry` `S6` 拆檔與測試 1:1 淨化 |
| `docs/ast/*.md` & `docs/knowledge-db/*.md` | Modify | 同步拆檔 `source_paths` 與移除之舊欄位／v4 殘留說明 |

- **ADR-01**：D4 同名型別改以 `dict[str, list[SymbolNode]]` 彙集全部候選成員（消除覆寫誤報），目錄掃描以 `n.id` 去重（消除重複目錄漏檢）。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：保留 `yscb.ast.sdk` 與 `yscb.knowledge_db.sdk` 既有公開跨模組契約（僅依 Mode A 移除雙檢 0-ref `MeansOutput.query`、`LexiconEntry.contributors`、`GrammarRegistry.from_contributes`/`query_cache_size` 及內部死參數）。

```python
# ast_engine.store: chunk size halved when query binds (*chunk, *chunk)
SQLITE_IN_CHUNK_SIZE: Final[int] = 500  # dual-bind uses SQLITE_IN_CHUNK_SIZE // 2
```

- **錯誤與例外契約**：`knowledge-db` `list_files`/`read_bytes` 失敗時中止該空間刪除提交與 watermark 推進；`ast_sync_ok=False` 必阻擋寫入 `WM_LAST_DOCS_CHECK_SIG`。
- **Bottom-Up 實作順序**：(1) `sub04-ast` 與 `sub04-kdb` 並行實作各自模組與測試 → (2) 雙模組 `@build` 熱部署 → (3) `sub04-verifier` 交叉驗證全倉 `dev check`/`dev test`/`kdb docs check`/`doctor`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：`knowledge-db` 高度依賴 `ast` 符號查詢與 catch-up sync；熱部署 `ast@build` 後必重跑 `dev test knowledge-db -j 2` 與全倉 `kdb docs check` 驗證跨模組零退化。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/ast/*.md`、`docs/knowledge-db/{governance,reference,architecture}.md` | Modify | 同步拆檔 `source_paths`、移除 v4 SQL 敘述與 `MeansOutput`/`LexiconEntry` 清理欄位 |
| **微觀 (Docstrings)** | 新增與異動之 `ast`/`kdb` 源碼 | Modify | 補齊 Docstring（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：完成 `ast` 生產碼 6 P0 + P1 + `D2` + `S6` 拆檔、`ast/tests/` 1:1 淨化與 `docs/ast/` 同步
- [x] **TASK-02**：完成 `knowledge-db` 生產碼 6 P0 + P1 + 310L 死路徑 + `S6` 拆檔、`knowledge-db/tests/` 1:1 淨化與 `docs/knowledge-db/` 同步
- [x] **TASK-DOC**：熱部署 `ast@build` 與 `knowledge-db@build`，全量通過 `dev check --all --strict`、`dev test ast -j 2`、`dev test knowledge-db -j 2`、`kdb docs check`、`doctor`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `dev check --strict` 之 `ISOLATION/FORBIDDEN_THREADING_LOCK` 禁止業務模組使用 `threading.Lock`，故 `ast` `_region_cache`/`_GLOBAL_QUERY_CACHE`/`_SPAN_CACHE` 改以 CPython C-atomic `dict` + `collections.deque` 無鎖有界 FIFO 消除迭代競爭並通過併發淘汰壓測 | 已通過 `dev check --strict` 與併發壓測 |
| TASK-02 | Minor | `knowledge-db` 拆分後實測 `checker.py` 731L、`module_entry.py` 611L（原 1,938L / 1,330L），全部 v4 死碼已移除且職責正交清晰 | 已通過 `dev check` / `dev test` / `kdb docs check --strict` |
