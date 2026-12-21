# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_01_aw_sdk_markdown_and_prep  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `dev` `CheckFinding.severity` 支援 | `CheckFinding` 新增 `severity: str = "FAIL"`；`_emit_finding` 對外部未知規則預設採 `finding.severity`（支援 `"FAIL"\|"WARN"\|"OFF"`），且 `--strict` 仍使 `WARN` 導致非零結束 | P0 | [P00:DR-01] |
| **FR-02** | `core` OpenCode 方言偵測 | `caller_mode.py` 拆出 `_OPENCODE_ENV_KEYS = ("OPENCODE",)`，環境含 `OPENCODE=1` 時 `_detect_host_dialect` 回傳 `"nouns-opencode"` | P1 | [P00:DR-02] |
| **FR-03** | `agents-workflow` 骨架與純淨 `sdk.py` | 建立 `manifest.json`（Tier 0、`optional: dev`）與純零 I/O `sdk.py`，完整定義 Packaging + Plan + `VerifyMarkdown*` + 3 事件 DTO、`AW_PACKAGING_EXTENSION_POINTS`、`AW_WORKFLOW_EXTENSION_POINTS`、`AW_VERIFY_MARKDOWN_REF` 與 `extract_active_requirement_ids()` | P0 | [P00:DR-04] |
| **FR-04** | `_byte_patch` 零 I/O 位元組原位替換 | 實作 `ByteEdit` 與 `apply_byte_edits(source, edits)`，依位元組偏移倒序套用，嚴格拒絕越界、重疊區間與同偏移多筆零寬插入 | P0 | [P00:DR-03] |
| **FR-05** | 純 stdlib YAML Frontmatter 與五步 Affix 正規化 | 實作 `frontmatter.py`（Pre-Stage-2 定界檢查、Post-Stage-2 嚴格 YAML 子集解析/重複鍵拒絕/無損改寫 `name:`）與 `affix.py`（kebab-case 校驗、自動補 `-`、防疊字冪等、`apply_affix` 豁免、碰撞守門） | P0 | [P00:DR-04] |
| **FR-06** | AST 內建 `markdown` 適配與 `AW_VERIFY_MARKDOWN_REF` | 實作 `ast_adapter.py`（分批 `<= 128` 呼叫 `AST_QUERY_REGIONS_REF` / `AST_PARSE_FILES_REF`、`html_block`/`html_tag` 辨識 `<!--...-->`）與 `markdown_verifier.py`（不可變標頭、HTML 註解、動態佔位符、章節對齊與 `<50%`/`>=50%` triage、H2 切檢、`unchecked_by_section`、`section_bodies`、可攜性 `WARN`）並於 `module_entry.py` 註冊 `agents-workflow.verify_markdown` | P0 | [P00:DR-03], [P00:DR-05] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `CheckFinding.severity` 傳入非法值 | `_emit_finding` 安全回退 `CheckSeverity.FAIL.value` |
| **EC-02** | `apply_byte_edits` 遇重疊區間、負偏移、越界或同偏移雙零寬插入 | 立即拋出 `ValueError` 拒絕無聲損毀 |
| **EC-03** | Frontmatter 含重複鍵、缺少 `name`/`description` 或 `name != skill_id` | 回傳明確結構化診斷，禁止寫出損毀 YAML |
| **EC-04** | `affix` 遇非法前綴字元、疊字（`yscb` + `yscb-cli-guide`）或二對一碰撞（`research` + `yscb-research`） | 非法字元與碰撞報錯攔截；疊字保持冪等不重複 |
| **EC-05** | `extract_active_requirement_ids` 遇 fenced code block、HTML 註解、刪除線 `~~FR-02~~`、行內反引號 | 全數剝除後僅提取有效 `FR/EC/NFR` ID |
| **EC-06** | `verify_markdown` 遇超過 128 檔批次、缺失模板章節 `>= 50%`、殘留 `[...]` 或 `file:///` 絕對路徑 | 分批 chunking 不越界；章節缺失達 50% 標 `FULL_REWRITE`；殘留佔位符報 `FAIL`；絕對路徑報 `WARN` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴與靜態合規 | `agents-workflow` 零第三方 `pip_dependencies`、`sdk.py` 通過 `SDK_PURITY`、全源碼通過 `dev check --strict`（0 FAIL / 0 WARN）與 Python 3.11 f-string 審計 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `dev check` 禁止業務模組使用 `os.path`、`pathlib.Path`、`print`、`Any`、`getattr`、`global`、`threading.Thread`；全部路徑計算統一使用 `SemanticUri`、`ctx.vfs` 與 `posixpath`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core (caller_mode OPENCODE) + dev (CheckFinding.severity)
        │
        ▼
agents-workflow (Tier 0)
  ├── sdk.py                  (純零 I/O DTO / ExtensionPoints / Events / TaskRef / extract_active_requirement_ids)
  ├── agents_workflow/
  │   ├── _byte_patch.py      (純 0-I/O 位元組原位替換器)
  │   ├── frontmatter.py      (純 stdlib YAML 子集解析 / 驗證 / name 無損改寫)
  │   ├── affix.py            (5 步冪等前後綴正規化 + 碰撞守門)
  │   ├── ast_adapter.py      (chunked ast.query_regions / parse_files + HTML 註解辨識)
  │   └── markdown_verifier.py(AW_VERIFY_MARKDOWN_REF 實作：模板比對、H2 切檢、分節待辦與正文萃取)
  └── module_entry.py         (AgentsWorkflowModule 初始入口，註冊 verify_markdown)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/dev/sdk.py` | Modify | `CheckFinding` 新增 `severity: str = "FAIL"` |
| `core_v2/yscb/source/dev/dev/checker.py` | Modify | `_emit_finding` 支援 `finding.severity` 預設值 |
| `core_v2/yscb/source/dev/tests/test_checker.py` | Modify | 補 `CheckFinding.severity="WARN"` 單測 |
| `core_v2/yscb/source/core/core/surface/cli/caller_mode.py` | Modify | 補 `_OPENCODE_ENV_KEYS` 與 `nouns-opencode` 偵測 |
| `core_v2/yscb/source/core/tests/test_cli_and_help.py` | Modify | 補 `OPENCODE` 方言偵測單測 |
| `core_v2/yscb/source/agents-workflow/manifest.json` | New | Tier 0 模組宣告（`dependencies: core, ast`; `optional: dev`） |
| `core_v2/yscb/source/agents-workflow/sdk.py` | New | 公開契約、擴充點、事件、TaskRef 與純函式 |
| `core_v2/yscb/source/agents-workflow/module_entry.py` | New | `AgentsWorkflowModule` 基礎模組入口 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/_byte_patch.py` | New | 位元組原位替換器 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/frontmatter.py` | New | stdlib YAML Frontmatter 解析與改寫 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/affix.py` | New | 5 步技能前後綴正規化與碰撞守門 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/ast_adapter.py` | New | AST 內建 `markdown` 分批查詢適配器 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/markdown_verifier.py` | New | `verify_markdown` 核心實作 |
| `core_v2/yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` | New | `sub_01` 完整單元與邊界測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `sdk.py` 同時定義並匯出全部 Packaging 與 Plan 契約，確保 `sub_02`、`sub_03`、`sub_05` 不必破壞性重寫公開契約。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# agents_workflow/_byte_patch.py
@dataclass(frozen=True, slots=True)
class ByteEdit:
    start_byte: int
    end_byte: int
    replacement: bytes

def apply_byte_edits(source: bytes, edits: Sequence[ByteEdit]) -> bytes: ...

# agents_workflow/frontmatter.py
@dataclass(frozen=True, slots=True)
class ParsedFrontmatter:
    fields: Mapping[str, object]
    body_start_offset: int
    name_line_range: Optional[tuple[int, int]]

def has_frontmatter_delimiters(text: str) -> bool: ...
def parse_frontmatter(text: str) -> ParsedFrontmatter: ...
def rewrite_frontmatter_name(text: str, new_name: str) -> str: ...

# agents_workflow/affix.py
def normalize_affix_token(raw: str, *, kind: Literal["prefix", "postfix"]) -> str: ...
def resolve_effective_skill_names(
    skill_ids: Mapping[str, bool], prefix: str, postfix: str
) -> Mapping[str, str]: ...

# agents_workflow/markdown_verifier.py
def verify_markdown_document(
    ctx: TaskContext, req: VerifyMarkdownInput
) -> VerifyMarkdownOutput: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：`_byte_patch` 越界/重疊拋 `ValueError`；`frontmatter` 非法語法/重複鍵拋 `ValueError`；`affix` 非法前綴或碰撞拋 `ValueError`；`verify_markdown` 回傳結構化 `VerifyMarkdownOutput(issues=..., warnings=...)`。
- **階段決策紀錄**：`[P03:DR-01]` `section_bodies` 以頂層 H2 數字章節編號字串（如 `"1"`、`"2"`、`"3"`）為鍵，未帶編號之 H2 以原始標題文字為鍵。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 皆已於介面簽名與實作中完整對齊
- [x] **邊界防護**：EC-01 ~ EC-06 皆有具體錯誤攔截與降級策略
- [x] **依賴純淨**：100% 符合 NFR-01 指標約束
- **靈魂拷問與防護解法**：YAML block scalar（`|` / `>`）與內嵌引號不可誤拆鍵值；`markdown_verifier` 掃描殘留佔位符與 HTML 註解時必須以 AST `fenced_code_block` / `code_span` 排除程式碼範例區塊，杜絕假陽性。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/_meta/sub_module_design/agents-workflow/*.md` | N/A | 已於傘計畫開立前同步定案 (`30e12f8`) |
| **微觀註解** | 新增模組源碼與 `sdk.py` Docstrings | Modify | 完整公開 API Docstring 與動機說明 |

- **決策定稿**：**[P04:DR-01]** 鎖定 `sub_01` 規格，進入實作與自測。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `dev` `CheckFinding.severity` 與 `core` `OPENCODE` 宿主方言微補丁並更新單測、重裝 `core@build` / `dev@build`
- [x] **TASK-02**：建立 `agents-workflow` 骨架（`manifest.json`、`sdk.py`、`module_entry.py`）與 `_byte_patch.py`、`frontmatter.py`、`affix.py`
- [x] **TASK-03**：實作 `ast_adapter.py`、`markdown_verifier.py` 與完整 `tests/test_foundation_and_markdown.py` 並跑通 `dev check --strict` 與單元自測

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | 首次測試 `agents-workflow` 透過 `YscbClient.local` 跨模組匯入 `yscb.ast.sdk` 時，發現 `core/surface/sdk/client.py` `_SdkDiskModuleProvider._scan_disk_descriptors` 遺漏填入 `ModuleDescriptor.direct_dependencies` | 依根因就地補齊 `direct_dependencies` 計算並重裝 `core@build`，隨後 `agents-workflow` 9/9 全綠 |
