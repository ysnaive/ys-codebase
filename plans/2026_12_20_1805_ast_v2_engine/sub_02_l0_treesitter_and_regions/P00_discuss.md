# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：L0 通用雙層 Tree-sitter 驅動、語法區段引擎與 7 內建語言自我注入 (`sub_02_l0_treesitter_and_regions`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：推進 Umbrella 第二子計畫 `sub_02`，落地零語言特判之 L0 通用雙層 Tree-sitter 解析驅動、`.regions.scm` 通用區段擷取引擎、三雜湊指紋計算、7 套內建語言 `.scm`／`.regions.scm` 自我注入，以及 `ast.parse_files` 與 `ast.query_regions` 兩支 L0 無狀態公開任務。
- **核心目標**：
  1. 實作零 `if language == "..."` 硬編碼之通用雙層 Tree-sitter 驅動（`ast_engine/parsers/treesitter_driver.py`），100% 由 `LanguageSpec` 宣告規則（`VisibilityRulesSpec`、`ScopeRulesSpec`、`ReceiverAliasesSpec`、`InlineGrammarSpec`、`grammar_by_extension`）驅動符號樹、部位座標 `parts`、匯入 `ImportSpec` 與呼叫／繼承邊 `RelationEdge` 提取。
  2. 實作 `.regions.scm` 通用區段擷取（`@region.<kind>`、`@attr.<key>`、`@span.<key>`、`#set! attr.<key> "<val>"`、雙層行內語法偏移疊加、`(start_byte, -end_byte)` 外層優先排序與單趟堆疊 `parent_index`），且 `ast.query_regions` 快路徑完全跳過符號建樹與 `post_parse_tasks`。
  3. 實作三顆正交雜湊（`content_hash`、忽略函式體／註解／行號之 `decl_sig_hash`、去註解／空白之 `semantic_hash`）與全部 7 套內建 Tree-sitter 語言查詢檔（`python`、`csharp`、`cpp`、`c`、`typescript`、`javascript`、`markdown`）並經 `contributes/ast.json` 自我注入。
  4. 於 `module_entry.py` 開放 `ast.parse_files`（支援 VFS 路徑與 `inline_content` 免落檔解析、`extensions=()` 方言如 `aw-markdown`）與 `ast.query_regions`。
- **邊界排除 (Explicitly Excluded)**：不含 `html`/`css`/`spice` 自注入 `parser_task`、`post_parse_tasks` 管線、`outline`/`slice`（屬 `sub_03`）與 L1 SQLite／Linker（屬 `sub_04`～`sub_05`）；人工 Windows UX 遞延至 `sub_06 P06`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `treesitter_driver.py` 嚴格禁止任何 `if language == "..."` 分支；所有可見度、類別外限定定義、`eof_container_nodes`、接收者實參預扣與雙層行內語法皆由 `LanguageSpec` 規則與 `.scm` 捕獲約定通用驅動。
- **[P00:DR-02]** 單檔 `decl_sig_hash` 僅雜湊跨檔連結契約（`imports`、`is_barrel`、`exported_names` 與剝除 `span`/`doc_summary`/`parts`/`semantic_hash` 之符號契約骨架）；`semantic_hash` 剔除註解與 Docstring 節點並正規化 Token 空白，確保純註解／縮排改動維持恆等。
- **[P00:DR-03]** 雙層 `InlineGrammarSpec` 對主層 CST 內所有 `inline` 葉節點（含標題、段落、表格單元格內文字）執行行內 Grammar 解析與 `.regions.scm` 查詢，將行內位元組與行列座標精準平移回整份文件全域座標後與主層區段合併排序並計算 `parent_index`。

---

## 3. 開放議題與確認紀錄

- 承續主計畫長任務授權，無未決開放議題。
