# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：完成 `agents-workflow` / `knowledge-db` / `agents-workflow-coding` 文檔治理歸一與 URI Scheme 統一：
  1. `agents-workflow` 全數協議正名為 `aw.{plans,archived,roadmap,standard,template}://`，移除 `docs` 空間與 `standards-docs` 歸屬，徹底純化為領域無關工作流微內核（無 `knowledge-db` 時獨立編譯 17 顆技能 × 4 宿主 0 warnings）。
  2. `knowledge-db` 接管 `kdb.docs://`（對應 `paths.docs`）、`knowledge-db/docs`、`/docs`（含 `ast`）、去領域化 `standards-docs`＋`STANDARDS_DOCS_DOMAIN_GUIDES` 插槽，改採開放標籤 `doc_types: []`，並新增 `checkers`（`Mapping[str, DocCheckerSpec]`, `MERGE`）擴充點與雙入口共用派發。
  3. `agents-workflow-coding` 新增必選相依 `knowledge-db >= 2.0.0.0`，註冊 7 類典範 `coding.{overview,architecture,spec,design,reference,guide,adr}` 與 `check_coding_docs`（`lock=None`）正式模組 `coding.spec` 伴生規則，並完成本倉組態與 25 篇 `docs/` 遷移。
- **關鍵設計取捨**：`checkers` 嚴格置於 D1–D4 `DocsCheckCacheEntry` 之後即時派發（避免快取陳舊與 `_ProbeTaskContext` 膨脹），採 Fail-Closed `checker_error:<id>` 並將 `(spaces, docs_root, doc_types, enabled_checkers)` 納入 `WM_LAST_DOCS_CHECK_SIG`；5 模組以 `--no-check` 打包搭配單筆原子 `install ...@build --force` 化解自舉切換。
- **驗證成果摘要**：Pre-UX 盲眼審查 4 項實質修補（2 MAJOR + 2 MINOR）後重裝與全軌複測全綠：`agents-workflow` 47/47、`knowledge-db` 16/16、`agents-workflow-coding` 12/12、`dev` 78/79 + `-j 1` 單測複驗 1/1（合計 79/79）；`dev check --all --strict` 7/7 PASS、`aw release --force` 0 warnings、`kdb docs check` `errors=0, warns=5`（5 個模組入口正確觸發 `CUSTOM_RULE:coding.missing_spec`）、舊 scheme 0 殘留；開發者明示 `code.p06` UX 免測結案。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `AGENTS.md` | Modify | 經 `aw release --force` 重新物化之宿主入口受管區塊 |
| `yscb.config.json` | Modify | 5 模組 `@build` 原子熱部署同步安裝清單 |
| `yscb/config/agents-workflow/config.project.json` | Modify | 移除舊 `"docs"` 路徑鍵對齊 `AwPathsConfig` |
| `yscb/config/knowledge-db/config.project.json` | Modify | 經組態補齊新增 `paths.docs` 預設值 |
| `yscb/source/agents-workflow/contributes/{core,ast,knowledge-db,agents-workflow}.json` | Modify | 統一 `aw.*`、收斂 `/plans`、移交 `docs` 與 `standards-docs` |
| `yscb/source/agents-workflow/sdk.py` | Modify | 移除 `AwPathsConfig.docs` 並正名 `aw.standard`/`aw.template` |
| `yscb/source/agents-workflow/agents_workflow/{backlog,builtins_macros,builtins_plan_hooks,compiler,markdown_verifier,packaging_cli,plan_engine,plan_groups,releaser}.py` | Modify | 全面正名 `aw.*`、移除 `releaser.py` `"docs"` 鍵 |
| `yscb/source/agents-workflow/assets/skills/standards-docs/SKILL.md` | Delete | 移交 `knowledge-db` 並去領域化 |
| `yscb/source/agents-workflow/assets/skills/standards-docs/references/author_guide_and_checklist.md` | Delete | 移交 `knowledge-db` 並去領域化 |
| `yscb/source/agents-workflow/README.md` | Modify | 更新 `aw.*` 協議、17 顆基座技能與 `paths` 契約 |
| `yscb/source/agents-workflow/assets/skills/{blind-subagent,context-init,continue,discuss,how-to-config-yscb,pause,plan,queue,roadmap,skill-audit,skill-creator,todo,workflow-research}/SKILL.md` | Modify | 全量正名 `aw.*` 與 `context-init` `module="knowledge-db"` 保護 |
| `yscb/source/agents-workflow/assets/skills/how-to-config-yscb/references/config-draft-templates.md` | Modify | 移除 `aw.paths.docs` 改由 `knowledge-db` 承接 |
| `yscb/source/agents-workflow/assets/skills/how-to-yscb/references/workflow-recipes.md` | Modify | 以 `@{if.begin}(module="knowledge-db")` 保護 `kdb.docs://` |
| `yscb/source/agents-workflow/assets/skills/plan/references/{batch_plan,batch_review,discuss,handoff,research,revision,workflow-catalog}.md` | Modify | 全量正名 `aw.*` |
| `yscb/source/agents-workflow/assets/skills/skill-audit/references/{audit-rubric,refactoring-patterns}.md` | Modify | 全量正名 `aw.standard://` |
| `yscb/source/agents-workflow/assets/skills/skill-creator/references/extension-guide.md` | Modify | 更新 15 個基座插槽與 `aw.*` 範例 |
| `yscb/source/agents-workflow/assets/standards/YscbSkillDesignToolStandards.md` | Modify | 範例正名 `aw.standard://` |
| `yscb/source/agents-workflow/assets/templates/roadmap.tmpl.md` | Modify | 正名 `aw.roadmap://` |
| `yscb/source/agents-workflow/tests/{test_base_assets_e2e,test_compiler_and_releaser,test_plan_engine_and_backlog}.py` | Modify | 驗證 `aw.*` 與無 `kdb` 17 顆基座技能 0 warnings 編譯 |
| `yscb/source/knowledge-db/contributes/core.json` | New | 註冊 `kdb.docs://` 與 `knowledge-db/docs` 空間 |
| `yscb/source/knowledge-db/contributes/ast.json` | New | 向 `ast` 註冊 `["/docs"]` 索引空間 |
| `yscb/source/knowledge-db/contributes/{knowledge-db,agents-workflow}.json` | Modify | `spaces: ["/docs"]`、`doc_types: []`；接管 `standards-docs` 與插槽 |
| `yscb/source/knowledge-db/assets/skills/standards-docs/SKILL.md` | New | 去領域化知識庫治理標準技能 |
| `yscb/source/knowledge-db/assets/skills/standards-docs/references/author_guide_and_checklist.md` | New | 去領域化作者指南與 5 項自檢清單 |
| `yscb/source/knowledge-db/assets/config_guide.md` | Modify | 更新 `paths.docs`、`doc_types: []` 與 `checkers` 說明 |
| `yscb/source/knowledge-db/assets/skills/manual-kdb/references/doc-governance-guide.md` | Modify | 更新開放標籤、`checkers`、`aw.plans://` 與模組條件保護 |
| `yscb/source/knowledge-db/README.md` | Modify | 更新 `kdb.docs://`、開放標籤與 `checkers` 公開契約 |
| `yscb/source/knowledge-db/knowledge_db/config.py` | Modify | 新增 `KdbPathsConfig`、`DocCheckerSpec`、`checkers` 擴充點 |
| `yscb/source/knowledge-db/knowledge_db/governance/frontmatter.py` | Modify | 改為開放標籤分類（移除 `allowed_doc_types`） |
| `yscb/source/knowledge-db/knowledge_db/sync/coordinator.py` | Modify | `WM_CONFIG_HASH` 收斂為 spaces-only |
| `yscb/source/knowledge-db/sdk.py` | Modify | 新增 `CUSTOM_RULE`、`rule_id`、`DocCheckHookRequest`/`Result` |
| `yscb/source/knowledge-db/module_entry.py` | Modify | 實作 `_run_enabled_checkers_and_merge`、policy hash 與 `gate_sync_docs` WARN 透傳 |
| `yscb/source/knowledge-db/tests/test_governance_and_e2e.py` | Modify | 更新開放標籤／`/docs` 斷言並補齊 `checkers` 完整單元測試 |
| `yscb/source/agents-workflow-coding/manifest.json` | Modify | 新增必選相依 `knowledge-db >= 2.0.0.0` |
| `yscb/source/agents-workflow-coding/contributes/knowledge-db.json` | New | 註冊 7 類 `coding.*` `doc_types` 與 `coding.spec_companion` 檢測器 |
| `yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | Modify | 正名 `aw.standard://`/`aw.template://` 與更新 `STANDARDS_DOCS_DOMAIN_GUIDES` 注入 |
| `yscb/source/agents-workflow-coding/agents_workflow_coding/doc_checkers.py` | New | 實作 `run_check_coding_docs` 正式模組 `coding.spec` 伴生規則 |
| `yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | Modify | 正名 6 處 `aw.template` / `aw.template://` |
| `yscb/source/agents-workflow-coding/module_entry.py` | Modify | 註冊 `check_coding_docs`（`lock=None`, `SecurityTier.SAFE`） |
| `yscb/source/agents-workflow-coding/README.md` | Modify | 更新 `knowledge-db` 必選相依、7 類 `coding.*` 與 `check_coding_docs` |
| `yscb/source/agents-workflow-coding/assets/references/standards-docs/coding-docs.md` | Modify | 改寫為 7 類典範 `coding.*` 分類表、`coding.spec` 伴生守門與雙層對齊規範 |
| `yscb/source/agents-workflow-coding/assets/references/auto/code_auto_fastpath.md` | Modify | 正名 `aw.*` |
| `yscb/source/agents-workflow-coding/assets/references/plan/{code_iterate_dev,code_p01_requirements,code_p02_architecture,code_p03_api_spec,code_p04_plan,code_p05_task,code_p06_test,code_p07_walkthrough,code_perf_preflight,code_perf_review,code_perf_run,exploration-and-delegation}.md` | Modify | 正名 `aw.*` 與 `kdb.docs://` |
| `yscb/source/agents-workflow-coding/assets/skills/code-audit/{SKILL.md,references/diagnostic-matrix.md,references/exploration-and-delegation.md,references/refactoring-playbook.md}` | Modify | 正名 `aw.*` |
| `yscb/source/agents-workflow-coding/assets/skills/{workflow-code-full,workflow-code-iterate,workflow-code-perf-loop}/SKILL.md` | Modify | 正名 `aw.*` |
| `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` | Modify | 更新 3 處 `kdb.sync-docs` E2E、新增 `check_coding_docs` 全邊界單元測試與 `testing="off"` 守門 |
| `yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md` | Modify | 以 `@{if.begin}(has_skill="standards-docs")` 條件保護 `standards-docs` |
| `yscb/source/ast/assets/config_guide.md` | Modify | 更新 `/docs`（`knowledge-db`）與 `/plans`（`agents-workflow`）歸屬說明 |
| `docs/README.md`、`docs/_project/{OVERVIEW,ARCHITECTURE}.md` | Modify | 遷移 `coding.overview`/`coding.architecture`，更新 `aw.*`/`kdb.docs://` 與 6 模組依賴拓撲 |
| `docs/agents-workflow/{README,compiler,plan_engine,coding_pack,DESIGN_NOTES}.md` | Modify | 遷移 `coding.{overview,design,adr}`，更新 `aw.*`、15 基座插槽、17 技能與 7 類 `coding.*` |
| `docs/knowledge-db/{README,governance,DESIGN_NOTES}.md` | Modify | 遷移 `coding.{overview,design,adr}`，更新 `kdb.docs://`、開放標籤與 `checkers` 機制 |
| `docs/core/{README,execution,filesystem,foundation,metadata,packaging,surface,DESIGN_NOTES}.md` | Modify | 遷移 `coding.{overview,design,adr}` 並更新 `filesystem.md` 範例為 `aw.plans://` |
| `docs/ast/{README,engine,DESIGN_NOTES}.md`、`docs/dev/{README,toolchain,DESIGN_NOTES}.md` | Modify | 遷移 `coding.{overview,design,adr}` 與 `last_updated` |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | 全倉 25 篇 `docs/**/*.md`（含 `_project/{OVERVIEW,ARCHITECTURE}`、`agents-workflow/*`、`knowledge-db/*`） | 已更新 | 實讀全部 9 篇受波及候選並對齊 `aw.*`/`kdb.docs://`、開放標籤、`checkers`、必選 `kdb` 與 7 類 `coding.*`（`kdb docs check` 0 errors） |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/knowledge-db/DESIGN_NOTES.md`、`docs/agents-workflow/DESIGN_NOTES.md` | 已更新 | 更新 `DN-04`（`kdb.docs://` 歸屬與 `last_docs_check_sig` 策略指紋）與 `aw.archived://` 引用 |
| **微觀 (Docstrings)** | `knowledge-db/{sdk,module_entry,config,frontmatter,coordinator}.py`、`agents-workflow-coding/doc_checkers.py`、`agents-workflow/{sdk,plan_engine,backlog}.py` | 已更新 | 全數公開 DTO、擴充點與檢測器皆具精準 Docstring，零工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(docs-governance): unify aw.*/kdb.docs:// schemes, move standards-docs to kdb, and add open-tag checkers with coding.* companion spec rule
```
