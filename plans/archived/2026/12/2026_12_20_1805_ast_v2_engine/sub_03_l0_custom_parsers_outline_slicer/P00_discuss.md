# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：L0 自注入非 Tree-sitter 解析器、後處理管線、大綱與無損切片 (`sub_03_l0_custom_parsers_outline_slicer`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：推進 Umbrella 第三子計畫 `sub_03`，補齊 L0 層剩餘 3 種內建格式（`html`/`css`/`spice` 自注入 `parser_task`）、`post_parse_tasks` 三護欄疊加管線（含 `ast.refine_markdown`），以及無損部位切片 `slicer.py`（含 `skeleton` 真實行號跳接）與 `ast.outline` / `ast.slice_parts` 兩支 L0 CLI 讀碼原語。
- **核心目標**：
  1. 將 `html`、`css`、`spice` 移植為 `cli=None` 批次 `@task`（`ast.parse_html`、`ast.parse_css`、`ast.parse_spice`），透過 `contributes/ast.json` `parser_task` 零特例自我注入。
  2. 於 `L0Service` 落地 `parser_task` 與 `post_parse_tasks` 批次委派管線，嚴守三道護欄：① `ast.query_regions` 跳過 `post_parse_tasks`；② 按拓撲序單次批次調用；③ 完成後統一重算封裝 `decl_sig_hash`；並落地 `ast.refine_markdown` 提取 Markdown 反引號與連結 `EdgeKind.REFERENCES` 邊。
  3. 實作 `ast_engine/slicer.py` 與 `ast.outline`（三維正交過濾 `-v/-b/-k`、`--no-doc`、純 L0 零阻塞）及 `ast.slice_parts`（`<path>::<fqn>` 純 L0 切片、`skeleton` 折疊方法體保留原檔真實 `1-based` 行號標尺）。
- **邊界排除 (Explicitly Excluded)**：不含 L1 SQLite 五表與 4-Pass Linker（屬 `sub_04`）、不含 `-m` 跨檔折疊查詢與 L1 選擇器（屬 `sub_05`）；人工 Windows UX 遞延至 `sub_06 P06`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `html`/`css`/`spice` 不得在 `L0Service` 內硬編碼判斷，必須與外部模組走完全對稱之 `ctx.call(TaskRef(lang.spec.parser_task, CustomParseInput, ParseFilesOutput))` 批次調用路徑。
- **[P00:DR-02]** `slicer.py` 實作 `SlicePartKind.SKELETON` 時，同時回傳折疊後文字與每行對應之原檔 `1-based` 行號陣列 `line_numbers`，確保 `SlicePartsOutput.render_text()` 跳接行號與 `S01` 規格 100% 吻合。

---

## 3. 開放議題與確認紀錄

- 承續主計畫長任務授權，無未決開放議題。
