---
doc_type: "coding.reference"
status: "active"
source_paths:
  - "yscb/source/knowledge-db/module_entry.py"
  - "yscb/source/knowledge-db/sdk.py"
  - "yscb/source/knowledge-db/knowledge_db/config.py"
  - "yscb/source/knowledge-db/knowledge_db/entry_dtos.py"
  - "yscb/source/knowledge-db/knowledge_db/store/schema.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/ast_adapter.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/hooks.py"
  - "yscb/source/knowledge-db/contributes/core.json"
  - "yscb/source/knowledge-db/contributes/ast.json"
  - "yscb/source/knowledge-db/contributes/knowledge-db.json"
  - "yscb/source/knowledge-db/contributes/agents-workflow.json"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./governance.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# `knowledge-db` CLI、組態、擴充點與 SDK 參考 (`reference`)

本文件提供 `knowledge-db 2.0`（`kdb`）精確查表規格，涵蓋所有 CLI／內部任務、執行期組態、`Contributes 2.0` 擴充點 Schema、公開 SDK DTO 與 SQLite 水位常數。

## 1. CLI 指令與內部任務總表

| 任務 ID (`TaskId`) | CLI 語法 | 安全等級 | 派發模式 | 鎖 / 並發 | 退出碼契約 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `knowledge-db.status` | `yscb kdb status [space] [-a\|--all]` | `SAFE` | `HYBRID` | 無鎖 / `PARALLEL` | `0` |
| `knowledge-db.clean` | `yscb kdb clean [space] [-a\|--all]` | `CONDITIONAL` | `COLD_ONLY` | `kdb:db` / `PREEMPT` | `0` |
| `knowledge-db.means` | `yscb kdb means <term...> [--exact]` | `SAFE` | `HYBRID` | 無鎖 / `PARALLEL` | 恆 `0`（0 參數報錯） |
| `knowledge-db.lexicon_list` | `yscb kdb lexicon list [--source=contributes\|project\|merged] [-q <query>]` | `SAFE` | `HYBRID` | 無鎖 / `PARALLEL` | `0` |
| `knowledge-db.lexicon_add` | `yscb kdb lexicon add <term> [-d <def>] [--synonyms <csv>] [--aliases <csv>] [--related <csv>]` | `CONDITIONAL` | `HYBRID` | `kdb:lexicon` / `SERIALIZE` | `0`（重複／禁詞報錯） |
| `knowledge-db.lexicon_set` | `yscb kdb lexicon set <term> [-d <def>] [--synonyms <csv>] [--aliases <csv>] [--related <csv>]` | `CONDITIONAL` | `HYBRID` | `kdb:lexicon` / `SERIALIZE` | `0`（禁詞報錯） |
| `knowledge-db.lexicon_remove` | `yscb kdb lexicon remove <term>` | `CONDITIONAL` | `HYBRID` | `kdb:lexicon` / `SERIALIZE` | `0`（無詞／唯讀報錯） |
| `knowledge-db.docs_list` | `yscb kdb docs list [path_prefix...] [--scope=all\|managed\|unmanaged] [--space=<id>] [--status=<st>] [--full]` | `SAFE` | `HYBRID` | `kdb:db` / `SERIALIZE` | `0` |
| `knowledge-db.docs_check` | `yscb kdb docs check [path_prefix...] [--strict]` | `SAFE` | `HYBRID` | `kdb:db` / `SERIALIZE` | `1`（有 `ERROR`）否則 `0` |
| `knowledge-db.bg_sync` | *(內部事件訂閱：`AST_INDEX_UPDATED_EVENT`)* | `SAFE` | `DAEMON_ONLY` | 無鎖 / `PARALLEL` | N/A |
| `knowledge-db.bg_sync_exec` | *(內部背景序列化同步)* | `SAFE` | `DAEMON_ONLY` | `kdb:db` / `SERIALIZE` | N/A |
| `knowledge-db.gate_sync_docs` | *(工作流門禁：`kdb.sync-docs`)* | `SAFE` | `HYBRID` | `kdb:db` / `SERIALIZE` | `AwPlanGateResult` |
| `knowledge-db.health_check` | *(內部探針：`core` `health_checks`)* | `SAFE` | `HYBRID` | 無鎖 / `PARALLEL` | `HealthCheckResult`（純唯讀不建庫） |

## 2. 執行期組態與原生 URI / 空間 Schema

### 2.1 `config://knowledge-db/config.project.json` (`KnowledgeDBConfig`)

| 欄位路徑 | 型別 | 預設值 | 說明 |
| :--- | :--- | :--- | :--- |
| `max_rendered_issues` | `int` | `25` | `docs check` 輸出與 `gate_sync_docs` 失敗／警告列表之最大展開筆數（呈現上限，不影響全量檢核） |
| `paths.docs` (`KdbPathsConfig.docs`) | `SemanticUri` | `project://docs` | 綁定 `kdb.docs://` 協議與 `knowledge-db/docs` 空間根目錄，並納入 `WM_LAST_DOCS_CHECK_SIG` 策略指紋 |

### 2.2 原生對外貢獻 (`contributes/{core,ast,agents-workflow}.json`)

| 目標模組 | 貢獻內容 | 關鍵規格 |
| :--- | :--- | :--- |
| `core` | `uri_schemes.kdb.docs`、`spaces.docs`、`health_checks.knowledge_db` | `kdb.docs://` 綁定 `knowledge-db.paths.docs`；`docs` 空間預設 `entries: ["kdb.docs://"]`、`include: ["*.md", "*.txt", "*.json", "*.yaml", "*.yml"]`、`exclude: [".git"]`、`watch: true`；註冊 `knowledge-db.health_check` 供 `yscb doctor` 檢測 |
| `ast` | `spaces` | 宣告 `["/docs"]`，確保知識庫文檔納入 AST 索引 |
| `agents-workflow` | `skills`、`tokens`、`steps`、`wires`、`inserts` | 貢獻 `manual-kdb`、`standards-docs`、插槽 `STANDARDS_DOCS_DOMAIN_GUIDES`、步驟 `kdb.sync-docs`（`standalone: true`，織入 `code.p06` → `code.p07` 涵蓋 `code.full`/`code.iterate`）與 11 條指引／手冊插槽注入 |

## 3. `Contributes 2.0` 擴充點與持久化 Schema

### 3.1 `KDB_EXTENSION_POINTS` (`contributes/knowledge-db.json` & `config://knowledge-db/contribute.json`)

| 擴充點 | 合併策略 | Payload 型別 | 預設值與欄位說明 |
| :--- | :--- | :--- | :--- |
| `spaces` | `EXTEND` | `tuple[str, ...]` | 本模組自宣告 `["/docs"]`；顯式 opt-in 納管空間 ID（`agents-workflow` 另注入 `["/plans"]`） |
| `doc_types` | `EXTEND` | `tuple[str, ...]` | 本模組自宣告 `[]`（開放標籤模型）；下游領域模組註冊標準 `doc_type` 清單 |
| `checkers` | `MERGE` | `Mapping[str, DocCheckerSpec]` | 每個 `checker_id` 含 `task: Optional[TaskId] = None`、`enabled: bool = True`、`description: str = ""`；專案層可用 `{"enabled": false}` 停用 |
| `lexicon` | `MERGE` | `Mapping[str, LexiconContribSpec]` | 每個術語含 `definition: str = ""` 及採內層 `EXTEND` 合併之 `synonyms`、`aliases`、`related`（`tuple[str, ...]`） |

### 3.2 Git 版控專案詞典 (`storage://knowledge-db/lexicon.json`)

```json
{
  "schema_version": 1,
  "entries": {
    "ManagedDoc": {
      "definition": "具 YAML Frontmatter 託管簽章鍵之受管知識庫文檔。",
      "synonyms": ["託管文檔", "受管文檔"],
      "aliases": [],
      "related": ["DocSpaces"]
    }
  }
}
```

## 4. 公開跨模組 SDK 契約 (`yscb.knowledge_db.sdk`)

### 4.1 公開 `TaskRef` 查表

| 符號名稱 | 任務 ID | Input DTO | Output DTO |
| :--- | :--- | :--- | :--- |
| `KDB_MEANS_REF` | `knowledge-db.means` | `MeansInput(terms, exact=False)` | `MeansOutput(queries, exact_matches, related_matches, unmatched_terms)` |
| `KDB_DOCS_LIST_REF` | `knowledge-db.docs_list` | `DocsListInput(path_prefixes, scope="all", space=None, status=None, full=False)` | `DocsListOutput(ast_generation, managed, unmanaged, filtered_prefixes, full)` |
| `KDB_DOCS_CHECK_REF` | `knowledge-db.docs_check` | `DocsCheckInput(path_prefixes, strict=False)` | `DocsCheckOutput(ast_generation, checked_managed_count, unmanaged_count, error_count, warn_count, watermark_stamped, issues, max_rendered_issues, warnings)` |
| `KDB_STATUS_REF` | `knowledge-db.status` | `KdbStatusInput(space=None, all_spaces=False)` | `KdbStatusOutput(db_exists, ast_generation, acked_ast_generation, last_docs_check_gen, lexicon_term_count, managed_doc_count, unmanaged_doc_count, spaces, unwatched_spaces)` |

### 4.2 下游 `checkers` 鉤子與核心資料模型 DTO

| DTO / 列舉 | 欄位與型別摘要 | 備註 |
| :--- | :--- | :--- |
| `DocCheckHookRequest` | `managed_docs: tuple[ManagedDocRecord, ...]`、`unmanaged_docs: tuple[UnmanagedDocRecord, ...]`、`path_prefixes: tuple[str, ...]`、`strict: bool`、`registered_doc_types: tuple[str, ...]`、`docs_root: str` | 由 `run_enabled_checkers_and_merge` 傳入全倉未過濾雙表清冊與 `docs_root` |
| `DocCheckHookResult` | `issues: tuple[DocValidationIssue, ...]` | 下游 checker `@task` 唯一合法回傳型別（須宣告 `lock=None`） |
| `DocValidationIssue` | `file_path: str`、`line: int`、`category: DocCheckCategory`、`severity: DocIssueSeverity`、`message: str`、`fix_hint: str = ""`、`rule_id: str = ""` | `rule_id` 非空時輸出為 `<CATEGORY>:<rule_id>` |
| `DocCheckCategory` | `D1_HEADER_SCHEMA`、`D2_SOURCE_PATH_MISSING`、`D3_BROKEN_LINK_OR_ANCHOR`、`D4_BROKEN_SYMBOL_ANCHOR`、`D4_STALE_MEMBER_REF`、`CUSTOM_RULE` | 下游規則與 Fail-Closed 錯誤一律採 `CUSTOM_RULE` |
| `DocIssueSeverity` | `ERROR ("error")`、`WARN ("warn")` | `--strict` 下 `WARN` 統一升級為 `ERROR` |
| `ManagedDocRecord` | `file_path`、`spaces`、`doc_type`、`status`、`source_paths`、`related_docs`、`last_updated`、`has_header_error` | `managed_docs` 公開唯讀投影 |
| `UnmanagedDocRecord` | `file_path`、`spaces`、`title`、`frontmatter_kind ("none" \| "other")` | `unmanaged_docs` 公開唯讀投影 |
| `LexiconEntry` | `term`、`definition`、`synonyms`、`aliases`、`related`、`source ("contributes" \| "project" \| "merged")` | 合併後領域詞典單筆詞條 |

## 5. SQLite Schema v4 水位鍵與關鍵常數

| 類別 | 識別符 | 數值 / 鍵名 | 職責 |
| :--- | :--- | :--- | :--- |
| **SQLite 庫名** | `DB_NAME` | `"index"` (`storage.local://knowledge-db/index.db`) | Schema v4 含 `file_spaces`、`managed_docs`、`unmanaged_docs` 三表 |
| **水位鍵** | `WM_ACKED_AST_GEN` | `"acked_ast_gen"` | 已對齊之最新 AST 世代 |
| **水位鍵** | `WM_CONFIG_HASH` | `"kdb_config_hash"` | 僅含 `effective_spaces` 之 8-byte `blake2b`，異動觸發 SQLite 重建 |
| **水位鍵** | `WM_MANAGED_DOCS` / `WM_UNMANAGED_DOCS` | `"managed_docs"` / `"unmanaged_docs"` | 隨 `apply_doc_delta` 原子寫入之篇數摘要 |
| **水位鍵** | `WM_LAST_DOCS_CHECK_GEN` | `"last_docs_check_gen"` | 最近一次全倉零錯誤 `docs check` / `gate_sync_docs` 之 AST 世代 |
| **水位鍵** | `WM_LAST_DOCS_CHECK_SIG` | `"last_docs_check_sig"` | `spaces + docs_root + doc_types + enabled checkers` 策略指紋與非純 `plans` 空間 `(space_gen, merkle_root)` |
| **水位鍵** | `space_gen_watermark_key(id)` | `"space_gen:<space_id>"` | 各納管空間最近已同步之空間世代 |
| **呈現與批次常數** | `_DOCS_CHECK_DEFAULT_CAP` / `_DOCS_CHECK_CHAR_BUDGET` / `_DOCS_LIST_FOLD_THRESHOLD` | `25` / `4500` / `30` | `docs check` 預設筆數／字元摺疊預算與 `docs list` 目錄自動摺疊門檻 |
| **AST 批次常數** | `_PARSE_BATCH_SIZE` / `_AST_FILE_BATCH_SIZE` / `_AST_TRAVERSE_BATCH_SIZE` | `128` / `256` / `64` | `AST_PARSE_FILES_REF`、`AST_QUERY_NODES_REF`/`AST_RESOLVE_REF` 與 `AST_TRAVERSE_EDGES_REF` 批次大小 |
