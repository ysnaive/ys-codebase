# 子模組實證場景與 CLI 渲染手冊：`ast 2.0`（多語言解析、L0 區段與骨架切片、兩段式重連癒合與拓撲審計 `S01`～`S08`）

> **對應核心機制規格**：`core_v2/_meta/sub_module_design/ast/ast.md`（`v2.0` 定案版）
>
> **定位**：純上游靜態語法與符號圖譜引擎端到端實證演練手冊（涵蓋 L0 免建庫讀碼漏斗、雙層 `.regions.scm` 區段擷取、零特例平權語言注入、選擇器消歧、兩段式增量重連斷鏈癒合、零鎖重入三態追平與靜態死碼／懸空呼叫審計）
>
> **狀態**：`Prototype Draft — v1.0 Companion Scenario & CLI Output SSOT`

## 0. 八大實證場景涵蓋機制總覽矩陣

| 場景編號 | 演練主題 | 驗證之核心機制與契約條款 |
| :--- | :--- | :--- |
| **`S01`** | **冷啟動零索引漸進讀碼漏斗** | 無 `index.db` 下之 `ast outline`、`ast slice <path>::<fqn> -p skeleton` 真實行號跳接與 `Span` 行尾換行收斂 |
| **`S02`** | **多語言同體折疊與類別外限定定義** | C# `partial class` 非阻塞 `[Partial Siblings]` vs. `-m` 合併視圖；C++ `Outer::Inner::Method` 與 `.hpp/.cpp` 配對 |
| **`S03`** | **雙層 Grammar `.regions.scm` 與 `inline_content`** | Markdown `InlineGrammarSpec`、`@region/@attr/@span/#set!` 通用區段擷取、`parent_index` 階層與免落檔片段解析 |
| **`S04`** | **零特例自我注入與外部語言平權擴充** | `contributes/ast.json` 新增 Tree-sitter 語言（`venv_group: "ast"`）、非 Tree-sitter `parser_task` 與三護欄 `post_parse_tasks` |
| **`S05`** | **統一選擇器消歧、C++ `::` 防撞與多型展開** | `parse_selector` 區分 `file::fqn` 與 `Outer::Inner`、多載實參消歧、`AMBIGUOUS` 候選卡（`exit_code=1`）與 `callees` 具象實作展開 |
| **`S06`** | **兩段式增量重連與斷鏈／歧義自動癒合** | `< 5 ms` `body_only` 快路徑 vs. `contract_relink` 免重解析全圖重連、`UNRESOLVED -> RESOLVED` 癒合與 SQLite 差量寫回 |
| **`S07`** | **零鎖重入併發協調與三態智慧追平** | 查詢端 `lock=None` 呼叫 `ast.sync`（`PREEMPT`）追平 `1..5` 髒檔 vs. 大改檔背景 `PREEMPT`（`background_only=True`）期間 `is_stale=True` 秒回 |
| **`S08`** | **靜態架構體檢、懸空呼叫與刪碼全引用防線** | `find --min-lines`、`find --orphans-only`、`traverse --status-filter unresolved` 與 `refs` 跨空間全引用核對 |

## 1. 場景 `S01`：冷啟動零索引漸進讀碼漏斗（`outline` $\to$ `slice -p skeleton` $\to$ `slice -p body`）

工作區剛拉取程式碼、尚未建立 `storage.local://ast/index.db`。開發者或 Coding Agent 欲閱讀一個 320 行的 `core/vfs/scoped.py` 並定位特定方法實作，全程不觸發全倉掃描。

### ① 執行 `yscb ast outline`（純 L0 單檔大綱與首行契約摘要）

```text
$ yscb ast outline core/vfs/scoped.py -v non-private
=== core/vfs/scoped.py [python] ===
  doc: Capability-scoped virtual file system isolating cross-module schemes.
  class ScopedVfs [L18-L294] (public)
    doc: Enforce per-module scheme read/write permissions over UriMountTable.
    method __init__(self, caller: ModuleId, mounts: UriMountTable) -> None [L24-L35] (public)
    method exists(self, uri: SemanticUri | str) -> bool [L37-L52] (public)
      doc: Return True when the resolved VFS target exists on disk.
    method read_bytes(self, uri: SemanticUri | str) -> bytes [L54-L118] (public)
      doc: Read raw bytes after verifying READ capability and module isolation.
    method write_bytes(self, uri: SemanticUri | str, data: bytes) -> None [L120-L210] (public)
      doc: Atomically write bytes when caller holds WRITE capability on scheme.
```

### ② 執行 `yscb ast slice <path>::<fqn> -p skeleton`（折疊方法體並保持原檔真實行號）

傳入帶檔案前綴之 `core/vfs/scoped.py::ScopedVfs` 時，`slice_parts` 100% 走純 L0 單檔解析（開啟 `include_parts=True`），無須 `index.db`。折疊各方法 `body` 後，下一方法的行號標尺直接跳回原檔真實 `1-based` 行號（如 `L24` 折疊後直接接 `L37`、`L54`、`L120`）：

```text
$ yscb ast slice core/vfs/scoped.py::ScopedVfs -p skeleton
=== core/vfs/scoped.py :: ScopedVfs [skeleton] L18-L294 ===
  18 | class ScopedVfs:
  19 |     """Enforce per-module scheme read/write permissions over UriMountTable."""
  20 |
  21 |     _MODULE_READ_ISOLATED_SCHEMES: ClassVar[frozenset[str]] = frozenset({"config.local"})
  24 |     def __init__(self, caller: ModuleId, mounts: UriMountTable) -> None: ...
  37 |     def exists(self, uri: SemanticUri | str) -> bool:
  38 |         """Return True when the resolved VFS target exists on disk."""
  39 |         ...
  54 |     def read_bytes(self, uri: SemanticUri | str) -> bytes:
  55 |         """Read raw bytes after verifying READ capability and module isolation."""
  56 |         ...
 120 |     def write_bytes(self, uri: SemanticUri | str, data: bytes) -> None:
 121 |         """Atomically write bytes when caller holds WRITE capability on scheme."""
 122 |         ...
```

### ③ 定點切取單一方法實作體（`Span` 尾端換行收斂驗證）

`read_bytes` 於原檔第 118 行結尾含 `\n`，Tree-sitter `end_point` 落在 `(row=118, col=0)`（即 1-based 第 119 行第 0 欄）；`Span` 建構器依規範自動收斂 `end_line = 118`，使標頭精準顯示 `L54-L118`（`line_count = 65`，零虛增行號）。

## 2. 場景 `S02`：多語言同體折疊與類別外限定定義（C# `partial` 與 C++ `Outer::Inner::Method`）

### ① C# `partial class`：零阻塞姊妹提示 vs. `-m` 跨檔合併大綱

`src/UI/Window.Layout.cs` 與 `src/UI/Window.Events.cs` 共同定義 `namespace UITK`（file-scoped namespace，由 `ScopeRulesSpec.eof_container_nodes = ("file_scoped_namespace_declaration",)` 自動將命名空間包覆至檔尾）下的 `public partial class Window`：

```text
# 預設 merged=False：純 L0 解析單檔，零等待寫鎖；因 index.db 已存在，透過 SnapshotReader 零鎖附註姊妹檔
$ yscb ast outline src/UI/Window.Layout.cs
=== src/UI/Window.Layout.cs [csharp] ===
  namespace UITK [L1-L88] (public)
    class Window [L5-L88] (public, partial)
      [Partial Siblings: src/UI/Window.Events.cs L6-L64 (4 members)]
      field _bounds : Rect [L7-L7] (private)
      method Measure(Size available) : Size [L10-L46] (public)
      method Arrange(Rect finalRect) : void [L48-L87] (public)

# 顯式指定 -m (--merged)：讀取 folded_groups 姊妹檔即時合併完整型別成員視圖
$ yscb ast outline src/UI/Window.Layout.cs -m -v public -k methods
=== src/UI/Window.Layout.cs [csharp, merged] ===
  namespace UITK [L1-L88] (public)
    class Window [merged: 2 files] (public, partial)
      method Measure(Size available) : Size [src/UI/Window.Layout.cs L10-L46] (public)
      method Arrange(Rect finalRect) : void [src/UI/Window.Layout.cs L48-L87] (public)
      method Focus() : bool [src/UI/Window.Events.cs L12-L30] (public)
      method Close() : void [src/UI/Window.Events.cs L32-L63] (public)
```

### ② C++ 標頭宣告配對與類別外限定方法作用域拆解

`include/engine.hpp` 宣告 `namespace core { class Engine { public: void Step(float dt); private: int tick_; }; }`（由 `VisibilityRulesSpec.sibling_access_node = "access_specifier"` 自動推導 `Step` 為 `public`、`tick_` 為 `private`）；`src/engine.cpp` 撰寫類別外實作 `void core::Engine::Step(float dt) { ... }`：

* **L0 作用域自動拆解**：因 `cpp` 之 `ScopeRulesSpec(separator="::", out_of_line_qualified_defs=True)`，`src/engine.cpp` 產出之 `SymbolNode` 自動拆解為 `scope_path=("core", "Engine")`、`name="Step"`、`fqn="core::Engine::Step"`、`id="src/engine.cpp::core::Engine::Step"`。
* **L1 Pass 1 配對**：`SymbolFoldingSpec(header_extensions=(".h", ".hpp", ...), impl_extensions=(".cpp", ...))` 自動建立 `group_key="pair:engine::core::Engine::Step"` 與 `DECLARES` 合成邊（`include/engine.hpp::core::Engine::Step -> src/engine.cpp::core::Engine::Step`）。

## 3. 場景 `S03`：雙層 Grammar `.regions.scm` 通用區段擷取與 `inline_content` 片段解析

### ① 雙層 Markdown `.regions.scm` 擷取（區塊層 ＋ 行內層 + `parent_index`）

內建 `markdown` 於 `ast/contributes/ast.json` 宣告主區塊層 `grammar: "tree_sitter_markdown"` 與行內層 `inline: InlineGrammarSpec(grammar="tree_sitter_markdown:inline_language", ...)`。查詢檔使用通用 Capture 約定：

```scheme
;; markdown.regions.scm (區塊層)
(minus_metadata) @region.frontmatter

(fenced_code_block
  (info_string (language) @attr.info_string)?
  (code_fence_content) @span.content
) @region.fenced_code_block

(list_item
  (task_list_marker_unchecked) @region.task_checkbox
  (#set! attr.state " ")
) @region.list_item

(list_item
  (task_list_marker_checked) @region.task_checkbox
  (#set! attr.state "x")
) @region.list_item
```

```scheme
;; markdown.inline.regions.scm (行內層，獨立對區塊內 inline 節點編譯執行)
(code_span) @region.code_span
(inline_link (link_destination) @region.link_destination)
```

對以下記憶體內聯文本呼叫 `AST_QUERY_REGIONS_REF`（全程零磁碟 I/O、零 `post_parse_tasks` 觸發）：

```python
from core.surface.sdk import TaskContext
from yscb.ast.sdk import AST_QUERY_REGIONS_REF, FileParseItem, QueryRegionsInput


def inspect_markdown_regions(ctx: TaskContext) -> None:
    sample = (
        "---\ntitle: Demo\n---\n"
        "- [x] Verify `ScopedVfs.read_bytes` in [spec](./vfs.md)\n"
        "```python\ndef ping() -> int:\n    return 1\n```\n"
    )
    outcome = ctx.call(
        AST_QUERY_REGIONS_REF,
        QueryRegionsInput(
            items=(FileParseItem(target="inline_doc.md", inline_content=sample, language="markdown"),),
        ),
    )
    if not outcome.ok or outcome.value is None:
        return
    regions = outcome.value.results[0].regions
    # regions 依 (start_byte, -end_byte) 外層優先排序：
    # [0] kind="frontmatter",       span=L1-L3, parent_index=None
    # [1] kind="list_item",         span=L4-L4, parent_index=None
    # [2] kind="task_checkbox",     span=L4-L4 ("[x]"), attributes={"state": "x"}, parent_index=1
    # [3] kind="code_span",         span=L4-L4 ("`ScopedVfs.read_bytes`"), parent_index=1
    # [4] kind="link_destination",  span=L4-L4 ("./vfs.md"), parent_index=1
    # [5] kind="fenced_code_block", span=L5-L8, attributes={"info_string": "python", "content_start_byte": ..., "content_end_byte": ...}, parent_index=None
    _ = regions
```

### ② 抽出圍欄代碼塊轉餵 `AST_PARSE_FILES_REF` 免落檔核對語意指紋

呼叫端利用 `regions[5].attributes["content_start_byte" / "content_end_byte"]` 切出 Python 代碼字串後，直接以 `FileParseItem(target="inline_doc.md#fence_5", inline_content=py_code, language="python")` 呼叫 `AST_PARSE_FILES_REF`，取得 `CallableDetail(signature="def ping() -> int", return_type="int", arg_count=0)` 與去註解之 `semantic_hash`，全程不落地任何暫存檔。

## 4. 場景 `S04`：零特例自我注入與外部語言平權擴充

### ① 外部模組新增 Tree-sitter 語言（如 `module:wgsl-support`）

1. `wgsl-support/manifest.json` 宣告 `"venv_group": "ast"` 與 `"pip_dependencies": {"tree-sitter-wgsl": ">=0.1.0"}`，由 `Core 2.0` `packaging.env` 共用建置進 `ast` 環境。
2. `wgsl-support/contributes/ast.json` 純宣告式註冊，零 Python 膠水碼即可獲得 `outline`、`slice`、`find`、`callers` 全套能力：

```json
{
  "languages": {
    "wgsl": {
      "name": "WebGPU Shading Language",
      "extensions": [".wgsl"],
      "grammar": "tree_sitter_wgsl",
      "query_files": ["module://wgsl-support/assets/queries/wgsl.scm"],
      "region_query_files": ["module://wgsl-support/assets/queries/wgsl.regions.scm"]
    }
  }
}
```

### ② 非 Tree-sitter `parser_task` 與既有語言 `post_parse_tasks` 疊加

* **主解析器注入（`parser_task`）**：內建 `spice` 於 `ast/contributes/ast.json` 宣告 `"parser_task": "ast.parse_spice"`（接收 `CustomParseInput` 批次產出 `.subckt` / `.model` `SymbolNode` 與 `.include` / `X...` `RelationEdge`）；外部硬體網表或自訂協定模組以完全相同介面註冊自家解析 `@task`。
* **語意疊加精煉（`post_parse_tasks`）**：靜態檢查模組可向 `"python"` 附加 `post_parse_tasks: ["dev.extract_task_entrypoints"]`（接收 `PostParseRefineInput`），將帶 `@task` / `@on_event` 裝飾器的方法在 `CallableDetail.modifiers` 補上 `"exported"`（使 `find --orphans-only` 自動豁免框架入口），並將 `TaskRef("mod.fn", ...)` 字串轉為 `EdgeKind.REFERENCES` 邊；跑完後由 `AstService` 統一封裝 `decl_sig_hash`。

## 5. 場景 `S05`：統一選擇器消歧、C++ `::` 防撞與抽象多型展開

### ① `parse_selector` 確定性切分矩陣

| 輸入選擇器字串 | `kind_filter` | `file_prefix` | `qualified_name` | `param_types` | `ordinal` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `Outer::Inner::Step` | `None` | `None` | `"Outer::Inner::Step"` | `None` | `None` |
| `src/engine.cpp::Outer::Inner::Step` | `None` | `"src/engine.cpp"` | `"Outer::Inner::Step"` | `None` | `None` |
| `method Window.cs::UITK.Window.Open()` | `"method"` | `"Window.cs"` | `"UITK.Window.Open"` | `()` | `None` |
| `UITK.Window.Open(string, int)` | `None` | `None` | `"UITK.Window.Open"` | `("string", "int")` | `None` |
| `docs/spec.md::測試案例.輸入#2` | `None` | `"docs/spec.md"` | `"測試案例.輸入"` | `None` | `2` |

### ② 跨型別撞名歧義候選卡（`AMBIGUOUS` $\to$ `exit_code = 1`）

當工作區同時存在 `core/vfs.py::ScopedVfs.close` 與 `core/storage.py::ModuleDatabase.close` 時，直接執行裸短名查詢不作模糊猜測，回傳退出碼 `1` 與可直接複製的精確選擇器清單：

```text
$ yscb ast callers close
[AMBIGUOUS] Selector 'close' matched 2 unrelated symbols across types/files (exit_code=1):
  - core/storage.py::ModuleDatabase.close() [L214-L238] (method, public)
  - core/vfs.py::ScopedVfs.close() [L280-L294] (method, public)
Hint: Re-run with an explicit scope or file prefix, e.g. 'ModuleDatabase.close' or 'core/vfs.py::ScopedVfs.close'.
```

### ③ `callees` 命中抽象介面時自動附註具象覆寫實作

當 `OrderService.checkout` 呼叫抽象介面 `PaymentGateway.charge` 時，Pass 3 `CompiledDag.descendants` 自動展開所有具象子類覆寫點，防止呼叫鏈斷在介面層：

```text
$ yscb ast callees OrderService.checkout
Seed: billing/service.py::OrderService.checkout(Cart) [L42-L79] (gen=14)
  [depth=1] billing/gateway.py
    L18: PaymentGateway.charge(Decimal) -> Receipt [calls @ service.py:L61 `return self._gw.charge(total)`] (abstract)
      [Implementations: 2]
        - billing/stripe_gw.py::StripeGateway.charge(Decimal) [L29-L58]
        - billing/mock_gw.py::MockGateway.charge(Decimal) [L14-L22]
```

## 6. 場景 `S06`：兩段式增量重連與斷鏈／歧義自動癒合實錄

以下按時間軸展示兩段式增量重連如何兼顧日常 `< 5 ms` 極速反應與 100% `--rebuild` 數學等價性：

1. **`T0`（初始建庫，存在 1 條懸空斷鏈）**：
   * `app/runner.py` 寫了 `from app.metrics import record_latency` 與 `record_latency(ms)`，但 `app/metrics.py` 尚未建立 `record_latency`。
   * `yscb ast sync` 完成建庫（`gen=1`）：`app/runner.py` 該呼叫邊存入 `edges` 為 `resolution_status='unresolved', target_id=NULL, target_file=NULL`。
2. **`T1`（修改 `app/runner.py` 函式內部實作與註解，未改簽名與匯入）**：
   * 執行查詢或同步時：無增刪檔（$A = R = \emptyset$），重解析 `app/runner.py` 後 `decl_sig_hash` 與舊值相等 $\implies$ 命中 **`body_only` 快路徑（耗時 `3.1 ms`）**。
   * 僅更新 `app/runner.py` 單檔之 `files`、`symbols` 與 `edges(source_file='app/runner.py')`；全倉其餘檔案 100% 零讀取、零寫入（`gen=2`）。
3. **`T2`（於 `app/metrics.py` 新增公開函式 `def record_latency(ms: float) -> None`）**：
   * `app/metrics.py` 之 `decl_sig_hash` 改變 $\implies$ 進入 **`contract_relink` 路徑**：
     * **僅對 `app/metrics.py` 1 個檔案執行 Tree-sitter 解析**；
     * `app/runner.py` 與其餘未改檔完全免重解析，直接自 SQLite 投影輕量符號頭、`raw_imports_json` 與 `is_synthetic=0 AND target_ord=0` 原邊執行記憶體 Pass 1～4；
     * `app/runner.py` 原本 `target_file=NULL` 的 `UNRESOLVED` 邊在 Pass 2 + Pass 4 中**自動癒合為 `RESOLVED -> app/metrics.py::record_latency`**！
     * **SQLite 差量寫回**：比對全倉各檔邊指紋，發現僅 `app/metrics.py` 與 `app/runner.py` 兩檔邊集合改變，`WriteTransaction` 僅改寫這 2 檔的 `edges` 資料列（`rewritten_edge_files=2`，`gen=3`），並發射 `AST_INDEX_UPDATED_EVENT(action="synced", ast_generation=3, updated_files=("app/metrics.py",))`。

## 7. 場景 `S07`：零鎖重入併發協調與三態智慧追平

1. **小批改碼後立即驗收（髒檔數 `2 <= 5`，零陳舊幻覺、零鎖重入衝突）**：
   * Agent 剛改完 2 個 `.py` 檔，下一秒立即執行 `yscb ast callers ScopedVfs.read_bytes`。
   * `ast.callers` 本身宣告 `lock=None`（未持有 `ast:db` 鎖），透過 `SpaceClient.diff(space_id, consumer="ast")` 計算未確認差異檔數發現 `pending_dirty_files == 2 <= auto_sync_max_dirty_files (5)`，遂安全呼叫 `ctx.call(AST_SYNC_REF)`（取得 `lock="ast:db", concurrency=PREEMPT`），幾毫秒內完成追平並釋放寫鎖，接著開啟 `db.read_snapshot()` 回傳最新 `gen=4, is_stale=False` 結果，全程零 `ILLEGAL_LOCK_REENTRANCY`。
2. **大規模切分支背景建圖期間之前景查詢（髒檔數 `180 > 5`）**：
   * 開發者執行 `git switch feature/big-refactor` 異動 180 個檔案；常駐 Daemon 收到 `SPACE_UPDATED_EVENT`（`background_only=True`），於背景啟動 `_bg_sync`（`DAEMON_ONLY`, `lock="ast:db"`, `PREEMPT`）。
   * 背景建圖進行至一半時，使用者於終端執行 `yscb ast find MountEntry`（未加 `--sync`）：因查詢端 `lock=None` 且 `180 > 5`，**完全不等待背景寫鎖**，直接透過 SQLite WAL `db.read_snapshot()` 秒回 `gen=4` 快照，並於首行醒目提示：

```text
[STALE SNAPSHOT: gen=4, 180 dirty files pending; pass --sync to catch up]
Matched 1 symbol (gen=4):
  core/vfs/mount.py
    L14-L48: class MountEntry (public) — Immutable scheme mount descriptor in UriMountTable.
```

   * 若使用者改下 `yscb ast find MountEntry --sync`，則內部呼叫 `ast.sync`（`FOREGROUND` + `PREEMPT`），透過 `CancellationToken` 立即中止並回滾背景未提交之背景 `PREEMPT` 批次，由前景獨佔完成追平後回傳最新 `gen=5`。

## 8. 場景 `S08`：靜態架構體檢、懸空錯誤呼叫攔截與刪碼全引用防線

### ① 巨型方法體檢與零外部入邊孤兒篩選（`ast find`）

```text
# 1. 找出超過 80 行之巨型程式碼符號
$ yscb ast find --min-lines 80 -k method
Matched 2 symbols (gen=5):
  core/execution/coordinator.py
    L710-L812 (103 lines): method ResourceCoordinator.acquire(self, spec: ResourceAcquireSpec) -> AcquireHandle (public)
  core/metadata/codec.py
    L310-L398 (89 lines): method DataclassCodec.decode(self, cls: type[T], raw: JsonValue) -> T (public)

# 2. 篩選零外部入邊之疑似死碼（自動排除 is_exported=1 公開匯出入口，且不把遞迴自呼叫誤當成有外部呼叫者）
$ yscb ast find --orphans-only
Matched 1 symbol (gen=5):
  core/vfs/legacy_helper.py
    L12-L39 (28 lines): function _normalize_legacy_drive_letter(raw: str) -> str (protected)
```

### ② 靜態攔截重構漏改之懸空錯誤呼叫（`traverse --status-filter unresolved`）

重構將 `LifoResourceStack.close_all` 改名為 `close_all_lifo` 後，無須執行程式即可靜態揪出全倉漏改呼叫點：

```text
$ yscb ast traverse LifoResourceStack -d in --status-filter unresolved
Unresolved incoming/outgoing edges check (gen=5):
  [unresolved] core/execution/worker.py::WorkerHost.shutdown [L142]
    calls `self._stack.close_all()` -> target_expr='self._stack.close_all' (status=unresolved)
```

### ③ 刪除疑似死碼前之跨空間全引用防線（`ast refs`）

刪除 `_normalize_legacy_drive_letter` 前執行 `yscb ast refs`，一次檢查跨 `source`、`tests` 與規格文檔（`is_code_domain=False` 之 `REFERENCES` 邊）是否仍有殘留引用：

```text
$ yscb ast refs _normalize_legacy_drive_letter
Seed: core/vfs/legacy_helper.py::_normalize_legacy_drive_letter(str) [L12-L39] (gen=5)
  [depth=1] docs/vfs_design_notes.md [references]
    L84: section `2.3 Windows 路徑相容歷史` -> references `_normalize_legacy_drive_letter`
```
