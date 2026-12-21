# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_01_aw_sdk_markdown_and_prep  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：執行 `agents_workflow_v2` 傘計畫首個子計畫 `sub_01`，補齊 2 處底座微補丁（`dev` `CheckFinding.severity`、`core` `OPENCODE` 宿主方言），並建立 `agents-workflow` 2.0 模組骨架、公開 `sdk.py`、`_byte_patch`、`frontmatter`、`affix`、AST 內建 `markdown` 適配層與 `AW_VERIFY_MARKDOWN_REF` 檢核服務。
- **核心目標**：交付零 I/O 契約純淨、通過 `dev check --strict` 與單元自測的 `agents-workflow` 基礎層，為 `sub_02` 編譯/發布器與 `sub_03` Plan 引擎提供穩定基底。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `core.surface.sdk`、`core.foundation.codec`、`ast` 內建 `language="markdown"`（`AST_QUERY_REGIONS_REF` / `AST_PARSE_FILES_REF`）與 `dev` `CheckValidatorContribution`。
- **邊界排除 (Explicitly Excluded)**：不含雙階段巨集編譯器與發布器（`sub_02`）、不含 Plan DAG 狀態機與 `plan` CLI（`sub_03`）、不含大量 Markdown 資產遷移（`sub_04`）、不修改 1.x 主線與 `.vscode/settings.json`。
- **架構影響範圍**：`core_v2/yscb/source/dev/`、`core_v2/yscb/source/core/` 與新建 `core_v2/yscb/source/agents-workflow/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `dev/sdk.py` `CheckFinding` 增設 `severity: str = "FAIL"`（接受 `"FAIL"|"WARN"|"OFF"`），`_emit_finding` 對未知外部 `rule_id` 尊重其預設嚴重度（`--strict` 仍升級 `FAIL`）。
- **[P00:DR-02]** `core/surface/cli/caller_mode.py` 增設 `_OPENCODE_ENV_KEYS = ("OPENCODE",)` 並於 `_detect_host_dialect` 回傳 `"nouns-opencode"`。
- **[P00:DR-03]** `agents-workflow` 直接復用 `ast` 內建 `language="markdown"`（`ast.query_regions` 依 `max_batch_size` 分批 `<= 128`，於 Python 層由 `html_block`/`html_tag` 識別 `<!--...-->`），不註冊重複 `aw-markdown`。
- **[P00:DR-04]** `agents-workflow/manifest.json` 宣告 `dependencies: {"core": ">=2.0.0.0", "ast": ">=2.0.0.0"}` 與 `optional: {"dev": {"constraint": ">=2.0.0.0", "reason": "..."}}`，`pip_dependencies: {}`（Tier 0 純標準庫）。
- **[P00:DR-05]** `AW_VERIFY_MARKDOWN_REF` 支援獨立檔全檢與 `P{XX}-{YY}_auto.md` 單一 `section_heading_prefix`（如 `"1."`..`"5."`）切檢，輸出 `issues`、`warnings`（含可攜性檢查）、`unchecked_count`、`unchecked_by_section` 與 `section_bodies`。

---

## 3. 開放議題與確認紀錄

- 全數 8 項架構設計與 5 子計畫藍圖已於傘計畫開立前獲開發者逐項確認並授權連續推進。
