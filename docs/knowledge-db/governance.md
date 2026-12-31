---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/knowledge-db/knowledge_db/governance/frontmatter.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/gfm.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/checker.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/ast_adapter.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/probe_cache.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/hooks.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/gate.py"
  - "yscb/source/knowledge-db/knowledge_db/store/models.py"
  - "yscb/source/knowledge-db/knowledge_db/store/schema.py"
  - "yscb/source/knowledge-db/knowledge_db/store/repository.py"
  - "yscb/source/knowledge-db/knowledge_db/sync/spaces.py"
  - "yscb/source/knowledge-db/knowledge_db/sync/coordinator.py"
  - "yscb/source/knowledge-db/knowledge_db/sync/bg_sync.py"
  - "yscb/source/knowledge-db/knowledge_db/lexicon/store.py"
  - "yscb/source/knowledge-db/knowledge_db/lexicon/engine.py"
  - "yscb/source/knowledge-db/knowledge_db/lexicon/mutations.py"
  - "yscb/source/knowledge-db/knowledge_db/entry_dtos.py"
  - "yscb/source/knowledge-db/module_entry.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "../ast/README.md"
last_updated: "2026-12-31"
---

# 文檔靜態治理、探針快取、SQLite 同步與詞典引擎設計

本設計文檔以維護者視角剖析 `knowledge-db 2.0` 的內部子系統實作、跨模組 AST 批次預熱、探針快取與下游 `checkers` 隔離、SQLite WAL 三表同步、雙源詞典索引及 `kdb.sync-docs` 門禁狀態機（對外行為契約與查表見 [spec.md](./spec.md) 與 [reference.md](./reference.md)）。

## 1. Frontmatter 子集剖析與雙表分流 (`frontmatter.py`)

`classify_markdown_document` 不作任何目錄結構假設，純依內容完成分流與 `D1` 預診斷：

1. **正規化與雜湊**：剝離 UTF-8 BOM（`\ufeff`）並將 `\r\n` / `\r` 統一為 `\n`，以 8-byte `blake2b` 產出 `content_hash`。
2. **YAML 子集解析（`_parse_leading_frontmatter`）**：僅當第 1 行為 `---` 且存在結束 `---` 時解析；支援單行純量、引號內保留 `#` 與跳脫反斜線／雙單引號（`''`）之行內註解剝離、具引號逗號保護之行內 JSON／單引號陣列（拒絕非字串或未閉合清單）與縮排 `- item` 區塊陣列；孤立清單項記錄於 `parse_errors`。
3. **簽章鍵分流**：檢查鍵集合是否與 `MANAGED_SIGNATURE_KEYS = {"doc_type", "source_paths", "related_docs"}` 有交集：
   - **無交集** $\to$ `UnmanagedDocRow`（標記 `frontmatter_kind = "other" | "none"`，取 `fm_end_line` 後首個 `#` 標題）。
   - **有交集** $\to$ `ManagedDocRow`（驗證開放標籤非空 `doc_type`、合法 `status`、陣列型別、`YYYY-MM-DD` 日期，並過濾僅保留行號大於 `fm_end_line` 之 `EdgeKind.REFERENCES` 邊存入 `doc_refs_json`）。

## 2. `D1`–`D4` AST 驗證管線與多階段預熱 (`checker.py`、`ast_adapter.py` & `gfm.py`)

`run_docs_check` 先以 `_parse_doc_meta` 單趟解析每篇非 `deprecated`/`archived` 託管文檔的 `source_paths`、`related_docs`、反引號 `Type.Member` / `Type::Member` 與連結邊，再交由 `ast_adapter.py` 依規模選擇最省 RPC 的預熱路徑：

```mermaid
flowchart TD
    A["載入 managed_docs 與單趟 _parse_doc_meta"] --> B["收集 #Symbol 顯式錨點檔與反引號引用型別集合"]
    B --> C{"候選非靜態資產碼檔 > 16?"}
    C -->|是| D["Phase-1: 256 檔批次 AST_QUERY_NODES_REF\n(kinds=型別, names=引用型別名下推)"]
    D --> E["AST_RESOLVE_REF 256 筆批次直解直接成員"]
    E --> F["僅未直解或錨點檔載入全檔符號"]
    C -->|否| G["256 檔批次 AST_QUERY_NODES_REF 載入相關檔符號"]
    F --> H["64 種子批次 AST_TRAVERSE_EDGES_REF\n(INHERITS/IMPLEMENTS/MERGES_WITH, depth<=8)"]
    G --> H
    H --> I["補查祖先型別所在檔案符號快取"]
    I --> J["逐篇執行 D1-D4 診斷並每 32 篇回報 ProgressEvent"]
```

- **GFM Slug 規則（`gfm.py`）**：`extract_markdown_heading_slugs` 略過 Frontmatter 與 ```` ``` ```` / `~~~` 圍欄代碼塊；`compute_gfm_slug` 剝離行內連結與反引號後轉小寫，保留 `-`、`_` 及 Unicode `L`/`N` 類別字元，空白轉 `-`，重複標題依序追加 `-1`、`-2`；比對時同時接受 `unquote(anchor).lower()` 與原始 `anchor.lower()`。
- **路徑邊界與 `D4` 雙重精確性（`checker.py` & `ast_adapter.py`）**：`_is_host_absolute` 僅檢查實際連結目標（`target_expr` 與 `](dest)`，不誤判連結顯示文字中之 `file:///`），並攔截 `/`、Windows UNC（`\\server\share`）、`file://` 與磁碟相對路徑（`C:foo.py`）。單檔顯式 `source_paths` 完整保留同名多型別集合（避免覆寫誤報），目錄掃描以 `SymbolNode.id` 去重（避免重複／重疊目錄造成唯一型別漏檢）；支援 C/C++/Rust `::` 成員語法，且 64 種子批次走訪遇 `truncated` 或空邊異常時退化為單種子 `_traverse_single_type_ancestors` 確保繼承成員零漏判。

## 3. 探針快取與下游 `checkers` 嚴格隔離 (`probe_cache.py`、`hooks.py` & `module_entry.py`)

1. **受界執行個體快取（`DocsCheckCacheEntry`）**：`KnowledgeDbModule._docs_check_cache`（上限 4 筆 FIFO，鍵為 `(clean_prefixes, strict, max_rendered_issues)`）透過 `probe_cache.py` 之 `_ProbeTaskContext` 與 `_ProbeVfs` 記錄整趟 `D1`–`D4` 觸碰之所有 URI 狀態（`stat_probes`、`dir_probes`、`read_md_probes`）與 2 秒 racy-clean 視窗（`_RACY_CLEAN_WINDOW_NS = 2_000_000_000`）內檔案之 16-byte `blake2b` 內容雜湊。
2. **嚴格重驗（`revalidate_docs_check_cache_entry`）**：僅當 `ast_sync_ok` 為真、`ast_relink_mode == "noop"`、`ast_generation` / `kdb_db_gen` / `ast_total_symbols` / `ast_total_edges` / `space_ids` / `space_merkles` 全部一致，且所有 `stat_probes`、`dir_probes`、`read_md_probes`（含 racy-clean 雜湊複檢）全數吻合時才命中快取並補發頭尾 `ProgressEvent`。
3. **下游 `checkers` 隔離合併（`hooks.py` `run_enabled_checkers_and_merge`）**：
   - `docs_check` 刻意以 `stamp_watermark=False` 取得純 `D1`–`D4` 報告（命中快取或重算），再於快取邊界**之外**派發 `run_enabled_checkers_and_merge`（傳入 `KdbRepository.list_docs` 全倉結果與 `docs_root`）；僅於全倉零錯誤且 `ast_sync_ok=True` 時烙印 `WM_LAST_DOCS_CHECK_SIG`。
   - `gate_sync_docs`（`gate.py` `execute_gate_sync_docs`）亦於 `run_docs_check(stamp_watermark=False)` 後共用同一合併函式，確保兩入口行為、Fail-Closed `checker_error:<id>` 錯誤合成、`--strict` 升級、`ast_sync_ok=False` 拒寫水位與全倉水位烙印／歸零邏輯 100% 一致。

## 4. SQLite WAL 三表倉儲與增量同步 (`store/` & `sync/`)

1. **Schema v4（`schema.py` & `repository.py`）**：建立於 Core 2.0 `ModuleDatabase`（SQLite WAL），僅保留 `file_spaces`（`WITHOUT ROWID` + `idx_file_spaces_space`）、`managed_docs`（+ `idx_managed_docs_status`）與 `unmanaged_docs` 三表；Migration v4 顯式清除歷史 `postings`、`symbol_vectors`、`symbols` 表。
2. **雙水位指紋分離**：
   - `WM_CONFIG_HASH`（`compute_config_hash`）：僅對 `effective_spaces` 計算 8-byte `blake2b`，異動時觸發 `full_rebuild` 全量重解析。
   - `WM_LAST_DOCS_CHECK_SIG`（`compute_docs_check_policy_hash` + 非純 `plans` 空間 `(space_gen, merkle_root)`）：涵蓋 `spaces`、`docs_root`、`doc_types` 與啟用中 `checkers`；僅於全倉檢核零錯誤且 `ast_sync_ok=True` 時烙印，`scan_non_plan_space_sig` 對多擁有者聯集空間（如 `/docs`）一致對齊 `ctx.spaces.status` 聯集快照供 `gate_sync_docs` 重驗快通比對。
3. **增量同步與背景接棒（`spaces.py`、`coordinator.py` & `bg_sync.py`）**：
   - `resolve_effective_spaces` 將宣告空間經 `normalize_space_key` 正規化後與存活空間做交集（支援完整鍵與 `/name` 聯集鍵）。
   - `sync_docs_workspace` 在 `sync_ast=True` 時先呼叫 `AST_CATCH_UP_SYNC_REF`，僅對 `sp.space_id` 精確命中 `scanned_spaces` 者略過重複掃描；多空間掃描、狀態查詢與檔案列舉均經 `SpaceClient.{scan_many,status_many,list_files_many}`（`include_hashes=False`，並於 `_collect_covered_space_files`、`hooks.py` 與 `status` 同採批次查詢及逐項容錯降級）並以 `SpaceClient.resolve_uris` 批次解析 Markdown URI；`list_files`/`list_files_many` 遇 `YscbError` 立即中止同步以防誤判清庫，`read_bytes` 失敗時拒絕推進對應空間之 `space_gen` 與 `WM_CONFIG_HASH`；內容未變但空間歸屬改變者僅寫 `space_only_updates`，內容異動檔再以 128 檔批次呼叫 `AST_PARSE_FILES_REF(include_parts=False)` 擷取 `EdgeKind.REFERENCES` 並經 `KdbRepository.apply_doc_delta` 原子入庫。
   - `KdbRepository.clean_space` 僅刪該空間 `file_spaces` 列，再以 `NOT EXISTS` 回收孤立文檔列並歸零檢核水位。
   - `bg_sync`（`DAEMON_ONLY`、無鎖）委派 `bg_sync.py` 訂閱 `AST_INDEX_UPDATED_EVENT` 並以 `fold_ast_events` 過濾非 `.md` 與非納管空間事件後，派發持 `kdb:db` 鎖的 `bg_sync_exec` 執行 `sync_docs_workspace(scan_spaces=False, sync_ast=False)`。

## 5. 雙源詞典索引與 `kdb.sync-docs` 門禁 (`lexicon/`、`gate.py` & `entry_dtos.py`)

- **雙源合併與快取（`lexicon/`）**：`build_lexicon_index` 以唯讀 `Contributes` 基底（`contributes`）為底，透過主詞鍵或同義詞鍵對齊 Git 版控 `storage://knowledge-db/lexicon.json`（合併為 `merged`，非空專案定義覆寫基底，其餘陣列聯集去重；純專案詞條為 `project`）。`LexiconIndex` 建置主詞、雙向同義詞與單向別名三組查表；`lexicon/mutations.py` 之 `load_merged_lexicon_cached` 結合 `VfsStat.exists`、`mtime_ns`/`size_bytes`、2 秒 racy-clean 內容雜湊與 `contrib_sig` 快取索引並於寫入後即時更新。
- **選配 `agents-workflow` 隔離（`entry_dtos.py`）**：以 `try / except ImportError` 封裝 `AwLedgerStepSnapshot` / `AwStepOutputSpec` / `AwPlanGateRequest` / `AwPlanGateResult` / `AwPlanGateIssue` 降級 DTO，使未裝 `agents-workflow` 時整個模組仍可無依賴載入。
- **門禁流程與受波及推導（`gate.py`）**：

```mermaid
flowchart TD
    S["進入 knowledge-db.gate_sync_docs"] --> P{"prior_state == passed?"}
    P -->|是| Q{"last_docs_check_gen > 0 且\n即時策略+非純 plans 簽章一致?"}
    Q -->|一致| FP["快通回傳 PASS"]
    Q -->|不一致| SYNC["sync_docs_workspace(scan_spaces=True, sync_ast=True)"]
    P -->|否| SYNC2["sync_docs_workspace\n(pending 免 sync_ast; active 觸發 sync_ast)"]
    SYNC2 --> PEND{"prior_state == pending?"}
    PEND -->|是| CAND["掃描 plan_dir 規格檔路徑對齊 source_paths\n(0 篇時關鍵詞推薦至多 6 篇非 plans 未託管檔)"]
    CAND --> NS["回傳 NOT_STARTED (DOCS_SYNC_CHECKPOINT)"]
    PEND -->|否| CHK["run_docs_check + run_enabled_checkers_and_merge"]
    SYNC --> CHK
    CHK --> ERR{"error_count > 0?"}
    ERR -->|是| FAIL["歸零水位並依 max_rendered_issues 摺疊回傳 FAIL"]
    ERR -->|否| PASS["ast_sync_ok=True 時烙印水位與簽章回傳 PASS\n(warn_count > 0 或 ast_sync_warning 時透傳摘要與 WARN 明細)"]
```
