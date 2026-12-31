# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-31  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：透過特別授權高頻迭代（`code.iterate`，`REV-01`–`REV-05`）完整落地 `sub_07` 全部 2 筆 Exit B 架構候選，並依 Windows 全軌道實測消除重型測試超時邊界：
  1. **`DA-01`（`REV-01`, `6a054cb3`）**：於 `core` 新增 4 支對稱批次空間系統任務（`core.space.{status,files,diff,scan}_batch`）與 `SpaceClient.{status_many,list_files_many,diff_many,scan_many}`（含 `core.space.files_batch` 零 JSON 編解碼 typed fast path），並於 `ast` 與 `knowledge-db` 全面採用（同步消除 `knowledge-db` 237× 逐檔 `resolve_uri` 與多餘雜湊計算）。
  2. **`DA-02`（`REV-02`, `265aa2f1`）**：於 `core.execution.runtime` 新增 `RuntimeTlsSnapshot`／`capture_runtime_tls_snapshot`／`inherited_runtime_tls_scope` 與有界同步回收之 `run_parallel_with_inherited_tls()`，於 `PackageTaskGroup.doctor()` Phase 2 將外部 Tier-1 子行程探針與單軌順序 Tier-0 探針批次並行重疊並保持確定性排序輸出。
  3. **Windows 跨平台測試健壯度（`REV-03`–`REV-05`, `fa93616a` / `6f2d3e44` / `22f604c1`）**：無損拆分 `agents-workflow` 與 `core` 兩支 300s 邊緣重型測試檔並補齊 NTFS 多次發布／全模組反射之 `@test_timeout(90_000)` 分層預算。
- **關鍵設計取捨**：
  - `doctor` Phase 2 實測確認同時並行 4 條 Tier-0 Python 模組載入會造成 GIL 與 `importlib` 鎖爭用（使 `LoadModule` 反而膨脹 2×），故改採「Tier-1 子行程（無 GIL 競爭）與單軌順序 Tier-0 批次並行重疊」，將 `B7 doctor_cold` 實測壓降至 **`1053.61 ms`**（再降 `-304.7 ms / -22.4%`，累計 vs Step 0 `-32.4%`）。
  - 所有多空間批次呼叫（`ast`、`knowledge-db`）保留對部分空間 `SPACE_NOT_FOUND`／`ACCESS_DENIED` 之透明逐項降級，維持 100% 既有故障隔離語意。
- **驗證成果摘要**：Linux `dev check --all --strict` 10/10 PASS、`core` 144/144、`ast` 65/65、`knowledge-db` 25/25、`agents-workflow --all-scopes` 81/81、`kdb docs check --strict` 48/48、`doctor --cold` `[OK]`（7/7 探針全綠）；Windows 全倉 9 模組 `--all-scopes` 實機複驗 **571 PASS / 0 FAILED / 0 ERRORS**（`agents-workflow` 81/81、`core` 200/200 含 4 預期 `SYMLINK` skip）。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/surface/bootstrap/system_contracts.py` | Modify | 新增 `SpaceStatusBatchInput`、`SpaceFilesBatchInput`、`SpaceDiffBatchInput`、`SpaceScanBatchInput` |
| `yscb/source/core/core/surface/bootstrap/__init__.py` | Modify | 匯出 4 支批次空間輸入 DTO（保持 `TYPE_CHECKING` / `_LAZY_EXPORTS` / `__all__` 一致） |
| `yscb/source/core/core/surface/bootstrap/system_groups.py` | Modify | 新增 `run_space_scan_batch_list()` 單鎖批次掃描與彙總 `SPACE_UPDATED_EVENT` 發射 |
| `yscb/source/core/core/surface/bootstrap/system_module.py` | Modify | 註冊 `core.space.{status,files,diff,scan}_batch` 4 支系統任務並對齊跨倉／保留空間／可見性守衛 |
| `yscb/source/core/core/execution/daemon/contracts.py` | Modify | 將 4 支 `core.space.*_batch` 納入 Daemon 任務白名單 |
| `yscb/source/core/core/execution/runtime/contracts.py` | Modify | `SpaceClient` 新增 `status_many`/`list_files_many`/`diff_many`/`scan_many`；`execute_encoded_with_presentation` 打通 `files_batch` typed fast path |
| `yscb/source/core/core/execution/runtime/step_context.py` | Modify | 擴展 `use_typed_fast_path` 涵蓋 `core.space.files_batch` |
| `yscb/source/core/core/execution/runtime/context_vars.py` | Modify | 新增 `RuntimeTlsSnapshot`、`capture_runtime_tls_snapshot()` 與 `inherited_runtime_tls_scope()` |
| `yscb/source/core/core/execution/runtime/step_host.py` | Modify | 新增有界同步回收＋獨立子 `ProfilerSession` 合併之 `run_parallel_with_inherited_tls()` |
| `yscb/source/core/core/execution/runtime/__init__.py` | Modify | 匯出 `run_parallel_with_inherited_tls` |
| `yscb/source/core/core/surface/bootstrap/system_pkg_ops.py` | Modify | `PackageTaskGroup.doctor()` Phase 2 改採 Tier-1 子行程與單軌 Tier-0 批次並行重疊並保確定性輸出排序 |
| `yscb/source/core/README.md` | Modify | 同步 `SpaceClient` 批次方法清單 |
| `yscb/source/ast/ast_engine/grep_service.py` | Modify | `_collect_grep_targets` 改採 `list_files_many(..., include_hashes=False)` 並附部分錯誤降級 |
| `yscb/source/ast/ast_engine/sync_engine.py` | Modify | `_read_space_dirty_counts`、`_scan_target_spaces`、`_collect_space_deltas` 全面採用 `status_many`/`scan_many`/`diff_many`/`list_files_many` |
| `yscb/source/ast/ast_engine/snapshot_ready.py` | Modify | 冷空間掃描與組態漂移狀態探查改採 `scan_many`/`status_many` |
| `yscb/source/knowledge-db/knowledge_db/sync/coordinator.py` | Modify | `sync_docs_workspace` 採用 `scan_many`/`status_many`/`list_files_many(include_hashes=False)` 與 `resolve_uris` 批次解析 |
| `yscb/source/knowledge-db/knowledge_db/governance/hooks.py` | Modify | `build_stored_non_plan_docs_sig` 與 `scan_non_plan_space_sig` 改採 `status_many`/`scan_many` |
| `yscb/source/knowledge-db/module_entry.py` | Modify | `status` 預取改採 `status_many`；`_collect_covered_space_files` 改採 `list_files_many(..., include_hashes=False)` |
| `yscb/source/core/tests/test_surface_bootstrap.py` | Modify | 補齊 4 支批次空間 RPC／typed fast path／安全防線斷言與 `test_doctor_parallel_probes_deterministic_order_and_tls_propagation` |
| `yscb/source/core/tests/test_surface_cli_e2e_core_b.py` | Modify | 保留前 3 支核心 CLI E2E 測試 |
| `yscb/source/core/tests/test_surface_cli_e2e_core_c.py` | New | 無損拆出後 3 支 E2E 測試改善 Windows 300s Worker 餘裕 |
| `yscb/source/core/tests/test_core_architecture.py` | Modify | `test_core_runtime_type_hints_and_self_attrs` 補齊 `@test_timeout(90_000)` |
| `yscb/source/core/tests/test_space.py` | Modify | `test_scheme_isolation_subtree_move_and_gitignore_markers` 補齊 `@test_timeout(90_000)` |
| `yscb/source/ast/tests/test_l1_store_and_sync.py` | Modify | 多空間測試假物件補齊 `scan_many`/`diff_many`/`list_files_many` |
| `yscb/source/ast/tests/test_l1_queries_and_cli.py` | Modify | Grep 測試假物件補齊 `list_files_many` |
| `yscb/source/knowledge-db/tests/test_store_and_sync.py` | Modify | 同步測試假物件對齊 `include_hashes` 與 `scan_many`/`status_many`/`list_files_many` |
| `yscb/source/knowledge-db/tests/test_governance_unit.py` | Modify | `_StatusSpaces` 補齊 `status_many` 驗證部分拒絕降級 |
| `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py` | Modify | 保留邏輯與前半編譯器測試並補齊重型測試 `@test_timeout(90_000)` |
| `yscb/source/agents-workflow/tests/test_compiler_cache_and_frontmatter.py` | New | 無損拆出 `TestCompilerStrictFrontmatter`（9 測試）並補齊 `@test_timeout(90_000)` |
| `yscb/source/agents-workflow/tests/test_releaser_and_locale.py` | New | 無損拆出 `TestReleaserAndLocaleIntegration`（6 測試）平衡 Windows 執行餘裕 |
| `docs/core/execution.md` | Modify | 同步 `SpaceClient` 批次方法、`files_batch` 直通路徑與 `run_parallel_with_inherited_tls` |
| `docs/core/surface.md` | Modify | 同步 `core.space.*_batch` 與 `PackageTaskGroup.doctor` Phase 2 受控並行排程 |
| `docs/ast/engine.md` | Modify | 同步 `ast` 採用 `SpaceClient.{status_many,list_files_many,diff_many,scan_many}` |
| `docs/knowledge-db/governance.md` | Modify | 同步 `knowledge-db` 採用批次空間 RPC 與 `resolve_uris` |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/core/execution.md`、`docs/core/surface.md`、`docs/ast/engine.md`、`docs/knowledge-db/governance.md`、`yscb/source/core/README.md` | 已更新 | 已實讀受影響文檔並同步公開契約、批次路徑與並行排程；`kdb docs check --strict` 48/48 0 errors |
| **中觀 (`DESIGN_NOTES.md`)** | 免更 | 免更 | 屬常規契約擴充與排程策略，未新增反直覺例外規範 |
| **微觀 (Docstrings)** | 上列 `core`、`ast`、`knowledge-db` 異動源碼檔 | 已更新 | 全部新增／調整公開 API 皆附完整 Docstring，零工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX`/`REV-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：Linux 與 Windows 全量自動化測試通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
docs(core,ast,kdb): align execution, surface, engine, governance docs and close sub_08 exit-b perf iteration
```
