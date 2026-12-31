---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb/source/knowledge-db/module_entry.py"
  - "yscb/source/knowledge-db/sdk.py"
  - "yscb/source/knowledge-db/knowledge_db/config.py"
  - "yscb/source/knowledge-db/knowledge_db/entry_dtos.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/frontmatter.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/checker.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/ast_adapter.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/hooks.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/gate.py"
  - "yscb/source/knowledge-db/knowledge_db/lexicon/store.py"
  - "yscb/source/knowledge-db/knowledge_db/lexicon/engine.py"
  - "yscb/source/knowledge-db/knowledge_db/lexicon/mutations.py"
  - "yscb/source/knowledge-db/contributes/knowledge-db.json"
  - "yscb/source/knowledge-db/contributes/agents-workflow.json"
related_docs:
  - "./README.md"
  - "./governance.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# `knowledge-db` 下游使用端規格書 (`spec`)

本規格書為 `knowledge-db 2.0`（`kdb`）對外可觀測行為、退出碼契約、靜態檢核裁決、下游 `checkers` 鉤子契約與 `kdb.sync-docs` 門禁行為的唯一真理來源（SSOT）；任何實作偏離本規格即視為缺陷。

## 1. 基礎外部保證

1. **零依賴與無損衍生（零號公理）**：模組不依賴任何第三方 `pip` 套件；刪除本機 `storage.local://knowledge-db/index.db` 後，下次執行 `docs list` 或 `docs check` 必能由工作區 Markdown、組態與 `storage://knowledge-db/lexicon.json` 完整無損重建。
2. **零目錄假設雙表分流**：凡位於納管 `spaces` 內之 `.md` / `.markdown` 檔，僅當第 1 行起具成對 `---` YAML Frontmatter 且包含 `doc_type`、`source_paths`、`related_docs` 任一簽章鍵時，歸入 `managed_docs`；否則歸入 `unmanaged_docs` 且絕不觸發任何檢核報錯。
3. **開放標籤 `doc_type` 模型**：`knowledge-db` 自身預設 `doc_types: []`。`doc_type` 僅需為非空字串即通過 `D1` 檢核；未在 `contributes.knowledge-db.doc_types` 註冊的自訂值照實作為標籤載入，不觸發 `ERROR` 或 `WARN`。
4. **選配 `agents-workflow` 隔離**：未安裝 `agents-workflow` 時，本模組所有核心 CLI（`docs`、`means`、`lexicon`、`status`、`clean`）與公開 SDK 必須正常載入與執行，不因缺少 `yscb.agents_workflow.sdk` 報錯。

## 2. CLI 指令可觀測行為規格

| 指令 | 預期行為與輸出契約 | 退出碼 / 錯誤契約 |
| :--- | :--- | :--- |
| `yscb kdb docs list [path_prefix...] [--scope] [--space] [--status] [--full]` | 增量同步文檔表（不觸發 `ast.sync`）並輸出雙表清冊；指定 `--status` 時僅輸出 `managed_docs`（略過 `unmanaged`）。省略 `path_prefix` 且未附 `--full` 時，任一表超過 30 篇自動按父目錄摺疊彙總，且必於頂部置頂顯示所有 `has_header_error=True` 的託管文檔。 | 正常皆回傳 `0`。 |
| `yscb kdb docs check [path_prefix...] [--strict]` | 先同步 AST 與文檔表，再對目標託管文檔執行全量 `D1`–`D4` 與啟用中下游 `checkers` 檢核。輸出以 `ERROR` 優先於 `WARN` 排序，受 `max_rendered_issues`（預設 `25`）與 `4,500` 字元雙預算摺疊，但不影響全量計算。僅於**省略 `path_prefix`** 全倉檢核時更新水位：`error_count == 0` 且 AST 同步成功時烙印 `last_docs_check_gen` 與 `last_docs_check_sig`（AST 同步失敗時絕不寫入簽章並透傳警告），`error_count > 0` 歸零水位。 | `error_count > 0` 回傳 `1`；`error_count == 0` 回傳 `0`（即使存在 `WARN`）。 |
| `yscb kdb means <term...> [--exact]` | 支援單詞或多詞批次查詢；以正規化鍵名比對主詞鍵、雙向 `synonyms` 與單向 `aliases` 作為精確命中，未附 `--exact` 時對其餘詞條執行子字串關聯回退；去重合併輸出並將未命中術語收入 `unmatched_terms` 並提示改用 `yscb ast grep`。 | **恆回傳 `0`**（包含部分或全部術語未命中，保護 `&&` 管線）；僅輸入 0 個有效術語時拋出 `CODEC_VALIDATION_FAILED`。 |
| `yscb kdb lexicon list [--source] [-q]` | 依正規化鍵字典序列出合併後詞典，支援以 `--source=contributes\|project\|merged` 及 `-q` 不分大小寫子字串篩選。 | 正常皆回傳 `0`。 |
| `yscb kdb lexicon add <term> [-d] [--synonyms] [--aliases] [--related]` | 寫入新詞條至 Git 版控 `storage://knowledge-db/lexicon.json` 並立即失效快取；若詞條已存在專案詞典、為空白、或符合 `^(?:DN\|DR)-\d+$` 編號規則，必須拒絕寫入。 | 違規或重複拋出 `BUSINESS_FAILURE`。 |
| `yscb kdb lexicon set <term> [-d] [--synonyms] [--aliases] [--related]` | 建立或局部覆寫專案詞條（未傳之選項保留既有值；僅當傳入非空 `-d` 時覆寫定義），同樣受空白與 `DN-XX`/`DR-XX` 守門限制，寫盤後立即生效。 | 違規拋出 `BUSINESS_FAILURE`。 |
| `yscb kdb lexicon remove <term>` | 自專案 `lexicon.json` 移除詞條並立即失效快取；若該詞條僅存在於唯讀 `Contributes` 基底或不存在於專案詞典，必須拒絕移除。 | 不存在或屬唯讀基底拋出 `BUSINESS_FAILURE`。 |
| `yscb kdb status [space] [-a/--all]` | $O(1)$ 零鎖讀取 `index.db` 水位、各空間世代同步狀態、未納入 `ast` 索引之 `unwatched_spaces` 警告、託管／未託管篇數與合併後詞條數，不觸發掃描或寫入。 | 正常皆回傳 `0`。 |
| `yscb kdb clean [space] [-a/--all]` | `[CONDITIONAL]` 且 `COLD_ONLY`；指定單空間（未附 `-a`）時僅解除該空間關聯、按多空間引用計數回收孤立列並歸零檢核水位；附 `-a/--all` 或省略空間時清空整座 `index.db` 三表與全水位。 | 正常皆回傳 `0`。 |

## 3. `D1`–`D4` 與 `CUSTOM_RULE` 可觀測裁決契約

| 類別 (`DocCheckCategory`) | 觸發條件 | 預設嚴重度 | `--strict` | `deprecated` / `archived` |
| :--- | :--- | :--- | :--- | :--- |
| `D1_HEADER_SCHEMA` | 缺少 `doc_type` 或 `status`；`status` 非 `draft\|active\|deprecated\|archived`；`source_paths`/`related_docs` 非字串陣列；`last_updated` 非 `YYYY-MM-DD`；Frontmatter 孤立清單語法錯誤 | `ERROR` | `ERROR` | **仍執行檢核** |
| `D2_SOURCE_PATH_MISSING` | `source_paths` 含主機絕對路徑（`/`、`\\server\share`、`C:\`、`C:foo`、`file://`）或目標檔案／目錄不存在 | `ERROR` | `ERROR` | 豁免 |
| `D3_BROKEN_LINK_OR_ANCHOR` | `related_docs` 或正文 `[text](target)` / `![alt](target)` 連結目標使用主機絕對路徑、Windows UNC、`C:foo` 或 `file://`、相對路徑越出工作區邊界、目標不存在，或 `.md#anchor` 對應之 GFM 標題 Slug 不存在 | `ERROR` | `ERROR` | 豁免 |
| `D4_BROKEN_SYMBOL_ANCHOR` | `source_paths` 或正文相對連結指向非 Markdown 檔案且附非行號錨點（`#Symbol`），但該檔 AST 符號查無相符名稱或 FQN 後綴 | `ERROR` | `ERROR` | 豁免 |
| `D4_STALE_MEMBER_REF` | 正文行內反引號 `` `Type.Member` `` 或 `` `Type::Member` `` 之 `Type` 命中本檔 `source_paths` 綁定型別（單檔全同名型別集合或目錄下按符號 ID 去重之唯一同名型別），且於候選型別與 8 層繼承／實作／合併祖先鏈皆查無 `Member` | `WARN` | **升級 `ERROR`** | 豁免 |
| `CUSTOM_RULE` | 已啟用下游 `contributes.knowledge-db.checkers` 回報之自訂問題（帶 `rule_id`）；或檢測器設定缺 `task`／執行失敗之 Fail-Closed 錯誤（`rule_id="checker_error:<id>"`） | 依規則定義（故障必為 `ERROR`） | `WARN` 升級 `ERROR` | 依下游規則 |

- **零誤報豁免邊界**：反引號含 `/` 或 `\` 或屬常見檔名副檔名（如 `.py`、`.md`、`.json`）不視為 `Type.Member`；`#L10` / `#L10-L25` 行號錨點不觸發 `D4_BROKEN_SYMBOL_ANCHOR`；目錄下重複同名型別與未綁定外部型別不觸發 `D4_STALE_MEMBER_REF`。

## 4. 下游 `checkers` 擴充點可觀測契約

1. **宣告與停用覆寫**：下游模組或專案透過 `contributes.knowledge-db.checkers`（`MergeStrategy.MERGE`）以 `checker_id -> DocCheckerSpec(task, enabled, description)` 註冊 `@task`；專案可於 `config://knowledge-db/contribute.json` 將特定 `checker_id` 設為 `enabled: false` 停用。
2. **全倉輸入與嚴格升級**：啟用中 checker 一律收到全倉未過濾 `managed_docs` / `unmanaged_docs`，以及 `path_prefixes`、`strict`、`registered_doc_types`、`docs_root`（`DocCheckHookRequest`），並回傳 `DocCheckHookResult`；`--strict` 時 `knowledge-db` 統一將回傳的 `WARN` 升級為 `ERROR`。
3. **Fail-Closed 守門**：啟用中 checker 若缺少 `task`、執行拋出 `YscbError` 或回傳非 `ok`，`knowledge-db` 必合成一筆 `CUSTOM_RULE` `ERROR`（`rule_id="checker_error:<checker_id>"`），絕不靜默略過。
4. **無鎖防死鎖約定**：因 `docs_check` 與 `gate_sync_docs` 皆持 `kdb:db` 鎖派發 checker，下游 checker `@task` **必須宣告 `lock=None`** 且不得回呼持 `kdb:db` 鎖之任務，僅直接檢核傳入之 `DocCheckHookRequest`。

## 5. `kdb.sync-docs` 兩段式工作流門禁規格

當安裝 `agents-workflow` 時，本模組註冊獨立步驟 `kdb.sync-docs`（門禁 `knowledge-db.gate_sync_docs`），自動掛載於 `code.full` 與 `code.iterate` 的 `code.p06` 之後、`code.p07` 之前：

1. **首次進入停靠（`prior_state == "pending"`）**：不觸發 `ast.sync`，回傳 `NOT_STARTED`（`DOCS_SYNC_CHECKPOINT`），於 `issues` 列出計畫規格檔提及路徑命中之受波及託管文檔候選（至多展開 12 篇）；若 0 篇直接命中，另依路徑與標題關鍵詞推薦至多 6 篇非 `plans/` 未託管文檔候選，要求實讀同步正文與補錄詞典。
2. **正式檢核（`prior_state == "active"`）**：同步 AST 與文檔表後執行全倉 `D1`–`D4` 與啟用中 `checkers`（`strict=False`）：
   - **`error_count > 0`**：歸零 `last_docs_check_gen`，依 `max_rendered_issues` 摺疊錯誤清單（超額附加 `DOCS_CHECK_FOLDED`），回傳 `FAIL` 阻斷過站。
   - **`error_count == 0`**：僅當 AST 追平同步成功（`ast_sync_ok=True`）時烙印 `last_docs_check_gen` 與 `last_docs_check_sig`，並回傳 `PASS`；**若 `warn_count > 0`（如 `D4_STALE_MEMBER_REF` 或 `coding.missing_spec`）或 AST 同步降級警告（`AST_SYNC_WARNING`），仍回傳 `PASS`，但於 `summary` 透傳預覽並於 `issues` 附帶 `severity="WARN"` 明細（受 `max_rendered_issues` 上限約束）**。
3. **已過站重驗快通（`prior_state == "passed"`）**：若 `last_docs_check_gen > 0` 且即時掃描之策略指紋（`spaces`、`docs_root`、`doc_types`、啟用中 `checkers`）與所有非純 `plans` 空間 `(space_gen, merkle_root)` 簽章與 `last_docs_check_sig` 完全一致，直接回傳 `PASS` 免重跑全倉檢核。
