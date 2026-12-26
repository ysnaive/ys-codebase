# 目標對齊與決策討論 (Discussion & Decisions)

> **建立日期**：2026-12-26  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與問題定義 (Context & Problem Statement)

- **原始需求與核心目標**：承接 `sub_04_v2_full_perf_bug_hygiene_loop` 結案後開發者拍板之 Exit B 收尾項目，加上 `yscb aw plan status` 子計畫顯示精簡優化，於隔離分支 `perf/sub04-v2-full-audit` 上以標準 `code.full` 完成最後一輪冷啟動效能釋放、AST/KDB SDK 向後相容擴容、2.0 封版前死碼清理與 CLI 輸出打磨。
- **既有資產復用與查重 (Reuse Discovery)**：
  - **PEP 562 門面模式**：Core 既有 8 個子包已建立標準 `_LAZY_EXPORTS` + `__getattr__` + `__dir__` 惰性門面與 `test_core_architecture.py` `_ALLOWED_PEP562_FACADE_INITS` 機制，本計畫 100% 沿用同套規範。
  - **AST/KDB 查詢與同步鏈**：沿用既有凍結 DTO `QueryNodesInput`（`ast/sdk.py`）與 `SyncOutput`，僅追加向後相容預設值選配欄位；KDB 端沿用 `checker.py` Phase-1 預熱與 `coordinator.py` 同步流程。
  - **計畫狀態渲染**：沿用 `agents_workflow/plan_engine.py::run_plan_status` 與 `_cli_dtos.py::PlanStatusOutput`，僅調整子計畫行格式化字串。
- **明確排除邊界 (Explicitly Excluded)**：
  - 不處理 `TODO-32`（`yscb diag perf/logs/inspect/bundle` 屬獨立中型 CLI 功能，留待後續另立計畫）。
  - 不處理已轉入 `TODO.md` 之 `TODO-43`（`DA-01`：`SpaceClient.resolve_uris`）與 `TODO-44`（`DA-11`：Core SDK 託管平行執行原語）。
  - 不處理已裁定維持現狀之 `DA-02`、`DA-03`、`DA-06`、`DA-12` 及 `DA-01` `QueryNodesInput` 欄位投影。
  - 本計畫內不主動將 `perf/sub04-v2-full-audit` 合併至 `core_v2` 或執行 `git push`。
- **影響範圍與依賴邊界**：
  - `core`（5 處 PEP 562 門面、`factory.py` 延遲引用、移除 `core.surface.cli.detect_caller_mode`、更新 `test_core_architecture.py` 與對應 `docs/core/` 文檔）。
  - `ast` 與 `knowledge-db`（`QueryNodesInput.names`、`SyncOutput.scanned_spaces`、KDB 端消費優化、更新合約測試與 `docs/ast/`、`docs/knowledge-db/`）。
  - `agents-workflow`（移除 `_byte_patch.py` 及其孤立單測與 `docs/agents-workflow/compiler.md` 引用；優化 `run_plan_status` 子計畫樹狀縮排顯示）。
  - `dev`（移除 `dev/testing/worker.py::_case_matches_filter` 並將 `test_testing_kit.py` 單測改指 `match_filter_expr`）。

---

## 2. 決策紀錄與確認清單 (Decision Records)

- **DR-01（Core 冷啟動 PEP 562 惰性匯入，`DA-04` + `DA-07`）**：將 `core/foundation/__init__.py`（惰性載入 `proc`/`profiler`）與 `core/packaging/installer/__init__.py`、`core/packaging/env/__init__.py`、`core/execution/daemon/__init__.py`、`core/surface/bootstrap/__init__.py`（配合 `factory.py` 按需載入）納入 `_ALLOWED_PEP562_FACADE_INITS` 啟用 PEP 562 `__getattr__` + `__dir__`，完整維持既有 `__all__` 匯出契約不變，預期全指令再降 ~55–65ms、`--cold` 再降 ~220–280ms。
- **DR-02（AST / KDB SDK 向後相容小擴容，`DA-08` + `DA-09`）**：於 `yscb.ast.sdk.QueryNodesInput` 新增選配欄位 `names: tuple[str, ...] = ()` 並在 `ast` SQL 查詢下推 `s.name IN (...)`（KDB Phase-1 傳入反引號前綴名集）；於 `yscb.ast.sdk.SyncOutput` 新增選配欄位 `scanned_spaces: tuple[str, ...] = ()`，供 KDB `sync_docs_workspace` 扣除 AST 剛掃描過之重疊空間避免重複 `ctx.spaces.scan`。
- **DR-03（2.0 封版前死碼清理，`DA-05` + `DA-10` + `DA-13`）**：移除零引用之 `core.surface.cli.detect_caller_mode`（同步自 `core/surface/cli/__init__.py` `__all__` 移除）、`agents_workflow/_byte_patch.py`（同步清理孤立單測 `test_foundation_and_markdown.py` 與 `docs/agents-workflow/compiler.md` `source_paths`）與 `dev/testing/worker.py::_case_matches_filter`（同步將 `test_testing_kit.py` 測試改測 `match_filter_expr`）。
- **DR-04（`aw plan status` 子計畫樹狀精簡顯示）**：於 `agents_workflow/plan_engine.py::run_plan_status` 渲染子計畫列時省略重複之父計畫目錄前綴，改以統一欄位 `*` 活躍標記搭配樹狀符號（`├─` / `└─`）僅顯示子計畫目錄名（如 `* └─ sub_05_exit_b_polish_and_cleanup [...]`）；頂部 `Active plan:` 行與 `PlanStatusOutput.active_plan` 維持完整 `parent/sub_XX_<slug>` 相對路徑不變。
- **DR-05（工作流與分支策略）**：採標準 `code.full` 全流程（`code.p01`～`code.p07`）於當前 `perf/sub04-v2-full-audit` 分支推進，完成並驗收後再由開發者決定整併回 `core_v2`。
- **開放議題與待確認項**：無（僅待確認上述 `DR-01`～`DR-05` 彙整，特別是 `DR-04` 樹狀符號格式 `* └─ sub_XX_<slug>` 是否符合預期）。

- [x] 確認核心目標、決策紀錄（DR-01～DR-05）、驗收準則與排除邊界皆已與開發者對齊
