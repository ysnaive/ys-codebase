# 修訂紀錄書 (Revision Log)

> 功能名稱：sub_04_v2_tail_polish_and_gated_allowlist  
> 建立日期：2026-12-25  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.0  

---

## 1. 修訂紀錄清單 (Revision Entries)

### [REV-01] `core` 正規化 Canonical CLI 字串與正則白名單擴充點 (`gated_allow_rules` / `security.gated_allow_patterns`)
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `core_v2/yscb/source/core/core/metadata/contributes/workspace_builtins.py`
  - `core_v2/yscb/source/core/core/metadata/contributes/aggregator.py`
  - `core_v2/yscb/source/core/core/metadata/contributes/__init__.py`
  - `core_v2/yscb/source/core/core/surface/cli/parser.py`
  - `core_v2/yscb/source/core/core/surface/cli/approval.py`
  - `core_v2/yscb/source/core/core/surface/cli/entrypoint.py`
  - `core_v2/yscb/source/core/core/surface/cli/__init__.py`
  - `core_v2/_meta/sub_module_design/metadata/contributes.md`
  - `core_v2/_meta/sub_module_design/surface/cli.md`
  - `core_v2/yscb/source/core/tests/_cli_e2e_suite.py`
  - `core_v2/yscb/source/core/tests/test_surface_cli_e2e_core_b.py`
- **修訂摘要**：新增 `format_canonical_cli_command`（剝除全域旗標、展開長選項字典序並對特殊值加 JSON 引號防旗標偽造）、`core` 內建 `gated_allow_rules` 擴充點（`MergeStrategy.UNIQUE`，含編譯期正則合法性校驗與專案 `enabled: false` 覆寫）與 `config://core` 之 `security.gated_allow_patterns` / `security.allow_contributed_gated_rules`（跨層聯集與損毀 Fail-Closed，匹配之 `GATED` 呼叫視同 `CONDITIONAL` 直通，`CRITICAL` 維持 `HUMAN_TTY` 硬鎖）。
- **驗證結果**：`verify_repo_meta.py` 1:1 Living Spec 對齊通過；`core` 架構測試（9/9）與 `test_gated_allow_rules_and_canonical_cli`（含反偽造引號、`enabled=False` 專案覆寫、`config.local` 正則白名單、非法正則 Fail-Closed 與 `CRITICAL` 免疫）通過。

### [REV-02] `dev` 本機 `@build` / `release --dry-run` 白名單貢獻與 `clean` / `plan archive` 定級對齊
- **修訂類別**：Parameter
- **涉及檔案**：
  - `core_v2/yscb/source/dev/contributes/core.json`
  - `core_v2/yscb/source/ast/module_entry.py`
  - `core_v2/yscb/source/ast/sdk.py`
  - `core_v2/yscb/source/knowledge-db/module_entry.py`
  - `core_v2/yscb/source/agents-workflow/agents_workflow/plan_groups.py`
  - `core_v2/yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md`
  - `core_v2/yscb/source/agents-workflow/assets/skills/manual-yscb-cli/SKILL.md`
  - `core_v2/yscb/source/agents-workflow/assets/skills/plan/SKILL.md`
  - `core_v2/yscb/source/agents-workflow-coding/assets/skills/manual-ast/SKILL.md`
  - `core_v2/yscb/source/ast/README.md`
  - `core_v2/yscb/source/ast/assets/usage_guide.md`
- **修訂摘要**：於 `dev/contributes/core.json` 貢獻 `dev.install_local_build` 與 `dev.release_dry_run` 正則規則；將 `ast.clean`、`knowledge-db.clean` 與 `agents-workflow.plan_archive` 對齊 `core.fs.clean` 調整為 `SecurityTier.CONDITIONAL`，並同步更新隨包技能手冊與使用說明。
- **驗證結果**：`verify_repo_meta.py` 1:1 Living Spec 對齊通過；`core` 架構測試（9/9）與 `test_gated_allow_rules_and_canonical_cli`（含反偽造引號、`enabled=False` 專案覆寫、`config.local` 正則白名單、非法正則 Fail-Closed 與 `CRITICAL` 免疫）通過。

### [REV-03] `knowledge-db` 之 `means` 多詞批次查詢、0 命中退出碼 `0` 與 `gate_sync_docs` 錯誤摺疊
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `core_v2/yscb/source/knowledge-db/sdk.py`
  - `core_v2/yscb/source/knowledge-db/module_entry.py`
  - `core_v2/yscb/source/knowledge-db/assets/skills/manual-kdb/SKILL.md`
  - `core_v2/yscb/source/knowledge-db/assets/usage_guide.md`
  - `core_v2/yscb/source/knowledge-db/tests/test_governance_and_e2e.py`
- **修訂摘要**：`MeansInput` 支援 `terms: tuple[str, ...]` 多詞批次查詢與命中去重；移除 `MeansOutput` 之 `ExitCodeProvider` 使未收錄詞回傳退出碼 `0` 不中斷 `&&` 串接；`gate_sync_docs` 失敗輸出套用 `max_rendered_issues` 摺疊上限。
- **驗證結果**：`verify_repo_meta.py` 1:1 Living Spec 對齊通過；`core` 架構測試（9/9）與 `test_gated_allow_rules_and_canonical_cli`（含反偽造引號、`enabled=False` 專案覆寫、`config.local` 正則白名單、非法正則 Fail-Closed 與 `CRITICAL` 免疫）通過。

### [REV-04] `agents-workflow` 之 `plan status` 新會話近期未歸檔結案記憶指針
- **修訂類別**：UI/UX/DX
- **涉及檔案**：
  - `core_v2/yscb/source/agents-workflow/agents_workflow/plan_engine.py`
  - `core_v2/yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`
- **修訂摘要**：僅當工作區無進行中（`ACTIVE`/`PAUSED`/`IDLE`）計畫且存在未歸檔 `CLOSED` 計畫時，於 `PlanStatusOutput` 附加最新 1 筆 `Recent closed: <plan> (summary: <doc_path>)` 指針。
- **驗證結果**：`verify_repo_meta.py` 1:1 Living Spec 對齊通過；`core` 架構測試（9/9）與 `test_gated_allow_rules_and_canonical_cli`（含反偽造引號、`enabled=False` 專案覆寫、`config.local` 正則白名單、非法正則 Fail-Closed 與 `CRITICAL` 免疫）通過。

---

## 2. 結案與合規檢核 (Completion & Compliance Checklist)

- [x] **修訂與驗證完畢**：所有修訂項目均已實作並通過測試或驗證，無殘留死代碼或除錯資訊。
- [x] **日誌與文檔同步**：已同步更新計畫內 `changelog.md` 與相關 `docs/` 知識庫文檔；若包含使用者可感知之重要變更，依比例原則追加至專案根目錄 `CHANGELOG.md`。
- [x] **標頭狀態更新**：完成上述檢核並將本清單其餘項勾選 `[x]` 後，將頂部標頭 `> 狀態：` 更新為 `Completed`。
- [x] **結構合規檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify <plan_name>` 驗證 100% Passed（若檢出未通過項則原地修正重驗）。
