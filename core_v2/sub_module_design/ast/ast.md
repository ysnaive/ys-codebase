# 子模組架構設計規格：`ast 2.0`（多語言語法樹、L0 雙原語結構提取、SQLite WAL 確定性符號圖譜與 Agent-First 讀碼門面）

> **所屬功能域**：`獨立靜態語法與符號圖譜引擎模組 (core_v2/source/ast/)`
>
> **模組類型**：`Tier 1`（依賴預編譯 `tree-sitter` 與各語言 Grammar binary wheels，由 `packaging.env` 建置不可變 `.venv`；正式移除 `networkx` 與執行期 `pip`）
>
> **依賴上限（Allowed Imports）**：`core.surface.sdk`、`core.surface.sdk.advanced`、Python 3.11+ 標準庫及 `manifest.json` 宣告之 `tree_sitter*` 套件（零內部 `core.*` 豁免、零 `pickle`、零自管鎖、零裸檔案 I/O）
>
> **狀態**：`Prototype Draft — Pre-Implementation SSOT (Blind-Audit & 133-Archive Empirical Calibrated)`

## 1. 模組定位與五大架構不變量

`ast 2.0` 為運行於 `Core 2.0` 微內核之通用、零領域偏見的**唯讀靜態語法結構與跨檔確定性符號圖譜基座**。它不耦合任何特定下游業務（零工作流模板展開語法、零全文 BM25 或 ONNX 向量推論、零工作區檔案改寫權限），專注為任意下游模組、外部工具與終端機 Coding Agent 提供毫秒級語法區段定位、無損部位切片與全倉語意拓撲查詢。

1. **`[DN-AST-01]` 標準庫防遮蔽與嚴格單向套件拓撲**：

   * `core_v2/source/ast/` **根目錄嚴禁放置 `__init__.py`，且嚴禁建立名為 `ast/` 的子目錄**，防止 Tier 1 Worker 或測試沙盒將模組根目錄加入 `sys.path` 時遮蔽 Python 標準庫 `import ast`。

   * 根目錄僅放置純契約單一真理門面 `sdk.py`（由微內核掛載為 `yscb.ast.sdk`）與宣告式薄路由入口 `module_entry.py`；全數內部實作封裝於 `ast_engine/` 子套件，由 `ast_engine/models.py` 反向重匯出 `yscb.ast.sdk` 以確保跨層類別身分 100% 同一。

2. **L0 / L1 嚴格物理分離與零阻塞鐵律**：

   * **L0（無狀態即時解析與切片層）**：直接透過 `ScopedVfs` 讀取目標檔案（或接收記憶體內聯文本）執行單次解析，**永不觸發全倉掃描或等待 L1 索引寫鎖**。`ast outline`（預設 `merged=False`）若偵測到 `storage.local://ast/index.db` 已存在，僅透過 `SnapshotReader` 零鎖查詢 `folded_groups` 附註跨檔 `[Partial Siblings]` 提示；若資料庫尚未建立，立即秒回單檔物理大綱。

   * **L1（全倉確定性關係圖譜與 SQLite WAL 快照層）**：持久化於 `storage.local://ast/index.db`（`ModuleDatabase` WAL MVCC），淘汰舊版 `.bin.gz`（`gzip + pickle`）整包反序列化與 `.ast_index.lock` 自管鎖。

3. **L0「具名符號 (`SymbolNode`)」與「無名語法區段 (`SyntaxRegion`)」雙原語正交分離**：

   * 徹底刪除 1.x 遺留之雙軌相容結構（`UnifiedSymbol`、`MemberInfo`、`SymbolCallSite`、`SemanticBundle`、`ASTSnapshot` 與 `_cached_dict` / `_own_*` 偷寫狀態），所有內建解析器（Tree-sitter、Python AST、Markdown、HTML、CSS、SPICE）100% 原生直出不可變 `FileSymbolGraph`。

   * **`SymbolNode`** 專職表達具語意身份、階層作用域與跨檔可連結性的具名宣告（類別、函式、方法、欄位、型別、章節標題、網表子電路），附帶忽略註解與空白之 `semantic_hash`。

   * **`SyntaxRegion`** 專職於 L0 表達無名稱、非符號化的通用 CST 結構區間（單多行註解、字串字面量、Code Fence、行內反引號、引言區塊、表格列／儲存格、超連結、Frontmatter、HTML/指令註解），不寫入 L1 全倉符號表，徹底消除非符號節點污染呼叫圖或偽造型別的問題。

4. **同庫共圖、預設分流與零幽靈邊確定性連結**：

   * 維持 4-Pass 確定性連結流水線（同體折疊 → 匯入綁定表 → 無環繼承與實作 Type DAG → 四階作用域瀑布消歧），嚴禁啟發式模糊計分連邊，明確區分 `RESOLVED / OVERLOAD_GROUP / AMBIGUOUS / EXTERNAL / UNRESOLVED` 五態。

   * 程式碼與結構化文檔／組態共存於同一張 SQLite `edges` 表，但 **`callers` / `callees` / `impact` 預設僅遍歷程式碼執行與型別邊（`calls`、`inherits`、`implements`）並完整保留遞迴自呼叫邊（`source_id == target_id`）**；顯式指定 `include_refs=True`（或呼叫 `ast refs`）時才納入跨文檔、測試與設定檔之 `references` 邊。

5. **Agent-First ACI 高信噪比輸出與小批微秒追平防幻覺**：

   * 針對下游 Coding Agent 讀碼漏斗最佳化：`outline` 預設輸出檔案頂層與各符號首行契約摘要（`doc_summary`）；`slice` 支援 `skeleton` 類別骨架折疊視圖並預設附帶原檔真實行號標尺；CLI 拓撲輸出預設採**按檔案歸組之緊湊純文字樹**（較縮排 JSON 節省 20%～53% Token）。

   * L1 查詢前自動檢查 `SpaceClient` 待更新髒檔數：當髒檔數 `<= auto_sync_max_dirty_files`（預設 `5` 檔）時直接同步微秒級追平再回傳，杜絕 Agent 剛改完代碼立刻驗收卻讀到上一秒舊快照的幻覺；僅在大規模改檔背景建圖期間回傳上一版快照，並強制於 DTO（`is_stale=True`）與首行文字醒目標示未追平檔數。

### 模組目錄與單向依賴分層拓撲

```mermaid
graph TD
    SDK["sdk.py (yscb.ast.sdk 純契約 SSOT)"]
    MODELS["ast_engine/models.py (唯一身分反向重匯出)"]
    ENTRY["module_entry.py (Module / TaskGroup / @task / @on_event)"]
    ENG["ast_engine/engine.py (AstService 雙層協調核)"]
    L0["ast_engine/parsers/ & slicer.py (L0 無狀態解析、SyntaxRegion 與切片)"]
    L1["ast_engine/graph/ & resolver.py (L1 4-Pass 確定性連結與選擇器)"]
    DB["ast_engine/store.py (ModuleDatabase SQLite WAL 持久化)"]
    DIAL["ast_engine/dialects/ & grammar_registry.py (純記憶體方言與唯讀 Grammar)"]

    MODELS --> SDK
    ENTRY --> MODELS
    ENTRY --> ENG
    ENG --> L0
    ENG --> L1
    ENG --> DB
    DB --> L1
    L1 --> L0
    L0 --> DIAL
    L1 --> DIAL

```

標準目錄佈局（`core_v2/source/ast/`）：

* `manifest.json`：`schema_version: 2`，`entry: "module_entry.py"`，宣告 `dependencies: {"core": ">=2.0.0"}` 與 `pip_dependencies`（`tree-sitter` 及 7 套官方 `tree-sitter-*` wheels，無 `networkx`）。

* `sdk.py`：全模組公開 DTO、`ExtensionPointSpec` 組件、`AstConfig`、`TaskRef`、純函式 `apply_byte_edits` 與 `AST_INDEX_UPDATED_EVENT` 唯一定義處。

* `module_entry.py`：`AstModule(Module)` 與 L0 / L1 `TaskGroup` 路由綁定，零業務演算法。

* `contributes/core.json`、`contributes/ast.json`、`configurable/config.project.json.tmpl`。

* `assets/queries/*.scm`：內建各語言符號提取 `*.scm`（相容官方 `tags.scm`）與語法區段 `*.regions.scm`。

* `ast_engine/`：內部實作套件（`__init__.py`、`models.py`、`grammar_registry.py`、`slicer.py`、`resolver.py`、`store.py`、`engine.py`、`dialects/*`、`parsers/*`、`graph/*`）。

* `tests/`：自託管三層沙盒測試套件（`LogicalTestFixture` / `WorkspaceTestFixture` / `CleanRoomTestFixture`）。

## 2. `Contributes 2.0` 語言擴充與強型別組態契約

### 2.1 淘汰字串反射之 `ExtensionPointSpec`（`contributes/ast.json`）

全面廢除 1.x `contributes/_format.json` 與 `importlib` 動態載入外部私有 Python 類別機制，亦將原本硬編碼於 `linker.py` 的 Barrel 檔名、`self/super` 別名與同體折疊副檔名全數收斂為宣告式欄位；內建 10 種語言（`python`、`csharp`、`cpp`、`c`、`typescript`、`javascript`、`markdown`、`html`、`css`、`spice`）同樣透過 `ast/contributes/ast.json` 自我貢獻平權註冊。第三方模組若需注入非 Tree-sitter 之特化解析或邊精煉邏輯，統一填寫選配 `TaskId` 欄位，由 `AstService` 以單次批次 `ctx.call(...)` 跨進程強型別調度。

```python
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Final, Mapping, Optional

from core.surface.sdk import ContribField, ExtensionPointSpec, MergeStrategy


@dataclass(frozen=True, slots=True)
class ReceiverAliasesSpec:
    """語言接收者語意別名宣告（消除 linker 硬編碼 self/cls/this/super/base）。"""

    self_aliases: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Aliases referring to current enclosing type instance/class"),
    ] = ()
    super_aliases: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Aliases referring to base/parent type chain"),
    ] = ()


@dataclass(frozen=True, slots=True)
class SymbolFoldingSpec:
    """跨檔同體宣告折疊規則（如 C# partial class、C/C++ header-impl、TS .d.ts-.ts）。"""

    partial_modifier: str = ""
    header_extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Declaration/header file extensions"),
    ] = ()
    impl_extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Implementation file extensions"),
    ] = ()


@dataclass(frozen=True, slots=True)
class LanguageSpec:
    """單一語言或結構化方言之宣告式擴充規格（零 importlib 反射）。"""

    id: str
    name: str
    extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Normalized lowercase file extensions with leading dot"),
    ]
    mode: str = "tree_sitter"
    grammar_module: str = ""
    scope_separator: str = "."
    barrel_filenames: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Package barrel filenames such as __init__.py or index.ts"),
    ] = ()
    query_files: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Semantic URIs to Tree-sitter symbol/edge .scm query files"),
    ] = ()
    region_query_files: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Semantic URIs to Tree-sitter SyntaxRegion .scm query files"),
    ] = ()
    spaces: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Optional core.space filter; empty applies workspace-wide"),
    ] = ()
    is_code_domain: bool = True
    receiver_aliases: ReceiverAliasesSpec = field(default_factory=ReceiverAliasesSpec)
    symbol_folding: SymbolFoldingSpec = field(default_factory=SymbolFoldingSpec)
    custom_parser_task_id: Optional[str] = None
    module_resolver_task_id: Optional[str] = None
    edge_refiner_task_ids: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Optional batch SDK TaskIds refining unresolved edges"),
    ] = ()


@dataclass(frozen=True, slots=True)
class AstContributesSpec:
    """module:ast 對外開放之 Contributes 2.0 擴充點根結構。"""

    spaces: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Default core.space IDs indexed by L1 workspace graph"),
    ] = ("source",)
    languages: Annotated[
        Mapping[str, LanguageSpec],
        ContribField(merge=MergeStrategy.MERGE, description="Registered language grammars, .scm queries, and linking rules"),
    ] = field(default_factory=dict)


AST_EXTENSION_POINT: Final[ExtensionPointSpec[AstContributesSpec]] = ExtensionPointSpec(
    host_module="ast",
    schema_type=AstContributesSpec,
    description="Declarative polyglot grammar, Tree-sitter query, SyntaxRegion, and deterministic linking rules.",
)

```

### 2.2 強型別模組組態契約 `AstConfig`（`config://ast`）

```python
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AstConfig:
    """config://ast 強型別組態契約。"""

    default_spaces: tuple[str, ...] = ("source",)
    auto_sync_max_dirty_files: int = 5
    tier1_relink_max_ratio: float = 0.15
    max_batch_size: int = 256
    max_traverse_depth: int = 16
    max_traverse_nodes: int = 2000

```

## 3. 公開純契約門面 `yscb.ast.sdk`（`core_v2/source/ast/sdk.py`）

`sdk.py` 僅匯入 Python 3.11+ 標準庫與 `core.surface.sdk`，提供 **L0 雙原語模型**、**0-I/O 無損位元組區間編輯器 `apply_byte_edits`**、**10 支批次優先 `TaskRef`** 與 **1 顆強型別世代推進事件 `AST_INDEX_UPDATED_EVENT`**。

```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Final, Literal, Mapping, Optional, Sequence, TypeAlias

from core.surface.sdk import Arg, EventMetadata, Option, TaskRef, define_event

JsonScalar: TypeAlias = str | int | float | bool | None


class SlicePartKind(Enum):
    """無損源碼部位切片槽位枚舉（含 Agent 讀碼高頻 SKELETON 類別骨架折疊視圖）。"""

    OUTER = "outer"
    NAME = "name"
    SIGNATURE = "signature"
    PARAMETERS = "parameters"
    RETURN_TYPE = "return_type"
    DOC = "doc"
    BODY = "body"
    SKELETON = "skeleton"


class EdgeKind(Enum):
    """統一有向語意關聯邊種類。"""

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
    """UTF-8 位元組與 1-based 行列雙座標不可變幾何區間。"""

    start_byte: int
    end_byte: int
    start_line: int
    start_col: int
    end_line: int
    end_col: int

    @property
    def line_count(self) -> int:
        """回傳涵蓋總行數（至少為 1）。"""
        return max(1, self.end_line - self.start_line + 1)


@dataclass(frozen=True, slots=True)
class ByteEdit:
    """LSP 式非重疊位元組區間替換原語。"""

    start_byte: int
    end_byte: int
    replacement: bytes


def apply_byte_edits(source: bytes, edits: Sequence[ByteEdit]) -> bytes:
    """純標準庫 0-I/O 無損原位切片替換：嚴驗邊界與零重疊後依位移逆序拼接，未觸碰區段位元 100% 原樣保留。"""
    if not edits:
        return source
    src_len = len(source)
    ordered = sorted(edits, key=lambda e: (e.start_byte, e.end_byte))
    prev_end = 0
    for item in ordered:
        if item.start_byte < 0 or item.end_byte < item.start_byte or item.end_byte > src_len:
            raise ValueError(f"ByteEdit out of bounds [0, {src_len}]: ({item.start_byte}, {item.end_byte})")
        if item.start_byte < prev_end:
            raise ValueError(f"Overlapping ByteEdit detected at byte offset {item.start_byte} < {prev_end}")
        prev_end = item.end_byte
    buf = bytearray(source)
    for item in reversed(ordered):
        buf[item.start_byte : item.end_byte] = item.replacement
    return bytes(buf)


@dataclass(frozen=True, slots=True)
class ProvenanceStep:
    """符號或關聯邊之規則來源稽核紀錄。"""

    provider_id: str
    action: str
    rule_id: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class SyntaxRegion:
    """L0 通用無名 CST 結構區段（註解、字串、Code Fence、行內反引號、表格、引言、連結等），不入 L1 符號表。"""

    kind: str
    span: Span
    attributes: Mapping[str, JsonScalar] = field(default_factory=dict)
    parent_index: Optional[int] = None


@dataclass(frozen=True, slots=True)
class SymbolNode:
    """具名語意宣告樹節點（單檔物理純度不變量，含去註解語意雜湊與首行契約摘要）。"""

    id: str
    file_path: str
    name: str
    short_name: str
    fqn: str
    scope_path: str
    primary_kind: str
    kinds: tuple[str, ...]
    language: str
    span: Span
    signature: str = ""
    doc_summary: str = ""
    visibility: str = "public"
    is_static: bool = False
    is_partial: bool = False
    is_abstract: bool = False
    is_exported: bool = False
    arg_count: Optional[int] = None
    decorators: tuple[str, ...] = ()
    semantic_hash: str = ""
    parts: Mapping[str, Span] = field(default_factory=dict)
    facets: Mapping[str, JsonScalar] = field(default_factory=dict)
    children: tuple[SymbolNode, ...] = ()
    provenance: tuple[ProvenanceStep, ...] = ()


@dataclass(frozen=True, slots=True)
class FileImportBinding:
    """單檔匯入綁定紀錄（完整涵蓋絕對匯入、相對點號匯入、TYPE_CHECKING、局部延遲匯入與 Barrel 重匯出）。"""

    local_alias: str
    target_expr: str
    span: Span
    relative_level: int = 0
    is_wildcard: bool = False
    is_reexport: bool = False
    is_type_checking_only: bool = False
    is_local_scope: bool = False
    target_file: Optional[str] = None
    target_symbol_id: Optional[str] = None
    status: ResolutionStatus = ResolutionStatus.UNRESOLVED


@dataclass(frozen=True, slots=True)
class RelationEdge:
    """跨符號有向語意關聯邊（保留遞迴自呼叫邊，明確標註消歧層級與目標集合）。"""

    source_id: str
    source_file: str
    target_expr: str
    kind: EdgeKind
    span: Span
    status: ResolutionStatus = ResolutionStatus.UNRESOLVED
    resolved_target_ids: tuple[str, ...] = ()
    target_file: Optional[str] = None
    arg_count: Optional[int] = None
    resolution_tier: Optional[int] = None
    call_line_snippet: str = ""
    provenance: tuple[ProvenanceStep, ...] = ()


@dataclass(frozen=True, slots=True)
class FileSymbolGraph:
    """單檔一次性解析產出之不可變語意子圖。"""

    file_path: str
    language: str
    content_hash: str
    decl_sig_hash: str
    semantic_hash: str
    is_barrel: bool = False
    module_doc_summary: str = ""
    exported_names: tuple[str, ...] = ()
    root_nodes: tuple[SymbolNode, ...] = ()
    imports: tuple[FileImportBinding, ...] = ()
    outgoing_edges: tuple[RelationEdge, ...] = ()
    regions: tuple[SyntaxRegion, ...] = ()


# --- L0 無狀態即時原語 DTO ---


@dataclass(frozen=True, slots=True)
class FileParseItem:
    """單筆待解析輸入（支援工作區 URI/路徑，或免落檔直接傳入 inline_content + language 供規格簽名核對）。"""

    target: str
    inline_content: Optional[str] = None
    language: Optional[str] = None


@dataclass(frozen=True, slots=True)
class ParseFilesInput:
    """ast.parse_files 批次輸入 DTO。"""

    items: tuple[FileParseItem, ...]
    include_regions: bool = False
    region_kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParseFilesOutput:
    """ast.parse_files 批次輸出 DTO。"""

    graphs: tuple[FileSymbolGraph, ...]
    errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class QueryRegionsInput:
    """ast.query_regions 批次語法區段查詢輸入 DTO。"""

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
    """ast.outline 單檔或多檔結構大綱輸入 DTO（預設 merged=False 純 L0 零索引阻塞）。"""

    files: Annotated[tuple[str, ...], Arg(summary="One or more file paths or semantic URIs")]
    visibility: Annotated[
        Optional[str],
        Option(summary="Filter visibility: public | non-private | protected | internal | private"),
    ] = None
    binding: Annotated[
        Optional[str],
        Option(summary="Filter binding: static | non-static"),
    ] = None
    member_kind: Annotated[
        Optional[str],
        Option(summary="Filter category: methods | fields | types"),
    ] = None
    merged: Annotated[
        bool,
        Option(short="m", summary="Merge cross-file partial declarations via L1 snapshot"),
    ] = False
    no_doc: Annotated[
        bool,
        Option(summary="Omit 1-line docstring contract summaries"),
    ] = False


@dataclass(frozen=True, slots=True)
class PartialSiblingHint:
    """跨檔 partial 同體宣告姊妹檔座標提示。"""

    file_path: str
    start_line: int
    end_line: int
    member_count: int


@dataclass(frozen=True, slots=True)
class OutlineNode:
    """結構化大綱樹節點（內建首行契約摘要與多型抽象標記）。"""

    name: str
    fqn: str
    kind: str
    span: Span
    signature: str
    doc_summary: str = ""
    visibility: str = "public"
    is_static: bool = False
    is_partial: bool = False
    is_abstract: bool = False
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
class OutlineOutput:
    """ast.outline 批次大綱輸出 DTO（實作 HumanRenderable 與 ExitCodeProvider）。"""

    files: tuple[FileOutline, ...]

    def exit_code(self) -> int:
        """任一目標檔案解析失敗時回傳非零退出碼 1。"""
        return 1 if any(f.error for f in self.files) else 0

    def render_text(self) -> str:
        """渲染緊湊樹狀大綱（附首行契約摘要與 Partial Siblings 提示）。"""
        ...


@dataclass(frozen=True, slots=True)
class SlicePartsInput:
    """ast.slice_parts 多目標無損部位切片輸入 DTO（支援 path::fqn 或全域唯一符號短名）。"""

    targets: Annotated[
        tuple[str, ...],
        Arg(summary="One or more '<path>::<fqn>', '<symbol_id>', or unique '<fqn>' selectors"),
    ]
    part: Annotated[
        SlicePartKind,
        Option(short="p", summary="Target slot: outer | signature | doc | body | skeleton | name | parameters | return_type"),
    ] = SlicePartKind.OUTER
    raw: Annotated[
        bool,
        Option(summary="Output raw unnumbered source text without header or line numbers"),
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
class SlicePartsOutput:
    """ast.slice_parts 輸出 DTO（預設附帶 === path :: fqn [Lstart-Lend] === 與原檔真實行號標尺）。"""

    items: tuple[SlicedPartItem, ...]
    raw: bool = False

    def exit_code(self) -> int:
        """任一目標切片失敗時回傳 1。"""
        return 1 if any(i.error for i in self.items) else 0

    def render_text(self) -> str:
        """渲染帶真實行號標尺或 --raw 原文之切片內容。"""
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
class StatusOutput:
    """ast.status O(1) 狀態快照輸出 DTO。"""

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
        """渲染索引世代、各空間追平水位與 Grammar 健康度。"""
        ...


@dataclass(frozen=True, slots=True)
class SyncInput:
    """ast.sync 顯式同步或全量重建輸入 DTO。"""

    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Specific space IDs to sync")] = ()
    rebuild: Annotated[bool, Option(summary="Force clean full rebuild of all indexed tables")] = False


@dataclass(frozen=True, slots=True)
class SyncOutput:
    """ast.sync 輸出 DTO。"""

    ast_generation: int
    relink_tier: Literal["noop", "tier0_body", "tier1_subgraph", "tier2_full", "rebuild"]
    parsed_files: int
    deleted_files: int
    relinked_files: int
    total_symbols: int
    total_edges: int
    elapsed_ms: float

    def render_text(self) -> str:
        """渲染增量同步世代、重連層級與耗時摘要。"""
        ...


@dataclass(frozen=True, slots=True)
class CleanInput:
    """ast.clean 輸入 DTO（GATED + COLD_ONLY）。"""

    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Specific spaces to purge; empty purges entire AST DB")] = ()


@dataclass(frozen=True, slots=True)
class CleanOutput:
    """ast.clean 輸出 DTO。"""

    purged_spaces: tuple[str, ...]
    db_removed: bool

    def render_text(self) -> str:
        """渲染索引清理結果。"""
        ...


@dataclass(frozen=True, slots=True)
class ResolveInput:
    """ast.resolve 批次確定性符號定位輸入 DTO。"""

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
    """ast.query_nodes / CLI `ast find` 結構化符號檢索與孤兒死碼／巨型方法體檢輸入 DTO。"""

    query: Annotated[str, Arg(summary="Symbol name, FQN prefix, or substring pattern (empty matches all)")] = ""
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Filter by space IDs")] = ()
    languages: Annotated[tuple[str, ...], Option(short="l", summary="Filter by language IDs")] = ()
    kinds: Annotated[tuple[str, ...], Option(short="k", summary="Filter by symbol kinds")] = ()
    visibility: Annotated[Optional[str], Option(summary="Filter by visibility")] = None
    orphans_only: Annotated[
        bool,
        Option(summary="Return only 0-incoming-edge symbols (dead-code / orphan audit mode)"),
    ] = False
    exclude_exported_orphans: Annotated[
        bool,
        Option(summary="When --orphans-only is set, exclude __all__ exported or decorated entrypoint symbols"),
    ] = True
    min_lines: Annotated[
        int,
        Option(summary="Filter symbols whose physical line count >= N (large method/class audit)"),
    ] = 0
    include_docs: Annotated[
        bool,
        Option(summary="Include non-code markup symbols (default excludes markup in find)"),
    ] = False
    sync: Annotated[bool, Option(summary="Force full catch-up sync before querying")] = False
    limit: Annotated[int, Option(summary="Maximum returned symbols")] = 100
    offset: Annotated[int, Option(summary="Pagination offset")] = 0


@dataclass(frozen=True, slots=True)
class QueryNodesOutput:
    """ast.query_nodes / CLI `ast find` 輸出 DTO。"""

    ast_generation: int
    is_stale: bool
    pending_dirty_files: int
    total_matched: int
    nodes: tuple[SymbolNode, ...]

    def render_text(self) -> str:
        """按檔案歸組渲染緊湊符號座標、簽名、行數與首行契約摘要（若 is_stale 醒目置頂提示）。"""
        ...


@dataclass(frozen=True, slots=True)
class TraverseEdgesInput:
    """ast.traverse_edges 統一有向圖多跳遍歷輸入 DTO（驅動 callers / callees / impact / hierarchy / refs / traverse）。"""

    seeds: Annotated[tuple[str, ...], Arg(summary="One or more seed symbol selectors")]
    direction: Annotated[TraverseDirection, Option(short="d", summary="Traversal direction: in | out | both")] = TraverseDirection.IN
    edge_kinds: Annotated[
        tuple[EdgeKind, ...],
        Option(short="k", summary="Edge kinds to traverse (default: calls, inherits, implements)"),
    ] = (EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.IMPLEMENTS)
    depth: Annotated[int, Option(summary="Maximum BFS hop depth")] = 1
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Restrict reached symbols to spaces")] = ()
    include_refs: Annotated[
        bool,
        Option(summary="Include cross-space markup/doc/config 'references' edges"),
    ] = False
    expand_overrides: Annotated[
        bool,
        Option(summary="Automatically expand abstract/interface methods to concrete implementations"),
    ] = True
    status_filter: Annotated[
        Optional[ResolutionStatus],
        Option(summary="Optional edge status filter (e.g. 'unresolved' to audit broken member calls)"),
    ] = None
    sync: Annotated[bool, Option(summary="Force full catch-up sync before traversal")] = False
    limit: Annotated[int, Option(summary="Maximum reached nodes")] = 200


@dataclass(frozen=True, slots=True)
class ReachedNodeLayer:
    """單一 BFS 跳數階層命中之符號清單。"""

    depth: int
    nodes: tuple[SymbolNode, ...]


@dataclass(frozen=True, slots=True)
class TraverseEdgesOutput:
    """ast.traverse_edges 輸出 DTO（含跨型別歧義候選卡、多型覆寫提示與陳舊快照標記）。"""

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
        """查無起始符號或發生未消歧跨型別碰撞時回傳 1。"""
        if self.resolution_status in (ResolutionStatus.NOT_FOUND, ResolutionStatus.AMBIGUOUS):
            return 1
        return 0

    def render_text(self) -> str:
        """按跳數與檔案分組渲染緊湊拓撲樹、呼叫行源碼切片與多型具象實作座標。"""
        ...


# --- 公開 TaskRef 與強型別領域事件常數 ---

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
    """AST 圖譜世代推進事件負載（統一所有更新路徑欄位集合）。"""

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

## 4. CLI 指令樹與 Agent-First 讀碼體驗矩陣

為兼顧「底層 SDK 原語最小正交（10 支 `TaskRef`）」與「終端機人類／Coding Agent 直覺零記憶負擔」，CLI 暴露以下子命令（其中 `callers`、`callees`、`impact`、`hierarchy`、`refs` 均為內部直接參數化委派至 `AstService.traverse_edges` 的薄語意入口）：

| 分層 | CLI 指令語法 | 對應 `TaskId` | 安全分級 | 預設行為與 Agent 讀碼實戰定位 | 
| ----- | ----- | ----- | ----- | ----- | 
| **L0** | `yscb ast outline <files...> [--visibility] [--binding] [--member-kind] [-m]` | `ast.outline` | `SAFE` | **零索引阻塞**批次輸出檔案頂層與階層符號簽名＋首行 `doc_summary`；單次呼叫壓縮大檔約 90% Token | 
| **L0** | `yscb ast slice <targets...> [-p outer|signature|doc|body|skeleton] [--raw]` | `ast.slice_parts` | `SAFE` | 批次精準切取符號或 `skeleton` 類別折疊骨架；**預設附帶 `=== path :: fqn [L1-L2] ===` 與原檔真實行號**，免二次開檔 | 
| **L1** | `yscb ast find [query] [-s] [-l] [-k] [--orphans-only] [--min-lines N]` | `ast.query_nodes` | `SAFE` | 全倉結構化「跳至定義」、零入邊孤兒死碼篩選（`--orphans-only`）與巨型函式／類別度量盤點（`--min-lines`） | 
| **L1** | `yscb ast callers <seeds...> [--depth 1] [--include-refs] [--sync]` | `ast.caller_tree` → `traverse_edges` | `SAFE` | 反向查上游程式碼呼叫者（預設隔離 Markdown 提及噪音、保留遞迴自呼叫邊） | 
| **L1** | `yscb ast callees <seeds...> [--depth 1] [--sync]` | `ast.callee_tree` → `traverse_edges` | `SAFE` | 正向查下游被呼叫目標；命中 `ABC` / `Protocol` 抽象方法時自動列出具象實作座標避免斷鏈 | 
| **L1** | `yscb ast impact <seeds...> [--depth 3] [--include-refs] [--sync]` | `ast.impact_tree` → `traverse_edges` | `SAFE` | 多跳 BFS 上游重構影響半徑分析（SQLite Recursive CTE 自動去環、按跳數與檔案歸組呈現） | 
| **L1** | `yscb ast hierarchy <seeds...> [-d both|in|out]` | `ast.hierarchy_tree` → `traverse_edges` | `SAFE` | 專注沿 `inherits / implements / merges_with` 展開父類鏈、子類樹、介面實作類別與方法覆寫點 | 
| **L1** | `yscb ast refs <seeds...> [-s]` | `ast.ref_tree` → `traverse_edges` | `SAFE` | **刪死碼前必跑防線**：展開跨 `source`、`tests`、`docs`（如 `DESIGN_NOTES.md`）與設定檔之全空間引用邊 | 
| **L1** | `yscb ast traverse <seeds...> [-k ...] [-d ...] [--status-filter unresolved]` | `ast.traverse_edges` | `SAFE` | 通用多邊種組合遍歷（如 `--kind imports` 驗跨模組單向 DAG，或 `--status-filter unresolved` 抓懸空錯誤方法呼叫） | 
| **L1** | `yscb ast status [-s]` | `ast.status` | `SAFE` | $O(1)$ 零鎖快讀 SQLite 世代、各空間追平水位與已安裝 Tree-sitter Grammar 健康清單 | 
| **L1** | `yscb ast sync [-s] [--rebuild]` | `ast.sync` | `CONDITIONAL` | 顯式消費 `SpaceClient.diff` 執行增量重連或 `--rebuild` 全庫重建 | 
| **L1** | `yscb ast clean [-s]` | `ast.clean` | `GATED` | `COLD_ONLY` 清除 `storage.local://ast/index.db` 與空間消費游標 | 

## 5. `ModuleDatabase`（SQLite WAL）六表 Schema、三段式重連與併發模型

### 5.1 `storage.local://ast/index.db` 六表正規化／半正規化 Schema

透過 `env.open_database("index.db", migrations=...)` 開啟（自動啟用 `WAL`、`foreign_keys=ON` 與內建 `_yscb_generation` / `_yscb_watermarks` 水位表；業務表嚴禁使用 `_yscb_` 前綴）：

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
    file_gen           INTEGER NOT NULL,
    updated_at_ns      INTEGER NOT NULL
);
CREATE INDEX idx_files_lang ON files(language);
CREATE INDEX idx_files_barrel ON files(is_barrel) WHERE is_barrel = 1;

CREATE TABLE symbols (
    symbol_id       TEXT PRIMARY KEY,
    file_path       TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
    parent_id       TEXT,
    name            TEXT NOT NULL,
    short_name      TEXT NOT NULL,
    fqn             TEXT NOT NULL,
    scope_path      TEXT NOT NULL DEFAULT '',
    primary_kind    TEXT NOT NULL,
    kinds_json      TEXT NOT NULL,
    language        TEXT NOT NULL,
    is_code_domain  INTEGER NOT NULL DEFAULT 1,
    visibility      TEXT NOT NULL DEFAULT 'public',
    is_static       INTEGER NOT NULL DEFAULT 0,
    is_partial      INTEGER NOT NULL DEFAULT 0,
    is_abstract     INTEGER NOT NULL DEFAULT 0,
    is_exported     INTEGER NOT NULL DEFAULT 0,
    arg_count       INTEGER,
    signature       TEXT NOT NULL DEFAULT '',
    doc_summary     TEXT NOT NULL DEFAULT '',
    decorators_json TEXT NOT NULL DEFAULT '[]',
    semantic_hash   TEXT NOT NULL DEFAULT '',
    start_byte      INTEGER NOT NULL,
    end_byte        INTEGER NOT NULL,
    start_line      INTEGER NOT NULL,
    end_line        INTEGER NOT NULL,
    line_count      INTEGER NOT NULL,
    facets_json     TEXT NOT NULL DEFAULT '{}',
    provenance_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX idx_sym_file ON symbols(file_path, start_line);
CREATE INDEX idx_sym_parent ON symbols(parent_id);
CREATE INDEX idx_sym_fqn ON symbols(fqn);
CREATE INDEX idx_sym_short_kind ON symbols(short_name, primary_kind, visibility);
CREATE INDEX idx_sym_name_nc ON symbols(short_name COLLATE NOCASE);
CREATE INDEX idx_sym_lines ON symbols(is_code_domain, line_count DESC);

CREATE TABLE symbol_spans (
    symbol_id  TEXT NOT NULL REFERENCES symbols(symbol_id) ON DELETE CASCADE,
    slot       TEXT NOT NULL,
    start_byte INTEGER NOT NULL,
    end_byte   INTEGER NOT NULL,
    start_line INTEGER NOT NULL,
    start_col  INTEGER NOT NULL,
    end_line   INTEGER NOT NULL,
    end_col    INTEGER NOT NULL,
    PRIMARY KEY (symbol_id, slot)
) WITHOUT ROWID;

CREATE TABLE folded_groups (
    group_key  TEXT NOT NULL,
    symbol_id  TEXT NOT NULL REFERENCES symbols(symbol_id) ON DELETE CASCADE,
    file_path  TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (group_key, symbol_id)
) WITHOUT ROWID;
CREATE INDEX idx_folded_sym ON folded_groups(symbol_id);

CREATE TABLE import_bindings (
    source_file           TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
    binding_idx           INTEGER NOT NULL,
    local_alias           TEXT NOT NULL,
    target_expr           TEXT NOT NULL,
    relative_level        INTEGER NOT NULL DEFAULT 0,
    is_wildcard           INTEGER NOT NULL DEFAULT 0,
    is_reexport           INTEGER NOT NULL DEFAULT 0,
    is_type_checking_only INTEGER NOT NULL DEFAULT 0,
    is_local_scope        INTEGER NOT NULL DEFAULT 0,
    target_file           TEXT,
    target_symbol_id      TEXT,
    resolution_status     TEXT NOT NULL,
    start_line            INTEGER NOT NULL,
    PRIMARY KEY (source_file, binding_idx)
);
CREATE INDEX idx_imp_target_file ON import_bindings(target_file) WHERE target_file IS NOT NULL;

CREATE TABLE edges (
    edge_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file        TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
    source_id          TEXT NOT NULL,
    target_id          TEXT,
    target_file        TEXT,
    edge_kind          TEXT NOT NULL,
    is_code_edge       INTEGER NOT NULL DEFAULT 1,
    target_expr        TEXT NOT NULL,
    arg_count          INTEGER,
    resolution_status  TEXT NOT NULL,
    resolution_tier    INTEGER,
    call_start_byte    INTEGER NOT NULL,
    call_end_byte      INTEGER NOT NULL,
    call_start_line    INTEGER NOT NULL,
    call_line_snippet  TEXT NOT NULL DEFAULT '',
    provenance_json    TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX idx_edges_out ON edges(source_id, edge_kind, is_code_edge, target_id, resolution_status);
CREATE INDEX idx_edges_in ON edges(target_id, edge_kind, is_code_edge, source_id, resolution_status) WHERE target_id IS NOT NULL;
CREATE INDEX idx_edges_src_file ON edges(source_file, edge_kind);
CREATE INDEX idx_edges_tgt_file ON edges(target_file) WHERE target_file IS NOT NULL;
CREATE INDEX idx_edges_status ON edges(resolution_status, edge_kind);
CREATE INDEX idx_edges_tier4 ON edges(resolution_tier, target_expr) WHERE resolution_tier = 4;

```

* **免全庫載入之多跳去環查詢（Recursive CTE）與零入邊孤兒查詢**：

  * 多跳 `impact / callers / hierarchy` 直接使用 `WITH RECURSIVE walk(sym_id, depth) AS (... UNION ...)` 沿 `idx_edges_in` / `idx_edges_out` 展開並受 `depth < :max_depth` 與 `LIMIT :limit` 保護，Python 端記憶體開銷恆為 $O(\text{回傳節點數})$。

  * `--orphans-only` 直接透過 `SELECT s.* FROM symbols s LEFT JOIN edges e ON e.target_id = s.symbol_id AND e.source_id != s.symbol_id WHERE e.target_id IS NULL AND s.is_code_domain = 1` 秒級定位全倉零外部入邊符號。

### 5.2 零幽靈邊之三段式混合增量重連演算法（3-Tier Incremental Re-linking）

當收到異動批次 $D = A \cup M \cup R$（新增 $A$、修改 $M$、刪除 $R$，以完整正規化 `file_path` 匹配，且先執行副檔名白名單過濾再呼叫 `ScopedVfs` 讀取）時，於單一 `WriteTransaction`（`BEGIN IMMEDIATE`）內執行：

1. **Tier 0（純函式體／行號微調快路徑 — 涵蓋日常改碼 80%+）**：

   * 觸發條件：$A = \emptyset \land R = \emptyset$，且所有 $f \in M$ 重新解析後的 `decl_sig_hash`（去行號之公開宣告、簽名、匯入、繼承與欄位型別結構指紋）與表中舊值完全相等。

   * 動作：僅更新 $f \in M$ 自身的 `files`、`symbols`、`symbol_spans` 與 `edges(source_file = f)`，僅對 $M$ 執行 Pass 4 局部呼叫消歧；全倉其餘檔案之入邊、`import_bindings`、`folded_groups` 與 Type DAG **100% 免動**。

2. **Tier 1（有界反向依賴閉包子圖重連）**：

   * 觸發條件：$\vert{}D\vert{} \le \max(4, \lfloor 0.05 N \rfloor)$。

   * 受影響檔案閉包 $S$ 計算（四路聯集缺一不可，徹底封死幽靈邊）：

     * 基礎集 $D$（$R$ 由 `DELETE FROM files WHERE file_path = ?` 觸發 `ON DELETE CASCADE` 自動清除物理節點與出邊）；

     * **同體折疊閉包**：共享 `folded_groups.group_key` 之所有姊妹檔案；

     * **反向匯入與 Barrel 傳遞閉包**：沿 `idx_imp_target_file` 向上 BFS 展開所有直接與多跳 `is_reexport = 1` Barrel 匯入檔；

     * **反向呼叫與繼承 Type DAG 閉包**：沿 `idx_edges_tgt_file` 展開呼叫或繼承 $D$ 之檔案；

     * **Tier 4 全域唯一短名碰撞守衛**：查詢 `idx_edges_tier4` 中 `resolution_tier = 4 AND target_expr IN (新增或刪除之短名集合)` 的 `source_file` 併入 $S$（防止新增同名符號後，原本靠全域唯一性連上的遠端檔案未降級為 `AMBIGUOUS`）。

   * 若 $\vert{}S\vert{} \le \lfloor \text{tier1\_relink\_max\_ratio} \cdot N \rfloor$（預設 `15%`），僅重連 $S$ 內檔案之 `import_bindings` 與 `edges`；否則自動升級至 Tier 2。

3. **Tier 2（免重解析源碼之全倉快速重連）**：

   * 無須重新呼叫 Tree-sitter 解析未異動源碼，直接自 SQLite `symbols` 與未解析原邊表投影出輕量記憶體結構，執行一次確定性 Pass 1～4（其中多跳 Barrel re-exports 採定點迭代收斂），於同一交易內原子更新 `folded_groups`、`import_bindings` 與 `edges`，推進 `tx.mark_generation_bumped()`、更新 `_yscb_watermarks` 並發射 `AST_INDEX_UPDATED_EVENT`。

### 5.3 `ConcurrencyMode` 與智慧追平協調矩陣

全模組統一以 `resource_key="ast:db"` 交由微內核 `ResourceCoordinator` 與 SQLite WAL MVCC 協調，零自管執行緒鎖或檔案鎖：

| 任務類別 | `ConcurrencyMode` | 優先級 / 觸發源 | 行為與一致性契約 | 
| ----- | ----- | ----- | ----- | 
| **L0 全原語**（`parse_files` / `query_regions` / `outline[merged=False]` / `slice_parts`） | 無鎖（不綁 `ast:db`） | `FOREGROUND` | 純記憶體單次解析與切片；即使背景正在全量重建 L1 資料庫亦 **0 等待秒回** | 
| **L1 前景查詢（髒檔數 `0` 或背景大建圖中且 `sync=False`）** | `PARALLEL` | `FOREGROUND` | 透過 `SnapshotReader`（`query_only=ON`）零鎖併發讀取最新已提交快照；若尚有未追平髒檔，強制回傳 `is_stale=True` 與 `pending_dirty_files` | 
| **L1 前景查詢（髒檔數 `1..5` 小批微改，或顯式 `sync=True`）** | 內部呼叫 `ast.sync`（`PREEMPT`）後轉快照讀 | `FOREGROUND` | 小批改碼後幾十毫秒內自動追平並回傳最新世代，徹底消滅 Agent 改碼後立即驗收之陳舊快照幻覺 | 
| **背景增量同步**（`@on_event(SPACE_UPDATED_EVENT, background_only=True)`） | `SERIALIZE` | `BACKGROUND` | `UNORDERED` 事件自動折疊連續存檔批次，單飛序列取得寫入交易，零 `SQLITE_BUSY` 競爭且不阻塞前景快照讀 | 
| **顯式同步／全量重建／清庫**（`ast.sync` / `ast.clean`） | `PREEMPT` | `FOREGROUND` | 透過 `CancellationToken` 禮貌搶占進行中之背景增量批次（SQLite 自動回滾未提交半成品），獨佔完成追平或清庫 | 

## 6. 歷史實證防退化紅線與必測驗收門檻（Verification Gate）

1. **靜態憲法與純契約門禁**：`yscb.py dev check ast` 34 條規則 `0 FAIL / 0 WARN`；`core_v2/source/ast/` 根目錄無 `__init__.py` 與 `ast/` 子目錄，確認 `import ast` 100% 指向 Python 標準庫；`manifest.json` 零 `networkx` 依賴；全模組 `0 Any`、`0 pickle`、`0 ResourceWarning`。

2. **L0 零阻塞與無損原語門禁**：在尚未建立 `index.db` 或人工注入進行中背景寫入事務時，`outline`（含內有 C# `partial` 類別之檔案）、`slice_parts`（含 `skeleton` 與真實行號標尺）、`query_regions` 與 `apply_byte_edits`（含重疊區間拒絕與 UTF-8 多位元組無損拼接）均須毫秒級零等待通過。

3. **多語言深水區 100% 不退化回歸集**：

   * **C#**：傳統大括號與 file-scoped `namespace` 分離、`partial class` `folded_groups` 視圖折疊與姊妹提示（單檔 `symbols` 表零 `_own_*` 污染）、無 `this.` 隱式呼叫、泛型呼叫 `Foo<T>()`、條件存取 `?.`、建構子／屬性／區域函式作用域、同名異載參數選擇器 `Window.Open(string, int)` 與 0-arg 多載消歧。

   * **C / C++**：`ptr->fn()`、`Class::Method` 與 `Outer::Inner::Method` 類別外定義、`.h/.hpp` 與 `.c/.cpp` 宣告實作配對、繼承存取修飾符與模板參數切分。

   * **Python**：相對點號匯入（`from ... import`）、`__init__.py` 多跳 Barrel 定點展開、`@overload` 共存、`__all__` 匯出識別、`TYPE_CHECKING` / 局部匯入標記與 `semantic_hash` 去註解／去 Docstring 恆等性。

   * **Markdown / HTML / CSS / SPICE**：Markdown 4-backtick 巢狀圍欄、引言、表格、連結之 `SyntaxRegion` 與 `SymbolNode` 正交提取；SPICE `.subckt / .model / .param / .include / X...` 拓撲連結。

4. **增量一致性與查詢分流門禁**：

   * 驗證收集階段前置副檔名過濾（非註冊副檔名如 `.png` 零 `ScopedVfs.read_bytes` 呼叫）。

   * 驗證跨目錄同名檔（`a/README.md` vs `b/README.md`、`pkg1/__init__.py` vs `pkg2/__init__.py`）單側刪除或修改時，另一側符號與入邊 100% 零連坐誤刪；`config_hash` 變更時刪除墓碑零遺漏。

   * 驗證 Tier 0 / Tier 1（含 Tier 4 全域唯一短名新增碰撞降級 `AMBIGUOUS`）/ Tier 2 增量重連結果與 `--rebuild` 全量重建 **100% 數學等價（零幽靈邊、零漏邊）**。

   * 驗證 `callers / impact` 預設保留遞迴自呼叫邊並隔離 Markdown `references` 邊，而 `refs` / `--include-refs` 精確涵蓋跨 `source + tests + docs + config` 引用，且 `find --orphans-only` 與 `--status-filter unresolved` 精準揪出零入邊死符號與錯誤方法呼叫。
