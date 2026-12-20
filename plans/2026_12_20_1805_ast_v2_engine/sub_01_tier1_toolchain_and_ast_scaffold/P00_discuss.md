# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Tier 1 測試沙盒基建與 ast 2.0 骨架契約 (`sub_01_tier1_toolchain_and_ast_scaffold`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據已拍板之 `R01` 調研結論與 `ast.md`（`5780430` 校準版），啟動 Umbrella 首個子計畫 `sub_01`，打通 `Dev 2.0` Tier 1 `.venv` 測試沙盒支援並完成 `ast 2.0` 骨架、`yscb.ast.sdk` 公開純唯讀契約、`Contributes 2.0` 雙扁平擴充點與 `GrammarRegistry`。
- **核心目標**：
  1. 擴充 `core_v2/yscb/source/dev/dev/{sandbox_provisioner,tester}.py` 支援 Tier 1 模組透過 `yscb.venv://` 解析虛擬環境 Python（`LogicalTestFixture`）與建立免符號連結輕量影子 `.venv`（`WorkspaceTestFixture`），一次解鎖 `ast` 與後續 `knowledge-db` 自動化測試。
  2. 建立 `core_v2/yscb/source/ast/` 模組骨架（嚴守 `[DN-AST-01]` 無根 `__init__.py`、無 `ast/` 子目錄）、`manifest.json` v2（`venv_group: "ast"`、8 顆 `tree-sitter*`、零 `networkx`）、`sdk.py`、`ast_engine/models.py`、`ast_engine/grammar_registry.py`、`module_entry.py`、`configurable/config.project.json.tmpl` 與 `contributes/ast.json`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - `Core 2.0` 內建 `yscb.venv://` 唯讀 VFS 協議、`DataclassCodec` 鑑別 Union 編解碼與雙扁平 `ExtensionPointSpec` 編譯均已就緒，零須修改 `Core 2.0` 內核。
- **邊界排除 (Explicitly Excluded)**：
  - 不修改 `Core 2.0` 內核源碼、不實作 Tree-sitter 語法查詢提取（屬 `sub_02`）、不實作 HTML/CSS/SPICE 解析器與 `slicer`（屬 `sub_03`）、不實作 L1 SQLite 與 Linker（屬 `sub_04`～`sub_05`）。
  - 人工 Windows UX 驗收依授權統一遞延至 `sub_06 P06`。
- **架構影響範圍**：`core_v2/yscb/source/dev/`（增量擴充）、`core_v2/yscb/source/ast/`（新建）、`core_v2/_meta/bootstrap_cabin.py`（選配 Tier 1 沙盒環境輔助）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `Dev 2.0` Tier 1 沙盒採「`yscb.venv://` 唯讀查尋 ＋ 輕量 `.pth` 影子 venv（`python -m venv --without-pip --copies` + `.yscb_env_meta.json` 複製 + `_yscb_host_venv.pth`）」：100% 滿足 Core `_resolve_verified_venv_python` 禁符號連結與 `include-system-site-packages = false` 檢驗，單 Worker 建置 $< 0.5\text{ s}$ 且對 Tier 0 模組零行為改變。
- **[P00:DR-02]** `ast` 採雙扁平 `AST_EXTENSION_POINTS`（`spaces` `MergeStrategy.EXTEND` + `languages` `MergeStrategy.MERGE`），`AstConfig.default_spaces` 預設 `("/source",)`，`OutlineInput` 宣告 `doc: bool = True`（自動導出 `--no-doc`）。
- **[P00:DR-03]** `GrammarRegistry` 嚴格透過 `importlib.import_module` + `inspect.getattr_static` 延遲載入 Grammar，同時建立 `lang_id` 索引與小寫副檔名索引，將 `extensions=()` 方言（如 `aw-markdown`）排除於 L1 副檔名白名單之外但支援顯式 `language` 呼叫。

---

## 3. 開放議題與確認紀錄

- 開發者已於 2026-12-20 核准 `sub_01`～`sub_06 P06` 連續推進與本機自動自檢守門，無未決開放議題。
