---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/knowledge-db/manifest.json"
  - "yscb/source/knowledge-db/module_entry.py"
  - "yscb/source/knowledge-db/sdk.py"
  - "yscb/source/knowledge-db/knowledge_db/config.py"
  - "yscb/source/knowledge-db/contributes/core.json"
  - "yscb/source/knowledge-db/contributes/ast.json"
  - "yscb/source/knowledge-db/contributes/knowledge-db.json"
  - "yscb/source/knowledge-db/contributes/agents-workflow.json"
related_docs:
  - "../_project/OVERVIEW.md"
  - "../ast/README.md"
  - "./governance.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-26"
---

# `knowledge-db` 模組概覽 (`kdb`)

`knowledge-db 2.0`（CLI 短別名 `kdb`）是 YS-Codebase 2.0 生態系之 **Tier 0 純標準庫**（進程內零外部套件，`pip_dependencies: {}`）文檔靜態治理與雙向領域詞典模組，透過單向無環依賴鏈 `core -> ast -> knowledge-db` 運作，並將 `agents-workflow` 宣告為選配依賴（缺席時由 `entry_dtos.py` 降級 DTO 隔離，不影響模組載入）。

## 1. 職責邊界與零號公理

| 維度 | 本模組負責（Do） | 本模組不負責（Do Not） |
| :--- | :--- | :--- |
| **文檔清冊與分流** | 依頂部 YAML Frontmatter 託管簽章鍵將納管空間 `.md` 分流至 `managed_docs` / `unmanaged_docs` 雙表，並於大量檔案時自動按目錄摺疊 | 不硬編碼固定目錄樹規則，亦不強制將非託管文檔（如 `SKILL.md`）報錯 |
| **靜態一致性檢核** | 執行確定性 `D1`–`D4` 檢核（標頭 Schema、`source_paths`、相對連結與 GFM 錨點、綁定型別與符號錨點存活）與下游 `contributes.knowledge-db.checkers` 自訂規則 | 不檢核自然語言敘述是否過時（正文語意同步由 `kdb.sync-docs` 人工停靠承接） |
| **領域詞典引擎** | 合併唯讀 `Contributes 2.0` 基底與 Git 版控專案詞典，提供雙向同義詞／別名查詢（`means`）與 CRUD（`lexicon`） | 不收錄設計備忘編號或計畫決策編號（一律拒寫），不介入語意排序 |
| **跨檔全文檢索** | 無（2.0 已徹底退役 BM25 / ONNX 向量與 RRF，詳見 [設計備忘](./DESIGN_NOTES.md)） | 跨檔字面值與符號檢索統一委由 [AST 模組](../ast/README.md)（`ast grep` / `find` / `outline` / `slice`） |

> [!NOTE]
> **零號公理（100% 版控檔案衍生性）**：本模組絕不保存脫離 Git 版控的隱藏記憶。本機 SQLite WAL 索引庫 `storage.local://knowledge-db/index.db` 隨時可整包刪除，並由工作區 Markdown、模組 `Contributes 2.0`、專案組態與 Git 版控 `storage://knowledge-db/lexicon.json` 完整無損重建。

## 2. CLI 指令與內部任務契約

`KnowledgeDbModule` 暴露 9 支 CLI 子命令與 3 支內部／工作流任務（公開契約定義於 `yscb.knowledge_db.sdk`）：

| 指令 / 任務 ID | 權限等級 | 派發模式 | 鎖 / 並發 | 核心職責與行為摘要 |
| :--- | :--- | :--- | :--- | :--- |
| `yscb kdb status` (`knowledge-db.status`) | `SAFE` | `HYBRID` | 無鎖 / `PARALLEL` | $O(1)$ 零鎖觀測 `index.db` 水位、各空間同步世代、託管／未託管篇數與詞條數 |
| `yscb kdb clean` (`knowledge-db.clean`) | `CONDITIONAL` | `COLD_ONLY` | `kdb:db` / `PREEMPT` | 清除單一空間（多空間引用計數安全回收）或以 `-a/--all` 清空整座 `index.db` |
| `yscb kdb means` (`knowledge-db.means`) | `SAFE` | `HYBRID` | 無鎖 / `PARALLEL` | 單／多詞批次釋義查詢；查無詞條亦回傳退出碼 `0` 以維持 `&&` 管線安全 |
| `yscb kdb lexicon list` (`knowledge-db.lexicon_list`) | `SAFE` | `HYBRID` | 無鎖 / `PARALLEL` | 依來源層（`contributes`/`project`/`merged`）或關鍵詞列出合併後領域詞典 |
| `yscb kdb lexicon add` (`knowledge-db.lexicon_add`) | `CONDITIONAL` | `HYBRID` | `kdb:lexicon` / `SERIALIZE` | 新增詞條至 `storage://knowledge-db/lexicon.json`（禁止重複與編號紀錄） |
| `yscb kdb lexicon set` (`knowledge-db.lexicon_set`) | `CONDITIONAL` | `HYBRID` | `kdb:lexicon` / `SERIALIZE` | 建立或局部覆寫專案詞條並立即刷新記憶體快取 |
| `yscb kdb lexicon remove` (`knowledge-db.lexicon_remove`) | `CONDITIONAL` | `HYBRID` | `kdb:lexicon` / `SERIALIZE` | 移除專案詞條（拒絕刪除僅存在於唯讀 `Contributes` 基底之詞條） |
| `yscb kdb docs list` (`knowledge-db.docs_list`) | `SAFE` | `HYBRID` | `kdb:db` / `SERIALIZE` | 增量同步後輸出雙表清冊；單表超過 30 篇且無前綴篩選時預設按目錄摺疊 |
| `yscb kdb docs check` (`knowledge-db.docs_check`) | `SAFE` | `HYBRID` | `kdb:db` / `SERIALIZE` | 同步 AST 與文檔表，執行 `D1`–`D4` 檢核；全倉零錯誤時烙印水位，有錯回傳退出碼 `1` |
| `knowledge-db.bg_sync` | `SAFE` | `DAEMON_ONLY` | 無鎖 / `PARALLEL` | 訂閱 `AST_INDEX_UPDATED_EVENT` 過濾非 `.md` 與非納管空間事件後派發同步 |
| `knowledge-db.bg_sync_exec` | `SAFE` | `DAEMON_ONLY` | `kdb:db` / `SERIALIZE` | 背景序列化執行增量 Markdown 雙表更新 |
| `knowledge-db.gate_sync_docs` | `SAFE` | `HYBRID` | `kdb:db` / `SERIALIZE` | 掛載於 `kdb.sync-docs` 之兩段式工作流門禁（先停靠提示受波及文檔，再驗 `D1`–`D4`） |

公開跨模組 SDK（`yscb/source/knowledge-db/sdk.py`）提供 4 支強型別 `TaskRef`（`KDB_MEANS_REF`、`KDB_DOCS_LIST_REF`、`KDB_DOCS_CHECK_REF`、`KDB_STATUS_REF`）與下游檢測器鉤子契約（`DocCheckHookRequest`、`DocCheckHookResult`、`DocCheckCategory.CUSTOM_RULE`）。

## 3. 原生 URI、組態與 `Contributes 2.0` 擴充點

- **原生 URI 與納管空間（`contributes/core.json` & `contributes/ast.json`）**：宣告組態綁定協議 `kdb.docs://`（對應 `KnowledgeDBConfig.paths.docs`，預設 `project://docs`）與 `knowledge-db/docs` 空間，並自動向 `ast` 與自身註冊 `["/docs"]` 索引空間；同時向 `agents-workflow` 貢獻領域無關之 `standards-docs` 技能與 `STANDARDS_DOCS_DOMAIN_GUIDES` 擴充插槽。
- **執行期組態（`config://knowledge-db/config.project.json`，對應 `KnowledgeDBConfig`）**：
  - `paths.docs: SemanticUri = project://docs`：綁定 `kdb.docs://` 根目錄。
  - `max_rendered_issues: int = 25`：控制 `docs check` 輸出與 `gate_sync_docs` 失敗回報的單次最大展開診斷條數（搭配 `4,500` 字元預算防終端截斷），不影響完整檢核與 `error_count` 判定。
- **擴充點（`KDB_EXTENSION_POINTS`，透過模組 `contributes/knowledge-db.json` 或專案 `config://knowledge-db/contribute.json` 宣告）**：

| 擴充點名稱 | 合併策略 | 型別契約 | 預設與來源說明 |
| :--- | :--- | :--- | :--- |
| `spaces` | `EXTEND` | `tuple[str, ...]` | 本模組自宣告 `["/docs"]`；`agents-workflow` 額外注入 `["/plans"]`，專案可於 `config://knowledge-db/contribute.json` 擴充（本倉另掛 `["project/module_source"]`） |
| `doc_types` | `EXTEND` | `tuple[str, ...]` | **開放標籤模型**（本模組自宣告 `[]`）；下游領域模組註冊標準分類（如 `agents-workflow-coding` 貢獻 7 類 `coding.*`），未註冊之非空 `doc_type` 亦靜默當標籤載入 |
| `checkers` | `MERGE` | `Mapping[str, DocCheckerSpec]` | 下游宣告式 `@task` 文檔檢核鉤子（`task`、`enabled`、`description`），於 `docs check` 與 `gate_sync_docs` 併行派發；專案層可以 `enabled: false` 覆寫停用 |
| `lexicon` | `MERGE` | `Mapping[str, LexiconContribSpec]` | 各模組宣告唯讀基底詞條（含 `definition`、`synonyms`、`aliases`、`related`），專案層詞典可覆寫與聯集擴充 |

## 4. 深入文件導覽

- [文檔治理機制、詞典引擎與同步門禁](./governance.md)：詳述雙表分流、`D1`–`D4` 細則、AST 符號驗證管線、SQLite 三表增量同步、雙向詞典與 `kdb.sync-docs` 兩段過關流程。
- [設計備忘與防坑邊界](./DESIGN_NOTES.md)：詳述退役 BM25/ONNX 之架構決策、`means` 零退出碼契約、輸出摺疊解耦與非純 `plans` 快通不變量。
- 跨模組脈絡：[專案全域總覽](../_project/OVERVIEW.md)｜[AST 模組概覽](../ast/README.md)
