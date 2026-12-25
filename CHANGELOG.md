# 專案變更歷史 (Changelog)

本檔記錄 **YS-Codebase 2.0** 主線之高階演進與里程碑發布摘要。完整 1.x 歷史變更日誌封存於 `legacy/1.x` 分支。

---

## [Unreleased] 2.0.0.0 — 根目錄 2.0 總遷移進行中 (`core_v2`)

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
