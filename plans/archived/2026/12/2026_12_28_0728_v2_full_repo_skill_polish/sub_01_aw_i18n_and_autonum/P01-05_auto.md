# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-28  
> **上游討論**：[../discuss_init.md](../discuss_init.md)（批次藍圖：[../batch_blueprint.md](../batch_blueprint.md)）  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | 專案語系繼承與 BCP-47 回退 | `AwConfig.language` 預設改為 `"auto"`；當 `language` 為 `"auto"` 或空字串時，經 `inspect_module_config_live(ctx, "core")` 讀取 `core.locale` 展開標準 BCP-47 回退鏈（如 `zh-TW` → `("zh-TW", "zh", "en")`、去重且恆以 `"en"` 結尾）；當 `language` 為顯式語系時將該顯式標籤置首展開；本倉 `core.locale` 設為 `["zh-TW", "en"]`、`agents-workflow.language` 設為 `"auto"` | DR-01 | P0 |
| **FR-02** | 多語系模板解析與平鋪相容 | 支援 `.../templates/{lang}/<name>.tmpl.md`、`.../templates/en/<name>.tmpl.md` 與既有平鋪 `.../templates/<name>.tmpl.md`；編譯器依有效 BCP-47 鏈依序探測 `<parent>/<tag>/<name>` → `<parent>/en/<name>` → 原始平鋪路徑，輸出單例檔名維持 `aw.template://<name>`；`markdown_verifier` 與 `builtins_plan_hooks` 完整支援英文與繁中模板 | DR-02 | P0 |
| **FR-03** | `@{lang}` 互動語言巨集與 `AGENTS.md` 注入 | 新增 Stage 2 內建巨集 `@{lang}(mode="tag")`（`tag` 回傳主 BCP-47 標籤、`directive` 回傳英文代理互動語言約束指令、`chain` 回傳逗號分隔回退鏈）；註冊於 `contributes/agents-workflow.json` 與 `module_entry.py` 並接入 `assets/standards/AgentsStandards.md` | DR-02 | P0 |
| **FR-04** | `@{num}()` 類 LaTeX 編譯期自動編號巨集 | 新增 Stage 2 後置巨集 `@{num}(group="", style="")`，嚴格於 Stage 1（`slot`/`include`/`ignore`）與 Stage 2 `@{if}` 剪枝收斂後、且於 `@{literal}` 還原前按最終存活文件順序計算，各 target 獨立計數零斷號；自動偵測 Markdown 標題行前導 `#{1,6}`（忽略 fenced code block）並以文件內使用 `@{num}()` 之最淺標題為深度 1 遞進／歸零（`1.`、`1.1`、`1.2`、`2.`、`2.1`）；支援具名 `group` 與 8 種樣式（`arabic`/`alpha`/`ALPHA`/`roman`/`ROMAN`/`greek`/`GREEK`/`circled`） | DR-03 | P0 |
| **EC-01** | 語系與模板快取指紋失效 | `core.locale` 變更、或高優先級語系模板檔新增／修改／刪除時，`CompileBundleCache`、`ValidationDiskEntry`（`_validation_cache.py`）與 `releaser` 短迴路指紋（`_compute_meta_fingerprint`、`_collect_source_uris`、`config_fingerprints`）必即時失效並重編譯 | DR-01, DR-02 | P0 |
| **EC-02** | 非法樣式與模式診斷攔截 | `@{num}(style="<unknown>")` 與 `@{lang}(mode="<unknown>")` 必回傳清晰 `MacroDiagnostic`（`severity="ERROR"` 與可操作 `fix_hint`）；`@{literal}` 內與 HTML 註解內之 `@{num}()` 絕不展開 | DR-02, DR-03 | P0 |
| **NFR-01** | 隔離與零領域偏見契約 | 嚴禁匯入 `pathlib.Path`、`os.path`、`posixpath`、`ntpath` 或直讀 `os.environ`；零 `knowledge-db` 硬依賴；生產源碼與 `docs/` 零工單編號殘留；明確排除 `\label`/`\ref` 文內交叉引用 | DR-01~03 | P0 |

- **既有踩坑與限制備忘**：`locales/definition.json` 須四宿主方言同步，故 `@{lang}` 獨立為內建巨集而非擴充 `locales/`；`@{num}()` 必須延後至 Stage 2 主迴圈（含 `@{if}` 與 `@{literal}` 哨兵化）收斂後、還原 `literal_stash` 前執行；`run_prepare_revision` 須優先讀取 `aw.template://revision_log.tmpl.md` 避免英文模板與寫死中文標題衝突。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. 新增純標準庫 `agents_workflow/i18n.py`（無跨模組循環依賴）：負責 BCP-47 正規化展開、有效語系鏈解算（接軌 `inspect_module_config_live(ctx, "core")`）、`@{lang}` 指令格式化與模板候選 URI 探測序列計算。
  2. 新增純標準庫 `agents_workflow/autonum.py`：負責 8 種樣式格式化、CommonMark fenced code block 感知之標題層級偵測與單檔線性後置編號。
  3. 編譯管線 `compiler.py`：解算 `effective_locale_chain` 寫入 `BuiltinMacroContext` 與快取鍵、記錄 `"core"` 組態指紋、依候選鏈解析模板來源，並在 `_run_stage_batch` Stage 2 主迴圈收斂後（`literal_stash` 還原前）統一執行 `@{num}` 後置遍歷。
  4. 發布與磁碟驗證快取 `releaser.py` / `_validation_cache.py`：納入有效語系鏈、語系檔與模板全部候選 URI，確保短迴路與驗證快取精準失效。
- **測試策略歸類**：功能擴充 → 依子系統 1:1 歸戶於既有 `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py`（BCP-47、模板候選、`@{lang}`、`@{num}` 單測與英文模板 `markdown_verifier` / `run_prepare_revision` 檢核）及 `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py`（`auto` 繼承 `core.locale`、雙語模板 fallback 與平鋪相容、`@{num}` 跨 `@{if}` 剪枝／多 target 隔離／`@{literal}` 防護、`AGENTS.md` 互動語言注入、以及 `core.locale` 與語系模板變動之快取與短迴路失效）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/sdk.py` | Modify | `AwConfig.language` 預設改為 `"auto"` |
| `yscb/source/agents-workflow/agents_workflow/i18n.py` | New | BCP-47 展開、有效語系鏈解析、互動語言指令與模板候選 URI 探測 |
| `yscb/source/agents-workflow/agents_workflow/autonum.py` | New | `@{num}()` 8 樣式格式化、標題階層自動偵測、具名群組與單檔後置編號 |
| `yscb/source/agents-workflow/agents_workflow/builtins_macros.py` | Modify | `BuiltinMacroContext.locale_chain`、更新 `eval_macro_locale`/`eval_macro_skill` 改用有效鏈，新增 `eval_macro_lang` 與 `eval_macro_num` |
| `yscb/source/agents-workflow/agents_workflow/compiler.py` | Modify | 語系鏈與 `core` 組態指紋接線、模板多語探測、Stage 2 後置 `@{num}` 遍歷與 `macro_lang` 派發 |
| `yscb/source/agents-workflow/agents_workflow/releaser.py` | Modify | `_collect_source_uris` 與 `_compute_meta_fingerprint` 納入有效語系鏈與模板候選探測 URI |
| `yscb/source/agents-workflow/agents_workflow/_validation_cache.py` | Modify | `compute_validation_env_fp` 依有效語系鏈指紋化語系檔與鏈順序 |
| `yscb/source/agents-workflow/agents_workflow/packaging_cli.py` | Modify | `build_standalone_macro_context` 注入有效語系鏈 |
| `yscb/source/agents-workflow/agents_workflow/markdown_verifier.py` | Modify | 擴充英文佔位符與英文 verdict 標籤白名單，確保 `en`/`zh-TW` 雙語模板對等檢核 |
| `yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py` | Modify | `run_prepare_revision` 優先讀取已發布模板、`NO_DEFERRED_ONLY_RE` 支援英文措辭 |
| `yscb/source/agents-workflow/module_entry.py` | Modify | 註冊 `@task` `macro_lang` 與 `macro_num` |
| `yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 宣告 `lang` 與 `num` 內建巨集規格 |
| `yscb/source/agents-workflow/assets/standards/AgentsStandards.md` | Modify | 以 `@{lang}("directive")` 與 `@{lang}()` 自動注入互動與產物語言規範 |
| `yscb/source/agents-workflow/README.md` | Modify | 同步 `language` 預設值 `"auto"` 與 `@{lang}` / `@{num}` 巨集摘要 |
| `yscb/config/core/config.project.json` | Modify | `locale` 更新為 `["zh-TW", "en"]` |
| `yscb/config/agents-workflow/config.project.json` | Modify | `language` 更新為 `"auto"` |
| `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` | Modify | 補齊 i18n、autonum、`@{lang}`、英文模板驗證之單元與契約測試 |
| `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py` | Modify | 補齊端到端編譯、多語模板回退、`@{num}` 剪枝隔離與快取指紋失效測試 |

- **ADR-01**：新增獨立巨集 `@{lang}(mode="tag")` 而非擴充 `locales/definition.json`，保持四宿主工具名詞方言純淨且支援任意 BCP-47 語系；`@{num}()` 維持 `stage="stage2"` 註冊契約，於 `_run_stage_batch` Stage 2 主迴圈收斂後、`literal_stash` 還原前執行單次後置掃描，零額外 AST 查詢與零重複解析診斷。

---

## 3. 介面與例外契約規格 (P03)

```python
# agents_workflow/i18n.py
def decompose_bcp47_tag(raw_tag: str) -> tuple[str, ...]: ...
def expand_bcp47_chain(tags: Sequence[str]) -> tuple[str, ...]: ...
def extract_core_locale_tags(core_eff: Mapping[str, JsonValue]) -> tuple[str, ...]: ...
def resolve_effective_locale_chain(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    *,
    core_eff: Optional[Mapping[str, JsonValue]] = None,
) -> tuple[str, ...]: ...
def format_language_directive(primary_tag: str) -> str: ...
def template_candidate_uris(declared_source: SemanticUri, locale_chain: Sequence[str]) -> tuple[SemanticUri, ...]: ...

# agents_workflow/autonum.py
VALID_NUM_STYLES: Final[frozenset[str]]
def format_counter(value: int, style: str) -> str: ...
def apply_autonum_pass(
    doc_id: str,
    text: str,
    invocations: Sequence[ParsedMacroInvocation],
) -> tuple[str, list[MacroDiagnostic]]: ...

# agents_workflow/builtins_macros.py
def eval_macro_lang(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult: ...
def eval_macro_num(req: MacroEvalRequest) -> MacroEvalResult: ...
```

- **錯誤與例外契約**：`format_counter` 遇非法樣式拋 `ValueError`；`apply_autonum_pass` / `eval_macro_num` 與 `eval_macro_lang` 將非法 `style` / `mode` 轉為 `MacroDiagnostic(severity="ERROR", fix_hint=...)` 不拋未捕獲例外；模板候選全數缺檔時由 `compiler` 回報既有 `tmpl:<aid>` `MacroDiagnostic`。
- **Bottom-Up 實作順序**：① `sdk.py` → ② `i18n.py` & `autonum.py` → ③ `builtins_macros.py` → ④ `compiler.py` & `packaging_cli.py` → ⑤ `releaser.py` & `_validation_cache.py` → ⑥ `markdown_verifier.py` & `builtins_plan_hooks.py` → ⑦ `module_entry.py` & `contributes/agents-workflow.json` & `AgentsStandards.md` & `README.md` & 本倉組態 → ⑧ 單元與契約測試。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：最核心風險是 `aw.language="auto"` 導致 `core.locale` 變更或新增高優先級語系模板時被三層快取／短迴路誤判為未變動；防護解法為統一在編譯期將 `"core"` 寫入 `config_cache`/`config_fingerprints`、在 `releaser` 收錄全部候選模板 URI 與有效語系鏈、並在 `_validation_cache` 依有效語系鏈計算環境指紋。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/agents-workflow/spec.md`、`docs/agents-workflow/compiler.md`、`docs/agents-workflow/reference.md` | Modify | 同步 `language="auto"` + BCP-47 回退、`templates/{lang}` 解析、`@{lang}` 與 `@{num}` 規格與巨集清冊（留待收尾同步） |
| **微觀 (Docstrings)** | `sdk.py`、`i18n.py`、`autonum.py`、`builtins_macros.py`、`compiler.py` | Modify | 公開 API Docstrings 與 Why-Driven 註解（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `i18n.py`、`autonum.py`、`sdk.py` 與 `builtins_macros.py` 核心語系與編號引擎
- [x] **TASK-02**：完成 `compiler.py`、`releaser.py`、`_validation_cache.py`、`packaging_cli.py`、`markdown_verifier.py`、`builtins_plan_hooks.py`、`module_entry.py`、`contributes/agents-workflow.json`、`AgentsStandards.md` 及本倉組態接線
- [x] **TASK-03**：於 `test_foundation_and_markdown.py` 與 `test_compiler_and_releaser.py` 補齊單元／契約測試並執行 `dev check` 與 `dev test` 全綠
- [x] **TASK-DOC**：同步更新新增／異動公開介面 Docstrings、`README.md` 與受波及 `docs/agents-workflow/`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 同步補強 `compiler._dispatch_macro_batch` 針對已安裝 donor 模組新增尚未部署之巨集 `@task` 時（存在於 `donor_tasks_index` 但尚未存在於已安裝 `tasks.index.json`）自動以 `[dry-run:<macro>]` 通過靜態驗證，消除日後已安裝模組擴充新巨集之雞生蛋阻塞 | 已實作並納入範圍，無介面破壞 |
