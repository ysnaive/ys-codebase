# 目標對齊與決策討論 (Discussion & Decisions)

> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與問題定義 (Context & Problem Statement)

- **原始需求與核心目標**：YS-Codebase 2.0 正式發版前最終精簡收尾，於單一計畫內落地 5 項小巧且具契約定型／效能／圖譜精度價值之技術債（`TODO-43`、`TODO-45`、`TODO-46`、`TODO-47`、`TODO-48`），涵蓋 `core`、`dev`、`ast`、`agents-workflow`、`agents-workflow-coding`（含 `vscode-support` DTO 鏡像對齊），並同步更新受影響之系統知識庫文檔、測試回歸與本機 `@build` 熱部署；另順手入庫 1 項 Plan-Level Conditional DAG Wire 路線圖提案。
- **既有資產復用與查重 (Reuse Discovery)**：
  - `core`：復用 `SpaceRegistry.resolve_file_path` / `iter_files`、`SpaceFileEntry`（`content_hash` 已允許空字串）及既有 `core.space.files` 同行程 Tier 0 型別直通與 `daemon/service.py` 系統任務清單；不另建新子系統。
  - `dev` / `agents-workflow`：`dev/checker.py::check_single_module` 已於外部驗證前呼叫 `core.compile_contracts` 並持有 `outcome.value.tasks_index`，直接擴充 `dev.sdk.CheckValidatorInput` 選配欄位透傳給 `agents_workflow.dev_validator`。
  - `ast`：復用 `linker.py` 既有 Pass 2 固定點展開迴圈（`_MAX_BARREL_ROUNDS`）與 `_TypeHierarchyContext.mro_ancestors` / `partial_peers` 查詢結構。
  - `agents-workflow` / `agents-workflow-coding`：復用既有 `VerifyMarkdownInput` 區段過濾框架、`revision_log.md` 載體與兩套既有模板，採 N-Way 通用升級。
- **明確排除邊界 (Explicitly Excluded)**：
  - 不納入 `TODO-01`（`constraints.txt`）、`TODO-19`（VS Code 擴充點合成）、`TODO-20`（`.venv` 零連結調研）、`TODO-32`（`yscb diag` CLI）、`TODO-44`（Public SDK 受控平行原語）。
  - 不實作 Plan-Level Conditional Wire（僅入庫 `plans/roadmap/` 留待 2.1+），亦不將 `code.iterate-dev` 改為單筆型 `#XX`。
  - 不執行 `[GATED]` 正式發版（`/release-modules`）或 `git push`。
  - 不更動 `SpaceClient.list_files` 既有預設行為（`include_hashes` 預設維持 `True`）。
- **影響範圍與依賴邊界**：
  - 源碼模組：`yscb/source/core/`、`yscb/source/dev/`、`yscb/source/ast/`、`yscb/source/agents-workflow/`、`yscb/source/agents-workflow-coding/`（及 `yscb/source/vscode-support/vscode_support/workspace_sync.py` 選配 DTO 欄位同步）。
  - 託管文檔：`docs/core/`、`docs/dev/`、`docs/ast/`、`docs/agents-workflow/` 受影響章節。
  - 帳本與路線圖：`plans/roadmap/TODO.md`（勾選 `TODO-43`/`45`/`46`/`47`/`48`）及新增 `plans/roadmap/aw_plan_level_conditional_wires.md`。

---

## 2. 決策紀錄與確認清單 (Decision Records)

- **DR-01（`TODO-43` 批次 URI 解析 API）**：於 `core` 新增 `core.space.resolve_uris` 系統任務與 `SpaceClient.resolve_uris(space_id, rel_paths) -> tuple[SemanticUri, ...]`（與 `rel_paths` 1:1 保序；空序列直接回傳 `()` 不發 IPC；任一路徑非法或受隔離阻斷採 Fail-Fast 拋出 `YscbError`），並將 `ast` 增量同步（`sync_engine.py`）切換為批次呼叫以消除 N+1 IPC。
- **DR-02（`TODO-45` `list_files` 選配免雜湊模式）**：於 `SpaceFilesInput`、`SpaceClient.list_files` 與 `SpaceRegistry.iter_files` 新增向後相容選配參數 `include_hashes: bool = True`；為 `False` 時跳過 SQLite 雜湊快取讀取與 `blake2b` 計算並回填 `content_hash=""`。套用於 `ast/ast_engine/grep_service.py` 與 `ast/ast_engine/sync_engine.py`。
- **DR-03（`TODO-46` `CheckValidatorInput` 透傳預編譯 `tasks_index`）**：於 `dev/sdk.py::CheckValidatorInput`（及 `agents-workflow`、`vscode-support` 對應 `DevCheckValidatorInput` 鏡像）新增選配欄位 `tasks_index: Optional[Mapping[str, JsonValue]] = None`；`dev/checker.py` 將已編譯之 `tasks_index` 透傳給外部驗證器，`agents_workflow/dev_validator.py::_collect_known_task_ids` 優先直接消費而免重複呼叫 `core.compile_contracts`。
- **DR-04（`TODO-47` `ast` Linker Pass 2 門面展開與 Tier 2 欄位繼承查找）**：① Pass 2 固定點展開納入「非 `__init__.py` 但具名再匯出／中繼匯入目標符號之門面檔（如 `sdk.py`）」且維持 `_MAX_BARREL_ROUNDS` 與防循環保護；② Tier 2 `self.field.method()` 沿 `hierarchy.mro_ancestors(enc_type, include_self=True)` 與 `partial_peers` 遞迴查找欄位型別，與 `_lookup_member_on_type` 行為一致。
- **DR-05（`TODO-48` `revision_log.md` N-Way 無痛升級協定）**：維持 `code.iterate-dev` 多輪單步語意並以無痛升級模式共享 `revision_log.md` 與 `REV-NN` 單調編號：
  1. `VerifyMarkdownInput` 新增選配 `ignore_extra_sections: bool = False`，開啟後僅驗證檔頭與自身範本宣告之 H2 區段，使 `aw.revision`（`§1`）、`code.iterate-dev`（`§0/§1/§2`）及未來第 N 種步驟互不干擾。
  2. `agents-workflow` 微內核維持零領域偏見：`run_prepare_revision` 取 `max(帳本既有 #XX, revision_log.md 既有 [REV-NN]) + 1` 配號並插於 `§1` 尾端（下一個 `## ` 之前）；`run_check_revision` 啟用 `ignore_extra_sections=True` 且掃描目標 `### [REV-XX]` 區段時同時在下一條 `### [` 或 `## ` 處截斷。
  3. `agents-workflow-coding` 新增 `prepare_iterate_dev` 原地無痛升級掛鉤（既有 `revision_log.md` 僅於 `§1` 前補 `§0`、檔尾補 `§2`，不動既有 `REV-XX` 且不往 `§1` 塞入佔位符）；`run_gate_iterate_dev` 與 `run_gate_p06` 啟用 `ignore_extra_sections=True` 並通用排除 `req.ledger_steps` 中所有綁定 `revision_log.md` 且帶數字 `instance_key` 之步階編號（策略 A，保持標題純淨零語法負擔）。
- **開放議題與待確認項**：無（DR-01 ~ DR-05 皆已拍板，Plan-Level Conditional Wire 另入庫 Roadmap）。

- [x] 確認核心目標、DR-01~DR-05 設計決策與排除邊界皆已與開發者對齊
