---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb/source/ast/sdk.py"
  - "yscb/source/ast/module_entry.py"
  - "yscb/source/ast/ast_engine/engine.py"
  - "yscb/source/ast/ast_engine/snapshot_ready.py"
  - "yscb/source/ast/ast_engine/find_query.py"
  - "yscb/source/ast/ast_engine/graph_traversal.py"
  - "yscb/source/ast/ast_engine/outline_merge.py"
  - "yscb/source/ast/ast_engine/clean_service.py"
  - "yscb/source/ast/ast_engine/grep_service.py"
  - "yscb/source/ast/ast_engine/selector.py"
  - "yscb/source/ast/ast_engine/slicer.py"
  - "yscb/source/ast/ast_engine/query_helpers.py"
  - "yscb/source/ast/ast_engine/sync_engine.py"
related_docs:
  - "./README.md"
  - "./engine.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# `ast 2.0` 下游使用端規格書 (`spec`)

本文件為 `ast 2.0` 對外行為與缺陷判定的唯一真理（SSOT），規範 CLI 13 支子命令、符號選擇器、輸出折疊與截斷預算、進程退出碼及 `yscb.ast.sdk` 公開契約之預期行為。精確旗標與型別查表見 [reference.md](./reference.md)。

---

## 1. 空間納管與快照追平契約

1. **零硬編碼空間模型**：`AstConfig.default_spaces` 預設為空元組 `()`；L1 與 `grep` 涵蓋之有效空間取決於各模組 `contributes/ast.json`（如 `knowledge-db` 貢獻 `/docs`、`agents-workflow` 貢獻 `/plans`）與專案 `config://ast/contribute.json` 之 `spaces` 聚合清單（若無貢獻才回退 `default_spaces`）。
2. **未知空間警告**：顯式傳入 `-s <space>` 但該空間未註冊於有效空間清單時，系統於輸出頂部附加 `[WARNING] Unknown space(s): ...`，不靜默偽造空結果。
3. **L1 查詢三態追平（`find` / `resolve` / `traverse` / 5 支拓撲門面）**：
   - **顯式強制追平（`--sync`）**：強制呼叫 `ast.catch_up_sync` 追平後查詢；若當下遭前景 `ast.sync` 搶占（`TASK_PREEMPTED`），優雅降級讀取既有快照並顯示 `[STALE SNAPSHOT: ...]` 橫幅。
   - **自動微秒追平（`1 <= pending_dirty <= auto_sync_max_dirty_files`，預設 `5`）**：對使用者透明完成增量同步，不顯示陳舊橫幅；若遇組態雜湊漂移且總計待掃檔數 `<= 5`，亦自動觸發追平重建。
   - **大批量陳舊或冷庫直讀（`pending_dirty > auto_sync_max_dirty_files` 且未帶 `--sync`）**：不阻塞查詢，立即讀取既有 SQLite WAL 快照並輸出橫幅——若索引尚未建立（`ast_generation == 0`）輸出 `[INDEX NOT BUILT: <M> files; run 'python yscb.py ast sync' or pass --sync]`；若已有舊世代則輸出 `[STALE SNAPSHOT: gen=<N>, <M> dirty files pending; pass --sync to catch up]`。
   - **冷空間自動首掃**：若任一目標空間 `space_generation == 0`，前置自動執行 `spaces.scan` 以取得真實髒檔水位。

---

## 2. CLI 13 子命令行為規格

### 2.1 `ast grep`（跨空間多字面值直掃）

- **純字面值與零鎖語意**：直接掃描納管空間檔案（不讀 `index.db`），單次請求合併位置參數與 `-g` 全部字面值並去重；**非正規表示式**。若無任一模式或 `--limit < 0`，回報 `CODEC_VALIDATION_FAILED`。
- **檔案過濾與安全護欄**：支援 `-f`（精確或路徑子字串，支援逗號分隔）、`--ftype`（無前導點副檔名，支援逗號分隔）、`-s` 與 `-i`（忽略大小寫）。自動略過空檔、超過 `1 MiB`（`1,048,576` bytes）之檔案及前 `4,096` bytes 含 `NUL`（`0x00`）之二進位檔。若 `-f` / `--ftype` 命中 0 檔，附 `[WARNING]` 提示。
- **排序與自適應折疊**：各模式結果依「單檔命中數降冪、相對路徑字典序升冪」排序；每檔最多附 `8` 個命中行號（超量標 `,...`）與首條 `100` 字元壓縮樣本。
- **預算截斷與正則誤用提示**：`--limit 0`（預設）套用總預算 `4,000` 字元（每模式保底 `1,200` 字元，且每模式至少保留 1 檔），被略過檔數以 `... [omitted N file(s); ...]` 呈現；當某模式 0 命中且字面含 `^`/`$`/`\.`/`\b`/`.*` 等正則記號時，附純字面值提示。

### 2.2 `ast outline`（無鎖階層結構大綱）

- **純 L0 預設與篩選**：`merged=False`（預設）不開啟寫鎖，直接解析目標檔案或語意 URI，輸出階層符號、真實 `1-based` 行號與截斷至 `100` 字元之首行 `doc:` 摘要（`--no-doc` 可隱藏）。支援 `-v` 可見性、`-b` 靜態性與 `-k` 類別（逗號分隔 `methods|fields|properties|types`，無效值拋 `ValueError`）。
- **跨檔分部感知與合併**：當 `index.db` 已存在時零鎖附註 `[Partial Siblings: <file> Lstart-Lend (N members)]`；傳入 `-m/--merged` 時先無過濾收集所有跨檔分部兄弟檔，合併其成員（附註 `[<source_file> Lstart-Lend]`）後再套用 `-v/-b/-k` 篩選，防止分部容器遭提前濾除。
- **大檔提示與三級無損預算壓縮**：檔案超過 `150L` 時於標題列標註 `<N>L -> large: slice`。渲染總長超過 `8,000` 字元時依序無損壓縮：① 正常視圖（同容器純葉 `field` 自動合併為單行 `fields: a(L1), b(L2)`）→ ② 省略所有 `doc:` 並附 `[budget] Auto-omitted doc summaries...` → ③ 將同容器純葉方法／函式／屬性合併為單行 `methods: fn(L1-5), ...` 並附 `[budget] Auto-folded method signatures...`（所有檔案與符號皆不遺漏）。

### 2.3 `ast slice`（8 槽位無損切片）

- **雙路徑解析**：
  - 目標帶檔案前綴（`<path>::<fqn>`）時 **100% 走純 L0 即時切片**，不依賴 `index.db`；同容器多載（如 `Open()` 與 `Open(string, int)`）與 L1 一致展開全部多載切片，跨容器重名則回報 `Ambiguous selector` 錯誤。
  - 裸選擇器（無檔案前綴）先批次透過 L1 `ast.resolve` 消歧，再單次批次送入 L0 切片（同檔僅解析一次）。若裸選擇器命中 `AMBIGUOUS`，列出至多 `15` 筆候選與 `Hint: re-run with '<file>::<fqn>'.` 並將該項目記為錯誤。
- **8 槽位與 `skeleton` 真實行號**：支援 `outer`（預設）、`name`、`signature`、`parameters`、`return_type`、`doc`、`body`、`skeleton`。預設輸出含標頭與等寬 `1-based` 行號標尺（`--raw` 輸出純原始碼）。`skeleton` 折疊子函式／方法體為 `...` 並保留 Docstring，且透過 `line_numbers` 確保折疊跳躍後每行仍對應原檔真實行號。
- **未命中迷你大綱建議**：L0 查無指定符號時不回傳空泛錯誤——若查詢含 `.`（如 `Cls.missing`），輸出該容器行號範圍與直屬 `methods:` / `members:` 迷你大綱（`1,400` 字元預算）及同檔同名提示；否則以 `difflib` 近似比對、子字串與頂層符號列舉至多 `24` 筆候選。

### 2.4 `ast find`（正交結構化符號檢索）

- **預設過濾語意**：預設排除 `file` 虛擬根節點（除非 `-k` 顯式包含 `file`）與非程式碼網域符號（加 `--include-markup` 納入 Markdown／HTML／CSS 等）。
- **檔案與精確名稱篩選**：`-f` 優先精確比對相對路徑，未命中才退回大小寫不敏感子字串比對（0 命中附 `[WARNING]`）；`--names` 精確匹配符號短名；`-k` 與 `-l` 均支援逗號分隔與重複傳入；支援 `--min-lines N`、`--since-gen G` 與 `--orphans-only`（零非自呼叫外部程式碼入邊，預設排除 `is_exported=1`，可加 `--include-exported-orphans` 納入）。
- **相關度排序、父容器折疊與預算截斷**：
  - 當 `query` 非空時，結果於分頁前依「精確 > 前綴 > 子字串；頂層容器 > 成員」排序，並將「父容器已命中且自身無已命中子孫」之葉成員向上折疊為父節點右側註記（如 `(+3 methods, 1 field)`）。
  - 當 `query` 含 `.` / `::` 或 `-k` 僅包含成員類型（`method`/`field`/`property`/`constant`/`enum_member`）時，自動關閉折疊以展開細項。
  - `--limit` 預設 `50`（`0` 回傳全量）；渲染受 `8,000` 字元預算控管（保底至少渲染 `10` 筆），超量截斷時附加 `Top files by hits` 最多 `8` 檔分佈與縮小範圍提示。

### 2.5 圖譜遍歷與 5 支語意門面（`callers` / `callees` / `impact` / `hierarchy` / `refs` / `traverse`）

- **預設語意分流**：
  - `callers`：`direction=in`、`depth=1`、`CALLS`（加 `--include-refs` 併入 `REFERENCES`），保留直接遞迴自呼叫邊（`source_id == target_id`）。
  - `callees`：`direction=out`、`depth=1`、`CALLS`，預設開啟 `expand_overrides=True`（可傳 `--no-expand-overrides` 關閉），針對抽象／介面方法展開 `[Implementations: N]` 具象同簽名實作。
  - `impact`：`direction=in`、`depth=3`、`CALLS`/`INHERITS`/`IMPLEMENTS`（加 `--include-refs` 併入 `REFERENCES`）。
  - `hierarchy`：`direction=both`（支援 `-d in|out|both`）、`depth=4`、`INHERITS`/`IMPLEMENTS`/`MERGES_WITH`/`DECLARES`。
  - `refs`：`direction=in`、固定 `depth=1`、`CALLS`/`INHERITS`/`IMPLEMENTS`/`IMPORTS`/`REFERENCES`；額外補掃符號級 `import_bindings` 顯式匯入與型別種子（名稱長度 `>= 2`）之 `ValueDetail.type_expr` 詞界引用（標註 `type: <type_expr>`）。
  - `traverse`：開放完整 `-d`、`-k`、`--depth`、`--expand-overrides`、`--status-filter`；傳入 `--status-filter unresolved` 時改走未解析邊審計模式，逐筆輸出懸空 `target_expr` 與行號。
- **有界截斷與渲染預算**：
  - 有效跳數上限為 `clamp(depth, 1, AstConfig.max_traverse_depth)`（預設 `16`）；有效節點數上限為 `min(limit, max_traverse_nodes)`（`--limit 0` 取 `max_traverse_nodes=2000`）。
  - 終端輸出受 `8,000` 字元預算保護（保底至少渲染 `10` 個節點或邊），單一節點之多處同類呼叫點自動壓縮為單行 `[kind @ file:L1, L5 (+N more) 'snippet']`（最多顯示 5 個行號）；截斷時附 `[TRUNCATED: ...]` 與 `Omitted files` 統計。
- **零猜測失敗策略**：種子中只要任一選擇器命中 `AMBIGUOUS`，立即中止遍歷並列出至多 `20` 筆候選（回傳 `exit_code=1`）；全部種子未命中則回報 `[NOT_FOUND]`（回傳 `exit_code=1`）。

### 2.6 生命週期與維護指令（`status` / `sync` / `clean`）

- **`ast status`**：$O(1)$ 零鎖回報 `ast_generation`、`db=ready|missing`、`is_stale`、全庫檔案／符號／邊計數、各納管空間世代與髒檔數，以及已安裝／缺漏 Grammar 清單（僅探測套件存在性，不載入原生二進位檔）。另於 `contributes/core.json` 註冊唯讀無鎖 `ast.health_check` 探針供 `yscb doctor` 彙報未建庫／陳舊／無空間告警（絕不自動建庫）。
- **`ast sync`**：`CONDITIONAL` 寫入命令；依異動性質自動分流 `noop` / `body_only` / `contract_relink` / `rebuild`（`--rebuild` 強制全量重建），並於 `ast_generation` 推進後發射 `AST_INDEX_UPDATED_EVENT`。`noop` 不推進世代且不發射事件。
- **`ast clean`**：`CONDITIONAL` + `COLD_ONLY`；未帶 `-s` 時關閉資料庫句柄後移除 `storage.local://ast/index.db`（含 `-wal`、`-shm`）並重設所有空間游標；帶 `-s <space>` 時僅清除指定空間之 M:N 歸屬列，僅刪除剩餘歸屬數歸零之孤兒檔案並對留存檔案重連，確保跨多空間共屬檔案不受波及。

---

## 3. 符號選擇器語意規格

統一語法：`[kind ] [file_or_uri::]qualified_name[(param_types)][#ordinal]`（精確 EBNF 與別名表見 [reference.md §2](./reference.md#2-符號選擇器文法與別名表)）。

1. **檔案前綴 `::` 與 C++ 作用域 `::` 消歧**：僅當第一個 `::` 左側包含 `/`、`\`、`://` 或 `.` 時，解析為 `file_prefix`；否則保留整段為 `qualified_name`（如 `ns::Widget::Render`）。
2. **四階確定性解析序（`resolve_one_selector`）**：
   - **Tier 0**：精確匹配規範 `symbol_id`（支援 `<file>::__file__`）。
   - **Tier 1**：精確匹配 `fqn`（自動嘗試 `.` 與 `::` 互換），並依 `file_prefix` 篩選（精確或路徑後綴 `/<prefix>`）。
   - **Tier 2**：以尾段短名查 `symbols.name`，保留精確 `fqn`、`.qname`/`::qname` 後綴或裸短名匹配。
   - **Tier 3**：無檔案前綴、無參數簽名且未指定非 `file` 類型時，回退匹配檔案虛擬根節點 `{file_path}::__file__`。
3. **重載、分部與歧義裁決**：
   - 依序套用 `(param_types)`（優先嚴格型別吻合，否則退回參數個數吻合）與 `#ordinal`（優先比對 ID 尾碼 `#N`，否則取 1-based 序位）。
   - 剩餘 `1` 筆 → `RESOLVED`；多筆同 `(file_path, parent_id, fqn)` → `OVERLOAD_GROUP`；多筆同屬單一 `folded_groups`（C# `partial` 或 C/C++ 標頭實作配對）→ `RESOLVED`（主宣告在前）；跨不同容器 `>= 2` 筆 → `AMBIGUOUS`（絕不猜測）。

---

## 4. 退出碼契約 (`ExitCodeProvider`)

| 子命令群組 | `exit_code = 0` | `exit_code = 1` / 非零 |
| :--- | :--- | :--- |
| `ast outline` | 全部目標檔案解析成功 | 任一目標檔案產生 `error`（檔案不存在、不支援語法等） |
| `ast slice` | 全部切片項目成功（含多載展開） | 任一目標回報 `error`（`NOT_FOUND`、`AMBIGUOUS`、語法不支援或無此槽位） |
| `ast traverse` / `callers` / `callees` / `impact` / `hierarchy` / `refs` | 種子解析為 `RESOLVED` 或 `OVERLOAD_GROUP`（即使 0 條命中邊） | 種子解析結果為 `AMBIGUOUS` 或 `NOT_FOUND` |
| `ast grep` / `find` / `status` / `sync` / `clean` | 執行成功（0 命中或空空間均為 `0`） | 參數驗證失敗（`CODEC_VALIDATION_FAILED`）或執行期錯誤（`YscbError`） |

---

## 5. SDK 消費者契約期望 (`yscb.ast.sdk`)

1. **12 支唯讀 `TaskRef`**：全部 DTO 為不可變 `frozen=True` dataclass（零 `Any`、零寫入原語）。`ast.parse_files` 與 `ast.query_regions` 單次批次上限受 `AstConfig.max_batch_size`（預設 `256`）約束，超限回報 `CODEC_VALIDATION_FAILED`；單檔讀取或語法錯誤記於 `errors` 映射而不中斷同批其餘檔案。
2. **`ast.query_regions` 純淨性**：保證跳過符號樹建構與 `post_parse_tasks`，回傳按 `(start_byte, -end_byte, kind)` 排序且已回填 `parent_index` 之 `SyntaxRegion`；純 `parser_task` 且無 `grammar` 之語言回傳空 `regions=()` 而非報錯。
3. **`SyncOutput.scanned_spaces` 精確去重契約**：僅包含本次 `sync_index` 實際成功執行 `ctx.spaces.scan` 之正規化精確空間 ID（`skip_scan=True` 或掃描失敗者不列入）；下游（如 `knowledge-db`）得以精確鍵成員檢查避免對同空間重複掃描。
4. **`AST_INDEX_UPDATED_EVENT`（`"ast.index_updated"`）**：僅於 `ast_generation` 實質遞增（`action="synced"|"rebuilt"`）或 `ast.clean` 完成（`action="cleaned"`，附 `spaces_cleaned`）時發射；`noop` 同步嚴格不發射。
