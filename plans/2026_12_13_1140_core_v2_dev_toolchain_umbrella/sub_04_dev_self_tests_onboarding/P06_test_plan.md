# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Dev 2.0 公開 SDK Surface、檔案放置檢查補齊與自身測試自舉上行 (`sub_04_dev_self_tests_onboarding`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Passed  
> 模型：Gemini Helium (XHigh)  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元 / 整合 | `yscb.dev.sdk` 純契約公開面身分一致性、`__all__`、零私有/進階依賴與跨模組下游 `ctx.call(DEV_*_REF, ...)` 實機呼叫 | FR-01, EC-01 | `dev test dev` (`test_sdk.py`) |
| **FT-02** | 單元 / 整合 | `worker.py` `_SandboxSdkMetaFinder` 映射、缺模組乾淨拋 `ModuleNotFoundError` 與 `WorkspaceTestFixture.client()` 按需延遲載入 `core.surface.bootstrap` | FR-02, EC-02, NFR-01 | `dev test dev` (`test_sdk.py`, `test_testing_kit.py`) |
| **FT-03** | 單元 / 整合 | `dev check` 34 條規則（含新增 5 條預設 `FAIL` 放置/組態/暫存/基類/docs 規則與 `yscb.<self>.sdk` 放行、`.yscbignore` 及覆寫） | FR-03, EC-03, EC-04, EC-05 | `dev test dev` (`test_checker.py`) + `dev check dev` |
| **FT-04** | 自舉 / E2E | `dev create`、`dev build`、`dev test 2.0` 四階段引擎、Auto-Contract 4 項、軌道防火牆與 `CleanRoomTestFixture` E2E | FR-04, NFR-01, NFR-02 | `dev build dev` + `dev test dev` (DAILY & `--all-scopes`) |
| **RT-01** | 回歸 / 門禁 | 除役 `test_dev_{build_create,check}.py` 後 Core `gate0` 雙模（`-B` / `-O -B`）零引用錯誤且零 `ResourceWarning` | EC-06, NFR-01 | `verify_execution_live.py --suite gate0` |
| **RT-02** | 回歸 / 效能 | 方案 B Core VFS/atomic/primitives 路徑驗證收斂雙模回歸（`vfs_storage_space`、`metadata_packaging`、`foundation_fs`）與實測耗時前後對比 | NFR-01, NFR-02 | `verify_execution_live.py` (`-B` / `-O -B`) + `profile_sleep_and_stages.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `test_sdk.py` 5/5 通過（含 `consumer_mod` 實機跨模組呼叫與未宣告依賴 `rogue_mod` 攔截） | 2026-12-19 |
| **FT-02** | `Passed` | `test_worker_sdk_shim_rejects_missing_module_cleanly` 通過；`bootstrap` 延遲載入後 `Stage 2 discovery` 由 `4,799ms -> 1,705ms` | 2026-12-19 |
| **FT-03** | `Passed` | `test_checker.py` 6/6 通過；`dev check dev`：`[PASS] dev (files=25, contract=ok, fails=0, warns=0)` | 2026-12-19 |
| **FT-04** | `Passed` | `dev build dev` 29 files PASS；`test_builder.py` 5/5（含 `core_builtin` 與 fallback-probe `_schema.json` round-trip）、`test_scaffold.py` 8/8（含 `vfs_access` 預設授權、`custom_tool` 與 7 組 `CONFIG_INVALID`）；DAILY `39/39 PASSED`（`112.27s`，原 `328.75s`）、`--all-scopes` `43/43 PASSED`（`131.08s`，原 `356.66s`），0 failed/errors/skipped/ResourceWarning | 2026-12-19 |
| **RT-01** | `Passed` | `gate0 (-B)` `48.67s` PASS、`gate0 (-O -B)` `47.12s` PASS（原 `107.78s`，0 `ResourceWarning`） | 2026-12-19 |
| **RT-02** | `Passed` | `vfs_storage_space` 雙模 PASS（`8.64s` / `9.73s`，含 `iter_entries` reparse 過濾還原覆驗）、`metadata_packaging` 雙模 PASS（`45.66s` / `55.31s`），0 `ResourceWarning`；`foundation_fs` 排除既有無關 `LogRotator` 跨進程並發競態（見下註）後 `-B` / `-O -B` 其餘全部通過 | 2026-12-19 |

> **備註（既有非範疇問題，未靜默修改）**：`core_v2/tests/test_foundation_fs.py:1128/1134` `_verify_flight_log_router_and_concurrent_rotator` 於 Windows 出現 `JSONDecodeError` / worker exit race；經核對 `observability.py` 未匯入本次修改之 `is_valid_relative_segment`、`atomic.py` 或 `provider.py`，係 `skeleton_slimming/sub_04` 移除 `LogRotator` 跨進程 `.lock` 側車鎖後之既有競態，已留待開發者裁定是否登記 `TODO.md` 或另案修復。

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `dev test dev`（DAILY `112.27s`、`--all-scopes` `131.08s`）、方案 B Core VFS 效能收斂幅度與 `foundation_fs` 既有 `LogRotator` 競態處置方式（記 TODO 或另案修復） | `[跳過/免測]` | 開發者指示免測；`LogRotator` 既有 Windows 跨進程並發競態已登記為 `TODO-38` |
