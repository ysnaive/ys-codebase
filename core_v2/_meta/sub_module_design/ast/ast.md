# 子模組架構設計規格：`ast 2.0`（零特例多語言語法樹、L0 雙原語提取、SQLite WAL 五表確定性符號圖譜與讀碼門面）

> **所屬功能域**：`獨立唯讀靜態語法與符號圖譜引擎模組 (core_v2/yscb/source/ast/)`
>
> **模組類型**：`Tier 1`（依賴預編譯 `tree-sitter` 與各語言 Grammar binary wheels，由 `packaging.env` 建置不可變 `.venv`；正式移除 `networkx`、`pickle` 與執行期 `pip`）
>
> **依賴上限（Allowed Imports）**：`core.surface.sdk`、`core.surface.sdk.advanced`、Python 3.11+ 標準庫及 `manifest.json` 宣告之 `tree_sitter*` 套件（零內部 `core.*` 豁免、零自管鎖、零裸檔案 I/O、零檔案編輯寫入原語）
>
> **狀態**：`Prototype Draft — v2.0 Finalized Pre-Implementation SSOT`

## 1. 模組定位與五大架構不變量

`ast 2.0` 為運行於 `Core 2.0` 微內核之通用、零領域偏見的**純唯讀靜態語法結構與跨檔確定性符號圖譜引擎**。全模組嚴格維持上游靜態分析純淨性：不夾帶任何位元組編輯／檔案改寫工具、不耦合任何特定下游業務語法或全文檢索模型，專注提供毫秒級語法區段擷取、無損部位切片與全倉語意關係查詢。

1. **`[DN-AST-01]` 標準庫防遮蔽與嚴格單向套件拓撲**：

   * `core_v2/yscb/source/ast/` **根目錄嚴禁放置 `__init__.py`，且嚴禁建立名為 `ast/` 的子目錄**，防止 Tier 1 Worker 或測試沙盒將模組根目錄加入 `sys.path` 時遮蔽 Python 標準庫 `import ast`。

   * 根目錄僅放置純契約單一真理門面 `sdk.py`（由微內核掛載為 `yscb.ast.sdk`）與宣告式薄路由入口 `module_entry.py`；全數內部實作封裝於 `ast_engine/` 子套件，由 `ast_engine/models.py` 反向重匯出 `yscb.ast.sdk` 以確保跨層型別身分 100% 同一。

2. **零內核語言特判與 100% 自我注入平權擴充**：

   * 引擎內核嚴禁硬編碼任何 `if language == "..."` 或封閉方言白名單；內建 10 種格式（`python`、`csharp`、`cpp`、`c`、`typescript`、`javascript`、`markdown`、`html`、`css`、`spice`）100% 透過 `ast/contributes/ast.json` 走公開 `LanguageSpec` 契約（Tree-sitter 雙層 Grammar + `.scm` 規則，或批次 `@task` 解析／後處理鉤子）自我注入，外部擴充模組享有完全對稱之擴充能力。

3. **L0 雙原語正交分離與角色化零死槽 Payload**：

   * 徹底刪除 1.x 遺留雙軌結構（`UnifiedSymbol`、`MemberInfo`、`SymbolCallSite`、`SemanticBundle`、`ASTSnapshot`、`ProvenanceStep` 與 `_cached_dict` 動態偷寫狀態），所有解析器原生直出不可變 `FileSymbolGraph`。

   * **`SymbolNode`** 表達具階層作用域與跨檔可連結身份的具名宣告，採用**最小通用骨架 ＋ 按角色分流之強型別 `SymbolDetail`（`CallableDetail` / `TypeDetail` / `ValueDetail` / `SectionDetail`）**，徹底消滅跨語言閒置空槽、稀疏布林旗標群與無型別 `facets` 字典；物理部位切片座標 `parts` 僅於 L0 按需填充，不寫入 L1 資料庫。

   * **`SyntaxRegion`** 於 L0 表達無名稱 CST 結構區段（註解、字串字面量、圍欄代碼塊、行內反引號、表格、勾選框、連結目標、Frontmatter 等），100% 由 `.regions.scm` Capture 命名約定通用驅動，不進入 L1 符號表。

4. **L0 / L1 嚴格物理分離、零鎖重入快照讀與兩段式等價重連**：

   * **L0（無狀態即時解析與切片層）**：直接經 `ScopedVfs` 讀取目標檔案或接收記憶體 `inline_content` 單次解析，**永不觸發全倉同步或等待 L1 寫鎖**。`ast.outline`（預設 `merged=False`）僅於 `index.db` 已存在時以零鎖 `SnapshotReader` 附註 `[Partial Siblings]`；`ast.slice_parts` 對 `<path>::<fqn>` 目標 100% 走純 L0 即時解析切片。

   * **L1（SQLite WAL 五表確定性圖譜層）**：持久化於 `storage.local://ast/index.db`。維持零啟發式 4-Pass 確定性連結（同體折疊 $\to$ 匯入與多跳 Barrel 定點收斂 $\to$ `compile_dag` 無環 Type DAG $\to$ 四階作用域瀑布消歧），並收斂為 **100% 與全量重建數學等價之兩段式增量重連**（`< 5 ms` `body_only` 函式體快路徑 ＋ 免重解析源碼之 `contract_relink` 全圖重連與 SQLite 差量寫回）。

5. **預設程式碼邊分流、高信噪比渲染與三態智慧追平**：

   * 程式碼邊與標記引用邊共存於 `edges` 表，`callers` / `callees` / `impact` 預設僅遍歷程式碼執行與型別邊（保留 `source_id == target_id` 遞迴自呼叫邊），顯式指定 `--include-refs` 或 `refs` 時才納入跨空間 `references` 邊。

   * L1 查詢任務本身宣告 `lock=None`，在髒檔數 `1..auto_sync_max_dirty_files`（預設 `5`）或冷啟動時無重入衝突地呼叫 `ast.sync`（`PREEMPT`）微秒級追平；大規模改檔背景建圖期間則直接透過 `SnapshotReader` 秒回已提交快照並標示 `is_stale=True`。

### 模組目錄與單向依賴分層拓撲

```mermaid
graph TD
    SDK["sdk.py (yscb.ast.sdk 純唯讀契約 SSOT)"]
    MODELS["ast_engine/models.py (唯一型別身分反向重匯出)"]
    ENTRY["module_entry.py (AstModule / @task / @on_event 薄路由)"]
    ENG["ast_engine/engine.py (AstService L0/L1 協調核)"]
    L0["ast_engine/parsers/ & slicer.py (通用 Tree-sitter 雙層驅動、內建自注入解析器與切片器)"]
    L1["ast_engine/linker.py & selector.py (4-Pass 確定性連結、兩段式重連與選擇器)"]
    DB["ast_engine/store.py (ModuleDatabase SQLite WAL 五表持久化與差量寫回)"]
    REG["ast_engine/grammar_registry.py (Contributes 2.0 語言聚合與唯讀 Grammar 載入)"]

    MODELS --> SDK
    ENTRY --> MODELS
    ENTRY --> ENG
    ENG --> L0
    ENG --> L1
    ENG --> DB
    DB --> L1
    L1 --> L0
    L0 --> REG
    L1 --> REG
```

標準目錄佈局（`core_v2/yscb/source/ast/`）：

* `manifest.json`：`schema_version: 2`，`entry: "module_entry.py"`，`venv_group: "ast"`，宣告 `dependencies: {"core": ">=2.0.0.0"}` 與 `pip_dependencies`（`tree-sitter` 及 7 套官方 `tree-sitter-*` binary wheels，零 `networkx`）。

* `sdk.py`：全模組公開唯讀 DTO、`ExtensionPointSpec` 組件、`AstConfig`、統一選擇器 `parse_selector`、10 支正交 `TaskRef` 與 `AST_INDEX_UPDATED_EVENT` 唯一定義處。

* `module_entry.py`：`AstModule(Module)` 宣告 L0 / L1 公開 `@task`、5 支 CLI 語意薄入口、自注入非 Tree-sitter 解析／精煉内部 `@task` 與 `@on_event(SPACE_UPDATED_EVENT)` 背景同步綁定。

* `contributes/ast.json`（內建 10 大語言零特例自我注入配置）、`contributes/agents-workflow.json`（向說明插槽貢獻用法指南）、`configurable/config.project.json.tmpl`。

* `assets/queries/*.scm`：各內建語言之符號／匯入／呼叫提取 `*.scm` 與無名語法區段 `*.regions.scm`（含 Markdown 區塊層與行內層分離查詢檔）。

* `ast_engine/`：內部實作套件（`__init__.py`、`models.py`、`grammar_registry.py`、`slicer.py`、`selector.py`、`store.py`、`linker.py`、`engine.py`、`parsers/*`）。

* `tests/`：三層沙盒測試套件（`LogicalTestFixture` / `WorkspaceTestFixture` / `CleanRoomTestFixture`）。

## 2. `Contributes 2.0` 零特例語言擴充與組態契約

### 2.1 `ExtensionPointSpec` 強型別語言擴充規格（`contributes/ast.json`）

徹底廢除 1.x `contributes/_format.json`、`importlib` 動態載入外部私有 Python 類別、以及 `on_register_ast_spaces` / `ast.storage://` / `ast.cache://` 舊機制。語言字典鍵名 `languages[lang_id]` 即唯一語言識別碼（不於結構內重複宣告 `id`），所有可見度推導、類別外限定定義、檔尾容器、雙層行內 Grammar、同體折疊與接收者別名全數收斂為正交宣告式子規格：

```python
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Annotated, Final, Optional

from core.surface.sdk import ContribField, ExtensionPointSpec, MergeStrategy, SemanticUri
from core.surface.sdk.advanced import TaskId


@dataclass(frozen=True, slots=True)
class InlineGrammarSpec:
    """雙層語法之行內層配置（獨立編譯行內 .scm，避免與區塊層節點型別表衝突）。"""

    grammar: str
    query_files: Annotated[
        tuple[SemanticUri, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Inline-layer symbol/edge .scm query URIs"),
    ] = ()
    region_query_files: Annotated[
        tuple[SemanticUri, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Inline-layer SyntaxRegion .regions.scm query URIs"),
    ] = ()


@dataclass(frozen=True, slots=True)
class VisibilityRulesSpec:
    """通用宣告式可見度推導規則（消除特定語言硬編碼分支）。"""

    default_top_level: str = "public"
    default_by_parent_kind: Annotated[
        Mapping[str, str],
        ContribField(merge=MergeStrategy.MERGE, description="Default member visibility keyed by enclosing symbol kind"),
    ] = field(default_factory=dict)
    sibling_access_node: str = ""
    prefix_rules: Annotated[
        Mapping[str, str],
        ContribField(merge=MergeStrategy.MERGE, description="Leading name prefix -> visibility mapping"),
    ] = field(default_factory=dict)
    preserve_dunder_public: bool = False


@dataclass(frozen=True, slots=True)
class ScopeRulesSpec:
    """通用作用域分隔、類別外限定名稱拆解與檔尾容器包覆規則。"""

    separator: str = "."
    out_of_line_qualified_defs: bool = False
    eof_container_nodes: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="CST node types whose scope extends to EOF"),
    ] = ()


@dataclass(frozen=True, slots=True)
class ReceiverAliasesSpec:
    """接收者語意別名宣告（供 L0 預扣顯式接收者實參數與 L1 Pass 4 成員派發共用）。"""

    self_aliases: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Aliases referring to current enclosing type"),
    ] = ()
    super_aliases: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Aliases referring strictly to base type ancestors"),
    ] = ()


@dataclass(frozen=True, slots=True)
class SymbolFoldingSpec:
    """跨檔同體宣告折疊與標頭實作配對規則。"""

    partial_modifier: str = ""
    header_extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Declaration/header file extensions"),
    ] = ()
    impl_extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Implementation file extensions"),
    ] = ()


@dataclass(frozen=True, slots=True)
class LanguageSpec:
    """單一語言或結構方言之零特例宣告式擴充規格。"""

    name: str = ""
    extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Lowercase extensions with leading dot; empty for inline-only dialects"),
    ] = ()
    is_code_domain: bool = True
    spaces: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Optional core.space filter; empty applies workspace-wide"),
    ] = ()
    grammar: str = ""
    grammar_by_extension: Annotated[
        Mapping[str, str],
        ContribField(merge=MergeStrategy.MERGE, description="Per-extension '<pkg>[:<entry_fn>]' override such as .tsx"),
    ] = field(default_factory=dict)
    query_files: Annotated[
        tuple[SemanticUri, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Primary symbol/import/edge .scm query URIs"),
    ] = ()
    region_query_files: Annotated[
        tuple[SemanticUri, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Primary SyntaxRegion .regions.scm query URIs"),
    ] = ()
    inline: Optional[InlineGrammarSpec] = None
    visibility_rules: VisibilityRulesSpec = field(default_factory=VisibilityRulesSpec)
    scope_rules: ScopeRulesSpec = field(default_factory=ScopeRulesSpec)
    barrel_filenames: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Package barrel filenames such as __init__.py or index.ts"),
    ] = ()
    receiver_aliases: ReceiverAliasesSpec = field(default_factory=ReceiverAliasesSpec)
    symbol_folding: SymbolFoldingSpec = field(default_factory=SymbolFoldingSpec)
    parser_task: Optional[TaskId] = None
    post_parse_tasks: Annotated[
        tuple[TaskId, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Additive batch post-parse FileSymbolGraph refinement TaskIds"),
    ] = ()


@dataclass(frozen=True, slots=True)
class AstContributesSpec:
    """module:ast 聚合後之強型別擴充點快照（由雙扁平擴充點 spaces + languages 組裝；零預設空間，由下游專案或模組按需貢獻）。"""

    spaces: tuple[str, ...] = ()
    languages: Mapping[str, LanguageSpec] = field(default_factory=dict)


AST_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="spaces",
        payload_type=tuple[str, ...],
        merge_strategy=MergeStrategy.EXTEND,
        description="Workspace core.space IDs indexed by L1 symbol graph (normalized with leading '/' if bare).",
    ),
    ExtensionPointSpec(
        name="languages",
        payload_type=dict[str, LanguageSpec],
        merge_strategy=MergeStrategy.MERGE,
        description="Registered polyglot grammars, SyntaxRegion .scm queries, post-parse hooks, and linking rules.",
    ),
)
```

* **雙軌對稱擴充與內建 10 格式自我注入**：
  1. **Tree-sitter 宣告軌**：`grammar` 採用 `"<python_pkg>[:<entry_fn>]"` 語法（省略 `:<entry_fn>` 時預設呼叫 `.language()`，透過 `inspect.getattr_static` 靜態解析入口函式並統一經 `tree_sitter.QueryCursor` 執行查詢）。內建 `python`、`csharp`、`cpp`（含 `.h` 相容超集）、`c`（保留 `.h` $\leftrightarrow$ `.c` 折疊配對）、`typescript`（`grammar="tree_sitter_typescript:language_typescript"` 且 `grammar_by_extension={".tsx": "tree_sitter_typescript:language_tsx"}`）、`javascript` 與 `markdown`（掛載 `inline=InlineGrammarSpec(grammar="tree_sitter_markdown:inline_language", ...)` 與 `post_parse_tasks=(TaskId("ast.refine_markdown"),)`）全數經 `ast/contributes/ast.json` 註冊。外部模組新增任意 Tree-sitter 語言時，僅需於 `manifest.json` 設定 `venv_group: "ast"` 並宣告對應 `tree-sitter-*` wheel 與 `.scm` 查詢檔。
  2. **非 Tree-sitter 主解析軌（`parser_task`）**：內建 `html`、`css`、`spice` 不設引擎特判，統一於 `ast/contributes/ast.json` 綁定 `ast.parse_html`、`ast.parse_css`、`ast.parse_spice` 三支 `cli=None`（僅供 SDK 呼叫）之批次 `@task`；外部自訂 DSL 模組使用完全相同之 `parser_task` 契約注入。
  3. **多模組非侵入語意疊加軌（`post_parse_tasks` 三道護欄）**：支援多個模組在既有語言上附加單檔語意精煉（如篩選結構化文件引用邊、識別框架裝飾器標記 `exported` 或補邊），並嚴守三道護欄：① `ast.query_regions` 快路徑完全跳過 `post_parse_tasks`；② 僅於建構 `FileSymbolGraph` 時按模組依賴拓撲序單次批次調用；③ 所有 `post_parse_tasks` 完成後才由 `AstService` 封裝計算 `decl_sig_hash`。
* **`.regions.scm` 通用擷取約定**：
  * `@region.<kind>`：提取匹配 CST 節點生成 `SyntaxRegion(kind="<kind>", span=...)`。
  * 同 Pattern 內選配子捕獲：`@attr.<key>` 將子節點去頭尾空白文字寫入 `attributes["<key>"]`；`@span.<key>` 將子節點起訖位元組寫入 `attributes["<key>_start_byte"]` 與 `attributes["<key>_end_byte"]`；`#set! attr.<key> "<val>"` 寫入常數屬性。
  * 單檔結果統一按 `(span.start_byte, -span.end_byte)` 外層優先排序，並以單趟堆疊演算法填入直接外層之 `parent_index`。

### 2.2 強型別模組組態契約 `AstConfig`（`config://ast`）

```python
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AstConfig:
    """config://ast 強型別組態契約。"""

    default_spaces: tuple[str, ...] = ()
    auto_sync_max_dirty_files: int = 5
    max_batch_size: int = 256
    max_traverse_depth: int = 16
    max_traverse_nodes: int = 2000
```

## 3. 公開純唯讀契約門面 `yscb.ast.sdk`（`core_v2/yscb/source/ast/sdk.py`）

`sdk.py` 僅匯入 Python 3.11+ 標準庫與 `core.surface.sdk`（零檔案修改原語、零 `Any`），匯出唯讀座標 `Span`、L0 雙原語模型（角色化 `SymbolDetail` + `SyntaxRegion`）、0-I/O 統一選擇器解析器 `parse_selector`、自訂解析批次鉤子 DTO、10 支正交 `TaskRef` 與 `AST_INDEX_UPDATED_EVENT`：

```python
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Annotated, Final, Literal, Optional, TypeAlias

from core.surface.sdk import (
    Arg,
    EventMetadata,
    ExitCodeProvider,
    HumanRenderable,
    Option,
    TaskRef,
    define_event,
)

JsonScalar: TypeAlias = str | int | float | bool | None
VisibilityFilter: TypeAlias = Literal["public", "non-private", "protected", "internal", "private"]
BindingFilter: TypeAlias = Literal["static", "non-static"]
MemberCategoryFilter: TypeAlias = Literal["methods", "fields", "types"]

_KIND_ALIASES: Final[Mapping[str, str]] = {
    "cls": "class",
    "class": "class",
    "struct": "struct",
    "iface": "interface",
    "interface": "interface",
    "enum": "enum",
    "type": "type_alias",
    "type_alias": "type_alias",
    "fn": "callable",
    "func": "callable",
    "def": "callable",
    "function": "function",
    "meth": "method",
    "method": "method",
    "ctor": "constructor",
    "constructor": "constructor",
    "prop": "property",
    "property": "property",
    "field": "field",
    "const": "constant",
    "constant": "constant",
    "var": "variable",
    "variable": "variable",
    "event": "event",
    "macro": "macro",
    "sec": "section",
    "section": "section",
    "subckt": "subcircuit",
    "subcircuit": "subcircuit",
    "model": "model",
}
_ORDINAL_TAIL_RE: Final[re.Pattern[str]] = re.compile(r"^(.*)#([1-9][0-9]*)$")


class SlicePartKind(Enum):
    """無損唯讀源碼部位切片槽位枚舉（含動態折疊子成員實作體之 SKELETON 視圖）。"""

    OUTER = "outer"
    NAME = "name"
    SIGNATURE = "signature"
    PARAMETERS = "parameters"
    RETURN_TYPE = "return_type"
    DOC = "doc"
    BODY = "body"
    SKELETON = "skeleton"


class EdgeKind(Enum):
    """統一有向語意關聯邊種類（7 種正交分類）。"""

    CALLS = "calls"
    IMPORTS = "imports"
    INHERITS = "inherits"
    IMPLEMENTS = "implements"
    REFERENCES = "references"
    DECLARES = "declares"
    MERGES_WITH = "merges_with"


class ResolutionStatus(Enum):
    """確定性符號與關聯邊消歧狀態（零啟發式模糊猜測）。"""

    RESOLVED = "resolved"
    OVERLOAD_GROUP = "overload_group"
    AMBIGUOUS = "ambiguous"
    EXTERNAL = "external"
    UNRESOLVED = "unresolved"
    NOT_FOUND = "not_found"


class TraverseDirection(Enum):
    """有向圖遍歷方向。"""

    IN = "in"
    OUT = "out"
    BOTH = "both"


@dataclass(frozen=True, slots=True)
class Span:
    """UTF-8 位元組 [start_byte, end_byte) 半開區間與 1-based [start_line, end_line] 閉區間唯讀座標。

    建構規則：當節點尾端含換行符使 Tree-sitter end_point 落在下一行 column == 0（且 end_byte > start_byte）時，
    統一將 (end_line, end_col) 收斂回前一行行尾，確保 line_count 與編輯器真實行號 100% 一致。
    """

    start_byte: int
    end_byte: int
    start_line: int
    start_col: int
    end_line: int
    end_col: int

    @property
    def line_count(self) -> int:
        return max(1, self.end_line - self.start_line + 1)

    def contains(self, other: Span) -> bool:
        return self.start_byte <= other.start_byte and other.end_byte <= self.end_byte

    def union(self, other: Span) -> Span:
        if self.start_byte < other.start_byte:
            sb, sl, sc = self.start_byte, self.start_line, self.start_col
        elif other.start_byte < self.start_byte:
            sb, sl, sc = other.start_byte, other.start_line, other.start_col
        else:
            sb, sl = self.start_byte, min(self.start_line, other.start_line)
            sc = min(self.start_col, other.start_col) if self.start_line == other.start_line else (
                self.start_col if self.start_line < other.start_line else other.start_col
            )
        if self.end_byte > other.end_byte:
            eb, el, ec = self.end_byte, self.end_line, self.end_col
        elif other.end_byte > self.end_byte:
            eb, el, ec = other.end_byte, other.end_line, other.end_col
        else:
            eb, el = self.end_byte, max(self.end_line, other.end_line)
            ec = max(self.end_col, other.end_col) if self.end_line == other.end_line else (
                self.end_col if self.end_line > other.end_line else other.end_col
            )
        return Span(sb, eb, sl, sc, el, ec)

    def slice_bytes(self, source: bytes) -> bytes:
        sb = max(0, min(self.start_byte, len(source)))
        eb = max(sb, min(self.end_byte, len(source)))
        return source[sb:eb]

    def slice_text(self, source: bytes, encoding: str = "utf-8") -> str:
        return self.slice_bytes(source).decode(encoding, errors="replace")


@dataclass(frozen=True, slots=True)
class SyntaxRegion:
    """L0 無名 CST 結構區段（由 .regions.scm 通用擷取，按外層優先排序，不進入 L1 符號表）。"""

    kind: str
    span: Span
    attributes: Mapping[str, JsonScalar] = field(default_factory=dict)
    parent_index: Optional[int] = None


# --- 角色化零死槽 SymbolDetail 子 Payload ---


@dataclass(frozen=True, slots=True)
class CallableDetail:
    """可呼叫符號專屬契約（function / method / constructor；arg_count 已預扣顯式 self/cls 接收者）。"""

    detail_kind: Literal["callable"] = "callable"
    signature: str = ""
    return_type: str = ""
    arg_count: int = 0
    visibility: str = "public"
    modifiers: tuple[str, ...] = ()
    decorators: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TypeDetail:
    """型別容器專屬契約（class / struct / interface / enum / type_alias）。"""

    detail_kind: Literal["type"] = "type"
    signature: str = ""
    bases: tuple[str, ...] = ()
    visibility: str = "public"
    modifiers: tuple[str, ...] = ()
    decorators: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ValueDetail:
    """值與成員欄位專屬契約（field / property / constant / variable / event）。"""

    detail_kind: Literal["value"] = "value"
    type_expr: str = ""
    visibility: str = "public"
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SectionDetail:
    """結構化文件章節專屬契約（如 Markdown H1..H6 section）。"""

    detail_kind: Literal["section"] = "section"
    level: int = 1


# DataclassCodec.encode 恆序列化輸出 detail_kind 鑑別欄位，確保多 dataclass Union 往返精確匹配
SymbolDetail: TypeAlias = CallableDetail | TypeDetail | ValueDetail | SectionDetail


@dataclass(frozen=True, slots=True)
class SymbolNode:
    """具名語意符號節點（最小通用骨架 + 角色化 detail；id 對行號位移免疫，parts 僅於 L0 按需填充）。

    Canonical id 編碼規則：'{file_path}::{fqn}[({norm_param_types})][#{dup_ordinal}]'
    """

    id: str
    name: str
    scope_path: tuple[str, ...]
    fqn: str
    kind: str
    language: str
    span: Span
    doc_summary: str = ""
    semantic_hash: str = ""
    detail: Optional[SymbolDetail] = None
    parts: Mapping[str, Span] = field(default_factory=dict)
    children: tuple[SymbolNode, ...] = ()

    @property
    def file_path(self) -> str:
        return self.id.split("::", 1)[0] if "::" in self.id else ""


@dataclass(frozen=True, slots=True)
class ImportSpec:
    """純 L0 單檔匯入語法事實（flags 緊湊收納 'wildcard' | 'reexport' | 'type_checking' | 'local'）。"""

    local_alias: str
    target_expr: str
    span: Span
    relative_level: int = 0
    flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RelationEdge:
    """跨符號有向語意關聯邊（檔案級匯入目標統一編碼為 '{target_file}::__file__'）。"""

    source_id: str
    target_expr: str
    kind: EdgeKind
    span: Span
    arg_count: Optional[int] = None
    snippet: str = ""
    status: ResolutionStatus = ResolutionStatus.UNRESOLVED
    resolved_target_ids: tuple[str, ...] = ()

    @property
    def source_file(self) -> str:
        return self.source_id.split("::", 1)[0] if "::" in self.source_id else ""


@dataclass(frozen=True, slots=True)
class FileSymbolGraph:
    """單檔解析產出之不可變語意子圖與三顆正交雜湊指紋。"""

    file_path: str
    language: str
    content_hash: str
    decl_sig_hash: str
    semantic_hash: str
    module_doc_summary: str = ""
    is_barrel: bool = False
    exported_names: tuple[str, ...] = ()
    root_nodes: tuple[SymbolNode, ...] = ()
    imports: tuple[ImportSpec, ...] = ()
    outgoing_edges: tuple[RelationEdge, ...] = ()
    regions: tuple[SyntaxRegion, ...] = ()


# --- 跨層統一 0-I/O 符號選擇器解析器 ---


@dataclass(frozen=True, slots=True)
class ParsedSelector:
    """結構化符號選擇器解析結果：'[kind ] [file_or_uri::]qualified_name[(param_types)][#ordinal]'。"""

    raw: str
    qualified_name: str
    file_prefix: Optional[str] = None
    kind_filter: Optional[str] = None
    param_types: Optional[tuple[str, ...]] = None
    ordinal: Optional[int] = None


def parse_selector(expr: str) -> ParsedSelector:
    """確定性解析符號選擇器，自動區分檔案前綴 '::' 與 C++ 作用域 '::'。"""
    raw = expr.strip()
    if not raw:
        raise ValueError("Symbol selector cannot be empty")
    rest = raw
    kind_filter: Optional[str] = None
    if " " in rest:
        head, tail = rest.split(None, 1)
        mapped = _KIND_ALIASES.get(head.lower())
        if mapped is not None and tail.strip():
            kind_filter = mapped
            rest = tail.strip()
    ordinal: Optional[int] = None
    m_ord = _ORDINAL_TAIL_RE.match(rest)
    if m_ord is not None:
        rest = m_ord.group(1).strip()
        ordinal = int(m_ord.group(2))
    param_types: Optional[tuple[str, ...]] = None
    if rest.endswith(")") and "(" in rest:
        lpar = rest.rfind("(")
        inner = rest[lpar + 1 : -1].strip()
        rest = rest[:lpar].strip()
        param_types = () if not inner else tuple(p.strip() for p in inner.split(",") if p.strip())
    file_prefix: Optional[str] = None
    if "::" in rest:
        left, right = rest.split("::", 1)
        if "/" in left or "\\" in left or "://" in left or "." in left:
            file_prefix = left.replace("\\", "/").strip()
            rest = right.strip()
    if not rest:
        raise ValueError(f"Invalid symbol selector missing qualified name: {expr!r}")
    return ParsedSelector(
        raw=raw,
        qualified_name=rest,
        file_prefix=file_prefix,
        kind_filter=kind_filter,
        param_types=param_types,
        ordinal=ordinal,
    )


# --- 自訂解析與單檔後處理擴充鉤子批次 DTO ---


@dataclass(frozen=True, slots=True)
class CustomParseItem:
    """LanguageSpec.parser_task 單筆待解析檔案輸入。"""

    file_path: str
    language: str
    content: str
    content_hash: str
    include_parts: bool = False
    include_regions: bool = False
    region_kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CustomParseInput:
    """LanguageSpec.parser_task 批次輸入 DTO（輸出復用 ParseFilesOutput）。"""

    items: tuple[CustomParseItem, ...]


@dataclass(frozen=True, slots=True)
class PostParseRefineItem:
    """LanguageSpec.post_parse_tasks 單筆待精煉子圖輸入。"""

    file_path: str
    content: str
    graph: FileSymbolGraph


@dataclass(frozen=True, slots=True)
class PostParseRefineInput:
    """LanguageSpec.post_parse_tasks 批次輸入 DTO（輸出復用 ParseFilesOutput）。"""

    items: tuple[PostParseRefineItem, ...]


# --- L0 無狀態即時原語 DTO ---


@dataclass(frozen=True, slots=True)
class FileParseItem:
    """單筆待解析目標（支援 VFS URI/路徑，或直接傳入 inline_content + language 免落檔解析）。"""

    target: str
    inline_content: Optional[str] = None
    language: Optional[str] = None


@dataclass(frozen=True, slots=True)
class ParseFilesInput:
    """ast.parse_files 批次輸入 DTO。"""

    items: tuple[FileParseItem, ...]
    include_parts: bool = False
    include_regions: bool = False
    region_kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParseFilesOutput:
    """ast.parse_files 批次輸出 DTO。"""

    graphs: tuple[FileSymbolGraph, ...]
    errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class QueryRegionsInput:
    """ast.query_regions 批次無名語法區段查詢輸入 DTO（跳過符號樹與 post_parse_tasks）。"""

    items: tuple[FileParseItem, ...]
    kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FileRegionsResult:
    """單檔 SyntaxRegion 提取結果。"""

    target: str
    language: str
    content_hash: str
    regions: tuple[SyntaxRegion, ...]


@dataclass(frozen=True, slots=True)
class QueryRegionsOutput:
    """ast.query_regions 批次輸出 DTO。"""

    results: tuple[FileRegionsResult, ...]
    errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OutlineInput:
    """ast.outline 結構大綱輸入 DTO（預設 merged=False 純 L0 零索引阻塞）。"""

    files: Annotated[tuple[str, ...], Arg(summary="Target file path(s) or semantic URI(s)")]
    visibility: Annotated[
        Optional[VisibilityFilter],
        Option(short="v", summary="Filter by visibility"),
    ] = None
    binding: Annotated[
        Optional[BindingFilter],
        Option(short="b", summary="Filter static vs non-static"),
    ] = None
    kind: Annotated[
        Optional[MemberCategoryFilter],
        Option(short="k", summary="Filter category: methods | fields | types"),
    ] = None
    merged: Annotated[
        bool,
        Option(short="m", summary="Fold cross-file partial declarations via L1 snapshot"),
    ] = False
    doc: Annotated[
        bool,
        Option(summary="Include 1-line doc_summary (pass --no-doc to omit)"),
    ] = True


@dataclass(frozen=True, slots=True)
class PartialSiblingHint:
    """跨檔同體宣告姊妹檔座標提示。"""

    file_path: str
    start_line: int
    end_line: int
    member_count: int


@dataclass(frozen=True, slots=True)
class OutlineNode:
    """結構化大綱樹節點（緊湊 modifiers 取代稀疏布林群）。"""

    name: str
    fqn: str
    kind: str
    span: Span
    signature: str = ""
    doc_summary: str = ""
    visibility: str = "public"
    modifiers: tuple[str, ...] = ()
    children: tuple[OutlineNode, ...] = ()
    partial_siblings: tuple[PartialSiblingHint, ...] = ()


@dataclass(frozen=True, slots=True)
class FileOutline:
    """單一檔案大綱視圖。"""

    file_path: str
    language: str
    module_doc_summary: str = ""
    merged: bool = False
    nodes: tuple[OutlineNode, ...] = ()
    error: str = ""


@dataclass(frozen=True, slots=True)
class OutlineOutput(HumanRenderable, ExitCodeProvider):
    """ast.outline 批次大綱輸出 DTO。"""

    files: tuple[FileOutline, ...]

    def exit_code(self) -> int:
        return 1 if any(f.error for f in self.files) else 0

    def render_text(self) -> str:
        ...


@dataclass(frozen=True, slots=True)
class SlicePartsInput:
    """ast.slice_parts 無損部位切片輸入 DTO（帶檔案前綴走純 L0，純符號選擇器經 L1 定位後走 L0 切片）。"""

    targets: Annotated[
        tuple[str, ...],
        Arg(summary="One or more '<path>::<fqn>' (pure L0) or '<selector>' targets"),
    ]
    part: Annotated[
        SlicePartKind,
        Option(short="p", summary="Slot: outer | signature | doc | body | skeleton | name | parameters | return_type"),
    ] = SlicePartKind.OUTER
    raw: Annotated[
        bool,
        Option(summary="Output raw source without header or line-number ruler"),
    ] = False


@dataclass(frozen=True, slots=True)
class SlicedPartItem:
    """單一切片結果明細。"""

    target: str
    symbol_id: str
    file_path: str
    part: SlicePartKind
    span: Span
    content: str
    error: str = ""


@dataclass(frozen=True, slots=True)
class SlicePartsOutput(HumanRenderable, ExitCodeProvider):
    """ast.slice_parts 輸出 DTO（skeleton 折疊處自動跳回原檔真實 1-based 行號）。"""

    items: tuple[SlicedPartItem, ...]
    raw: bool = False

    def exit_code(self) -> int:
        return 1 if any(i.error for i in self.items) else 0

    def render_text(self) -> str:
        ...


# --- L1 全倉 SQLite WAL 圖譜原語 DTO ---


@dataclass(frozen=True, slots=True)
class SpaceIndexStats:
    """單一邏輯空間之 AST 索引水位與統計。"""

    space_id: str
    space_generation: int
    indexed_space_generation: int
    pending_dirty_files: int
    file_count: int
    symbol_count: int


@dataclass(frozen=True, slots=True)
class StatusInput:
    """ast.status 輸入 DTO。"""

    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Filter specific space IDs")] = ()


@dataclass(frozen=True, slots=True)
class StatusOutput(HumanRenderable):
    """ast.status O(1) 零鎖狀態快照輸出 DTO。"""

    ast_generation: int
    config_hash: str
    db_exists: bool
    is_stale: bool
    total_files: int
    total_symbols: int
    total_edges: int
    spaces: tuple[SpaceIndexStats, ...]
    available_grammars: tuple[str, ...]
    missing_grammars: tuple[str, ...] = ()

    def render_text(self) -> str:
        ...


@dataclass(frozen=True, slots=True)
class SyncInput:
    """ast.sync 顯式同步或全量重建輸入 DTO。"""

    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Specific space IDs to sync")] = ()
    rebuild: Annotated[bool, Option(summary="Force clean full rebuild of all indexed tables")] = False


@dataclass(frozen=True, slots=True)
class SyncOutput(HumanRenderable):
    """ast.sync 輸出 DTO（對應兩段式增量重連）。"""

    ast_generation: int
    relink_mode: Literal["noop", "body_only", "contract_relink", "rebuild"]
    parsed_files: int
    deleted_files: int
    rewritten_edge_files: int
    total_symbols: int
    total_edges: int
    elapsed_ms: float

    def render_text(self) -> str:
        ...


@dataclass(frozen=True, slots=True)
class CleanInput:
    """ast.clean 輸入 DTO（GATED + COLD_ONLY）。"""

    spaces: Annotated[
        tuple[str, ...],
        Option(short="s", summary="Specific spaces to purge; empty purges entire AST DB"),
    ] = ()


@dataclass(frozen=True, slots=True)
class CleanOutput(HumanRenderable):
    """ast.clean 輸出 DTO。"""

    purged_spaces: tuple[str, ...]
    db_removed: bool

    def render_text(self) -> str:
        ...


@dataclass(frozen=True, slots=True)
class ResolveInput:
    """ast.resolve 批次確定性符號選擇器定位輸入 DTO。"""

    selectors: tuple[str, ...]
    spaces: tuple[str, ...] = ()
    sync: bool = False


@dataclass(frozen=True, slots=True)
class ResolvedSelectorItem:
    """單一選擇器消歧結果（區分唯一命中、同名異載群組、跨型別歧義與查無目標）。"""

    selector: str
    status: ResolutionStatus
    targets: tuple[SymbolNode, ...] = ()
    ambiguous_candidates: tuple[SymbolNode, ...] = ()


@dataclass(frozen=True, slots=True)
class ResolveOutput:
    """ast.resolve 批次輸出 DTO。"""

    ast_generation: int
    is_stale: bool
    pending_dirty_files: int
    results: tuple[ResolvedSelectorItem, ...]


@dataclass(frozen=True, slots=True)
class QueryNodesInput:
    """ast.query_nodes / CLI 'ast find' 正交符號表檢索輸入 DTO。"""

    query: Annotated[str, Arg(summary="Symbol name, FQN prefix, or substring pattern (empty matches all)")] = ""
    files: Annotated[tuple[str, ...], Option(short="f", summary="Filter by exact relative file path(s)")] = ()
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Filter by space IDs")] = ()
    languages: Annotated[tuple[str, ...], Option(short="l", summary="Filter by language IDs")] = ()
    kinds: Annotated[tuple[str, ...], Option(short="k", summary="Filter by symbol kinds")] = ()
    visibility: Annotated[Optional[VisibilityFilter], Option(short="v", summary="Filter by visibility")] = None
    orphans_only: Annotated[
        bool,
        Option(summary="Return only 0-external-incoming-edge code symbols"),
    ] = False
    include_exported_orphans: Annotated[
        bool,
        Option(summary="When --orphans-only is set, also include exported symbols"),
    ] = False
    min_lines: Annotated[
        int,
        Option(summary="Filter symbols whose physical line count >= N"),
    ] = 0
    include_markup: Annotated[
        bool,
        Option(summary="Include non-code markup domain symbols (is_code_domain=False)"),
    ] = False
    sync: Annotated[bool, Option(summary="Force full catch-up sync before querying")] = False
    limit: Annotated[int, Option(summary="Maximum returned symbols (0 returns all matches)")] = 100
    offset: Annotated[int, Option(summary="Pagination offset")] = 0


@dataclass(frozen=True, slots=True)
class QueryNodesOutput(HumanRenderable):
    """ast.query_nodes / CLI 'ast find' 輸出 DTO。"""

    ast_generation: int
    is_stale: bool
    pending_dirty_files: int
    total_matched: int
    nodes: tuple[SymbolNode, ...]

    def render_text(self) -> str:
        ...


@dataclass(frozen=True, slots=True)
class TraverseEdgesInput:
    """ast.traverse_edges 統一有向圖多跳遍歷原語輸入 DTO（純 edge_kinds 正交控制，無重複布林旗標）。"""

    seeds: Annotated[tuple[str, ...], Arg(summary="One or more seed symbol selectors")]
    direction: Annotated[
        TraverseDirection,
        Option(short="d", summary="Traversal direction: in | out | both"),
    ] = TraverseDirection.IN
    edge_kinds: Annotated[
        tuple[EdgeKind, ...],
        Option(short="k", summary="Edge kinds to traverse"),
    ] = (EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.IMPLEMENTS)
    depth: Annotated[int, Option(summary="Maximum BFS hop depth")] = 1
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Restrict reached symbols to spaces")] = ()
    expand_overrides: Annotated[
        bool,
        Option(summary="Expand abstract/interface methods to concrete implementations"),
    ] = True
    status_filter: Annotated[
        Optional[ResolutionStatus],
        Option(summary="Optional edge status filter (e.g. 'unresolved' to audit broken calls)"),
    ] = None
    sync: Annotated[bool, Option(summary="Force full catch-up sync before traversal")] = False
    limit: Annotated[int, Option(summary="Maximum reached nodes")] = 200


@dataclass(frozen=True, slots=True)
class ReachedNodeLayer:
    """單一 BFS 跳數階層命中之符號清單。"""

    depth: int
    nodes: tuple[SymbolNode, ...]


@dataclass(frozen=True, slots=True)
class TraverseEdgesOutput(HumanRenderable, ExitCodeProvider):
    """ast.traverse_edges 與 5 支 CLI 語意拓撲子命令共用之輸出 DTO。"""

    ast_generation: int
    is_stale: bool
    pending_dirty_files: int
    resolution_status: ResolutionStatus
    seed_nodes: tuple[SymbolNode, ...]
    ambiguous_candidates: tuple[SymbolNode, ...] = ()
    layers: tuple[ReachedNodeLayer, ...] = ()
    edges: tuple[RelationEdge, ...] = ()
    polymorphic_implementations: Mapping[str, tuple[SymbolNode, ...]] = field(default_factory=dict)
    truncated: bool = False

    def exit_code(self) -> int:
        if self.resolution_status in (ResolutionStatus.NOT_FOUND, ResolutionStatus.AMBIGUOUS):
            return 1
        return 0

    def render_text(self) -> str:
        ...


# --- 10 支正交公開 TaskRef 與強型別領域事件常數 ---

AST_PARSE_FILES_REF: Final[TaskRef[ParseFilesInput, ParseFilesOutput]] = TaskRef(
    "ast.parse_files", ParseFilesInput, ParseFilesOutput
)
AST_QUERY_REGIONS_REF: Final[TaskRef[QueryRegionsInput, QueryRegionsOutput]] = TaskRef(
    "ast.query_regions", QueryRegionsInput, QueryRegionsOutput
)
AST_OUTLINE_REF: Final[TaskRef[OutlineInput, OutlineOutput]] = TaskRef(
    "ast.outline", OutlineInput, OutlineOutput
)
AST_SLICE_PARTS_REF: Final[TaskRef[SlicePartsInput, SlicePartsOutput]] = TaskRef(
    "ast.slice_parts", SlicePartsInput, SlicePartsOutput
)
AST_STATUS_REF: Final[TaskRef[StatusInput, StatusOutput]] = TaskRef(
    "ast.status", StatusInput, StatusOutput
)
AST_SYNC_REF: Final[TaskRef[SyncInput, SyncOutput]] = TaskRef(
    "ast.sync", SyncInput, SyncOutput
)
AST_CLEAN_REF: Final[TaskRef[CleanInput, CleanOutput]] = TaskRef(
    "ast.clean", CleanInput, CleanOutput
)
AST_RESOLVE_REF: Final[TaskRef[ResolveInput, ResolveOutput]] = TaskRef(
    "ast.resolve", ResolveInput, ResolveOutput
)
AST_QUERY_NODES_REF: Final[TaskRef[QueryNodesInput, QueryNodesOutput]] = TaskRef(
    "ast.query_nodes", QueryNodesInput, QueryNodesOutput
)
AST_TRAVERSE_EDGES_REF: Final[TaskRef[TraverseEdgesInput, TraverseEdgesOutput]] = TaskRef(
    "ast.traverse_edges", TraverseEdgesInput, TraverseEdgesOutput
)


@dataclass(frozen=True, slots=True)
class AstIndexUpdatedPayload:
    """AST 圖譜世代推進事件負載（僅於 ast_generation 實質推進或清庫後發射，noop 零空轉）。"""

    action: Literal["synced", "rebuilt", "cleaned"]
    ast_generation: int
    space_generations: Mapping[str, int]
    updated_files: tuple[str, ...] = ()
    deleted_files: tuple[str, ...] = ()


AST_INDEX_UPDATED_EVENT: Final[EventMetadata[AstIndexUpdatedPayload]] = define_event(
    "ast.index_updated",
    AstIndexUpdatedPayload,
    ordered=False,
    description="Emitted after L1 SQLite WAL symbol and relation graph commits a new ast_generation.",
)
```

## 4. CLI 12 子命令與緊湊文字渲染契約

### 4.1 12 支 CLI 子命令與 `@task` 1:1 宣告對映矩陣

* **7 支直通子命令**直接綁定 `yscb.ast.sdk` 公開之 `TaskRef`；**5 支高頻語意便利子命令**（`callers`、`callees`、`impact`、`hierarchy`、`refs`）於 `module_entry.py` 宣告為獨立 `@task(cli=...)`，各自擁有最簡專屬 CLI Input DTO，內部組裝 `TraverseEdgesInput` 委派 `AstService.traverse_edges` 並回傳 `TraverseEdgesOutput`（`yscb.ast.sdk` 不重複匯出這 5 支語法糖 `TaskRef`）。
* 全域 `--json` 輸出統一由 `Core 2.0` `core.surface.cli` 處理，業務 DTO 不再自建 `--json` 或 `--md` 旗標。

| 分層 | CLI 指令語法 | 綁定 `TaskId` | 安全分級 / 派發 | 預設行為與靜態分析定位 |
| :--- | :--- | :--- | :--- | :--- |
| **L0** | `yscb ast outline <files...> [-v] [-b] [-k] [-m] [--no-doc]` | `ast.outline` | `SAFE` / `HYBRID` | **零索引阻塞**輸出階層符號簽名與首行 `doc_summary`；`index.db` 存在時零鎖附註 `[Partial Siblings]` |
| **L0** | `yscb ast slice <targets...> [-p outer\|signature\|doc\|body\|skeleton\|...] [--raw]` | `ast.slice_parts` | `SAFE` / `HYBRID` | `<path>::<fqn>` 走 100% 純 L0 即時切片；`skeleton` 折疊函式體並自動跳回原檔真實 `1-based` 行號 |
| **L1** | `yscb ast find [query] [-f] [-s] [-l] [-k] [-v] [--orphans-only] [--min-lines N] [--include-markup]` | `ast.query_nodes` | `SAFE` / `HYBRID` | 全倉結構化符號查詢、按檔批次提取、零外部入邊死碼審計與巨型類別／函式體量篩選 |
| **L1** | `yscb ast callers <seeds...> [--depth 1] [--include-refs] [-s] [--sync]` | `ast.callers` | `SAFE` / `HYBRID` | 反向查上游程式碼呼叫者（固定 `direction=IN`，預設 `edge_kinds=(CALLS,)`，保留遞迴自呼叫邊） |
| **L1** | `yscb ast callees <seeds...> [--depth 1] [--no-expand-overrides] [-s] [--sync]` | `ast.callees` | `SAFE` / `HYBRID` | 正向查下游被呼叫目標（固定 `direction=OUT`、`edge_kinds=(CALLS,)`，預設展開抽象／介面具象實作） |
| **L1** | `yscb ast impact <seeds...> [--depth 3] [--include-refs] [-s] [--sync]` | `ast.impact` | `SAFE` / `HYBRID` | 多跳 BFS 上游修改爆炸半徑（固定 `direction=IN`，預設 `depth=3`、`CALLS/INHERITS/IMPLEMENTS`） |
| **L1** | `yscb ast hierarchy <seeds...> [-d both\|in\|out] [--depth 4] [-s] [--sync]` | `ast.hierarchy` | `SAFE` / `HYBRID` | 型別繼承鏈、介面實作類別與跨檔同體折疊展開（固定 `INHERITS/IMPLEMENTS/MERGES_WITH/DECLARES`） |
| **L1** | `yscb ast refs <seeds...> [-s] [--sync]` | `ast.refs` | `SAFE` / `HYBRID` | 刪碼前全空間防線：展開 `CALLS/INHERITS/IMPLEMENTS/IMPORTS/REFERENCES` 全引用邊 |
| **L1** | `yscb ast traverse <seeds...> [-d ...] [-k ...] [--depth 1] [--status-filter unresolved] [-s] [--sync]` | `ast.traverse_edges` | `SAFE` / `HYBRID` | 通用有向圖多邊種組合遍歷（如 `-k imports` 查模組匯入圖，或 `--status-filter unresolved` 抓懸空呼叫） |
| **L1** | `yscb ast status [-s]` | `ast.status` | `SAFE` / `HYBRID` | $O(1)$ 零鎖讀取世代水位、各空間髒檔數與已安裝 Tree-sitter Grammar 清單 |
| **L1** | `yscb ast sync [-s] [--rebuild]` | `ast.sync` | `CONDITIONAL` / `HYBRID` | `lock="ast:db"` (`PREEMPT`) 顯式增量重連或 `--rebuild` 全庫重建 |
| **L1** | `yscb ast clean [-s]` | `ast.clean` | `GATED` / `COLD_ONLY` | `lock="ast:db"` (`PREEMPT`) 冷啟動安全清除 `storage.local://ast/index.db` 與空間消費游標 |

### 4.2 `HumanRenderable.render_text()` 四條高信噪比排版不變量

1. **陳舊快照醒目置頂提示**：凡 `is_stale == True`，首行固定輸出 `[STALE SNAPSHOT: gen={ast_generation}, {pending_dirty_files} dirty files pending; pass --sync to catch up]`。
2. **按跳數與檔案歸組去重**：`find` 與 `traverse` 系列一律先按 `(depth, file_path)` 歸組、同檔內按 `start_line` 升冪排列，免除每行重複輸出冗長路徑前綴（較縮排 JSON 節省 20%～53% Token），並於呼叫邊附單行 `snippet` 現場預覽。
3. **跨型別歧義消解候選卡**：當起始選擇器判定為 `AMBIGUOUS` 時，`exit_code()` 回傳 `1`，不作啟發式猜測，直接列出全數候選符號之可複製精確選擇器 `<file_path>::<fqn>[(params)] [Lstart-Lend]`。
4. **多型抽象實作自動附註**：命中 `abstract` 或 `interface` 方法且 `polymorphic_implementations` 非空時，於該節點下方縮排附註具象覆寫實作座標，防止呼叫鏈在抽象介面層斷鏈。

## 5. SQLite WAL 五表 Schema、4-Pass 連結、兩段式重連與併發模型

### 5.1 `storage.local://ast/index.db` 五表正規化 Schema

透過 `env.open_database("index.db", migrations=...)` 開啟（自動啟用 `WAL`、`foreign_keys=ON` 與內建 `_yscb_generation` / `_yscb_watermarks` 系統表）。因 `parts` 已收斂為純 L0 按需提取，正式移除 `symbol_spans` 表；`files.raw_imports_json` 與 `edges` 之 `(source_file, is_synthetic, edge_ord, target_ord)` 唯一複合鍵確保免重解析源碼即可 1:1 還原未改檔之 L0 匯入與未解析原邊：

```sql
CREATE TABLE files (
    file_path          TEXT PRIMARY KEY,
    space_key          TEXT NOT NULL,
    language           TEXT NOT NULL,
    is_code_domain     INTEGER NOT NULL DEFAULT 1,
    content_hash       TEXT NOT NULL,
    decl_sig_hash      TEXT NOT NULL,
    semantic_hash      TEXT NOT NULL,
    is_barrel          INTEGER NOT NULL DEFAULT 0,
    module_doc_summary TEXT NOT NULL DEFAULT '',
    exported_json      TEXT NOT NULL DEFAULT '[]',
    raw_imports_json   TEXT NOT NULL DEFAULT '[]',
    file_gen           INTEGER NOT NULL,
    updated_at_ns      INTEGER NOT NULL
);
CREATE INDEX idx_files_lang ON files(language);
CREATE INDEX idx_files_barrel ON files(is_barrel) WHERE is_barrel = 1;

CREATE TABLE symbols (
    symbol_id      TEXT PRIMARY KEY,
    file_path      TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
    parent_id      TEXT,
    name           TEXT NOT NULL,
    fqn            TEXT NOT NULL,
    scope_json     TEXT NOT NULL DEFAULT '[]',
    kind           TEXT NOT NULL,
    language       TEXT NOT NULL,
    is_code_domain INTEGER NOT NULL DEFAULT 1,
    visibility     TEXT NOT NULL DEFAULT 'public',
    is_exported    INTEGER NOT NULL DEFAULT 0,
    is_partial     INTEGER NOT NULL DEFAULT 0,
    start_byte     INTEGER NOT NULL,
    end_byte       INTEGER NOT NULL,
    start_line     INTEGER NOT NULL,
    start_col      INTEGER NOT NULL,
    end_line       INTEGER NOT NULL,
    end_col        INTEGER NOT NULL,
    line_count     INTEGER NOT NULL,
    doc_summary    TEXT NOT NULL DEFAULT '',
    semantic_hash  TEXT NOT NULL DEFAULT '',
    detail_json    TEXT
);
CREATE INDEX idx_sym_file ON symbols(file_path, start_line);
CREATE INDEX idx_sym_parent ON symbols(parent_id);
CREATE INDEX idx_sym_fqn ON symbols(fqn);
CREATE INDEX idx_sym_name_kind ON symbols(name, kind, visibility);
CREATE INDEX idx_sym_name_nc ON symbols(name COLLATE NOCASE);
CREATE INDEX idx_sym_lines ON symbols(is_code_domain, line_count DESC);

CREATE TABLE folded_groups (
    group_key  TEXT NOT NULL,
    symbol_id  TEXT NOT NULL REFERENCES symbols(symbol_id) ON DELETE CASCADE,
    file_path  TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (group_key, symbol_id)
) WITHOUT ROWID;
CREATE INDEX idx_folded_sym ON folded_groups(symbol_id);

CREATE TABLE import_bindings (
    source_file       TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
    local_alias       TEXT NOT NULL,
    target_expr       TEXT NOT NULL,
    is_wildcard       INTEGER NOT NULL DEFAULT 0,
    is_reexport       INTEGER NOT NULL DEFAULT 0,
    target_file       TEXT,
    target_ids_json   TEXT NOT NULL DEFAULT '[]',
    resolution_status TEXT NOT NULL,
    PRIMARY KEY (source_file, local_alias)
);
CREATE INDEX idx_imp_target_file ON import_bindings(target_file) WHERE target_file IS NOT NULL;

CREATE TABLE edges (
    edge_id           INTEGER PRIMARY KEY,
    source_file       TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
    is_synthetic      INTEGER NOT NULL DEFAULT 0,
    edge_ord          INTEGER NOT NULL,
    target_ord        INTEGER NOT NULL DEFAULT 0,
    source_id         TEXT NOT NULL,
    target_id         TEXT,
    target_file       TEXT,
    edge_kind         TEXT NOT NULL,
    is_code_edge      INTEGER NOT NULL DEFAULT 1,
    target_expr       TEXT NOT NULL,
    arg_count         INTEGER,
    resolution_status TEXT NOT NULL,
    start_byte        INTEGER NOT NULL,
    end_byte          INTEGER NOT NULL,
    start_line        INTEGER NOT NULL,
    start_col         INTEGER NOT NULL,
    end_line          INTEGER NOT NULL,
    end_col           INTEGER NOT NULL,
    snippet           TEXT NOT NULL DEFAULT '',
    UNIQUE (source_file, is_synthetic, edge_ord, target_ord)
);
CREATE INDEX idx_edges_out ON edges(source_id, edge_kind, is_code_edge, target_id, resolution_status);
CREATE INDEX idx_edges_in ON edges(target_id, edge_kind, is_code_edge, source_id, resolution_status) WHERE target_id IS NOT NULL;
CREATE INDEX idx_edges_src_file ON edges(source_file, edge_kind);
CREATE INDEX idx_edges_tgt_file ON edges(target_file) WHERE target_file IS NOT NULL;
CREATE INDEX idx_edges_status ON edges(resolution_status, edge_kind);
```

* **Recursive CTE 多跳去環查詢與零入邊孤兒 SQL**：
  * 多跳 `traverse`（`impact` / `callers` / `hierarchy`）以 `WITH RECURSIVE walk(sym_id, depth) AS (... UNION ...)` 沿純量 `idx_edges_in` / `idx_edges_out` B-Tree 索引走訪，受 `max_traverse_depth` 與 `max_traverse_nodes` 保護，記憶體開銷恆為 $O(\text{命中節點數})$。
  * `--orphans-only` 直接以 `SELECT s.* FROM symbols s LEFT JOIN edges e ON e.target_id = s.symbol_id AND e.source_id != s.symbol_id WHERE e.target_id IS NULL AND s.is_code_domain = 1 AND (:include_exported = 1 OR s.is_exported = 0)` 秒級定位零外部入邊符號。

### 5.2 4-Pass 確定性連結流水線（接入 `core.surface.sdk.compile_dag`）

1. **Pass 1 — 跨檔同體折疊（`folded_groups` 與 `MERGES_WITH` / `DECLARES`）**：
   * 依 `LanguageSpec.symbol_folding.partial_modifier` 將同語言同 `fqn` 之分部型別歸入同一 `group_key`（子成員數最多、平手取 `file_path` 字典序最小者標 `is_primary = 1`）並生成 `is_synthetic = 1` 雙向 `MERGES_WITH` 邊；依 `header_extensions` $\leftrightarrow$ `impl_extensions` 配對宣告與實作並生成 `DECLARES` 邊。
2. **Pass 2 — 匯入綁定與多跳 Barrel 定點展開（`import_bindings` 與 `IMPORTS`）**：
   * 由所有已註冊 `LanguageSpec` 動態聚合之 `extensions` 與 `barrel_filenames` 解析 `raw_imports_json`（相對路徑、前導點號 `relative_level`、標頭後綴、`#anchor` 與模組點號路徑）。
   * 非相對匯入未命中工作區檔案時標為 `EXTERNAL`；相對匯入或指向工作區內已存在檔案卻查無目標符號者標為 `UNRESOLVED`。對 `is_barrel = 1` 與 `"wildcard"` / `"reexport"` 執行防環 BFS ＋ 上限 `8` 輪定點迭代收斂。
3. **Pass 3 — `compile_dag` 無環 Type DAG 與欄位型別表**：
   * 消歧 `INHERITS` / `IMPLEMENTS` 邊後，直接呼叫微內核原語 `compile_dag(type_nodes, missing_target="ignore", on_cycle="append_remaining")`：外部父類自動忽略，編輯中偶發的循環繼承安全截斷回邊不崩潰；利用 `CompiledDag.descendants(type_id)` 提供抽象／介面方法具象覆寫展開，並按宣告順序保留同層 `direct_bases` 滿足多重繼承左優先 MRO。同步將 `ValueDetail.type_expr` 消歧為 `(type_id, field_name) -> target_type_id`。
4. **Pass 4 — 四階作用域瀑布消歧（零模糊猜測、零語言特判）**：
   * 依序執行：**Tier 1（同檔詞法包圍作用域）** $\to$ **Tier 2（包圍型別、Type DAG、`receiver_aliases` 與 `self.field.method()` 欄位型別派發）** $\to$ **Tier 3（Pass 2 `import_bindings`，若匯入目標為 `EXTERNAL` 則呼叫邊同步標為 `EXTERNAL`）** $\to$ **Tier 4（`path#Symbol` 錨點或全倉唯一符號匹配；跨不同型別／檔案出現 2 個以上同名候選時一律標為 `AMBIGUOUS`）**。
   * 同容器多載群消歧直接比對整數 `callable_detail.arg_count == edge.arg_count`（L0 已依 `receiver_aliases.self_aliases` 預扣顯式接收者參數）：唯一吻合升格 `RESOLVED`，多筆吻合展開為 `OVERLOAD_GROUP`（`target_ord = 0..K-1`）。

### 5.3 100% 數學等價之兩段式增量重連與三顆雜湊分工

* **三顆單檔雜湊嚴格分工**：
  * `content_hash`：原始 UTF-8 `bytes` SHA-256。
  * `decl_sig_hash`：僅雜湊影響跨檔連結契約之結構（`imports`、`is_barrel`、`exported_names`、符號樹之 `id/fqn/kind/detail`［排除函式實作體、註解、Docstring 與行號］），於 `post_parse_tasks` 執行完畢後計算。
  * `semantic_hash`：剔除所有註解、Docstring、純空白縮排與行號後之正規化 AST Token 雜湊。
* **兩段式增量重連（淘汰易漏癒合邊之局部反向閉包猜測）**：
  當收到已通過前置副檔名白名單過濾之異動批次 $D = A \cup M \cup R$（以完整正規化 `file_path` 匹配）時，於單一 `WriteTransaction` 內分流：
  1. **快路徑（`body_only` — $A = \emptyset \land R = \emptyset$ 且所有 $f \in M$ 之 `decl_sig_hash` 未變，涵蓋日常改碼 80%+，耗時 `< 5 ms`）**：外部連入 $M$ 之任何邊與型別圖 100% 不變；僅更新 $f \in M$ 自身之 `files`、`symbols` 與 `edges(source_file = f)`，僅對 $M$ 跑 Pass 4。
  2. **契約變更路徑（`contract_relink` — 有增刪檔或任一 `decl_sig_hash` 改變）**：**僅對異動檔執行解析**；未改檔案直接自 SQLite 單次投影出輕量符號頭、`raw_imports_json` 與原邊（`WHERE is_synthetic = 0 AND target_ord = 0`），於記憶體執行完整 Pass 1～4（**天然與 `--rebuild` 100% 數學等價，`UNRESOLVED / AMBIGUOUS -> RESOLVED` 斷鏈與歧義自動癒合、零幽靈邊**），最後比對各檔消歧邊指紋，**僅對邊集合實際改變的檔案執行 SQLite 差量 `DELETE / INSERT`**。

### 5.4 零鎖重入併發協調、三態追平與零空轉事件守衛

* **資源鎖嚴格單層化（根除 `ILLEGAL_LOCK_REENTRANCY`）**：
  * **L0 全原語與 L1 全查詢任務（`status` / `resolve` / `query_nodes` / `traverse_edges`）一律 `lock=None`**：直接依賴 SQLite WAL `with db.read_snapshot() as reader:`（`query_only=ON`）零鎖 MVCC 快照讀。
  * **前景寫入 `ast.sync`**：`lock="ast:db", concurrency=ConcurrencyMode.PREEMPT`（遇 `SERIALIZE` 背景同步 `ast.bg_sync_exec` 時由 Core `ResourceCoordinator` 自動優先級提升至前景並接續共享已完成的冷索引成果，免除丟棄進度重算）。
  * **背景增量同步兩段式無鎖過濾與序列化抗活鎖（`ast.bg_sync` → `ast.bg_sync_exec`）**：外層 `ast.bg_sync` 以 `dispatch_mode=DispatchMode.DAEMON_ONLY, lock=None, concurrency=ConcurrencyMode.PARALLEL` 搭配 `@on_event(SPACE_UPDATED_EVENT, mapper=..., background_only=True)` 先無鎖過濾非追蹤空間（避免無關空間如 `agents-workflow/plans` 觸碰 `ast:db`）；僅受追蹤空間始委派至內部任務 `ast.bg_sync_exec`（`cli=None, dispatch_mode=DispatchMode.DAEMON_ONLY, lock="ast:db", concurrency=ConcurrencyMode.SERIALIZE, skip_scan=True`），徹底杜絕連續存檔背景自相搶占活鎖，並由 Core 優先級提升保護前景 `ast.sync` 直接共享已完成之冷索引成果（停機取消仍透過 `cancel_token` 合作退出）。
  * **清庫 `ast.clean`**：`dispatch_mode=DispatchMode.COLD_ONLY, security=SecurityTier.GATED, lock="ast:db", concurrency=ConcurrencyMode.PREEMPT`；執行時須先顯式關閉 `ModuleDatabase` 句柄（避免 Windows 檔鎖），再刪除 `storage.local://ast/index.db*` 並呼叫 `ctx.spaces.reset_cursor(...)` 重設各空間游標。
* **L1 查詢前置三態追平與冷庫游標自癒**：因查詢端本身 `lock=None`，開啟 `db.read_snapshot()` 前先將輸入空間 ID 正規化（裸名補前導 `'/'`）並透過 `SpaceClient.diff(space_id, consumer="ast")` 計算經註冊副檔名過濾之未確認差異檔數 `pending_dirty_files`，再可無重入衝突地呼叫 `ctx.call(AST_SYNC_REF)`：① `index.db` 不存在、空庫（`ast_generation == 0` / 無水位時自動重設游標或走 `list_files` + `ack_cursor` 防外部刪庫後游標漂移）或 `sync=True` 時同步建庫／追平；② `1 <= pending_dirty_files <= auto_sync_max_dirty_files`（預設 `5`）時自動微秒追平；③ `pending_dirty_files > 5` 且 `sync=False` 時零等待讀取上一版已提交快照並標示 `is_stale=True`。
* **事件零空轉守衛**：僅當 `WriteTransaction` 提交且 `ast_generation` 實質推進（或執行 `clean`）時才發射 `AST_INDEX_UPDATED_EVENT`；`relink_mode == "noop"` 時靜默返回。

## 6. 防退化紅線與必測驗收門檻（Verification Gate）

1. **靜態憲法與純唯讀契約門禁**：`yscb.py dev check ast` 全規則 `0 FAIL / 0 WARN`；根目錄無 `__init__.py` 與 `ast/` 子目錄（`import ast` 100% 指向標準庫）；`sdk.py` 零位元組改寫／檔案寫入原語、零 `Any`、零 `pickle`、`manifest.json` 零 `networkx`；測試全程 `0 ResourceWarning`。
2. **零特例平權擴充門禁**：`ast_engine` 內核零 `if language == "..."` 硬編碼分支；驗證外部沙盒模組透過 `contributes/ast.json` 分別以 Tree-sitter `.scm`、`parser_task` 與 `post_parse_tasks` 注入新語言與疊加邊時，行為與內建 10 語言完全一致，且 `ast.query_regions` 100% 不觸發 `post_parse_tasks`。
3. **L0 零阻塞、座標精準度與 `skeleton` 行號門禁**：在無 `index.db` 或背景寫入交易持鎖期間，`outline`（含 C# `partial` 檔）、`slice <path>::<fqn>`、`parse_files(inline_content=...)` 與 `query_regions` 均零等待完成；驗證尾端含 `\n` 節點之 `Span.end_line` 不虛增行數，且 `slice -p skeleton` 折疊後各方法行號標尺與原檔真實 `1-based` 行號 100% 吻合。
4. **多語言深水區與選擇器零碰撞門禁**：涵蓋 C#（file-scoped namespace、`partial` 折疊、隱式 `this`、`?.`、泛型呼叫、多載選擇器 `Window.Open(string, int)` 與 `Window.Open()`）、C/C++（`Outer::Inner::Method` 類別外定義與檔案前綴 `src/a.cpp::Outer::Inner::Method` 零碰撞、`.h/.cpp` 配對、`access_specifier` 可見度繼承）、TypeScript（`.ts` vs `.tsx` `grammar_by_extension`、`index.ts` 多跳 Barrel）、Python（前導點號匯入、預扣 `self/cls` 實參數、去註解 `semantic_hash` 恆等性）、Markdown（區塊＋行內雙層 `.regions.scm` 與反引號／錨點引用精煉）及 SPICE（`.subckt / .model / .include`）。
5. **兩段式增量重連等價性與併發門禁**：驗證前置副檔名過濾（二進位檔零 `ScopedVfs.read_bytes`）、同名不同目錄檔案單側刪改零連坐誤刪、`body_only` 與 `contract_relink`（含 `UNRESOLVED -> RESOLVED` 斷鏈癒合與 `AMBIGUOUS -> RESOLVED` 消歧癒合）結果與 `--rebuild` 100% 數學等價，以及髒檔 `1..5` 自動追平全程零 `ILLEGAL_LOCK_REENTRANCY`。
