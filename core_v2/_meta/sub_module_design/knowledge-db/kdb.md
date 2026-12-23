# 子模組架構設計規格：`knowledge-db 2.0`（多欄位混合語意檢索、雙源領域詞典、零目錄假設文檔託管雙表與工作流同步門禁）

> **所屬層級**：`Tier 1 領域檢索與知識治理模組`（`module:knowledge-db`，CLI 短別名 `kdb`）
> **模組路徑**：`core_v2/yscb/source/knowledge-db/`（公開契約 `yscb.knowledge_db.sdk` 對應 `sdk.py`，入口 `module_entry.py`）
> **上游依賴（Allowed Dependencies）**：`core`（`core.surface.sdk` / `core.surface.sdk.advanced`：`ScopedVfs`、`SpaceClient`、`ModuleDatabase`、`Contributes 2.0`、`ConfigStore`）、`ast`（`yscb.ast.sdk`：`AST_STATUS_REF`、`AST_SYNC_REF`、`AST_QUERY_NODES_REF`、`AST_PARSE_FILES_REF`、`AST_TRAVERSE_EDGES_REF`、`AST_INDEX_UPDATED_EVENT`、`AstIndexUpdatedPayload`、`EdgeKind`、`FileParseItem`、`SyncInput`、`StatusInput`、`QueryNodesInput`、`ParseFilesInput`、`TraverseEdgesInput`、`TraverseDirection`、`parse_selector`）、`agents-workflow`（宣告於 `manifest.json` `"optional"`，採受保護延遲／fallback 匯入 `yscb.agents_workflow.sdk` DTO，確保未安裝 `agents-workflow` 時模組仍可正常載入）
> **第三方執行期依賴（`pip_dependencies`）**：`fastembed`、`onnxruntime`、`numpy`、`huggingface-hub`（因屬 Tier 1 模組，`core.install` 會急切於 `.venv` 備妥上述套件；但於**執行期**若本地尚未下載模型權重或設定 `enable_vector_search=False`，詞彙 BM25、領域詞典與文檔託管檢核仍完全不觸發 ONNX 推論與網路連線）
> **狀態**：`Active Living Spec — v2.3（Landed & Ecosystem-Wired in core_v2）`

## 1. 模組定位、零號公理與四大正交業務範疇

### 1.1 模組定位與 1.x 去殼減法清單

`knowledge-db 2.0` 建立於 `core.space`（邏輯空間與消費游標底座）與 `ast 2.0`（多語言語法樹、L0 部位提取與 L1 SQLite WAL 符號圖譜）之上，與上游構成嚴格單向無環圖（`core.space -> ast -> knowledge-db`）：

- **100% 保留 1.x 經實戰驗證的外部檢索品質與容差體驗**：完整繼承四欄獨立長度正規化之多欄位加權 Okapi BM25（`k1=1.5, b=0.75`，平滑 IDF、精確匹配 `2.0x` 加成、Filter Push-Down、顯式 Opt-in `space_weights`）、`FastEmbed` ONNX 動態維度離線推論、雙軌等權 `RRF (k=60, w=0.5/0.5)` 與檔案群組 `max + 0.2 * sum` 聚合、雙重底噪過濾（純向量 Cosine `>= 0.70`、三子詞以上複合識別符詞彙覆蓋率 `>= 0.50`）、缺本地模型時之嚴格 `[GUARD]` 指引、冷熱雙模容差熔斷（`jit_vector_timeout_ms` 與冷啟動 10 符號計時探針），以及三級視圖（`Simple / Preview / Detail`）搭配 8,000 字元動態預算衰減與 `UniversalRedundancyFilter` 切片去重。
- **徹底清除 1.x 內部髒亂基礎設施與歷史越界包袱**：
  1. **退役 Pickle 全量覆寫快取（`unified.index.bin.gz` / `unified.vectors.bin` / `unified.meta.bin`）**：全面收斂至 `storage.local://knowledge-db/index.db`（`ModuleDatabase` SQLite WAL 六表與內建 `_yscb_watermarks` API），消滅單檔改動重寫數十 MB 壓縮檔的 I/O 放大。
  2. **退役自管鎖、`.worker_state.json` 檔案輪詢與舊版 Hook 腳本**：刪除 `.kdb_index.lock`、記憶體 `_index_lock`、`.worker_state.json` 及 `scripts/hook.{ast,core,dev}.py`；寫入互斥與背景觸發統一交由 `Core 2.0` 兩段事件守門（`kdb.bg_sync` 零鎖過濾 $\to$ `kdb.bg_sync_exec` `@task(lock="kdb:db", concurrency=SERIALIZE)`）與 `@on_event(AST_INDEX_UPDATED_EVENT, mapper=...)` 託管；跨進程 Stage 2 忙碌狀態改由 `ModuleDatabase` 水位鍵（`stage2_started_at_ms`、`stage2_heartbeat_ms` 15 秒 TTL、`stage2_phase`）配合原生 `ctx.has_foreground_waiters()` 零鎖協作（杜絕 Windows `os.kill(pid, 0)` 行為歧異）。
  3. **退役無消費者之發布打包器與跨模組轉發殼**：刪除 `index --export`（`SemanticBundle` `.bundle.json` 與 `bundler.py`）、刪除 `callers / callees / impact` CLI 與 SDK 轉發殼（回歸 `yscb ast` 唯一正統入口）、刪除 `contributes.knowledge-db.languages` 相容墊片（回歸 `contributes/ast.json`），並以 `aw 2.0` Stage 2 無參巨集 `@{kdb.spaces_table}()` 取代 `KNOWLEDGE_DB_SPACE` `code.func://` 反射字串。

### 1.2 零號公理與六大架構不變量

1. **零號公理（100% 版控檔案衍生性 — Zeroth Axiom of Pure File Derivability）**：`knowledge-db` 絕不儲存任何脫離 Git 版控檔案的黑盒狀態或隱藏記憶庫。本機 `storage.local://knowledge-db/`（含 `index.db` 與本地 ONNX 模型快取）在任何時刻被整包刪除後，皆可 100% 由工作區源碼／Markdown 文檔、模組 `Contributes 2.0` 宣告、專案組態以及 Git 版控之 `storage://knowledge-db/lexicon.json` 無損重建。
2. **純 `AST 2.0` 單向下游與 L1+L0 正交取數不變量**：`knowledge-db` **不直接訂閱 `SPACE_UPDATED_EVENT`**（避免與 `ast.bg_sync` 雙重搶跑），背景僅訂閱 `AST_INDEX_UPDATED_EVENT`；前景與冷啟動結合 `ctx.spaces.diff(space_id, consumer="knowledge-db")`（精確捕捉含「符號被刪空之空檔」與刪檔在內的所有檔案異動）與 L1 `AST_QUERY_NODES_REF(kinds=("file",), since_gen=acked_ast_gen, include_markup=True, sync=True, limit=0)` 定位髒檔集合，單趟透過 `ScopedVfs` 讀取髒檔 UTF-8 內容後，以 `inline_content` 按 `<= 256` 批次呼叫 L0 `AST_PARSE_FILES_REF(..., include_parts=True)` 一次取得每個符號之 `parts["doc"]` Span（透過 `span.slice_text` 切片；Markdown `section`/`doc_section` 則取 `parts["body"]` 與 `parts["signature"]`）、樹狀子成員 `children` 及 `.md` 圍欄外 `EdgeKind.REFERENCES` 引用邊（濾除 Frontmatter 行區間並保留 `edge.snippet` 供檢核 `file:///`）。
3. **顯式 SQLite 四欄長度表徵與 `fqn` 無碰撞向量繼承不變量**：捨棄黑盒 SQLite `FTS5`，於 `index.db`（Schema v3）建立顯式 `VACUUM` 安全 `sym_rowid INTEGER PRIMARY KEY` 與四欄長度 `symbols(len_name, len_sig, len_members, len_doc)`、整數 `sym_rowid` 壓縮倒排表 `postings(term, sym_rowid, f_name, f_sig, f_members, f_doc) WITHOUT ROWID`（JOIN `symbols.sym_rowid` 取代長字串鍵重複儲存）與正規化 `float16 BLOB`（相容自動讀取舊 `float32 BLOB`）`symbol_vectors` 表；符號上方插入行導致行號平移時，憑包含完整限定名之複合鍵 `(file_path, fqn, kind, text_hash, model_name)` 於 SQLite 內 $O(1)$ 原地繼承舊向量，徹底杜絕同檔並列／嵌套類別同名方法碰撞，零重複 ONNX 推論。
4. **雙源領域詞典邊界、雙向等價索引與查詢期零重建不變量**：領域詞典僅收錄**專案領域術語、核心概念、縮寫及中英同義／別名／關聯詞**，**嚴格排除 `DN-XX`（工程妥協防坑應直接寫於源碼 Docstring 或 `DESIGN_NOTES.md`）與 `DR-XX`（計畫局部決策紀錄）**；記憶體載入時自動為 `synonyms` 建立雙向對稱反向索引（`aliases` 維持單向展開）並套用 Max-Weight Retention（`1.0 > 0.6 > 0.25`），詞典編修 `0 ms` 免重建索引即時生效；切換 `embedding_model` 僅重算 `symbol_vectors` 表。
5. **缺模型嚴格 `[GUARD]` 守衛與雙模輸出潔淨不變量**：當 `enable_vector_search=True` 且本地尚未下載對應 ONNX 權重時，`search` 絕不私自發起網路連線——透過 `SearchOutput.guard_notice` 承載顯式 `[GUARD]` 提示要求 Agent 停步請示開發者執行 `yscb kdb model download` 或關閉 `enable_vector_search`：於人類文字模式由 `SearchOutput.render_text()` 渲染於輸出頂部；於 `--json` 模式由 Core CLI 跳過 `render_text()` 並直接序列化 DTO 欄位，確保 `stdout` 100% 純淨 JSON 且無須改動 `core` 核心或讀取 CLI 內部 `CallerMode`。
6. **零目錄結構假設之文檔雙表多空間分流與零誤報檢核不變量**：文檔治理不硬編碼任何 `docs/` 目錄樹規則，僅對納管空間內之 `.md`（剝離 UTF-8 BOM 與正規化 `\r\n` 後）檢視頂部 Frontmatter 是否含託管專屬簽章鍵（`doc_type / source_paths / related_docs`）分流寫入 `managed_docs` 或 `unmanaged_docs`（空間成員關係統一透過 `file_spaces` 多對多關聯，支援單檔跨多空間零覆蓋）；未託管文檔 100% 可搜尋且零報錯，已託管文檔僅執行 `D1`～`D4` 四條高確定性檢核。

### 1.3 四大不重疊宏觀業務範疇（Orthogonal Business Domains）

| 業務域編號與名稱 | 核心解決問題 | 持久化與資料來源（100% 符合零號公理） | 對外能力出口 |
| :--- | :--- | :--- | :--- |
| **① 語意與混合搜尋** | 未知路徑下之跨語言代碼與 Markdown 章節精準定位與切片預覽 | `AST 2.0` (L1+L0) + `ScopedVfs` 原文 $\to$ `index.db` (`symbols`, `file_spaces`, `postings`, `symbol_vectors`) | `kdb search`、`KDB_SEARCH_REF`、`knowledge-db` 技能、`CODE_EXPLORATION_TOOLS` 插槽 |
| **② 領域詞典管理與釋義** | 專有名詞／縮寫秒級釋義（`means`）與中英跨詞彙搜尋召回擴展 | `Contributes 2.0` 唯讀模組基底 + Git 版控 `storage://knowledge-db/lexicon.json` 專案自訂層 | `kdb means`、`kdb lexicon list/add/set/remove`、`KDB_MEANS_REF` |
| **③ Header 驅動文檔託管與治理** | 零目錄假設納管清冊盤點、死鏈／斷錨／失效 `source_paths`／自有類別符號漂移防線 | 納管空間 `.md` Header + L0 `REFERENCES` 邊 + L1 符號樹 $\to$ `index.db` (`managed_docs`, `unmanaged_docs`) | `kdb docs list/check`、`KDB_DOCS_LIST_REF`、`KDB_DOCS_CHECK_REF`、`kdb.sync_docs` 門禁 |
| **④ 空間視野與語料／模型觀測** | Opt-in 空間權重治理、雙水位與向量覆蓋率診斷、離線 ONNX 權重預載 | `space_weights` 組態、`ModuleDatabase` 水位 API（`_yscb_watermarks`）、`storage.local://knowledge-db/models/` | `kdb status`、`kdb index`、`kdb clean`、`kdb model status/download`、`@{kdb.spaces_table}()` |

### 1.4 模組目錄與內部單向依賴分層拓撲

```text
core_v2/yscb/source/knowledge-db/
├── manifest.json                   # Tier 1 模組清單 (dependencies: core, ast; pip_dependencies: fastembed, onnxruntime, numpy)
├── contributes/
│   ├── knowledge-db.json           # 零硬編碼業務空間（space_weights={}）、核心詞條與預設 doc_types
│   └── agents-workflow.json        # 貢獻正交 knowledge-db 技能、CODE_EXPLORATION_TOOLS、@{kdb.spaces_table}()、頂層 wires 與靜態插槽
├── assets/
│   ├── usage_guide.md              # HOW_TO_YSCB_MODULES 速查卡
│   ├── config_guide.md             # HOW_TO_CONFIG_MODULES 組態速查卡
│   └── skills/
│       └── knowledge-db/           # 正交語意檢索、詞典釋義與文檔治理技能及 references/{registered-spaces,doc-governance-guide}.md
├── sdk.py                          # [L0 公開契約層] yscb.knowledge_db.sdk 強型別不可變 DTO 與 6 支公開 TaskRef
├── module_entry.py                 # [L4 宣告式門面層] KnowledgeDbModule (13 支 CLI @task、@on_event、aw 巨集與門禁)
└── knowledge_db/
    ├── config.py                   # [L0] KnowledgeDBConfig 與 KDB_EXTENSION_POINTS 強型別定義
    ├── lexical/                    # [L1 純標準庫詞彙原語] MultilingualTokenizer、四欄獨立 avgdl BM25 與子詞覆蓋率
    ├── lexicon/                    # [L1 雙源詞典原語] 雙向同義詞反向索引、storage://@/lexicon.json CRUD 與查詢期展開
    ├── embedding/                  # [L1 向量推論原語] 離線探針先行 FastEmbed ONNX 封裝、動態維度與 10 符號計時探針
    ├── governance/                 # [L1 文檔託管原語] BOM/CRLF 安全 Header 解析、GFM Slug 計算與 D1~D4 檢核器
    ├── store/                      # [L2 SQLite WAL 倉儲層] index.db 六表讀寫快照、fqn 向量繼承與單空間引用計數清理
    ├── sync/                       # [L3 增量協調層] L1+L0 兩階段差量同步、微批次向量補齊與跨進程冷熱容差狀態機
    ├── retrieval/                  # [L3 混合檢索層] Selector 推導、Filter Push-Down、0.5/0.5 RRF、雙底噪與 [GUARD]
    └── formatter/                  # [L3 視圖渲染層] Simple/Preview/Detail 三級視圖、8,000 字元衰減與切片去重
```

```mermaid
graph TD
    M["module_entry.py (KnowledgeDbModule)"] --> RET["retrieval/ (BM25 + ONNX RRF & GUARD)"]
    M --> FMT["formatter/ (3-Tier View & RedundancyFilter)"]
    M --> SYNC["sync/ (2-Stage L1+L0 Delta Sync & Tolerance)"]
    M --> LEX["lexicon/ (Bidirectional Lexicon CRUD & Expansion)"]
    M --> GOV["governance/ (Header Parser, GFM Slug & D1-D4)"]
    RET --> STORE["store/ (SQLite WAL 6-Table Repository)"]
    RET --> LEXICAL["lexical/ (MultilingualTokenizer & 4-Field BM25)"]
    RET --> LEX
    RET --> EMB["embedding/ (FastEmbed ONNX & 10-Symbol Probe)"]
    SYNC --> STORE
    SYNC --> LEXICAL
    SYNC --> EMB
    SYNC --> GOV
    STORE --> CFG["config.py + sdk.py (L0 Pure Contracts)"]
    LEXICAL --> CFG
    LEX --> CFG
    EMB --> CFG
    GOV --> CFG
```

## 2. `Contributes 2.0` 擴充規格與組態契約

### 2.1 `ExtensionPointSpec` 強型別擴充規格（`contributes/knowledge-db.json`）

- **零硬編碼業務空間原則（Zero Default Business Spaces）**：比照 `core` 與 `ast` 2.0 確立之零預設業務空間公理，`knowledge-db` 自身於 `contributes/knowledge-db.json` **不預設宣告任何硬編碼業務空間**（`"space_weights": {}`）；系統級文檔與計畫空間權重（`"/docs": 1.2`、`"/plans": 0.85`）由定義這兩個空間之 `agents-workflow`（透過 `agents-workflow/contributes/{ast,knowledge-db}.json` 同步向 `ast` 與 `knowledge-db` 註冊）注入，而各專案的業務源碼空間（如母倉之 `"project/module_source": 1.0`）則由宿主專案透過 `config://knowledge-db/contribute.json` 顯式宣告，徹底杜絕懸空或幽靈預設空間。

```python
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Final

from core.surface.sdk import (
    ContribField,
    ExtensionPointSpec,
    MergeStrategy,
)


@dataclass(frozen=True, slots=True)
class LexiconContribSpec:
    """Single domain term entry contributed declaratively by a module or project contribute.json."""

    definition: str = ""
    synonyms: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Bidirectional equivalent terms (query weight 0.6)"),
    ] = ()
    aliases: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Directional alias expansions when this term is queried (weight 0.6)"),
    ] = ()
    related: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Associative neighbor terms (query weight 0.25)"),
    ] = ()


KDB_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="space_weights",
        payload_type=Mapping[str, float],
        merge_strategy=MergeStrategy.MERGE,
        description="Explicit opt-in core.space IDs mapped to positive retrieval score multipliers (> 0.0).",
    ),
    ExtensionPointSpec(
        name="lexicon",
        payload_type=Mapping[str, LexiconContribSpec],
        merge_strategy=MergeStrategy.MERGE,
        description="Read-only base domain terminology definitions, bidirectional synonyms (0.6), directional aliases (0.6), and related terms (0.25).",
    ),
    ExtensionPointSpec(
        name="doc_types",
        payload_type=tuple[str, ...],
        merge_strategy=MergeStrategy.EXTEND,
        description="Allowed managed Markdown header doc_type values (self-contributed defaults: readme, topic, design_notes, changelog, overview).",
    ),
)
```

**`knowledge-db/contributes/knowledge-db.json` 自我貢獻基準範例**：

```json
{
  "space_weights": {},
  "doc_types": [
    "readme",
    "topic",
    "design_notes",
    "changelog",
    "overview"
  ],
  "lexicon": {
    "RRF": {
      "definition": "Reciprocal Rank Fusion (k=60)，融合多欄位加權 BM25 與 ONNX 餘弦相似度排名的無母數融合演算法。",
      "synonyms": ["倒數排名融合", "Reciprocal Rank Fusion"],
      "related": ["BM25", "embedding", "hybrid_search"]
    },
    "ManagedDoc": {
      "definition": "knowledge-db 2.0 以頂部 YAML Frontmatter 託管簽章鍵（doc_type/source_paths/related_docs）與 status/last_updated 識別之受管知識庫文檔，納入 D1~D4 一致性與漂移檢核。",
      "synonyms": ["託管文檔", "受管文檔"],
      "related": ["SpaceWeights", "RRF"]
    },
    "SpaceWeights": {
      "definition": "knowledge-db 2.0 顯式 opt-in 檢索空間權重映射（contributes/knowledge-db.json 與 config://knowledge-db/contribute.json），採零預設空間原則控制納入索引之空間與排序加成。",
      "synonyms": ["空間權重"],
      "aliases": ["space_weights"],
      "related": ["ManagedDoc", "RRF"]
    }
  }
}
```

### 2.2 強型別運作組態契約 `KnowledgeDBConfig`（`config://knowledge-db`）

運作期組態遵循 `config.local://knowledge-db/config.local.json` 覆蓋 `config://knowledge-db/config.project.json` 之雙層優先序（`int | Literal["auto"]` 原生受 `Core 2.0` `DataclassCodec` 與 `SchemaExporter` 雙向驗證支援）：

```python
from dataclasses import dataclass
import os
from typing import Final, Literal

DEFAULT_EMBEDDING_MODEL: Final[str] = "BAAI/bge-small-zh-v1.5"


@dataclass(frozen=True, slots=True)
class KnowledgeDBConfig:
    """config://knowledge-db 強型別運作期組態契約。"""

    enable_vector_search: bool = True
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    jit_vector_timeout_ms: int = 3000
    vector_batch_size: int = 32
    max_threads: int | Literal["auto"] = "auto"

    def resolve_thread_budget(self) -> int:
        """Resolve effective ONNX thread budget ('auto' or <= 0 -> max(1, min(4, cpu_count // 2)))."""
        cpu_total = os.cpu_count() or 1
        auto_budget = max(1, min(4, cpu_total // 2))
        if isinstance(self.max_threads, str) or self.max_threads <= 0:
            return auto_budget
        return max(1, min(self.max_threads, cpu_total))
```

## 3. 公開契約門面 `yscb.knowledge_db.sdk`（`core_v2/yscb/source/knowledge-db/sdk.py`）

`sdk.py` 僅依賴 Python 3.11+ 標準庫與 `core.surface.sdk`（零 `Any`、零第三方向量庫匯入、零檔案寫入副作用），匯出搜尋、詞典釋義、文檔雙表檢核與索引狀態 DTO 及 **6 支跨模組公開 `TaskRef`**（注意 `SearchInput` 之 `preview / detail / simple` 綁定互斥 `group="view"`，而正交預算參數 `limit` 與 `max_snippet_lines` 不設互斥群組，可自由並用）：

```python
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Final, Literal, Optional

from core.surface.sdk import (
    Arg,
    ExitCodeProvider,
    HumanRenderable,
    Option,
    TaskRef,
)

SearchTier = Literal["auto", "simple", "preview", "detail"]
RetrievalMode = Literal["hybrid_rrf", "lexical_bm25_degraded", "lexical_bm25_only"]
LexiconSourceKind = Literal["contributes", "project", "merged"]
DocStatus = Literal["draft", "active", "deprecated", "archived"]
DocScopeFilter = Literal["all", "managed", "unmanaged"]


class DocIssueSeverity(Enum):
    """Deterministic managed document validation severity."""

    ERROR = "error"
    WARN = "warn"


class DocCheckCategory(Enum):
    """Managed document D1-D4 validation rule categories."""

    D1_HEADER_SCHEMA = "D1_HEADER_SCHEMA"
    D2_SOURCE_PATH_MISSING = "D2_SOURCE_PATH_MISSING"
    D3_BROKEN_LINK_OR_ANCHOR = "D3_BROKEN_LINK_OR_ANCHOR"
    D4_BROKEN_SYMBOL_ANCHOR = "D4_BROKEN_SYMBOL_ANCHOR"
    D4_STALE_MEMBER_REF = "D4_STALE_MEMBER_REF"


# --- ① 語意與混合搜尋 DTO ---


@dataclass(frozen=True, slots=True)
class SearchInput:
    """Input DTO for knowledge-db.search / CLI 'yscb kdb search'."""

    query: Annotated[tuple[str, ...], Arg(summary="Search keywords, symbol selector, or natural-language concept")]
    preview: Annotated[
        bool,
        Option(short="s", summary="Tier 2 preview mode with line-numbered code/doc snippets", group="view"),
    ] = False
    detail: Annotated[
        bool,
        Option(short="d", summary="Tier 3 full diagnostic mode with matched terms and symbol IDs", group="view"),
    ] = False
    simple: Annotated[
        bool,
        Option(summary="Tier 1 compact file/symbol outline without snippets", group="view"),
    ] = False
    space: Annotated[
        Optional[str],
        Option(summary="Restrict search to a single registered space ID"),
    ] = None
    ftype: Annotated[
        Optional[str],
        Option(summary="Filter by file extension(s) without dot; supports comma-separated list (e.g. py,md,cs)"),
    ] = None
    kind: Annotated[
        tuple[str, ...],
        Option(summary="Filter by AST symbol kinds (e.g. class, function, method, section)"),
    ] = ()
    lang: Annotated[
        tuple[str, ...],
        Option(summary="Filter by language IDs (e.g. python, markdown, csharp)"),
    ] = ()
    limit: Annotated[
        str,
        Option(summary="Maximum returned items ('auto' or positive integer)"),
    ] = "auto"
    max_snippet_lines: Annotated[
        int,
        Option(summary="Maximum preview lines per symbol before truncation hint"),
    ] = 40
    lexical_only: Annotated[
        bool,
        Option(summary="Bypass ONNX vector inference and run pure weighted BM25"),
    ] = False
    file_uri: Annotated[
        bool,
        Option(summary="Include full file:/// URI in output"),
    ] = False


@dataclass(frozen=True, slots=True)
class SearchCodeSnippet:
    """Line-bounded source or Markdown snippet attached in preview/detail tiers."""

    code: str
    code_lines: tuple[int, int]
    full_code_lines: Optional[tuple[int, int]] = None
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class SearchMatchItem:
    """Single ranked symbol match within a file group."""

    name: str
    kind: str
    line_number: int
    end_line: int
    score: float
    signature: str = ""
    summary: str = ""
    snippet: Optional[SearchCodeSnippet] = None
    symbol_id: Optional[str] = None
    matched_terms: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FileSearchGroup:
    """File-grouped ranked hits (total_score = max(S_i) + 0.2 * sum(S_j)) after redundancy filtering."""

    file_path: str
    total_score: float
    language: str
    items: tuple[SearchMatchItem, ...]
    file_uri: Optional[str] = None
    spaces: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SearchOutput(HumanRenderable):
    """Output DTO for knowledge-db.search preserving 3-tier token density and [GUARD] notices."""

    query: str
    tier: Literal["simple", "preview", "detail"]
    retrieval_mode: RetrievalMode
    ast_generation: int
    total: int
    results: tuple[FileSearchGroup, ...]
    guard_notice: str = ""
    degraded_notice: str = ""
    expanded_terms: tuple[str, ...] = ()

    def render_text(self) -> str:
        lines: list[str] = []
        if self.guard_notice:
            lines.append(self.guard_notice)
        if self.degraded_notice:
            lines.append(self.degraded_notice)
        if not self.results:
            lines.append(f"[knowledge-db] 查無匹配結果: {self.query!r} (mode={self.retrieval_mode})")
            return "\n".join(lines)
        lines.append(
            f"[knowledge-db] 查詢 {self.query!r} 命中 {self.total} 個檔案群組 "
            f"(tier={self.tier}, mode={self.retrieval_mode}, gen={self.ast_generation}):"
        )
        for grp in self.results:
            uri_tail = f" ({grp.file_uri})" if grp.file_uri else ""
            sp_tail = f" spaces={list(grp.spaces)}" if (self.tier == "detail" and grp.spaces) else ""
            lines.append(f"  {grp.file_path} [{grp.language}, score={grp.total_score:.4f}]{sp_tail}{uri_tail}")
            for itm in grp.items:
                sig = f" :: {itm.signature}" if itm.signature else f" :: {itm.name}"
                lines.append(
                    f"    L{itm.line_number}-L{itm.end_line} [{itm.kind}, {itm.score:.4f}]{sig}"
                )
                if self.tier == "detail":
                    if itm.symbol_id:
                        lines.append(f"      id: {itm.symbol_id}")
                    if itm.matched_terms:
                        lines.append(f"      matched_terms: {', '.join(itm.matched_terms)}")
                if itm.summary and self.tier in ("preview", "detail"):
                    lines.append(f"      doc: {itm.summary}")
                if itm.snippet is not None:
                    for raw_ln in itm.snippet.code.splitlines():
                        lines.append(f"      | {raw_ln}")
                    if itm.snippet.truncated and itm.snippet.full_code_lines is not None:
                        f_start, f_end = itm.snippet.full_code_lines
                        shown = itm.snippet.code_lines[1] - itm.snippet.code_lines[0] + 1
                        omitted = max(1, (f_end - f_start + 1) - shown)
                        lines.append(
                            f"      | ... [truncated {omitted} lines; "
                            f"target spans lines {f_start}-{f_end}, use 'yscb ast slice' to view]"
                        )
        return "\n".join(lines)


# --- ② 領域詞典釋義 DTO ---


@dataclass(frozen=True, slots=True)
class LexiconEntry:
    """Unified merged domain lexicon entry feeding both 'kdb means' and query-time expansion."""

    term: str
    definition: str = ""
    synonyms: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    source: LexiconSourceKind = "project"
    contributors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MeansInput:
    """Input DTO for knowledge-db.means / CLI 'yscb kdb means'."""

    term: Annotated[str, Arg(summary="Domain term, concept name, or acronym to look up")]
    exact: Annotated[
        bool,
        Option(summary="Match normalized term/synonym/alias keys only without substring fallback"),
    ] = False


@dataclass(frozen=True, slots=True)
class MeansOutput(HumanRenderable, ExitCodeProvider):
    """Output DTO for knowledge-db.means."""

    query: str
    exact_matches: tuple[LexiconEntry, ...]
    related_matches: tuple[LexiconEntry, ...] = ()

    def exit_code(self) -> int:
        return 0 if (self.exact_matches or self.related_matches) else 1

    def render_text(self) -> str:
        if not self.exact_matches and not self.related_matches:
            return f"[knowledge-db] 詞典未收錄術語: {self.query!r}（可使用 'yscb kdb search' 進行全文語意檢索）"
        lines: list[str] = []
        for entry in (*self.exact_matches, *self.related_matches):
            lines.append(f"=== {entry.term} [{entry.source}] ===")
            if entry.definition:
                lines.append(f"  定義: {entry.definition}")
            if entry.synonyms:
                lines.append(f"  同義詞 (0.6x 雙向): {', '.join(entry.synonyms)}")
            if entry.aliases:
                lines.append(f"  別名展開 (0.6x 單向): {', '.join(entry.aliases)}")
            if entry.related:
                lines.append(f"  關聯詞 (0.25x): {', '.join(entry.related)}")
        return "\n".join(lines)


# --- ③ 文檔託管雙表與一致性檢核 DTO ---


@dataclass(frozen=True, slots=True)
class ManagedDocRecord:
    """Row representation of a header-governed Markdown file in managed_docs (multi-space via file_spaces)."""

    file_path: str
    spaces: tuple[str, ...]
    doc_type: str
    status: str
    source_paths: tuple[str, ...] = ()
    related_docs: tuple[str, ...] = ()
    last_updated: str = ""
    has_header_error: bool = False


@dataclass(frozen=True, slots=True)
class UnmanagedDocRecord:
    """Row representation of an un-governed Markdown file in unmanaged_docs (multi-space via file_spaces)."""

    file_path: str
    spaces: tuple[str, ...]
    title: str
    frontmatter_kind: Literal["none", "other"] = "none"


@dataclass(frozen=True, slots=True)
class DocsListInput:
    """Input DTO for knowledge-db.docs_list / CLI 'yscb kdb docs list'."""

    scope: Annotated[
        DocScopeFilter,
        Option(summary="Table filter: all | managed | unmanaged"),
    ] = "all"
    space: Annotated[
        Optional[str],
        Option(summary="Filter by space ID"),
    ] = None
    status: Annotated[
        Optional[DocStatus],
        Option(summary="Filter managed docs by lifecycle status"),
    ] = None


@dataclass(frozen=True, slots=True)
class DocsListOutput(HumanRenderable):
    """Dual-table inventory snapshot output DTO for knowledge-db.docs_list."""

    ast_generation: int
    managed: tuple[ManagedDocRecord, ...]
    unmanaged: tuple[UnmanagedDocRecord, ...]

    def render_text(self) -> str:
        lines = [
            f"[knowledge-db] 文檔託管雙表清冊 (gen={self.ast_generation}, "
            f"已託管={len(self.managed)}, 未託管={len(self.unmanaged)}):"
        ]
        if self.managed:
            lines.append("  [Managed Docs]")
            for doc in self.managed:
                err_flag = " [HEADER_ERROR]" if doc.has_header_error else ""
                sp_str = ",".join(doc.spaces)
                lines.append(
                    f"    {doc.file_path} (spaces=[{sp_str}], type={doc.doc_type}, "
                    f"status={doc.status}, sources={len(doc.source_paths)}){err_flag}"
                )
        if self.unmanaged:
            lines.append("  [Unmanaged Docs Inventory]")
            for udoc in self.unmanaged:
                sp_str = ",".join(udoc.spaces)
                lines.append(
                    f"    {udoc.file_path} (spaces=[{sp_str}], fm={udoc.frontmatter_kind}, title={udoc.title!r})"
                )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class DocValidationIssue:
    """Single deterministic D1-D4 validation diagnostic on a managed Markdown document."""

    file_path: str
    line: int
    category: DocCheckCategory
    severity: DocIssueSeverity
    message: str
    fix_hint: str = ""


@dataclass(frozen=True, slots=True)
class DocsCheckInput:
    """Input DTO for knowledge-db.docs_check / CLI 'yscb kdb docs check'."""

    path_prefix: Annotated[
        Optional[str],
        Arg(summary="Optional file or directory prefix filter; omit for full-workspace check & watermark stamp"),
    ] = None
    strict: Annotated[
        bool,
        Option(summary="Promote D4 scoped backtick member drift warnings (WARN) to hard errors (ERROR)"),
    ] = False


@dataclass(frozen=True, slots=True)
class DocsCheckOutput(HumanRenderable, ExitCodeProvider):
    """Output DTO for knowledge-db.docs_check."""

    ast_generation: int
    checked_managed_count: int
    unmanaged_count: int
    error_count: int
    warn_count: int
    watermark_stamped: bool
    issues: tuple[DocValidationIssue, ...] = ()

    def exit_code(self) -> int:
        return 1 if self.error_count > 0 else 0

    def render_text(self) -> str:
        stamp_note = " [stamped last_docs_check_gen]" if self.watermark_stamped else ""
        lines = [
            f"[knowledge-db] 文檔一致性檢核 (gen={self.ast_generation}, 已檢核託管文檔={self.checked_managed_count}, "
            f"未託管略過={self.unmanaged_count}, errors={self.error_count}, warns={self.warn_count}){stamp_note}"
        ]
        for iss in self.issues:
            lines.append(
                f"  [{iss.severity.value.upper()}] {iss.file_path}:L{iss.line} ({iss.category.value}) {iss.message}"
            )
            if iss.fix_hint:
                lines.append(f"    Hint: {iss.fix_hint}")
        return "\n".join(lines)


# --- ④ 空間語料與模型狀態觀測 DTO ---


@dataclass(frozen=True, slots=True)
class SpaceCorpusStats:
    """Per-space weight, watermark alignment, and indexed document/symbol counts."""

    space_id: str
    weight: float
    space_generation: int
    acked_space_generation: int
    in_sync: bool
    indexed_files: int
    symbol_count: int
    managed_doc_count: int
    unmanaged_doc_count: int


@dataclass(frozen=True, slots=True)
class VectorIndexStats:
    """ONNX vector table coverage and dimensionality summary."""

    enabled: bool
    model_name: str
    model_downloaded: bool
    dimension: int
    embedded_symbols: int
    total_symbols: int
    coverage_pct: float
    stage2_busy_elapsed_ms: int = 0


@dataclass(frozen=True, slots=True)
class KdbStatusInput:
    """Input DTO for knowledge-db.status / CLI 'yscb kdb status'."""

    space: Annotated[
        Optional[str],
        Arg(summary="Optional space ID filter; omit for all weighted spaces"),
    ] = None
    all_spaces: Annotated[
        bool,
        Option(short="a", long_name="all", summary="Display all weighted spaces"),
    ] = False


@dataclass(frozen=True, slots=True)
class KdbStatusOutput(HumanRenderable):
    """Lock-free O(1) observability snapshot output DTO for knowledge-db.status."""

    db_exists: bool
    retrieval_mode: RetrievalMode
    ast_generation: int
    acked_ast_generation: int
    last_docs_check_gen: int
    total_symbols: int
    total_postings_terms: int
    lexicon_term_count: int
    managed_doc_count: int
    unmanaged_doc_count: int
    vector: VectorIndexStats
    spaces: tuple[SpaceCorpusStats, ...]

    def render_text(self) -> str:
        lines = [
            f"[knowledge-db] Status: db={'ready' if self.db_exists else 'missing'} "
            f"mode={self.retrieval_mode} ast_gen={self.acked_ast_generation}/{self.ast_generation} "
            f"docs_checked_gen={self.last_docs_check_gen}",
            f"  corpus: symbols={self.total_symbols} terms={self.total_postings_terms} "
            f"lexicon={self.lexicon_term_count} managed_docs={self.managed_doc_count} "
            f"unmanaged_docs={self.unmanaged_doc_count}",
            f"  vector: enabled={self.vector.enabled} model={self.vector.model_name} "
            f"downloaded={self.vector.model_downloaded} dim={self.vector.dimension} "
            f"coverage={self.vector.embedded_symbols}/{self.vector.total_symbols} ({self.vector.coverage_pct:.1f}%) "
            f"stage2_busy_ms={self.vector.stage2_busy_elapsed_ms}",
        ]
        for sp in self.spaces:
            lines.append(
                f"  space {sp.space_id} (w={sp.weight}): gen={sp.acked_space_generation}/{sp.space_generation} "
                f"files={sp.indexed_files} symbols={sp.symbol_count} "
                f"docs(managed={sp.managed_doc_count}, unmanaged={sp.unmanaged_doc_count})"
            )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class KdbIndexInput:
    """Input DTO for knowledge-db.index / CLI 'yscb kdb index'."""

    space: Annotated[
        Optional[str],
        Arg(summary="Optional target space ID; omit to index union of all space_weights spaces"),
    ] = None
    all_spaces: Annotated[
        bool,
        Option(short="a", long_name="all", summary="Index all weighted spaces"),
    ] = False
    force: Annotated[
        bool,
        Option(short="f", summary="Force full rebuild of BM25 postings, vectors, and doc tables"),
    ] = False


@dataclass(frozen=True, slots=True)
class KdbIndexOutput(HumanRenderable):
    """Output DTO for knowledge-db.index."""

    acked_ast_generation: int
    updated_files: int
    deleted_files: int
    total_symbols: int
    reused_vectors: int
    computed_vectors: int
    managed_docs: int
    unmanaged_docs: int
    elapsed_ms: float

    def render_text(self) -> str:
        return (
            f"[knowledge-db] Index Synced (gen={self.acked_ast_generation}): "
            f"updated_files={self.updated_files} deleted_files={self.deleted_files} "
            f"symbols={self.total_symbols} vectors(reused={self.reused_vectors}, computed={self.computed_vectors}) "
            f"docs(managed={self.managed_docs}, unmanaged={self.unmanaged_docs}) ({self.elapsed_ms:.1f}ms)"
        )


# --- 6 支正交跨模組公開 TaskRef ---

KDB_SEARCH_REF: Final[TaskRef[SearchInput, SearchOutput]] = TaskRef(
    "knowledge-db.search", SearchInput, SearchOutput
)
KDB_MEANS_REF: Final[TaskRef[MeansInput, MeansOutput]] = TaskRef(
    "knowledge-db.means", MeansInput, MeansOutput
)
KDB_DOCS_LIST_REF: Final[TaskRef[DocsListInput, DocsListOutput]] = TaskRef(
    "knowledge-db.docs_list", DocsListInput, DocsListOutput
)
KDB_DOCS_CHECK_REF: Final[TaskRef[DocsCheckInput, DocsCheckOutput]] = TaskRef(
    "knowledge-db.docs_check", DocsCheckInput, DocsCheckOutput
)
KDB_STATUS_REF: Final[TaskRef[KdbStatusInput, KdbStatusOutput]] = TaskRef(
    "knowledge-db.status", KdbStatusInput, KdbStatusOutput
)
KDB_INDEX_REF: Final[TaskRef[KdbIndexInput, KdbIndexOutput]] = TaskRef(
    "knowledge-db.index", KdbIndexInput, KdbIndexOutput
)
```

## 4. CLI 13 子命令、安全分級與三級高信噪比渲染契約

### 4.1 13 支 CLI 子命令與 `@task` 1:1 宣告對映矩陣

- **6 支核心查詢與索引指令**直接對應 `yscb.knowledge_db.sdk` 之公開 `TaskRef`；**7 支運維與詞典編修子命令**（`clean`、`model status`、`model download`、`lexicon list/add/set/remove`）定義於 `module_entry.py`，不增加跨模組 SDK 表面積。
- 全域 `--json` 統一由 `Core 2.0` `core.surface.cli` 序列化輸出 DTO；於人類文字模式，`guard_notice` 與 `degraded_notice` 直接由 `SearchOutput.render_text()` 渲染於輸出頂部；於 `--json` 模式下 Core CLI 自動跳過 `render_text()` 並由 DTO 欄位純淨承載，絕不污染 JSON 串流，亦無須跨界讀取 CLI 內部 `CallerMode`。

| 業務域 | CLI 指令語法 | 綁定 `TaskId` | 安全分級 / 派發 / 鎖 | 預設行為與關鍵契約 |
| :--- | :--- | :--- | :--- | :--- |
| **語意搜尋** | `yscb kdb search <query...> [-s\|-d\|--simple] [--space] [--ftype] [--kind] [--lang] [--limit] [--max-snippet-lines 40] [--lexical-only] [--file-uri]` | `knowledge-db.search` | `SAFE` / `HYBRID` / `lock=None` | 四欄 BM25 + 雙向詞典展開 + ONNX RRF；缺模型輸出 `[GUARD]` |
| **索引觀測** | `yscb kdb index [space] [-a] [-f]` | `knowledge-db.index` | `CONDITIONAL` / `HYBRID` / `kdb:db (PREEMPT)` | 全空間同步推進 `acked_ast_gen`；單空間同步僅推進 `space_gen:<space>` |
| **索引觀測** | `yscb kdb status [space] [-a]` | `knowledge-db.status` | `SAFE` / `HYBRID` / `lock=None` | $O(1)$ 零鎖讀取世代水位、Stage 2 忙碌耗時、向量覆蓋率與雙表統計 |
| **索引觀測** | `yscb kdb clean [space] [-a]` | `knowledge-db.clean` | `GATED` / `COLD_ONLY` / `kdb:db (PREEMPT)` | 無參／`-a` 清空整庫；指定單一 `space` 僅移除 `file_spaces` 關聯並回收零參照孤兒檔 |
| **模型治理** | `yscb kdb model status` | `knowledge-db.model_status` | `SAFE` / `HYBRID` / `lock=None` | 探測本地 ONNX 權重目錄、就緒狀態與實際 `embedding_size` 維度 |
| **模型治理** | `yscb kdb model download [-f]` | `knowledge-db.model_download` | `CONDITIONAL` / `COLD_ONLY` / `lock=None` | 獨立冷進程顯式下載 FastEmbed ONNX 權重至 `storage.local://@/models/` |
| **領域詞典** | `yscb kdb means <term> [--exact]` | `knowledge-db.means` | `SAFE` / `HYBRID` / `lock=None` | 秒級查詢合併後詞典釋義、雙向同義詞（`0.6`）、單向別名（`0.6`）與關聯詞（`0.25`） |
| **領域詞典** | `yscb kdb lexicon list [--source] [-q]` | `knowledge-db.lexicon_list` | `SAFE` / `HYBRID` / `lock=None` | 檢視 `contributes` 基底與專案 `lexicon.json` 詞條清冊 |
| **領域詞典** | `yscb kdb lexicon add <term> [-d] [--synonyms] [--aliases] [--related]` | `knowledge-db.lexicon_add` | `CONDITIONAL` / `HYBRID` / `kdb:lexicon (SERIALIZE)` | 新增詞條至 `storage://knowledge-db/lexicon.json`（禁 `DN/DR-XX`，已存在則報錯） |
| **領域詞典** | `yscb kdb lexicon set <term> [-d] [--synonyms] [--aliases] [--related]` | `knowledge-db.lexicon_set` | `CONDITIONAL` / `HYBRID` / `kdb:lexicon (SERIALIZE)` | 新增或更新專案詞條（可覆寫基底釋義並聯集擴充關聯詞群） |
| **領域詞典** | `yscb kdb lexicon remove <term>` | `knowledge-db.lexicon_remove` | `CONDITIONAL` / `HYBRID` / `kdb:lexicon (SERIALIZE)` | 自專案 `lexicon.json` 刪除詞條；若僅屬唯讀 `contributes` 則報錯提示 |
| **文檔託管** | `yscb kdb docs list [--scope] [--space] [--status]` | `knowledge-db.docs_list` | `SAFE` / `HYBRID` / `lock=None` | 透過 `file_spaces` 關聯輸出 `managed_docs` 與 `unmanaged_docs` 雙表清冊 |
| **文檔託管** | `yscb kdb docs check [path_prefix] [--strict]` | `knowledge-db.docs_check` | `SAFE` / `HYBRID` / `lock=None` | 執行 `D1`～`D4` 檢核；全倉無過濾且 `0 ERROR` 時簽章 `last_docs_check_gen` |

### 4.2 三級視圖、8,000 字元階梯衰減、分數斷崖與雙重去重不變量

1. **三級視圖資訊密度控制**：
   - **Tier 1（預設 `auto / simple`）**：預設輸出工作區相對路徑 `path Lstart-Lend`（僅顯式傳入 `--file-uri` 時附帶 `file:///`），省略 `snippet`、`symbol_id` 與 `matched_terms`，最大化單次廣域探索信噪比。
   - **Tier 2（`-s / --preview`，Agent 首選讀碼入口）**：附帶摘要與受 `--max-snippet-lines`（預設 `40` 行）保護之行號代碼切片；超長符號自動附加截斷行區間與 `yscb ast slice` 引導提示。
   - **Tier 3（`-d / --detail`）**：完整輸出 `symbol_id`、`spaces` 與 `matched_terms` 詞彙命中明細供排名診斷。
2. **8,000 字元階梯預算衰減與 `limit="auto"` 自適應分數斷崖（完整保留 1.x 實戰調校）**：
   - **自適應斷崖截斷（Adaptive Score-Drop Cutoff）**：當 `limit="auto"` 時，檔案群組上限 `15` 組；自第 4 名起（保留前 3 名高信心命中），若檔案總分 `< top_score * 0.38` 或 `< prev_score * 0.55` 即自動截斷，避免長尾低分雜訊洗版。
   - **階梯行數衰減與硬停底線**：渲染累計字元 `< 3,500` 時維持切片上限（最高 30 行）、`3,500..6,000` 線性由 `30 -> 10` 行衰減、`6,000..7,000` 壓至 `10` 行、`>= 7,000` 降為 `0` 行純元數據摘要；達 `>= 8,000` 字元硬停（且滿足 **`AUTO_MIN_RENDERED_ITEMS = 5`** 保底）並於尾端標註省略筆數。
3. **雙重切片淨化與去重（`UniversalRedundancyFilter`）**：
   - **層一（切片內冗餘淨化，承襲 1.x）**：於單一預覽切片內部自動剝離 SPDX / Copyright / License 檔頭註解、已由摘要欄位呈現之重疊 Markdown `# Heading` 與 Python `"""` / C-style `/*...*/` Docstring，以及收合連續 `>= 2` 空行（並保證目標核心行永遠保留）。
   - **層二（同檔父子重疊區間去重）**：同一檔案內若父容器（如 `class` 或外層 Markdown `section`）與其子成員同時命中，剔除已被高分聚焦子切片涵蓋之冗餘父層切片，確保同一行源碼絕不在單次搜尋輸出中重複印出兩遍。

## 5. 核心業務引擎機制細部設計

### 5.1 `storage.local://knowledge-db/index.db` SQLite WAL 六表正規化 Schema

透過 `env.open_database("index")` 開啟受管 `ModuleDatabase`（自動啟用 `WAL`、`NORMAL` 同步與 `SnapshotReader` 零鎖快照讀取）。系統水位與跨進程 Stage 2 忙碌探針統一透過 `SnapshotReader.get_watermark / list_watermarks` 與 `WriteTransaction.set_watermark`（底層儲存於 `ModuleDatabase` 內建系統表 `_yscb_watermarks`，絕不自建裸 `watermarks` SQL 表）維護以下鍵值：
- `acked_ast_gen`：所有有效納管空間皆已完成全量對齊之最新 `ast_generation`。
- `space_gen:<space_id>`：各單一邏輯空間已同步之 `SpaceStatusSnapshot.generation`（支援單空間 `kdb index <space>` 不破壞他空間增量游標）。
- `kdb_config_hash`、`embedding_model`、`embedding_dim`：組態與向量維度一致性指紋。
- `avgdl_name`、`avgdl_sig`、`avgdl_members`、`avgdl_doc`：Stage 1 提交時同步刷新之四欄全庫平均長度快取（`>= 1.0`）。
- `stage2_started_at_ms`、`stage2_heartbeat_ms`、`stage2_phase`：背景 Stage 2 微批次向量補齊之起始毫秒時戳、每微批次更新之心跳時戳（`15,000 ms` TTL，跨平台判定崩潰殘留，零 `os.kill` Windows 歧異）與狀態相位（`idle | embedding | yielded_to_foreground | degraded_offline`；結束或退出 `finally` 時清為 `idle` 並歸零）。
- `last_docs_check_gen`：最近一次全範圍 `yscb kdb docs check` 達 `0 ERROR` 時簽章之 `ast_generation`。

```sql
CREATE TABLE IF NOT EXISTS symbols (
    sym_rowid       INTEGER PRIMARY KEY,
    symbol_id       TEXT NOT NULL UNIQUE,
    file_path       TEXT NOT NULL,
    name            TEXT NOT NULL,
    fqn             TEXT NOT NULL,
    kind            TEXT NOT NULL,
    language        TEXT NOT NULL,
    start_line      INTEGER NOT NULL,
    end_line        INTEGER NOT NULL,
    signature       TEXT NOT NULL DEFAULT '',
    members_text    TEXT NOT NULL DEFAULT '',
    docstring       TEXT NOT NULL DEFAULT '',
    len_name        INTEGER NOT NULL DEFAULT 0,
    len_sig         INTEGER NOT NULL DEFAULT 0,
    len_members     INTEGER NOT NULL DEFAULT 0,
    len_doc         INTEGER NOT NULL DEFAULT 0,
    text_hash       TEXT NOT NULL,
    file_ext        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path);
CREATE INDEX IF NOT EXISTS idx_symbols_filter ON symbols(language, kind);
CREATE INDEX IF NOT EXISTS idx_symbols_name_lower ON symbols(lower(name));
CREATE INDEX IF NOT EXISTS idx_symbols_ext ON symbols(file_ext);

CREATE TABLE IF NOT EXISTS file_spaces (
    file_path       TEXT NOT NULL,
    space_id        TEXT NOT NULL,
    PRIMARY KEY (file_path, space_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_file_spaces_space ON file_spaces(space_id, file_path);

CREATE TABLE IF NOT EXISTS postings (
    term            TEXT NOT NULL,
    sym_rowid       INTEGER NOT NULL,
    f_name          INTEGER NOT NULL DEFAULT 0,
    f_sig           INTEGER NOT NULL DEFAULT 0,
    f_members       INTEGER NOT NULL DEFAULT 0,
    f_doc           INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (term, sym_rowid)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_postings_symbol ON postings(sym_rowid);

CREATE TABLE IF NOT EXISTS symbol_vectors (
    symbol_id       TEXT PRIMARY KEY,
    file_path       TEXT NOT NULL,
    fqn             TEXT NOT NULL,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL,
    text_hash       TEXT NOT NULL,
    model_name      TEXT NOT NULL,
    dim             INTEGER NOT NULL,
    vector_blob     BLOB NOT NULL  -- canonical L2-normalized little-endian float16 (dim*2 bytes); reader auto-supports legacy float32 (dim*4 bytes)
);
CREATE INDEX IF NOT EXISTS idx_vectors_reuse ON symbol_vectors(file_path, fqn, kind, text_hash, model_name);
CREATE INDEX IF NOT EXISTS idx_vectors_file ON symbol_vectors(file_path);

CREATE TABLE IF NOT EXISTS managed_docs (
    file_path           TEXT PRIMARY KEY,
    doc_type            TEXT NOT NULL,
    status              TEXT NOT NULL,
    source_paths_json   TEXT NOT NULL DEFAULT '[]',
    related_docs_json   TEXT NOT NULL DEFAULT '[]',
    last_updated        TEXT NOT NULL DEFAULT '',
    header_issues_json  TEXT NOT NULL DEFAULT '[]',
    doc_refs_json       TEXT NOT NULL DEFAULT '[]',
    content_hash        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_managed_docs_status ON managed_docs(status);

CREATE TABLE IF NOT EXISTS unmanaged_docs (
    file_path           TEXT PRIMARY KEY,
    title               TEXT NOT NULL,
    frontmatter_kind    TEXT NOT NULL DEFAULT 'none',
    content_hash        TEXT NOT NULL
);
```

### 5.2 純 `AST 2.0` 下游 L1+L0 兩階段增量同步、`fqn` 向量繼承與跨進程冷熱容差協調

1. **空間正規化、空符號檔防漏與 L1+L0 單趟精準取數**：
   - **有效納管空間解析（對齊 `SpaceId` 雙格式規範）**：將 `space_weights`（`weight > 0.0`）之鍵名規範化為合法 `SpaceId`——若不含 `/`（如 `"docs"`）自動補上前導 `/` 成為合成聯集空間 `"/docs"`；若已含 `/`（如 `"project/module_source"` 或 `"agents-workflow/docs"`）維持原樣——再與 `ctx.spaces.list_spaces()` 現存空間比對解析得 `effective_spaces`（未註冊之空間名安全略過不拋錯）；若任一有效空間尚未被 `AST 2.0` 同步，前景同步時先對該空間呼叫 `AST_SYNC_REF(SyncInput(spaces=tuple(effective_spaces)))` 確保上游圖譜就緒。
   - **熱／冷異動檔無死角收斂（徹底杜絕空符號檔幽靈殘留）**：
     - 背景兩段事件守門：`kdb.bg_sync`（`@on_event(AST_INDEX_UPDATED_EVENT, background_only=True, mapper=_fold_ast_events)` + `@task(lock=None, concurrency=PARALLEL)`）先零鎖過濾無關空間事件；唯命中有效納管空間或 `action in ("cleaned", "rebuilt")` 時，方委派內部任務 `kdb.bg_sync_exec`（`cli=None, dispatch_mode=DAEMON_ONLY, lock="kdb:db", concurrency=SERIALIZE`）執行全表對帳或消費 `updated_files / deleted_files`（避免跨空間無效搶佔與背景活鎖）。
     - 前景／冷啟動同步：若 `current_ast_gen < acked_ast_gen`（離線期間 `ast` 曾全量清庫重建）立即走全表重建；否則以 `ctx.spaces.diff(sp_id, consumer="knowledge-db")` 之 `added / modified / deleted`（即使某檔內所有類別與函式被刪空成為純註解空檔，亦必定出現在 `modified` 中）聯集 `AST_QUERY_NODES_REF(kinds=("file",), spaces=tuple(effective_spaces), include_markup=True, since_gen=acked_ast_gen, sync=True, limit=0)` 鎖定精確異動檔與刪檔集合。
   - **單趟 `ScopedVfs` 讀檔 + 分塊 L0 `AST_PARSE_FILES_REF(include_parts=True)`**：對每個異動存活檔僅經 `ScopedVfs` 讀取一次原文，按 `<= 256` 檔（對齊 `AstConfig.max_batch_size`）切塊以 `(target=file_path, inline_content=text)` 送入 L0 `AST_PARSE_FILES_REF(..., include_parts=True)`（零二次磁碟 I/O）：
     - 程式碼符號以 `parts["doc"].slice_text(src_bytes)` 取得 Docstring（若無則取 `node.doc_summary`）；類別／容器之 `members_text` 索引該檔自有子成員（`children`）之 **`name + signature + doc`**（C# `partial class` 僅取本檔自有成員避免跨檔灌水）。
     - Markdown 節點（含 `section` 與無標題檔回退之 `doc_section`）不依賴未填充之 `parts["doc"]`，改由 `parts["signature"]` 取原始標題列、由 `parts["body"]`（或 `node.span`）切片作為語意內文；同時自 `outgoing_edges` 濾除位於 Frontmatter 區間（`line <= frontmatter_end_line`）之雜訊邊，保留 `EdgeKind.REFERENCES` 之 `target_expr`、`line` 與 `snippet`（保留 `file:///` 與連結／反引號區分特徵）序列化存入 `managed_docs.doc_refs_json`。
2. **兩階段落庫、單空間引用計數保護與 `(file_path, fqn, kind, text_hash, model_name)` 向量繼承**：
   - **單空間清理與共享檔保護**：檔案與空間採 `file_spaces(file_path, space_id)` 多對多映射（同時服務 `symbols`、`managed_docs` 與 `unmanaged_docs`）。執行單空間 `yscb kdb clean <space>`（或某檔自單一空間移除）時，僅刪除 `file_spaces` 對應列，並**唯獨在該 `file_path` 於 `file_spaces` 已無任何其他空間參照時**方才連動清除 `symbols / postings / symbol_vectors / managed_docs / unmanaged_docs`。單空間 `yscb kdb index <space>` 僅更新 `space_gen:<space>`，不提前推進全域 `acked_ast_gen`。
   - **Stage 1（詞彙倒排、四欄 `avgdl`、文檔雙表與 `fqn` 向量繼承秒級提交）**：於單一 `db.write_transaction()` 內更新異動檔之 `symbols`（記錄四欄 Token 數 `len_name, len_sig, len_members, len_doc`）、`postings` 與 `managed_docs / unmanaged_docs`（若某 `.md` 新增或移除託管 Header，同一事務內自動從對側表刪除舊列）；寫入新符號時以複合鍵 **`(file_path, fqn, kind, text_hash, model_name)`** 查舊 `symbol_vectors`——凡語意雜湊未變（僅行號平移）者 **100% 原地保留 `vector_blob` 零重算**，並在事務尾端刷新四欄 `avgdl_*` 水位後立即提交與 `ack_cursor`。
   - **Stage 2（微批次向量差集自癒、ONNX 實戰防護與前景讓位）**：
     - 嵌入輸入文本採用 1.x 驗證之 `_preprocess_text()`（切開 CamelCase／縮寫並替換 `_.\/` 為空白後轉小寫，避免 uncased BERT `[UNK]` 退化），並僅截斷 `docstring[:400]`（格式 `f"{kind} {fqn}\n{signature}\n{docstring[:400]}"`，防長簽名吃光 docstring）。
     - 透過 `ScopedVfs.try_get_physical_path("storage.local://@/models")` 提供 FastEmbed `cache_dir`（合規 `dev check` 禁 `pathlib`/`os.environ`）；以 `warnings` / `huggingface_hub` API 靜音 Windows Symlink 警告與進度條；對損壞之 `.onnx` 記錄 `(mtime_ns, size)` 負快取防反覆崩潰。
     - 對缺向量符號寫入水位 `stage2_started_at_ms`、`stage2_heartbeat_ms`、`stage2_phase="embedding"`，按 `vector_batch_size=32` 微批次短事務提交寫回 `symbol_vectors`（不阻塞 WAL 零鎖 `search`），每批間 `5 ms` 讓位、更新 `stage2_heartbeat_ms` 並檢查 `ctx.cancel_token` 與 `ctx.has_foreground_waiters()`；遇前景請求即主動讓位並寫入 `stage2_phase="yielded_to_foreground"`（其餘結束於 `finally` 歸回 `idle`）。若僅切換 `embedding_model`，僅清空並重算 `symbol_vectors` 表。
3. **跨進程冷熱雙模 `jit_vector_timeout_ms` 容差、嚴格 `[GUARD]` 與完整度防偏斜（承襲 1.x `DN-10 / DN-32`）**：
   - **`[GUARD]` 優先檢查**：凡 `enable_vector_search == True` 且本地無目標模型權重，`search` 絕不連線下載，立即退回純 BM25 並填入 `guard_notice = "[GUARD] 向量檢索已啟用但本地尚未下載模型 '<model>'，當前結果僅由純 BM25 產出（召回品質受限）；請停步詢問開發者是否執行 'yscb kdb model download' 或於組態將 enable_vector_search 設為 false。"`
   - **跨進程熱模式心跳 TTL 與剩餘預算等待**：前景 `search` 零鎖讀取 `_yscb_watermarks` 之 `stage2_started_at_ms`、`stage2_heartbeat_ms`、`stage2_phase`（若 `now_ms - stage2_heartbeat_ms > 15_000 ms` 視同崩潰殘留忽略）；當 `stage2_phase == "embedding"` 且心跳有效時：若 `elapsed_ms >= jit_vector_timeout_ms`（預設 `3000 ms`）等待 `0 ms` 瞬時降級純 BM25；若 `0 < elapsed_ms < jit_vector_timeout_ms` 最多輪詢等待剩餘預算 `jit_vector_timeout_ms - elapsed_ms`，逾時即降級並填入 `degraded_notice = "[後台向量資料庫更新中，已暫時降級為純 BM25 搜尋]"`。
   - **無 Daemon 冷啟動 10 符號動態探針**：冷啟動且無有效 Stage 2 心跳時，若待補向量符號數 `N <= 10` 直接原地推論落庫；`N > 10` 時先取前 `10` 個符號推論並落庫（不浪費算力），依實測耗時 `t_10` 推估若 `t_10 * (N / 10) > jit_vector_timeout_ms` 立即熔斷放棄剩餘推論並降級純 BM25 秒回。
   - **向量完整度防偏斜守門（`DN-32`）**：進入 RRF 融合前以 $O(1)$ 檢查活躍 `embedding_model` 之覆蓋狀態（`embedded_symbols == total_symbols` 且 `stage2_phase` 非 `embedding / yielded_to_foreground`）；凡仍有向量缺口，**整趟查詢統一降級為 `lexical_bm25_degraded`**（附 `degraded_notice`），嚴禁將部分向量混入 RRF 扭曲排名。

### 5.3 四欄獨立長度正規化 BM25、雙向詞典展開與 `0.5/0.5` RRF 檔案聚合

1. **Selector 智慧前綴推導與中英雙語分詞（`parse_selector` + `MultilingualTokenizer`）**：
   - 搜尋入口先檢查查詢是否符合結構化選擇器形態（僅在剝除可選前綴後之 `qualified_name` 為單一識別符／點號鏈／`file::sym` 或尾端帶 `()` 時才套用 `yscb.ast.sdk.parse_selector`，防止 `"model download"`、`"section header"` 等多詞自然語言查詢被誤拆）：若顯式帶型別前綴（如 `class ScopedVfs`）自動推導 `kind` 並剝離前綴（`parse_selector` 之 `"callable"` 別名展開為 `("function", "method", "constructor")`）；尾帶 `()` 且未指定 `--kind` 時推導 `kind=("function", "method")`；支援 `doc/h1..h4` 前綴對應 `("section", "doc_section")`。
   - 分詞器支援 `camelCase / PascalCase / snake_case / HTMLParser` 複合識別符拆解（保留原複合詞與拆解子詞）、連續中英混合切分（如 `解析InvertedIndex`）、英文小寫正規化、`DEFAULT_STOPWORDS`（常見英／程式碼關鍵詞 `self/cls/def/class/return/import/true/false/none/null/void` 與中文單字停用詞）過濾，以及中文單字（Unigram，套用停用詞）＋雙字詞（Bigram，不濾停用詞）切分。
2. **查詢期雙向同義詞展開與 Max-Weight Retention（`0 ms` 免重建）**：
   - 記憶體詞典載入時自動建構**雙向 `synonyms` 等價反向索引**（宣告 `"RRF": {"synonyms": ["倒數排名融合"]}` 時，查 `"倒數排名融合"` 自動反向展開 `"RRF"` 與同群所有同義詞；而 `aliases` 僅建立正向單向展開），並賦予原詞權重 $w_q = 1.0$、`synonyms / aliases` 權重 $w_q = 0.6$、`related` 關聯詞權重 $w_q = 0.25$；若同一 Token 經多條路徑命中，嚴格保留最高權重 **`max(1.0, 0.6, 0.25)`**。
3. **四欄獨立長度正規化加權 Okapi BM25（`k1=1.5, b=0.75`，對齊 1.x）**：
   - 先由 `symbols` 與 `file_spaces` 依 `space / lang / kind / ftype`（`ftype` 支援逗號分隔多副檔名如 `py,md`）下推篩出候選符號集合；對四個欄位 $f \in \{\text{name}, \text{sig}, \text{members}, \text{doc}\}$ 各自使用其獨立長度 $\text{len}_f(s)$、全庫欄位平均長度 $\text{avgdl}_f = \max(1.0, \overline{\text{len}_f})$ 與欄位權重 $W_f$（`name: 3.5`、`sig: 2.0`、`members: 2.0`、`doc: 1.5`），徹底避免長 Docstring 稀釋短符號名稱命中分：
     $$\text{IDF}(t) = \ln\left(1 + \max\left(0, \frac{N - df(t) + 0.5}{df(t) + 0.5}\right)\right), \quad \text{BM25}(s) = \sum_{t \in Q} w_q(t) \cdot \text{IDF}(t) \sum_{f} W_f \cdot \frac{tf_f(t, s) \cdot (k_1 + 1)}{tf_f(t, s) + k_1 \left(1 - b + b \cdot \frac{\text{len}_f(s)}{\text{avgdl}_f}\right) + 10^{-9}}$$
   - 若符號 `name` 或其末段（`.` / `::` 之後的 `last_segment`）不分大小寫完全等於原始目標識別符，套用 **`2.0x` Exact Match Boost**。
4. **雙重底噪過濾、候選池規模、雙軌等權 `RRF (k=60, w=0.5/0.5)` 與檔案群組 `max + 0.2 * sum` 聚合**：
   - **複合子詞覆蓋率底噪門檻**：以原始查詢之 `base_tokens` 計數（不計入詞典展開衍生詞）；當 `len(base_tokens) >= 3` 時，僅在詞彙軌命中之候選若**非**精確匹配（`not has_exact`）、**非**由詞典展開詞命中，且原始子詞覆蓋率 `< 0.50` 則予以剔除，防止高頻通用子詞洗版同時避免 `foo_bar` 精確命中反遭誤殺。
   - **純向量餘弦底噪門檻**：未命中任何 BM25 詞彙、純靠向量召回之候選，其 L2 正規化餘弦相似度必須 **`>= 0.70`** 方可進入融合池。
   - **候選池與雙軌等權 RRF**：單軌取回上限採 `fetch_limit = max(limit * 3, 30)`，聚合前符號池上限 `sym_pool_cap = max(limit * 32, min(N, 1000), 60)`；對通過底噪之符號按詞彙排名 $r_{\text{bm25}}$ 與向量排名 $r_{\text{vec}}$（1-based；單軌未命中則該軌項為 `0`）套用雙軌 `0.5` 等權融合，並乘上該檔所屬納管空間之最大 `space_weights` 乘數 $W_{\text{space}}(s)$：
     $$S(s) = W_{\text{space}}(s) \times \left(\frac{0.5}{60 + r_{\text{bm25}}(s)} + \frac{0.5}{60 + r_{\text{vec}}(s)}\right)$$
   - **檔案群組分數聚合（2.0 防大檔灌水精修）**：同一檔案內取前 `top_k = 3` 個最高分命中符號 $S_1 \ge S_2 \ge \dots \ge S_m$（$m \le 3$），檔案群組總分為：
     $$\text{TotalScore}(F) = S_1 + 0.2 \sum_{j=2}^{m} S_j$$

### 5.4 雙源領域詞典合併與 CRUD 治理規則

1. **嚴格收錄邊界**：僅收錄領域專有名詞、子系統概念、核心縮寫與中英對照詞群；**明確禁止收錄 `DN-XX` 與 `DR-XX` 編號紀錄**（CLI `lexicon add / set` 若偵測 `term` 符合 `^(?:DN|DR)-\d+$` 樣式，立即回傳拒絕訊息並提示將工程防坑寫入源碼 Docstring 或 `DESIGN_NOTES.md`）。
2. **雙層確定性疊加與雙向連通（`Project lexicon.json > Module Contributes`）**：
   - 基底層來自 `Contributes 2.0` 各模組與專案 `contribute.json` 之 `lexicon` 擴充點（唯讀）；專案動態編修層持久化於 Git 追蹤之 **`storage://knowledge-db/lexicon.json`**（按正規化鍵名排序輸出 2-space UTF-8 JSON；依 `Core 2.0` `vfs.md` Scheme B 規則，模組對自身 `storage://@/` 原生具備讀寫權，`manifest.json` 無須亦禁止宣告未知 `permissions` 欄位）。
   - 當同一術語（不分大小寫正規化比對，或透過雙向 `synonyms` 連通至同一等價詞群）同時存在於 `Contributes` 基底與 `lexicon.json` 時：`definition` 以專案層非空值優先覆蓋，`synonyms`、`aliases`、`related` 採去重保序聯集（`source` 標示為 `"merged"`），且 `lexicon remove` 僅移除專案層覆寫紀錄。

### 5.5 零目錄結構假設之文檔雙表分流、GFM Slug 與 `D1`～`D4` 零誤報檢核

1. **BOM/CRLF 正規化與頂部託管簽章判準**：
   - 解析任何 `.md` 前一律先執行 `text.lstrip("\ufeff").replace("\r\n", "\n")`（防止 Windows CRLF 或 UTF-8 BOM 導致託管文檔漏檢滑入未託管表），僅檢查檔案第 1 行起始之 `---\n ... \n---\n` Frontmatter 區塊。
   - 定義託管專屬簽章鍵集合 $\mathcal{K}_{\text{managed}} = \{\text{doc\_type}, \text{source\_paths}, \text{related\_docs}\}$：
     - **進入 `managed_docs`**：頂部 Frontmatter 含有 $\mathcal{K}_{\text{managed}}$ 中**任一鍵**（即使漏寫其他必填鍵或型態錯誤，亦強制留在 `managed_docs` 記錄 `D1_HEADER_SCHEMA` 錯誤，絕不滑入未託管表逃檢）。
     - **進入 `unmanaged_docs`**：無頂部 Frontmatter（`frontmatter_kind="none"`），或頂部 Frontmatter 完全不含 $\mathcal{K}_{\text{managed}}$（`frontmatter_kind="other"`，如 `SKILL.md` 的 `name / description`）。
2. **`D1`～`D4` 四條確定性零誤報檢核規則（針對 `managed_docs`，讀取預存 `doc_refs_json` + L1 符號表）**：
   - **`D1_HEADER_SCHEMA` (`ERROR`)**：檢核 `doc_type` 屬於已註冊 `doc_types` 集合、`status` 屬於 `draft | active | deprecated | archived`、`source_paths` 與 `related_docs` 為字串陣列、`last_updated`（若有填）符合 `YYYY-MM-DD`（其餘專案自訂擴充鍵如 `namespace`、`owner`、`target` 等均靜默容許）。當 `status` 為 `deprecated` 或 `archived` 時，僅驗 `D1`，跳過 `D2`～`D4` 漂移阻斷。
   - **`D2_SOURCE_PATH_MISSING` (`ERROR`)**：解析 `source_paths` 中每一筆路徑（剝離選配 `#Symbol` 尾綴後，支援 `SemanticUri` 與工作區相對檔案／目錄路徑），透過 `ScopedVfs` 驗證目標檔案或目錄真實存在。
   - **`D3_BROKEN_LINK_OR_ANCHOR` (`ERROR`)**：檢核 `related_docs` 及 `doc_refs_json` 記錄之圍欄外且位於 Frontmatter 之後的相對連結（依 `snippet.startswith("[")` 區分連結與反引號）：同時檢查 `target_expr` 與 `snippet`（因 `ast.refine_markdown` 會自 `target_expr` 剝除 `file:///`），禁止主機絕對路徑（`/workspace/...`、`C:\...`、`file:///`）；目標檔案必須存在。若連結帶 `#anchor`，以**確定性 GFM Slug 規則**（轉小寫、保留 Unicode 字母／數字／中日韓字元／連字號／底線／空白並剔除其餘標點、空白轉 `-`、同檔重複標題依出現序追加 `-1`、`-2`）比對目標 `.md` 標題集合（目標 `.md` 若位於非索引空間但檔案存在於工作區，自動透過 `ScopedVfs` 即時掃描圍欄外 `#` 標題列核驗，杜絕跨空間連結誤報）。
   - **`D4` 精準作用域符號漂移檢核（杜絕通用類別名、教學範例與外部庫誤報）**：
     - **`D4_BROKEN_SYMBOL_ANCHOR` (`ERROR`)**：凡於 `source_paths` 或 Markdown 連結顯式寫明 `path/to/file.py#QualifiedSymbol` 者，透過 `AST_QUERY_NODES_REF(files=(path,), limit=0)` 查詢該檔符號集合，缺席即報 `ERROR`。
     - **`D4_STALE_MEMBER_REF` (`WARN`，傳入 `--strict` 時升為 `ERROR`)**：針對 `doc_refs_json` 內圍欄外正文反引號 `` `Prefix.member` ``（依 `snippet.startswith("`")` 識別；凡含路徑分隔符 `/`、`\` 或末段副檔名命中常見檔案副檔名集合如 `.cs`、`.py`、`.md`、`.json` 等之檔名標記如 `` `DagSolver.cs` ``、`` `AssetManagerModule.DirtySave.cs` ``、`` `README.md` `` 一律直接略過），僅在以下高確定性作用域內檢查：收集本篇 `source_paths` 中**「顯式單檔綁定」內定義之型別**，以及**「目錄綁定」內全目錄唯一且非歧義之型別**（若某目錄下存在多個同名型別則不納入隱式反引號比對）；唯獨當 `Prefix` 命中上述自有型別集合，且該型別本身及透過 **`AST_TRAVERSE_EDGES_REF(direction=OUT, edge_kinds=(INHERITS, IMPLEMENTS, MERGES_WITH))`** 展開之繼承／分部祖先鏈（以 `AST_QUERY_NODES_REF(files=...)` 比對 `scope_path` 取得扁平節點成員）下均不存在名為 `member` 之成員時方才報 `WARN`。

## 6. 與 `agents-workflow 2.0` 正交咬合契約

### 6.1 `knowledge-db/contributes/agents-workflow.json` 完整宣告與正交模組組裝

- **正交技能分工（零觸發歧義）**：
  - `knowledge-db` 註冊專屬技能 **`knowledge-db`**，專職「未知路徑之文檔／概念語意檢索（`kdb search`）、領域專有名詞釋義與詞典維護（`kdb means` / `kdb lexicon`）、託管文檔清冊與一致檢核（`kdb docs list/check`）」，**不重複塞入 `ast` 的 9 支結構／圖譜指令**，確保在純非軟工專案亦精簡獨立。
  - 同時透過 **`CODE_EXPLORATION_TOOLS`** 插槽向 `agents-workflow-coding` 的 `code-exploration` 技能疊加 Stage 0 入口（若連檔名與符號名都未知，先以 `@{task}("knowledge-db.search")` / `@{task}("knowledge-db.means")` 定位座標再接續 `ast`），兩張技能嚴格正交零重疊。
- **頂層 `wires` 與缺裝靜默安全**：`kdb.sync_docs` 依 `agents-workflow` 2.0 正式頂層 `wires` 契約掛接至 `scope: ["code.full"]`、`after: ["code.P06"]`、`before: ["code.P07"]`（確保 `code.P07` 維持 `code.full` 唯一標準結案終點）。當工作區未安裝 `agents-workflow-coding` 時，頂層 `wires` 跳過無對應 composite 之 scope、未消費之 `CODE_P04_GUIDES` / `CODE_P07_GUIDES` / `CODE_RESEARCH_GUIDES` / `CODE_EXPLORATION_TOOLS` 插槽亦由編譯器靜默略過（0 ERROR / 0 WARN），無須額外覆蓋組態。所有 CLI 指引一律以 `@{task}("knowledge-db.*")` 巨集渲染以保多宿主可攜性與編譯期靜態連結校驗。

```json
{
  "skills": {
    "knowledge-db": {
      "source": "module://knowledge-db/assets/skills/knowledge-db"
    }
  },
  "macros": {
    "kdb.spaces_table": {
      "task": "knowledge-db.macro_spaces_table",
      "stage": "stage2",
      "description": "Render registered knowledge-db opt-in spaces and score weights as a Markdown table."
    }
  },
  "actions": {
    "kdb.sync_docs": {
      "title": "知識庫文檔同步與連結有效性檢核",
      "refs": {
        "skills": ["documentation"],
        "docs": ["skill://knowledge-db/references/doc-governance-guide.md"]
      },
      "gates": ["knowledge-db.gate_sync_docs"]
    }
  },
  "wires": [
    {
      "node": "kdb.sync_docs",
      "after": ["code.P06"],
      "before": ["code.P07"],
      "scope": ["code.full"]
    }
  ],
  "inserts": [
    {
      "token": "AGENTS_SKILL_ROUTING",
      "mode": "below",
      "const": "| **未知路徑之文檔／概念語意檢索（`kdb search`）、專案專有名詞釋義（`kdb means`）或託管文檔一致性檢核（`kdb docs check`）** | `@{skill}(\"knowledge-db\")` |"
    },
    {
      "token": "CODE_EXPLORATION_TOOLS",
      "mode": "below",
      "const": "### 語意檢索與詞典前置入口（`knowledge-db`）\n- 若未知目標檔案或精確符號名，先以 `@{task}(\"knowledge-db.search\") \"<概念或關鍵詞>\" [-s] [--ftype=md]` 鎖定候選檔案與行區間，再銜接上方 `ast outline / slice / callers / impact`。\n- 遇未知專案專有名詞或縮寫時，先以 `@{task}(\"knowledge-db.means\") \"<term>\"` 查詞典釋義（詳閱 @{skill}(\"knowledge-db\")）。"
    },
    {
      "token": "WORKFLOW_DISCUSS_GUIDES",
      "mode": "below",
      "const": "- **既有資產與領域術語對齊**：收斂架構方案前，先以 `@{task}(\"knowledge-db.search\")` 與 `@{task}(\"knowledge-db.means\")` 核實既有組件與專有名詞定義，避免重複造輪或術語歧義。"
    },
    {
      "token": "NEW_PLAN_PREFLIGHT_CHECKS",
      "mode": "below",
      "const": "- **立項前語意查重**：先執行 `@{task}(\"knowledge-db.search\")`（含 `--ftype=md`）確認目標功能未有現成實作或設計手冊。"
    },
    {
      "token": "DOCUMENTATION_DOMAIN_GUIDES",
      "mode": "below",
      "const": "- **託管文檔 Header 綁定與靜態檢核**：正式知識庫 `.md` 頂部應維護 `doc_type`、`status`、`source_paths`、`related_docs`、`last_updated` YAML Frontmatter，更新後執行 `@{task}(\"knowledge-db.docs_check\")` 確保零死鏈與零失效 `source_paths`。"
    },
    {
      "token": "CODE_P04_GUIDES",
      "mode": "below",
      "const": "- **受影響託管文檔與領域詞條盤點**：於 P04 定稿文檔衝擊前，執行 `@{task}(\"knowledge-db.docs_list\") --scope=managed` 盤點受波及之託管文檔，並標記本次需補錄至 `storage://knowledge-db/lexicon.json` 之新專有名詞。"
    },
    {
      "token": "CODE_P07_GUIDES",
      "mode": "below",
      "const": "- **彙整 `kdb.sync_docs` 文檔與詞典同步成果**：前置步階 `kdb.sync_docs` 已完成 `@{task}(\"knowledge-db.docs_check\")` 綠燈簽章；請於 `P07_walkthrough.md` 雙層文檔交付表據實彙整本次更新之託管文檔與專案詞典異動。"
    },
    {
      "token": "RESEARCH_EVIDENCE_GUIDES",
      "mode": "below",
      "const": "   - **知識庫既有文檔與術語取證（`knowledge-db`）**：收集第一手事實前，先執行 `@{task}(\"knowledge-db.search\") \"<命題關鍵詞>\" --ftype=md` 與 `@{task}(\"knowledge-db.means\") \"<術語>\"`，快速對齊專案現有文檔與專有名詞定義。"
    },
    {
      "token": "CODE_RESEARCH_GUIDES",
      "mode": "below",
      "const": "- **知識庫既有文檔與領域術語前置取證**：蒐集事實證據前，優先執行 `@{task}(\"knowledge-db.search\") \"<命題關鍵詞>\" --ftype=md` 與 `@{task}(\"knowledge-db.means\") \"<術語>\"`，對齊現有架構規格與專有名詞定義。"
    },
    {
      "token": "HOW_TO_YSCB_MODULES",
      "mode": "below",
      "uri": "module://knowledge-db/assets/usage_guide.md"
    },
    {
      "token": "HOW_TO_CONFIG_MODULES",
      "mode": "below",
      "uri": "module://knowledge-db/assets/config_guide.md"
    }
  ]
}
```

### 6.2 `KnowledgeDbModule` 宣告式門面與 `kdb.sync_docs` 防吞提醒暨防偽重驗零死鎖狀態機

`gate_sync_docs` 同時兼顧**「首次抵達 `kdb.sync_docs` 時不被貪婪推進吃掉提醒」**以及**「已過關 `[x]` 後面對 `aw 2.0` 防偽重驗（如後續修改 `changelog.md` 或推進兄弟子計畫 `sub_02` 導致全域 `ast_generation` 增長）絕不誤降級死鎖」**（比照 `aw_plan_mechanism.md` §1.5.2 `aw.handoff` 防偽重驗語意）：

1. **硬性死鏈／斷錨防線優先（任何時刻皆生效）**：先執行全倉託管文檔 `D1`～`D4` 檢查；只要 `report.error_count > 0`，無論本步階先前是否已過關，一律回傳 **`FAIL`**（確保後續改碼若意外弄壞文檔連結，防偽重驗仍能精準攔截）。
2. **已過關步階之防偽重驗直通（`self_step.state == "passed"` 且 `error_count == 0`）**：查閱 `req.ledger_steps` 中對應 `req.instance_id` 之狀態；若該步階先前已完成簽章成為 `"passed"` 且當前全倉託管文檔 `0 ERROR`，直接回傳 **`PASS`**，絕不因後續寫入 `changelog.md` 或其他子計畫推進 `ast_generation` 而退回 `IN_PROGRESS` 造成母傘封存死鎖。
3. **首次抵達前沿之停駐提醒與 CLI 簽章過關（`state != "passed"`）**：當步階尚未過關時，若 `last_docs_check_gen < report.ast_generation` 則回傳 **`IN_PROGRESS`** 並附帶 **`status_label="WAITING_DOCS_SYNC"`** 與一筆 `severity="INFO"` 之 `PlanGateIssue`（因 `aw plan check` 在 `IN_PROGRESS` 態僅渲染 `status_label` 與 `issues`，不印 `summary`），平穩停駐於 `[/] kdb.sync_docs`（`EXIT 0`）並投影完整同步指引與 `kdb docs check` 指令；待 Agent 整理完畢並實機執行 `yscb kdb docs check` 寫入 `last_docs_check_gen == report.ast_generation` 後，再跑 `yscb aw plan check` 即轉為 **`PASS`**。

```python
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import ClassVar, Optional

from core.surface.sdk import (
    ConcurrencyMode,
    DispatchMode,
    ExtensionPointSpec,
    Module,
    ModuleEnv,
    SecurityTier,
    TaskContext,
    on_event,
    task,
)
from yscb.ast.sdk import AST_INDEX_UPDATED_EVENT, AstIndexUpdatedPayload

try:
    from yscb.agents_workflow.sdk import (
        MacroEvalRequest,
        MacroEvalResult,
        PlanGateIssue,
        PlanGateRequest,
        PlanGateResult,
    )
except ImportError:
    # Fallback structural DTOs when optional 'agents-workflow' is not installed.
    ...


@dataclass(frozen=True, slots=True)
class BgSyncEventBatch:
    """Folded AST_INDEX_UPDATED_EVENT batch produced by @on_event mapper."""

    actions: tuple[str, ...] = ()
    updated_files: tuple[str, ...] = ()
    deleted_files: tuple[str, ...] = ()
    spaces_cleaned: tuple[str, ...] = ()


def _fold_ast_events(batch: Sequence[AstIndexUpdatedPayload]) -> BgSyncEventBatch:
    ...


class KnowledgeDbModule(Module):
    """Declarative Tier 1 module entry for knowledge-db 2.0."""

    id: ClassVar[str] = "knowledge-db"
    aliases: ClassVar[tuple[str, ...]] = ("kdb",)
    description: ClassVar[str] = "Semantic hybrid search, domain lexicon, and header-driven doc stewardship."
    config_type: ClassVar[Optional[type[object]]] = KnowledgeDBConfig
    extension_points: ClassVar[tuple[ExtensionPointSpec[object], ...]] = KDB_EXTENSION_POINTS
    group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType(
        {
            "model": "Inspect or pre-download local FastEmbed ONNX embedding weights",
            "lexicon": "Manage Git-tracked project domain lexicon entries",
            "docs": "List managed/unmanaged Markdown tables and run D1-D4 link/anchor checks",
        }
    )

    def on_init(self, env: ModuleEnv) -> None:
        ...

    @task(
        name="bg_sync",
        summary="Lock-free filter for AST_INDEX_UPDATED_EVENT dispatching serialized background sync.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    @on_event(AST_INDEX_UPDATED_EVENT, background_only=True, mapper=_fold_ast_events)
    def bg_sync(self, req: BgSyncEventBatch, ctx: TaskContext) -> None:
        """Filter out untracked spaces lock-free; delegate tracked work to bg_sync_exec."""
        ...

    @task(
        name="bg_sync_exec",
        summary="Serialized Stage 1 lexical/doc delta sync + Stage 2 micro-batched ONNX catch-up.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def bg_sync_exec(self, req: BgSyncEventBatch, ctx: TaskContext) -> None:
        ...

    @task(
        name="macro_spaces_table",
        summary="Render registered knowledge-db spaces and weights table for Stage 2 skill packaging.",
        security=SecurityTier.SAFE,
    )
    def macro_spaces_table(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        table_md = self._render_registered_spaces_markdown(ctx)
        return MacroEvalResult(values={item.call_id: table_md for item in req.items})

    @task(
        name="gate_sync_docs",
        summary="Remind Agent to sync docs/lexicon and verify D1-D4 link validity via 'yscb kdb docs check'.",
        security=SecurityTier.SAFE,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def gate_sync_docs(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        report, last_checked_gen = self._evaluate_workspace_docs(ctx)
        if report.error_count > 0:
            gate_issues = tuple(
                PlanGateIssue(
                    file=iss.file_path,
                    line=iss.line,
                    category=iss.category.value,
                    message=iss.message,
                    fix_hint=iss.fix_hint or "請修正文檔標頭、source_paths 或相對連結後執行 'yscb kdb docs check'。",
                )
                for iss in report.issues
                if iss.severity.value == "error"
            )
            return PlanGateResult(
                status="FAIL",
                summary=f"檢出 {report.error_count} 項託管文檔連結或錨點錯誤",
                issues=gate_issues,
            )

        self_step = next((s for s in req.ledger_steps if s.instance_id == req.instance_id), None)
        if self_step is not None and self_step.state == "passed":
            return PlanGateResult(
                status="PASS",
                summary=self_step.summary
                or f"已通過 {report.checked_managed_count} 篇託管文檔連結與錨點有效性檢核",
            )

        if last_checked_gen < report.ast_generation:
            return PlanGateResult(
                status="IN_PROGRESS",
                status_label="WAITING_DOCS_SYNC",
                issues=(
                    PlanGateIssue(
                        file="docs",
                        category="DOCS_SYNC",
                        severity="INFO",
                        message=(
                            "請檢視並同步本次變更受波及之系統文檔與專案詞典"
                            f" (checked_gen={last_checked_gen}, current_gen={report.ast_generation})"
                        ),
                        fix_hint="完成文檔與詞典整理後執行 'yscb kdb docs check' 簽章最新世代，再執行 'yscb aw plan check'。",
                    ),
                ),
            )

        return PlanGateResult(
            status="PASS",
            summary=f"已通過 {report.checked_managed_count} 篇託管文檔連結與錨點有效性檢核 (gen={report.ast_generation})",
        )

    def _render_registered_spaces_markdown(self, ctx: TaskContext) -> str:
        ...

    def _evaluate_workspace_docs(self, ctx: TaskContext) -> tuple[DocsCheckOutput, int]:
        ...
```

## 7. 防退化紅線與必測驗收門檻（Verification Gate）

1. **零號公理無損重建與多空間引用計數測試**：寫入專案詞條至 `storage://knowledge-db/lexicon.json`、配置多空間重疊檔案與含／不含託管 Header（含 UTF-8 BOM + CRLF）之 `.md` 文檔；驗證 `kdb clean <single_space>` 不誤刪另一空間仍在引用之共享符號與文檔，且物理刪除整個 `storage.local://knowledge-db/` 後執行查詢可 100% 自動無損重建。
2. **純 `AST 2.0` 單向事件隔離、無 `aw` 孤立載入與空符號檔清零測試**：靜態掃描確認 `knowledge-db` 零訂閱 `SPACE_UPDATED_EVENT`、零匯入 `pickle`、零自建鎖檔、零 `os.environ`/`pathlib`；驗證工作區未安裝 `agents-workflow` 時 `KnowledgeDbModule` 仍能乾淨載入；動態將某已索引 `.py` 內所有類別與函式刪空（僅留註解）以及觸發 `ast sync --rebuild`，驗證舊符號 100% 清零無幽靈殘留。
3. **行號位移與同檔並列類別同名方法 `fqn` 無碰撞向量繼承測試**：於同檔定義 `ClassA.run` 與 `ClassB.run`，頂部插入 30 行註解平移全檔行號，觸發增量 `index` 後斷言 `computed_vectors == 0`、`reused_vectors == 既有符號總數` 且兩方法各自精準保留自身 `fqn` 向量零錯配。
4. **四欄獨立 BM25、`0.5/0.5` RRF、缺模型 `[GUARD]`、心跳容差與 `DN-32` 完整度降級測試**：驗證長 Docstring 不稀釋短 `name` 命中分、`last_segment` Exact Match、檔案群組分等於 `max + 0.2 * sum`、斷崖截斷與雙重 `UniversalRedundancyFilter`；驗證缺模型時文字模式由 `SearchOutput.render_text()` 頂部輸出 `[GUARD]` 而 `--json` 保持純淨 DTO；驗證透過 `_yscb_watermarks` 之 `stage2_started_at_ms + stage2_heartbeat_ms (15s TTL) + stage2_phase` 執行剩餘預算等待、前景讓位及向量未滿覆蓋時整體降級純 BM25（零偏斜 RRF）。
5. **雙向同義詞展開與 `DN/DR` 邊界測試**：驗證僅於鍵 `"RRF"` 下定義 `"synonyms": ["倒數排名融合"]` 時，搜尋 `"倒數排名融合"` 能反向展開 `"RRF"`（`0.6x`）即時召回，且 `lexicon add DN-01 / DR-02` 遭明確拒絕。
6. **文檔雙表零誤報、`kdb.sync_docs` 停駐提醒與防偽重驗零死鎖測試**：驗證 `SKILL.md` 歸入 `unmanaged_docs`、損壞標頭留於 `managed_docs` 報 `D1`、`file:///` 與 Frontmatter 邊正確處理、`PIDController` 與目錄級同名通用型別零誤報、自有單檔型別失效成員（含 `AST_TRAVERSE_EDGES_REF` 繼承鏈）報 `D4 WARN`；並驗證 `kdb.sync_docs` 首次抵達回 `IN_PROGRESS`（`status_label="WAITING_DOCS_SYNC"` + `INFO` issue）、`kdb docs check` 簽章後轉 `PASS`、且後續推進兄弟 `sub_02` 觸發 `plan check / plan archive` 防偽重驗時穩定保持 `PASS`（唯後續實際破壞文檔連結時降級為 `FAIL`）。
7. **活規格轉正檢查點**：待 `core_v2/yscb/source/knowledge-db/` 與尾部收尾子計畫（`agents-workflow` 空間貢獻 + 母倉組態）實作落地後，於 `verify_repo_meta.py` 將 `knowledge-db/kdb.md` 自 `_DRAFT_SPECS` 晉升至 `_NON_CORE_ACTIVE_SPECS` 並於標頭補入 `Active Living Spec` 標記。
