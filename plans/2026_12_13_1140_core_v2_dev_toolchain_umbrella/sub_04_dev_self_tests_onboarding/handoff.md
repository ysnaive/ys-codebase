# 當前進度與暫停交接現場 (Handoff Context)

> 暫停時間：2026-12-13 16:50  
> 所屬計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella/sub_04_dev_self_tests_onboarding`  
> 當前所在階段：Phase 05 -> Phase 06 批次 B 前斷點（狀態: In Progress；源碼與測試實作及全量實機驗證 100% 通過，但 `dev test` 耗時過長須列為接手後第一優先排查項，收斂後再執行 Batch B `P06_test_plan.md`、`plan verify` 與 Pre-UX 盲審）  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 現場已完成事項
- [x] **TASK-01**：建立 `core_v2/source/dev/sdk.py`（`yscb.dev.sdk` 純契約公開門面：所有公開 DTO、組態與 4 支 `DEV_*_REF`，附顯式 `__all__`）；改寫 `core_v2/source/dev/module_entry.py` 與 `core_v2/source/dev/dev/models.py`（含顯式 `__all__`）統一走 `from yscb.dev.sdk import ...`；於 `core_v2/source/dev/dev/testing/worker.py` 尾部掛載只讀 `_SandboxSdkMetaFinder` 並於沙盒含 `core` 時載入 `core.surface.bootstrap` 支援 `YscbClient.local` 冷調用內建 `core.*` 任務。
- [x] **TASK-02**：於 `core_v2/source/dev/dev/ast_rules.py` 雙分支放行 `yscb.<self>.sdk` 並新增 `audit_test_base_classes(tree)`；於 `core_v2/source/dev/dev/checker.py` 補齊 5 條預設統一 `FAIL` 規則（`SCATTERED_CONFIG_FILE`、`INVALID_CONFIGURABLE_FILE`、`LEFTOVER_TEMP_FILE`、`TEST_BASE_CLASS_VIOLATION`、`DOCS_PATH_POLLUTION`，`KNOWN_RULE_IDS` 合計 34 條）。
- [x] **TASK-03**：依子系統 1:1 歸戶建立 `core_v2/source/dev/tests/{__init__,test_scaffold,test_builder,test_checker,test_sdk,test_testing_kit,test_runner}.py`，完整移植舊測並補齊 `dev.testing`、`dev test 2.0`、`yscb.dev.sdk` 跨模組呼叫與 5 條新規則實測。
- [x] **TASK-04**：更新 `core_v2/tests/test_gate0.py`（移除兩筆除役匯入與 `all_suite_mods` `13 -> 11`），正式刪除 `core_v2/tests/test_dev_build_create.py` 與 `core_v2/tests/test_dev_check.py`；實機全綠驗證通過：
  - `dev check dev`：`PASS`（`files=25, contract=ok, fails=0, warns=0`）
  - `dev build dev`：`PASS`（`dev@2.0.0.0.build, Tier 0, 29 files, contracts=[tasks.index.json, config.schema.json]`）
  - `dev test dev`（DAILY）：`37/37 PASSED`（`failed=0, errors=0, skipped=0`, `328.75s`, 0 `ResourceWarning`）
  - `dev test dev --all-scopes`：`41/41 PASSED`（`failed=0, errors=0, skipped=0`, `356.66s`, 含 Auto-Contract 4 + Logical + E2E + CleanRoom E2E + Stress + Perf）
  - `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite gate0`：`PASS`（`107.78s, 0 ResourceWarning`）
- [x] **TASK-DOC**：已更新 `core_v2/sub_module_design/dev/dev.md` Stage 4 狀態註記（保留 `Draft` 標記以通過 `gate0`）。

---

## 2. 現場未完成 / 進行中待辦
- [ ] **[P0 優先排查] `dev test` 執行耗時異常過長根因量測與優化評估**：
  - 現象：`dev test dev` DAILY（37 cases）耗 `328.8s`、`--all-scopes`（41 cases）耗 `356.7s`；單檔 `test_testing_kit.py` 測試本體僅 `1.2s` 卻總耗 `41.9s`（框架底噪 ~40s），`test_scaffold.py` 本體 `8.5s` 總耗 `36.5s`（底噪 ~28s），`test_runner.py` 巢狀跑 `dev.test` 單檔佔 `193.2s`。
  - 動作：先以分段 `time.perf_counter()` 實測拆解 Stage 1 模板配給（`sandbox_provisioner.py:48-76` `copy_vfs_tree` 逐檔 `ScopedVfs.write_bytes` 原子複製 `.modules/core`）、Stage 2 Discovery、Stage 3 Worker 沙盒複製與子行程冷啟動、Stage 4 `ctx.vfs.delete` 清理各自真實耗時，精確定位瓶頸後再向開發者呈遞優化方案拍板（切勿憑推測盲改）。
- [ ] **Batch B（`auto/SKILL.md` §2 批次 B）**：待上述效能排查決議（當場優化或另立任務）收斂後，讀取 `.agents/.yscb/templates/P06_test_plan.md`，將 `P01-05_auto.md` 更新為 `Completed`、勾選 `§5.1` 全部 `[x]` 並於 `§5.2` 補記 `worker.py` `core.surface.bootstrap` 載入，一次寫出 `P06_test_plan.md`（`Passed`）。
- [ ] 執行單次 `plan verify`：`python yscb.py agents-workflow plan verify 2026_12_13_1140_core_v2_dev_toolchain_umbrella/sub_04_dev_self_tests_onboarding --log "..." --model "Unknown"`。
- [ ] 派發支柱三 **Pre-UX 唯讀冷眼盲審**（`research` Subagent，對照 `9ab67c19..HEAD` 核對完整變更），收斂至 `REVIEW_STATUS: PASSED` 後輸出 P06 Checkpoint 卡等待開發者驗收與 Phase 07 結案。

---

## 3. 踩坑與注意事項 (Gotchas & Blockers)
- [WARN] **`YscbClient.local` 冷調用內建 `core.*` 任務**：`core.surface.sdk.client` 要求先 `import core.surface.bootstrap` 方可冷執行內建 `core.*` 任務（`core.compile_contracts` 等）；已於 `dev/testing/worker.py` `_bootstrap_worker_sys_path` 在沙盒含 `core` 時自動 `importlib.import_module("core.surface.bootstrap")` 根治。
- [WARN] **`dev test` 效能瓶頸尚未 Profiler 實測確認**：目前僅由 log 差額反推主因可能為 `sandbox_provisioner.py:48-76` `copy_vfs_tree` 透過 `ScopedVfs` 逐檔 `.tmp -> os.replace` 複製 `.modules/core`（~100 檔）、`ctx.vfs.delete`、子行程冷啟動或 Windows Defender 掃描；接手後須先插分段計時取第一手數據，再決定優化策略（如減少不必要複製或優化沙盒配給路徑）。
- [WARN] **暫存驗證腳本位於 Artifact scratch**：`C:\Users\yishi\.gemini\antigravity\brain\9a606121-583e-4bb7-a5e8-b7862c78378d\scratch\run_dev_self_test.py` 可直接重跑全量自舉回歸（無污染倉庫）。
- [WARN] **WIP Commit 提醒**：本次暫停已以 `wip(dev): ...` 提交變更，接手進入 Pre-UX 盲審時應請盲審 Subagent 對照 `9ab67c19..HEAD`（或對照前一個正式 commit `9ab67c19`）審查完整 `sub_04` diff。

---

## 4. 上下文交接 (Compressed Task Context)
- **任務核心脈絡與定案清單**：
  - `sub_04_dev_self_tests_onboarding` 隸屬 `2026_12_13_1140_core_v2_dev_toolchain_umbrella`（branch `core_v2`，前序 `sub_01`=`be5d07c5`、`sub_02`=`707707d4`、`sub_03`=`9ab67c19`）。
  - 所有 5 條新增 `dev check` 規則預設皆為 `FAIL`（開發者已拍板）；1.x 主線 (`ys_codebase/source/**`、`docs/**`) 嚴格零更動。
- **關鍵檔案與行號座標**：
  - `core_v2/source/dev/sdk.py`（L1-391，`yscb.dev.sdk` 公開純契約 SSOT）
  - `core_v2/source/dev/dev/models.py`（L1-87，轉匯 `yscb.dev.sdk` + 內部 `CompileContracts*` + `__all__`）
  - `core_v2/source/dev/dev/testing/worker.py`（L26-188，`_SandboxSdkMetaFinder` + `_install_sandbox_sdk_finder` + `core.surface.bootstrap` 載入）
  - `core_v2/source/dev/dev/ast_rules.py`（L383-420 放行 `yscb.<self>.sdk`；L625-680 `audit_test_base_classes`）
  - `core_v2/source/dev/dev/checker.py`（L32-70 34 條 `KNOWN_RULE_IDS`；L453-515 結構/設定/docs 檢查輔助函式；L558-635 `check_single_module` 整合）
  - `core_v2/source/dev/dev/sandbox_provisioner.py`（L48-76 `copy_vfs_tree`、L92-105 `extract_zip_bytes_to_vfs`，效能排查首選觀測座標）
  - `core_v2/source/dev/dev/tester.py`（Stage 1~4 主編排流程，效能分段計時觀測座標）
  - `core_v2/source/dev/tests/{__init__,test_scaffold,test_builder,test_checker,test_sdk,test_testing_kit,test_runner}.py`（37 日常 / 41 全軌道全綠）

---

## 5. 下一次接手時的第 1 步 (Immediate Next Action)
- **第 1 步（優先）**：針對 `core_v2/source/dev/dev/tester.py`（Stage 1~4）與 `core_v2/source/dev/dev/sandbox_provisioner.py`（`copy_vfs_tree` / `clone_template_for_worker` / `cleanup_single_run_sandbox`）跑一次輕量分段計時（可用 scratch 腳本對 `test_testing_kit.py` 單檔量測 Stage 1 / Discovery / Clone / Worker Exec / Cleanup 各段毫秒數），定位 30~40s 框架底噪的真實來源並向開發者呈遞根因與優化選項；待拍板收斂後，再執行 Batch B（`P01-05_auto.md` -> `Completed`、`P06_test_plan.md`、`plan verify`、Pre-UX 盲審 `git diff 9ab67c19..HEAD`）。
