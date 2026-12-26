---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/knowledge-db/knowledge_db/governance/frontmatter.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/gfm.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/checker.py"
  - "yscb/source/knowledge-db/knowledge_db/store/schema.py"
  - "yscb/source/knowledge-db/knowledge_db/store/repository.py"
  - "yscb/source/knowledge-db/knowledge_db/sync/spaces.py"
  - "yscb/source/knowledge-db/knowledge_db/sync/coordinator.py"
  - "yscb/source/knowledge-db/knowledge_db/lexicon/store.py"
  - "yscb/source/knowledge-db/knowledge_db/lexicon/engine.py"
  - "yscb/source/knowledge-db/module_entry.py"
related_docs:
  - "./README.md"
  - "./DESIGN_NOTES.md"
  - "../ast/README.md"
last_updated: "2026-12-26"
---

# 文檔靜態治理、詞典引擎與同步門禁機制

本專題詳述 `knowledge-db 2.0` 的五大中觀子系統：Header 驅動雙表分流、`D1`–`D4` 靜態一致性檢核與 AST 符號驗證、SQLite WAL 三表增量同步、雙源雙向領域詞典，以及 `kdb.sync-docs` 兩段式工作流門禁。

## 1. 零目錄假設之雙表分流 (`frontmatter.py`)

`knowledge-db` 不對倉庫目錄結構作任何假設，所有納管空間內的 `.md` / `.markdown` 皆由 `classify_markdown_document` 經以下步驟分流：

1. **BOM 與換行正規化**：先剝離 UTF-8 BOM（`\ufeff`）並將 `\r\n` / `\r` 統一為 `\n`，再以 8-byte `blake2b` 計算 `content_hash`。
2. **首行 Frontmatter 剖析**：僅當第 1 行為 `---` 且存在成對結束 `---` 時解析 YAML 子集（支援單行純量、引號去註解、行內 JSON/逗號陣列與縮排 `- item` 區塊陣列）。
3. **託管簽章鍵判定**：檢查解析鍵集合是否與 `MANAGED_SIGNATURE_KEYS = {"doc_type", "source_paths", "related_docs"}` 有交集：
   - **無交集（或無 Frontmatter）** $\to$ 歸入 `unmanaged_docs`：標記 `frontmatter_kind` 為 `"other"`（如僅含 `name`/`description` 的 `SKILL.md`）或 `"none"`，並擷取 Frontmatter 之後首個 `#` 標題作為 `title`，不觸發任何檢核報錯。
   - **有交集** $\to$ 歸入 `managed_docs`：記錄 `doc_type`、`status`、`source_paths`、`related_docs`、`last_updated`、`header_issues_json`，並將 AST 解析所得 `EdgeKind.REFERENCES` 邊中位於 Frontmatter 結束行之後的正文引用存入 `doc_refs_json`。
4. **`docs list` 目錄自動摺疊**：`DocsListOutput.render_text()` 在未指定 `path_prefixes` 且未附 `--full` 時，若 `managed` 或 `unmanaged` 任一表超過 30 篇（`_DOCS_LIST_FOLD_THRESHOLD = 30`），自動按父目錄彙總計數，但一律先置頂列出所有 `has_header_error=True` 的託管文檔以防遺漏。

## 2. `D1`–`D4` 靜態檢核規則、開放標籤與下游 `checkers` 擴充 (`checker.py`, `gfm.py` & `module_entry.py`)

| 規則分類 (`DocCheckCategory`) | 檢核對象與失敗條件 | 預設嚴重度 | `--strict` 行為 | `deprecated`/`archived` |
| :--- | :--- | :--- | :--- | :--- |
| `D1_HEADER_SCHEMA` | 缺少必填 `doc_type` 或 `status`；`status` 非 `draft\|active\|deprecated\|archived`；`source_paths`/`related_docs` 非字串陣列；`last_updated` 非 `YYYY-MM-DD`；Frontmatter 孤立陣列語法錯誤（開放標籤：`doc_type` 僅需為非空字串） | `ERROR` | `ERROR` | **仍執行檢核** |
| `D2_SOURCE_PATH_MISSING` | `source_paths` 含主機絕對路徑（`/`、`C:\`、`file:///`）或目標檔案／目錄於 VFS 不存在 | `ERROR` | `ERROR` | 豁免 |
| `D3_BROKEN_LINK_OR_ANCHOR` | `related_docs` 或正文 `[text](target)` / `![alt](target)` 使用主機絕對路徑／`file:///`、相對路徑越出工作區邊界、目標不存在，或 `.md#anchor` 對應 GFM Slug 不存在 | `ERROR` | `ERROR` | 豁免 |
| `D4_BROKEN_SYMBOL_ANCHOR` | `source_paths` 或正文相對連結指向非 Markdown 檔案且附非行號錨點（`#Symbol` 而非 `#L10-L20`），但該檔案 AST 符號中查無此名稱或 FQN 後綴 | `ERROR` | `ERROR` | 豁免 |
| `D4_STALE_MEMBER_REF` | 正文行內反引號 `` `Type.Member` `` 中 `Type` 命中本檔 `source_paths` 綁定型別，且於該型別與 8 層繼承／實作／合併祖先鏈皆查無 `Member` | `WARN` | **升級為 `ERROR`** | 豁免 |
| `CUSTOM_RULE` | 下游模組透過 `contributes.knowledge-db.checkers` 註冊之 `@task`（`DocCheckHookRequest -> DocCheckHookResult`，附 `rule_id`）；啟用中 checker 缺 `task` 或執行失敗時 Fail-Closed 回報 `checker_error:<id>` | 依規則定義（通常 `WARN`） | `WARN` 升級 `ERROR` | 依下游規則 |

- **開放標籤 `doc_types` 與 `checkers` 雙入口共用派發**：`contributes.knowledge-db.doc_types` 預設為 `[]`，未註冊之非空 `doc_type` 靜默當作標籤載入且不納入 `WM_CONFIG_HASH` SQLite 重建指紋；`docs_check`（於 `D1`–`D4` 快取之後）與 `gate_sync_docs` 共用 `_run_enabled_checkers_and_merge`，一律傳入全倉未過濾 `list_docs(scope="all")`、`path_prefixes`、`registered_doc_types` 與 `docs_root`，並將活躍 `checkers` 與 `doc_types` 併入 `WM_LAST_DOCS_CHECK_SIG` 防快通陳舊。
- **GFM Slug 規則（`gfm.py`）**：`extract_markdown_heading_slugs` 會略過開頭 Frontmatter 與 ```` ``` ```` / `~~~` 圍欄代碼塊；`compute_gfm_slug` 剝離行內連結語法與反引號後轉小寫，保留 `-`、`_` 與 Unicode `L`/`N` 類別字元（含中文）、將空白轉 `-`，重複標題依序追加 `-1`、`-2`。比對錨點時同時接受 `unquote(anchor).lower()` 與原始 `anchor.lower()`。
- **零誤報過濾規則**：
  - 反引號表達式含 `/` 或 `\`，或末段副檔名屬於 `_FILENAME_EXTS`（如 `.py`、`.cs`、`.md`、`.json`、`.onnx` 等）時視為檔名路徑，不作 `Type.Member` 解析。
  - `#L10` / `#L10-L25` 符合 `_LINE_ANCHOR_RE` 之行號錨點豁免符號查核。
  - 行內程式碼反引號內的正則或表達式不會由 AST 產出 `[...](...)` 連結邊，因此不會觸發 `D3` 誤報。

## 3. 跨模組 AST 符號驗證管線 (`checker.py`)

`run_docs_check` 在 `docs check` 前置同步 AST 後，透過批次 RPC 跨模組驗證 `D4` 符號錨點與型別成員，避免逐檔逐成員往返開銷：

```mermaid
flowchart TD
    A["載入目標 managed_docs 與預擷取 doc_refs_json"] --> B["過濾 deprecated/archived 與解析 source_paths/related_docs/backtick/link"]
    B --> C["收集顯式 #Symbol 錨點檔案與 source_paths 綁定檔案"]
    C --> D["256 檔批次呼叫 AST_QUERY_NODES_REF (含 names 下推) 預熱檔案符號快取"]
    D --> E["計算各檔 D4 綁定自有型別 (單檔全型別 + 目錄唯一同名型別)"]
    E --> F["64 種子批次呼叫 AST_TRAVERSE_EDGES_REF (INHERITS/IMPLEMENTS/MERGES_WITH, depth<=8)"]
    F --> G["補查祖先型別所在檔案之符號快取"]
    G --> H["逐篇執行 D1-D4 診斷並回報 ProgressEvent (每 32 篇)"]
    H --> I{"全倉檢核且 error_count == 0?"}
    I -->|是| J["烙印 last_docs_check_gen 與非純 plans 空間簽章"]
    I -->|否| K["歸零 last_docs_check_gen 並依 max_rendered_issues 摺疊輸出"]
```

- **目錄型別唯一性限定**：若 `source_paths` 綁定單一檔案，該檔所有型別節點（`class`/`struct`/`interface`/`enum`/`type_alias`/`trait`/`protocol`）均納入作用域；若綁定目錄，僅該目錄下**名稱唯一出現 1 次**的型別納入，同名重複型別與外部型別一律不觸發 `D4_STALE_MEMBER_REF`。
- **祖先走訪降級保護**：64 種子批次走訪若觸發 `truncated` 或空邊異常，會自動退化為單種子 `_traverse_single_type_ancestors` 確保繼承成員零漏判。

## 4. SQLite WAL 三表倉儲與增量同步 (`store/` & `sync/`)

### 4.1 Schema v4 與水位鍵契約 (`storage.local://knowledge-db/index.db`)

`KdbRepository` 建立於 Core 2.0 `ModuleDatabase`（SQLite WAL）之上，Schema v4 僅維護 3 張業務表與受管 `_yscb_watermarks` 水位表（Migration v4 顯式清除舊版 `postings`、`symbol_vectors`、`symbols`）：

| 資料表 / 水位鍵 | 鍵與主要欄位 | 職責與不變量 |
| :--- | :--- | :--- |
| `file_spaces` (`WITHOUT ROWID`) | `PK (file_path, space_id)` + `idx_file_spaces_space(space_id, file_path)` | M:N 追蹤單一 Markdown 跨多納管空間成員關係；支援多空間引用計數安全清理 |
| `managed_docs` | `PK file_path`、`doc_type`、`status`、`source_paths_json`、`related_docs_json`、`last_updated`、`header_issues_json`、`doc_refs_json`、`content_hash` | 存放所有含託管簽章鍵之文檔解析快照與正文引用邊 |
| `unmanaged_docs` | `PK file_path`、`title`、`frontmatter_kind`、`content_hash` | 存放無託管簽章鍵文檔清冊，供 `docs list` 與無託管推薦候選查詢 |
| `acked_ast_gen` / `kdb_config_hash` | 整數世代 / 8-byte `blake2b` | 記錄已對齊之 AST 世代與 `effective_spaces` 組態指紋；指紋異動自動觸發全量重建 |
| `space_gen:<space_id>` | 每空間整數世代 | 追蹤各納管空間最近一次同步之 `SpaceClient` 世代，世代一致直接跳過掃描 |
| `managed_docs` / `unmanaged_docs` | 篇數統計字串 | 隨每次 `apply_doc_delta` 原子寫入之摘要計數 |
| `last_docs_check_gen` / `last_docs_check_sig` | 整數世代 / 非純 `plans` 空間簽章 | 全倉 `docs check` 零錯誤時烙印，供 `status` 觀測與 `gate_sync_docs` 重驗快通 |

### 4.2 空間解析、增量同步與背景事件管線

1. **零預設空間交集解析 (`spaces.py`)**：`resolve_effective_spaces` 將 `contributes.knowledge-db.spaces` 經 `normalize_space_key` 正規化（如 `docs` $\to$ `/docs`）後，與 `ctx.spaces.list_spaces()` 存活空間做交集（支援完整空間鍵或 `/name` 聯集鍵），未註冊空間靜默略過。
2. **內容雜湊跳過、精確掃描去重與批次 L0 解析 (`coordinator.py`)**：若本輪已觸發前置 `ast.sync`，僅對 `sp.space_id` 精確命中 `SyncOutput.scanned_spaces` 之空間略過重複 `ctx.spaces.scan`（不跨 union/owned 推斷，避免不同 `target_key` 世代漏掃）；僅對 `space_gen` 變動或 `full_rebuild` 的空間列舉 `.md` / `.markdown`，先比對正規化文本之 8-byte `blake2b` `content_hash`：內容未變但所屬空間集合改變時僅更新 `file_spaces`；內容異動檔才以 128 檔為一批（`_PARSE_BATCH_SIZE = 128`）呼叫 `AST_PARSE_FILES_REF(include_parts=False)` 擷取 `EdgeKind.REFERENCES` 邊並透過 `doc_classifier` 分流寫入。
3. **多空間引用計數清除 (`clean_space`)**：清除單一空間時僅刪除該 `space_id` 對應的 `file_spaces` 列，再以 `NOT EXISTS (SELECT 1 FROM file_spaces ...)` 回收已無任何空間引用的 `managed_docs` / `unmanaged_docs` 列，並歸零 `space_gen:<space_id>`、`acked_ast_gen`、`last_docs_check_gen` 與 `last_docs_check_sig`。
4. **背景兩段事件同步 (`module_entry.py`)**：`bg_sync`（`DAEMON_ONLY`、零鎖）訂閱 `AST_INDEX_UPDATED_EVENT` 並透過 `_fold_ast_events` 僅保留 `.md`/`.markdown` 異動與空間清除事件；確認命中已追蹤空間且具實質異動後，再派發持 `kdb:db` 鎖的 `bg_sync_exec` 執行 `sync_docs_workspace(scan_spaces=False, sync_ast=False)`。

## 5. 雙源雙向領域詞典引擎 (`lexicon/`)

- **雙層合併 (`build_lexicon_index`)**：以只讀 `Contributes 2.0` 基底（`source="contributes"`）為底層，疊加 Git 版控 `storage://knowledge-db/lexicon.json`（`schema_version: 1`，鍵名依正規化小寫字典序寫盤）。專案條目可透過主詞鍵或同義詞鍵對齊既有基底詞條並合併為 `source="merged"`（專案 `definition` 非空時覆寫基底定義，`synonyms` / `aliases` / `related` 聯集去重）；僅存在專案層者標記為 `source="project"`。
- **三層檢索 (`LexiconIndex.lookup_means`)**：
  1. **精確鍵與雙向同義詞**：主詞鍵、`synonyms` 反向索引與 `aliases` 反向索引均視為 `exact_matches`（`synonyms` 具雙向對稱性，`aliases` 單向指向主詞條）。
  2. **子字串關聯回退**：當 `exact=False` 時，對未進入精確命中的詞條掃描 `(term, *synonyms, *aliases, *related)` 是否包含查詢子字串，結果歸入 `related_matches`。
  3. **多詞批次與零退出碼**：`means` 支援單次傳入多個術語，去重彙整精確與關聯命中，未命中詞彙收入 `unmatched_terms` 並維持退出碼 `0`（僅 0 參數時回報 `CODEC_VALIDATION_FAILED`）。
- **寫入守衛與快取失效**：`validate_lexicon_term_allowed` 拒絕空白字串與符合 `^(?:DN|DR)-\d+$` 的編號紀錄；`lexicon remove` 僅允許刪除專案層詞條並拒絕移除純 `Contributes` 基底詞條；記憶體 `LexiconIndex` 快取以 `(lexicon.json mtime_ns+size, contributes_sig)` 鍵值自動失效，編修後立即生效。

## 6. `kdb.sync-docs` 兩段式工作流門禁 (`module_entry.py`)

`contributes/agents-workflow.json` 將步驟 `kdb.sync-docs`（`standalone: true`，門禁 `knowledge-db.gate_sync_docs`）掛載於 `code.p06` 之後、`code.p07` 之前（涵蓋 `code.full` 與 `code.iterate`）：

```mermaid
flowchart TD
    S["進入 knowledge-db.gate_sync_docs"] --> P{"prior_state == passed?"}
    P -->|是| Q{"last_docs_check_gen > 0 且\n非純 plans 空間簽章一致?"}
    Q -->|一致| FP["快通回傳 PASS (免重跑同步與檢核)"]
    Q -->|不一致| SYNC["執行 sync_docs_workspace (scan_spaces=True, sync_ast=True)"]
    P -->|否| SYNC2["執行 sync_docs_workspace\n(pending 不觸發 sync_ast; active 觸發 sync_ast)"]
    SYNC2 --> PEND{"prior_state == pending?"}
    PEND -->|是| CAND["掃描 plan_dir 規格檔路徑\n比對 managed_docs.source_paths\n(0 篇時以關鍵詞推薦非 plans 未託管文檔)"]
    CAND --> NS["回傳 NOT_STARTED (DOCS_SYNC_CHECKPOINT)\n要求實讀同步正文與補錄詞典"]
    PEND -->|否| CHK["執行全倉 run_docs_check(strict=False)"]
    SYNC --> CHK
    CHK --> ERR{"error_count > 0?"}
    ERR -->|是| FAIL["歸零 last_docs_check_gen\n依 max_rendered_issues 摺疊並回傳 FAIL"]
    ERR -->|否| PASS["烙印 last_docs_check_gen 與\n非純 plans 空間簽章後回傳 PASS"]
```

- **受波及文檔推導範圍**：掃描 `req.plan_dir` 下 `P01-05_auto.md`、`P04_implementation_plan.md`、`P02_architecture_plan.md`、`P05_task_plan.md`、`P06_test_plan.md`、`revision_log.md` 及其他符合 `P\d{2}-\d{2}_auto.md` 之規格檔內提及的專案相對路徑，與所有非 `deprecated`/`archived` 託管文檔的 `source_paths` 進行雙向前綴比對；若無直接命中則排除 `plans/` 與 `AGENTS.md`/`CLAUDE.md` 後，依路徑與標題關鍵詞重疊推薦至多 6 篇未託管文檔候選。
