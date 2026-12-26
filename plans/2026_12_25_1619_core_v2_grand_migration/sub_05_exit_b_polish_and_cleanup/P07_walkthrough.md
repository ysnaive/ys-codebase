# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. **Core 五門面 PEP 562 惰性匯入**：將 `core/foundation`、`core/packaging/{installer,env}`、`core/execution/daemon`、`core/surface/bootstrap` 轉為 `_LAZY_EXPORTS` + `__getattr__` + `__dir__`，搭配 `factory.py`/CLI/runtime/locale 延遲命名空間取用，使 `--help` 冷啟動載入 `0` 個重型子模組（`01_launcher_help_cold` 降至 **219.09ms**，min 207.68ms）。
  2. **AST / KDB 精準下推與去重掃描**：於 `yscb.ast.sdk` 新增向後相容欄位 `QueryNodesInput.names`（SQL `s.name IN (...)` 下推含雙 >500 笛卡爾分塊）與 `SyncOutput.scanned_spaces`；KDB Phase-1 `_batch_query_file_type_map` 傳入已知型別名集，且 `sync_docs_workspace` 僅於 `sp.space_id in ast_scanned_spaces` 精確鍵相符時略過重掃。
  3. **三處封版死碼清理**：移除零引用 `core.surface.cli.detect_caller_mode`、`agents_workflow/_byte_patch.py`（含孤立單測與文檔條目）及 `dev/testing/worker.py::_case_matches_filter`。
  4. **`aw plan status` 子計畫樹狀呈現**：子計畫列以 `├─`/`└─` 省略父目錄前綴，`Active plan:` 與 `PlanStatusOutput.active_plan` 維持完整相對路徑。
  5. **`deployer.py` `virtiofs`/NTFS 目錄鎖根因修復**：新增 `_replace_dir_with_lock_retry` 鎖衝突退避重試與 Step 2（`staging -> target`）句柄鎖就地同步回退（`_inplace_atomic_sync_directory` + `_precompile_staged_bytecode`），同步清理死行程 `.staging_*` 並容錯 `finally:` 殘餘刪除，使 `/workspace` 實機 `install core@build --force` 穩定自置換。
- **關鍵設計取捨**：遵循 `test_core_architecture.py` 禁函式內匯入規則採頂層 `import core.<pkg> as _alias`；因 `SpaceScanner` 以獨立 `target_key` 維護世代，KDB 掃描去重嚴格採精確集合比對避免 union→owned 漏掃。
- **驗證成果摘要**：全倉 `dev check --all --strict --cold` **7/7 PASS**（253 檔，0 fails/0 warns）；`/workspace` `kdb docs check --strict --cold` **25/25 PASS**（gen=455，0 errors/0 warns）；五模組 `--all-scopes` 全軌道回歸 **363/363 PASS**（`core` 165、`dev` 79、`ast` 57、`agents-workflow` 47、`knowledge-db` 15）；`/workspace` 實機完成 2 次 `install core@build --force --cold` 自置換與 `virtiofs` 真唯讀 FD 雙鎖壓測；開發者已實機驗收 `P06_test_plan.md` §3 `UX-01` `[測試通過]` 並核准結案。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/__init__.py` | Modify | 轉為 PEP 562 `_LAZY_EXPORTS` + `__getattr__` + `__dir__` 惰性門面 |
| `yscb/source/core/core/packaging/env/__init__.py` | Modify | 轉為 PEP 562 惰性門面 |
| `yscb/source/core/core/packaging/installer/__init__.py` | Modify | 轉為 PEP 562 惰性門面 |
| `yscb/source/core/core/packaging/installer/deployer.py` | Modify | 新增 `_replace_dir_with_lock_retry`、Step 2 句柄鎖就地同步回退、死行程 `.staging_*` 清理與 `finally` 容錯 |
| `yscb/source/core/core/execution/daemon/__init__.py` | Modify | 轉為 PEP 562 惰性門面 |
| `yscb/source/core/core/execution/runtime/cli_contracts.py` | Modify | 改經 `core.foundation` 套件別名延遲取用 `profiler` |
| `yscb/source/core/core/execution/runtime/context_vars.py` | Modify | 改經 `core.foundation` 套件別名延遲取用重型子模組 |
| `yscb/source/core/core/execution/runtime/daemon_wire.py` | Modify | 改經 `core.foundation` 套件別名延遲取用 `profiler` |
| `yscb/source/core/core/metadata/config/locale_chain.py` | Modify | 改經 `core.foundation` 套件別名延遲取用 |
| `yscb/source/core/core/surface/bootstrap/__init__.py` | Modify | 轉為 PEP 562 惰性門面並以無預載閉包註冊 CLI/SDK 工廠 |
| `yscb/source/core/core/surface/bootstrap/contract_compiler.py` | Modify | 改用頂層套件別名延遲取用重型子模組 |
| `yscb/source/core/core/surface/bootstrap/factory.py` | Modify | 以頂層套件別名與惰性屬性延遲載入 `installer`/`env`/`daemon` |
| `yscb/source/core/core/surface/bootstrap/lazy_sessions.py` | Modify | 改用頂層套件別名延遲取用 `daemon` |
| `yscb/source/core/core/surface/bootstrap/provider_adapter.py` | Modify | 改用頂層套件別名延遲取用 `installer`/`env` |
| `yscb/source/core/core/surface/bootstrap/space_sync.py` | Modify | 改用頂層套件別名並保留 `query_daemon_control` 輕量匯入 |
| `yscb/source/core/core/surface/bootstrap/system_contracts.py` | Modify | 改用頂層套件別名延遲取用重型子模組 |
| `yscb/source/core/core/surface/bootstrap/system_groups.py` | Modify | 改用頂層套件別名延遲取用重型子模組 |
| `yscb/source/core/core/surface/bootstrap/system_pkg_ops.py` | Modify | 改用頂層套件別名並保留 `query_daemon_control` 輕量匯入 |
| `yscb/source/core/core/surface/cli/__init__.py` | Modify | 移除死碼 `detect_caller_mode` 匯出 |
| `yscb/source/core/core/surface/cli/caller_mode.py` | Modify | 刪除零引用 `detect_caller_mode` |
| `yscb/source/core/core/surface/cli/entrypoint.py` | Modify | 改經 `core.foundation` 套件別名延遲取用重型子模組 |
| `yscb/source/core/core/surface/cli/fast_session.py` | Modify | 改經 `core.foundation` 套件別名延遲取用重型子模組 |
| `yscb/source/core/tests/test_core_architecture.py` | Modify | 擴充 `_ALLOWED_PEP562_FACADE_INITS` 並補測 5 門面冷啟動惰性隔離與 `detect_caller_mode` 移除 |
| `yscb/source/core/tests/test_metadata_packaging.py` | Modify | 新增 `test_deployer_staging_rename_lock_retry_and_inplace_fallback` 驗證鎖衝突重試／就地回退／權限回滾 |
| `yscb/source/ast/sdk.py` | Modify | 新增選配 `QueryNodesInput.names` 與 `SyncOutput.scanned_spaces` |
| `yscb/source/ast/ast_engine/engine.py` | Modify | 實作 `QueryNodesInput.names` SQL `IN` 下推與笛卡爾分塊查詢 |
| `yscb/source/ast/ast_engine/sync_engine.py` | Modify | 記錄本次實際成功掃描之空間於 `SyncOutput.scanned_spaces` |
| `yscb/source/ast/tests/test_l1_store_and_linker.py` | Modify | 補測 `names` 下推、雙 >500 笛卡爾分塊與 `scanned_spaces` 正負向行為 |
| `yscb/source/knowledge-db/knowledge_db/governance/checker.py` | Modify | Phase-1 `_batch_query_file_type_map` 傳遞 `names` 下推至 `AST_QUERY_NODES_REF` |
| `yscb/source/knowledge-db/knowledge_db/sync/coordinator.py` | Modify | 僅於 `sp.space_id in ast_scanned_spaces` 精確相符時略過重複掃描 |
| `yscb/source/knowledge-db/tests/test_governance_and_e2e.py` | Modify | 補測 Phase-1 `names` 下推與 `scanned_spaces` 精確去重（含 union 不誤略過） |
| `yscb/source/agents-workflow/agents_workflow/_byte_patch.py` | Delete | 移除零引用死模組 |
| `yscb/source/agents-workflow/agents_workflow/plan_engine.py` | Modify | `run_plan_status` 子計畫列改採 `├─`/`└─` 省略父目錄前綴 |
| `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` | Modify | 移除 `_byte_patch.py` 孤立測試 |
| `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py` | Modify | 補測 `run_plan_status` 子計畫樹狀縮排與 `Active plan:` 完整路徑 |
| `yscb/source/dev/dev/testing/worker.py` | Modify | 移除零引用死包裝函式 `_case_matches_filter` |
| `yscb/source/dev/tests/test_testing_kit.py` | Modify | 改以 `match_filter_expr` 直接驗證測試過濾規則 |
| `docs/agents-workflow/compiler.md` | Modify | 移除 `_byte_patch.py` 條目與 `source_paths` 引用 |
| `docs/agents-workflow/plan_engine.md` | Modify | 更新 `aw plan status` 子計畫樹狀縮排規格與 `last_updated` |
| `docs/ast/engine.md` | Modify | 補充 `QueryNodesInput.names` SQL 下推與 `SyncOutput.scanned_spaces` 契約 |
| `docs/core/foundation.md` | Modify | 更新 `core.foundation.__init__` PEP 562 惰性門面不變量 |
| `docs/core/packaging.md` | Modify | 更新目錄原子替換退避重試與 `virtiofs`/NTFS 雙階段句柄鎖回退規格 |
| `docs/knowledge-db/governance.md` | Modify | 補充 Phase-1 `names` 下推與 `SyncOutput.scanned_spaces` 精確去重掃描 |
| `yscb.config.json` | Modify | 本機 5 模組 `@build` 熱部署 `installed_at` 時間戳同步 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/core/{foundation,packaging}.md`、`docs/ast/engine.md`、`docs/knowledge-db/governance.md`、`docs/agents-workflow/{compiler,plan_engine}.md` | 已更新 | 已實讀 6 篇受波及手冊並修正過時陳述（含 `foundation.md` 舊版禁 `__getattr__` 敘述），`kdb docs check --strict` 25/25 零錯誤 |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/{core,ast,knowledge-db,agents-workflow,dev}/DESIGN_NOTES.md` | 免更 | 本次改動均為標準效能／契約微調與常規退避回退，無新增反直覺防坑特例 |
| **微觀 (Docstrings)** | `deployer.py`、5 處 PEP 562 `__init__.py`、`ast/sdk.py`、`engine.py`、`sync_engine.py`、`plan_engine.py` | 已更新 | 公開 API Docstring 與 Why-Driven 註解已同步，零工單標籤殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
perf(v2): add PEP 562 lazy facades, AST/KDB pushdown dedup, virtiofs swap fallback, and Exit B cleanup
```
