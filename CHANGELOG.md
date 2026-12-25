# 專案變更歷史 (Changelog)

本檔記錄 **YS-Codebase 2.0** 主線之高階演進與里程碑發布摘要。完整 1.x 歷史變更日誌封存於 `legacy/1.x` 分支。

---

## [Unreleased] 2.0.0.0 — 根目錄 2.0 總遷移進行中 (`core_v2`)

### `2026_12_25_1619_core_v2_grand_migration / sub_03_downstream_ux_docs_and_checker` (Completed)

- **`dev check` 下游文檔與啟動器靜態守門升級（42 → 46 條規則）**：
  - 新增 `PY311_FSTRING_BACKSLASH`、`MODULE_README_MISSING`、`DOCS_INTERNAL_TAG_POLLUTION`、`LAUNCHER_STATIC_VIOLATION` 並擴充 `DOCS_PATH_POLLUTION`（涵蓋 `ys_codebase/source/` 與 `_meta/sub_module_design/`）；透過純 `ScopedVfs` 之 `check_workspace_launcher()` 於 `dev check --all` 輸出 `workspace-launcher` 報告（維持 DN-02 零模組硬編碼），並同步 `dev create` 骨架與 `docs/dev/`。
- **啟動器執行期元稽核內化與 `_meta/` 徹底退役**：
  - 將 `_meta/verify_repo_meta.py --launcher` 完整遷移至 `yscb/source/core/tests/test_launcher_audit.py`（6 支測試），徹底刪除 `_meta/` 目錄。
- **2.0 正式根目錄 `README.md` 與六大模組下游隨包手冊齊備**：
  - 全面重寫根目錄 `README.md` 為 YS-Codebase 2.0 正式入口指南；補齊／重寫全 6 核心模組下游 `README.md`（徹底移除過時 1.x 與 BM25/ONNX 殘留），修正 `ast`/`knowledge-db` `contributes/agents-workflow.json` 清庫權限為 `[CONDITIONAL]` 並完成 `@build` 熱部署與 `aw release --force` 同步。

### `2026_12_25_1619_core_v2_grand_migration / sub_02_docs_promotion_and_meta_retirement` (Completed)

- **2.0 系統知識庫轉正與詞典播種 (`docs/` + `kdb lexicon`)**：
  - 依真實源碼去陳轉正建立 25 篇 `knowledge-db` 2.0 託管知識庫文檔（`docs/README.md`、`docs/_project/{OVERVIEW,ARCHITECTURE}.md` 及 `core`/`dev`/`ast`/`knowledge-db`/`agents-workflow` 五大領域手冊與 `DESIGN_NOTES.md`），全數通過 `kdb docs check --strict`（`errors=0, warns=0`）。
  - 播種 9 筆核心 2.0 領域詞條至 `yscb/storage/knowledge-db/lexicon.json`（與 11 筆模組貢獻詞條合併為 20 筆雙向詞典）。
- **全倉生產源碼 Docstring 與註解契約審計**：
  - 針對 `yscb.py` 及 6 大模組（27 支 `.py` 檔）完成公開介面 Docstring 與註解校準，經機械剝除 Docstring 之 `ast.dump` 驗證與 `HEAD` 零邏輯差異，6/6 模組全過 `dev check --all --strict`。
- **過渡期 `_meta/` 設計稿退休與 `scripts/bootstrap_cabin.py` 歸位**：
  - 將 Day-0 自舉腳本移置 `scripts/bootstrap_cabin.py`（僅修訂路徑 Docstring），刪除 `_meta/sub_module_design/` 與 5 篇過渡設計稿（留存 `_meta/verify_repo_meta.py` 交由 `sub_03` 內化進 `dev check`）。
  - 更新 `yscb/config/agents-workflow/snippets/project_role.md` 並執行 `aw compile && aw release --force` 同步 `AGENTS.md`。

### `2026_12_25_1619_core_v2_grand_migration / sub_01_root_cutover` (Completed)

- **倉庫根目錄 2.0 原子總遷移 (`./yscb/` 扶正)**：
  - 自 `main` 建立 `legacy/1.x` 封檔分支，於 `core_v2` 分支完成 `core_v2/` 至倉庫根目錄之原子切換（引擎工作區統一為 `./yscb/`，清空 1.x `ys_codebase/`、`docs/` 與 `.agents/`）。
  - 遷移專案特化工程準則（單次寫檔 ≤ 150 行、`Honest-but-Buggy` 基準）與 2.0 Dev Container 執行防呆指引至 `yscb/config/agents-workflow/snippets/`，並新增 2.0 專案發布技能 `/release-modules`（取代 1.x `/bump-revision`）。
  - 完成根目錄 `yscb.py`、`.gitignore`、`AGENTS.md` 與 `.agents/skills/` 2.0 自給自足物化，保留 `plans/archived/` 開發歷程並盤整 `plans/roadmap/`（納入 `agents-workflow-session-audit`）。

---

## 封版 1.x 系列概觀 (`legacy/1.x` Archive Summary)

- **YS-Codebase 1.x（`2026-10` ～ `2026-12`，終版分支 `legacy/1.x`）**：
  - 建立純 Python 標準庫微內核 `yscb.py` / `core` 與 `file-space`、`server`、`ast`、`knowledge-db`、`agents-workflow`、`dev`、`vscode-support`、`gdrive-support` 模組生態與 SOP 0~7 研發工作流。
  - 完成 2.0 架構重構前置驗證（`core 2.0` 內化 `file-space` 與 `server` 為 `filesystem.space` / `execution.daemon`、`dev 2.0` 雙軌沙盒與變更集發布、`ast 2.0` Tree-sitter + `grep`/`find`/`outline`/`slice`/`refs`、`knowledge-db 2.0` 輕量文檔與領域詞典治理、`agents-workflow` + `agents-workflow-coding` 雙層無狀態編譯與 Axiom-0 計畫引擎）。
  - 完整 1.x 變更日誌與源碼請參閱 `legacy/1.x` 分支之 `CHANGELOG.md`。
