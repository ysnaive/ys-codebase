# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-31  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件受開發者顯式授權啟動 `code.iterate` 高頻短循環源碼開發流程（接續 [sub_07_perf-loop/deferred_audit.md](../sub_07_perf-loop/deferred_audit.md)）：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行（`<= 100 LOC`）修訂上限，並授權擴展 `core` Public SDK 批次空間介面與調整 `doctor` 探針並行生命週期。
- **強制底線**：全程維持「零臆測」、「零敷衍修補」、第一方架構邊界隔離（六域 DAG、SDK 互補不交集、無 `threading.Lock` 於業務模組）與實機回歸＋基準測試紀律；高頻迭代結束後直通 `code.p06`（全量 `REV-XX` 追溯測試）、`kdb.sync-docs`（雙層文檔同步）及 `code.p07` 結案。
- **授權範圍與目標**：
  - **`REV-01`（`DA-01`）**：於 `core` 新增對稱批次空間 RPC（`core.space.{status,files,diff,scan}_batch`）與 `SpaceClient.{status_many,list_files_many,diff_many,scan_many}`（含 `step_context.py` typed fast path 與權限/過濾 100% 對齊），並於 `ast` 與 `knowledge-db` 落地採用以消除多空間序列 IPC 往返。
  - **`REV-02`（`DA-02`）**：於 `core` `doctor` Phase 2 實作 TLS 上下文安全傳遞之有界並行探針執行（`ThreadPoolExecutor`，優先派發 Tier-1 子行程探針並與 Tier-0 模組載入／體檢重疊，同時保持 100% 確定性輸出排序、嚴格隔離、零孤兒執行緒與完整 `--profile` 歸屬）。
  - **排除邊界**：僅限本機隔離分支 `refactor/full-repo-audit-20261230` 與 Track A `@build` 驗證；不執行 `dev bump`、`git push` 或合併分支。

---

## 1. 迭代紀錄清單 (Short-Cycle Iterations)

### [REV-01] `DA-01`：Core 批次空間 RPC（`status`/`files`/`diff`/`scan_batch`）＋ `SpaceClient.*_many` 與 `ast`／`knowledge-db` 全面採用（Commit `6a054cb3`）
- **異動檔案**：
  - `yscb/source/core/core/surface/bootstrap/system_contracts.py`、`yscb/source/core/core/surface/bootstrap/__init__.py`、`yscb/source/core/core/surface/bootstrap/system_groups.py`、`yscb/source/core/core/surface/bootstrap/system_module.py`
  - `yscb/source/core/core/execution/daemon/contracts.py`、`yscb/source/core/core/execution/runtime/contracts.py`、`yscb/source/core/core/execution/runtime/step_context.py`、`yscb/source/core/tests/test_surface_bootstrap.py`
  - `yscb/source/ast/ast_engine/grep_service.py`、`yscb/source/ast/ast_engine/sync_engine.py`、`yscb/source/ast/ast_engine/snapshot_ready.py`、`yscb/source/ast/tests/test_l1_store_and_sync.py`、`yscb/source/ast/tests/test_l1_queries_and_cli.py`
  - `yscb/source/knowledge-db/knowledge_db/sync/coordinator.py`、`yscb/source/knowledge-db/knowledge_db/governance/hooks.py`、`yscb/source/knowledge-db/module_entry.py`、`yscb/source/knowledge-db/tests/test_store_and_sync.py`、`yscb/source/knowledge-db/tests/test_governance_unit.py`
- **變更摘要**：
  - 於 `core` 新增 4 支對稱批次空間系統任務（`core.space.{status,files,diff,scan}_batch`）與 `SpaceClient.{status_many,list_files_many,diff_many,scan_many}`（空清單零 RPC 短路、1:1 保序、100% 沿用跨倉／保留空間／可見性防禦與單點 `SPACE_MUTATION_LOCK` 彙總發事件），並於 `step_context.py` 與 `execute_encoded_with_presentation` 打通 `core.space.files_batch` 零 JSON 編解碼 typed fast path。
  - 於 `ast`（`grep_service`、`sync_engine`、`snapshot_ready`）與 `knowledge-db`（`coordinator`、`hooks`、`module_entry`）全面採用多空間批次 RPC（含部分空間 `SPACE_NOT_FOUND`/`ACCESS_DENIED` 透明逐項降級），同步將 `knowledge-db` `_collect_covered_space_files` 與 `coordinator` 改採 `include_hashes=False` ＋ `resolve_uris` 批次解析消除 237× 逐檔 URI 往返。
  - 於 `core/tests/test_surface_bootstrap.py` 補齊 4 支批次 RPC、typed fast path 零 `encode_typed`、跨倉與保留空間 `ACCESS_DENIED` 及型別邊界斷言。
- **實機驗證結果**：
  - `python yscb.py dev check --all --strict`：**10/10 PASS**（0 fails / 0 warns）。
  - `python yscb.py dev test core -j 2`：**143/143 PASS**；`dev test ast -j 2`：**65/65 PASS**；`dev test knowledge-db -j 2`：**25/25 PASS**（全 0 skipped）。
  - Track A `@build` 熱部署 `core@build`、`ast@build`、`knowledge-db@build` 後實測 `--profile`：`kdb docs check` `CallbackInvoke` 6× 序列 IPC → **1× `scan_batch` + 1× `diff_batch`**（`30.44 → 18.90 ms`）；`ast grep` 3× `files` → **1× `files_batch`**；`B4 kdb_docs_check` `217.00 → 199.25 ms`（**-17.75 ms**），`B3a ast_grep_warm` `236.47 → 206.12 ms`（**-30.35 ms**）。

### [REV-02] `DA-02`：`doctor` Phase 2 受控 TLS 承繼並行派發（Tier-1 子行程與單軌 Tier-0 批次重疊，Commit `265aa2f1`）
- **異動檔案**：
  - `yscb/source/core/core/execution/runtime/context_vars.py`、`yscb/source/core/core/execution/runtime/step_host.py`、`yscb/source/core/core/execution/runtime/__init__.py`
  - `yscb/source/core/core/surface/bootstrap/system_pkg_ops.py`
  - `yscb/source/core/tests/test_surface_bootstrap.py`
- **變更摘要**：
  - 於 `core.execution.runtime.context_vars` 新增不可變 `RuntimeTlsSnapshot`、`capture_runtime_tls_snapshot()` 與 `inherited_runtime_tls_scope()`，於 `step_host.py`（合規於既定執行緒治理白名單）實作有界同步回收之 `run_parallel_with_inherited_tls()`（`ThreadPoolExecutor` 退出即 join 零孤兒執行緒；開啟 `--profile` 時為各平行軌道配置獨立 `ProfilerSession` 並安全合併至父樹，關閉時零配置開銷）。
  - 實證剖析發現將 4 條 Tier-0 Python 模組載入同時並行會引發 GIL 與 `importlib` 鎖爭用（使 `LoadModule` 反而膨脹至 2×），因此於 `PackageTaskGroup.doctor()` 精準將外部 **Tier-1 子行程探針（無 GIL 競爭）** 與 **單一順序 Tier-0 批次** 平行重疊執行，最後於主執行緒依確定性排序 `(donor_id, check_key)` 彙整輸出（JSON 結構、嚴重度與 `recommended_fixes` 順序 100% 確定且零跨執行緒共用寫入）。
  - 於 `core/tests/test_surface_bootstrap.py` 新增 `test_doctor_parallel_probes_deterministic_order_and_tls_propagation`，以 `threading.Barrier(2)` 實證並行重疊、TLS 承繼、`ProfilerSession` `DoctorProbes` 子樹合併與確定性排序輸出。
- **實機驗證結果**：
  - `python yscb.py dev check --all --strict`：**10/10 PASS**（0 fails / 0 warns，零新增 `rule_overrides`）。
  - `python yscb.py dev test core -j 2`：**144/144 PASS**（0 failed / 0 errors / 0 skipped）。
  - Track A 熱部署 `core@build` 後實測 `python yscb.py kdb docs check --strict`（48/48 PASS，0 errors）與 `python yscb.py doctor --cold`（`[OK]`，7/7 Module Health Checks OK）。
  - `perf_bench.py --warmup 1 --runs 5` 實測：**`B7 doctor_cold`** `1358.30 → 1053.61 ms`（**-304.69 ms / -22.4%**；累計 vs Step 0 `1557.57 ms` 達 **-503.96 ms / -32.4%**），**`B4 kdb_docs_check`** `199.25 ms`、**`B3a ast_grep_warm`** `206.12 ms`、**`B6 dev_check_all`** `294.33 ms`，全項零退化。

### [REV-03] 拆分 `agents-workflow` 與 `core` 兩支超重測試檔以改善 Windows 300s Worker 執行餘裕（Commit `fa93616a`）
- **異動檔案**：
  - `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py`、`yscb/source/agents-workflow/tests/test_compiler_cache_and_frontmatter.py`（新增）
  - `yscb/source/core/tests/test_surface_cli_e2e_core_b.py`、`yscb/source/core/tests/test_surface_cli_e2e_core_c.py`（新增）
- **變更摘要**：
  - Windows 全軌道實測顯示 7/9 模組 100% 零失敗，唯獨 `test_compiler_and_releaser.py`（300.1s）與 `test_surface_cli_e2e_core_b.py`（300.0s）觸碰單 Worker 300s 硬上限。
  - 無損拆出 `TestCompilerStrictFrontmatter`（9 支工作區編譯／快取／短路線測試）至 `test_compiler_cache_and_frontmatter.py`，以及將 `TestSurfaceCliE2ECoreB` 後 3 支重型 E2E 測試（`test_surface_convergence_regressions`、`test_gated_allow_rules_and_canonical_cli`、`test_core_doctor_real_e2e`）無損拆至 `test_surface_cli_e2e_core_c.py`（`TestSurfaceCliE2ECoreC`）；全部斷言與測試數 100% 等價保留。
- **實機驗證結果**：
  - `python yscb.py dev check --all --strict`：**10/10 PASS**（0 fails / 0 warns）。
  - `python yscb.py dev test agents-workflow --all-scopes -j 2`：**81/81 PASS**（0 failed / 0 errors / 0 skipped，115.5s）。
  - `python yscb.py dev test core --e2e -k "test_surface_cli_e2e_core_b or test_surface_cli_e2e_core_c" --no-build -j 2`：**6/6 PASS**（32.6s）。

### [REV-04] 為 Windows NTFS 多次發布／全模組反射重型測試補齊 `@test_timeout(90_000)` 分層預算（Commit `6f2d3e44`）
- **異動檔案**：
  - `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py`、`yscb/source/agents-workflow/tests/test_compiler_cache_and_frontmatter.py`
  - `yscb/source/core/tests/test_core_architecture.py`、`yscb/source/core/tests/test_space.py`
- **變更摘要**：
  - Windows `-j 2` 補測確認 `agents-workflow` 6/6 檔零 300s Worker 超時且 79/81 通過，唯 2 支多次呼叫完整 `aw release`（寫出 109 檔受 NTFS/Defender 掃描）之測試於 Logical 預設 30s 單測上限報超時（46.9s / 38.7s）；同步補齊前述 Windows log 命中同原因之 `core` 2 支重型測試（全 182 模組反射 `test_core_runtime_type_hints_and_self_attrs` 與 `test_scheme_isolation_subtree_move_and_gitignore_markers`）與 3 支同級多次發布 `aw` 測試之 `@test_timeout(90_000)`，零修改任何斷言。
- **實機驗證結果**：
  - `python yscb.py dev check --all --strict`：**10/10 PASS**（0 fails / 0 warns）。
  - `python yscb.py dev test agents-workflow -k "test_auto_locale_templates_fallback or test_target_mutate_invalidates_warm_vfs_gen" --no-build -j 2`：**2/2 PASS**（13.5s）。
  - `python yscb.py dev test core -k "test_core_runtime_type_hints_and_self_attrs or test_scheme_isolation_subtree_move_and_gitignore_markers" --no-build -j 2`：**2/2 PASS**（6.6s）。

### [REV-05] 續拆 `test_compiler_and_releaser.py` 為 `test_compiler_and_releaser.py`＋`test_releaser_and_locale.py` 消除 Windows `--cold` 300s 超時（Commit `22f604c1`）
- **異動檔案**：
  - `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py`、`yscb/source/agents-workflow/tests/test_releaser_and_locale.py`（新增）
- **變更摘要**：
  - Windows `--cold -j 2` 補測確認 `test_compiler_cache_and_frontmatter.py` 等 5/6 檔全過（55/55 PASS，零 30s 超時），僅剩 `test_compiler_and_releaser.py`（仍含 26 測試／13 支重型工作區測試）撞 300s Worker 上限；將其後半 6 支發布／語系／編號／投射測試無損拆至 `test_releaser_and_locale.py`（`TestReleaserAndLocaleIntegration`），兩檔各半平衡執行。
- **實機驗證結果**：
  - `python yscb.py dev check agents-workflow --strict --cold`：**PASS**（38 files, 0 fails / 0 warns）。
  - `python yscb.py dev test agents-workflow --all-scopes -k "test_compiler_and_releaser or test_releaser_and_locale" --no-build -j 2 --cold`：**26/26 PASS**（25.3s，0 skipped）。
  - **Windows 端全倉全軌道實機複驗（`--all-scopes --no-build -j 2 --cold`）**：`agents-workflow` **81/81 PASS**（0 failed / 0 errors / 0 skipped，7/7 檔）、`core` **200/200 PASS**（0 failed / 0 errors / 4 預期 `SYMLINK` skip，28/28 檔）；併計其餘 7 模組全倉 Windows 合計 **571 PASS / 0 FAILED / 0 ERRORS**。
  - Linux 端 SQLite 複驗：`ast/index.db` 與 `core/space/state.db` `PRAGMA quick_check` 皆 `ok`；`kdb docs check --strict` **48/48 PASS**（0 errors / 0 warns）。

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

> **停靠守門**：高頻迭代進行中請保持下方核取方框為未勾選 `- [ ]`，可持續於 `§1` 遞增追加 `### [REV-XX]` 紀錄；待開發者明確確認高頻迭代結束後再勾選 `- [x]`，並執行 `python yscb.py aw plan check` 推進至 `code.p06` 進行全量 `REV-XX` 追溯驗收。

- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收
