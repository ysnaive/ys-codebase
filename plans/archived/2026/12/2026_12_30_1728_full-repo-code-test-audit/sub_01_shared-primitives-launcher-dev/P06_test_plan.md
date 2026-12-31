# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | Windows Reparse tag 精準過濾（放行 OneDrive/WOF、攔截 SYMLINK/MOUNT_POINT）、`robust_rmtree_nofollow` 安全刪樹、共用原語等價性 | FR-01, FR-02 | `yscb/source/core/tests/test_foundation_fs.py::test_reparse_point_filter_robust_rmtree_and_shared_primitives` |
| **FT-02** | 契約測試（更新） | `core.surface.sdk.advanced.__all__`（46 符號含 `is_stat_symlink_or_reparse`）與 `test_vfs_access_policy_config_driven` 遷移至 `core/tests/` | FR-01, NFR-01 | `yscb/source/core/tests/test_surface_sdk.py`、`yscb/source/core/tests/test_vfs_storage_space.py` |
| **FT-03** | 負向／邊界測試（新增） | `dev bump --dry-run --sync-launcher`、`dev change add` / `dev index-patch` 非法參數、`worker._UnitTestResult` 多重錯誤保留根因、`dev test` worker 崩潰／逾時／壞 JSON、`test_progress.py` 無損分流 | FR-04, FR-05 | `yscb/source/dev/tests/{test_builder,test_checker,test_release,test_runner,test_testing_kit,test_scaffold,test_sdk}.py` |
| **ET-01** | 邊界／靜態檢查 | `yscb.py` 單檔純 stdlib、零 `shutil.rmtree`、後序刪樹、懶驗證 3 連錯、協定版本 Fail-Closed、`--json` 錯誤封套 | FR-03, EC-01 | `python yscb.py dev check --all --strict`、`python yscb.py doctor --cold`、`python yscb.py status --cold --json` |
| **RT-01** | 子系統回歸 | `core`、`dev` 全量預設軌測試、全倉靜態檢核、受管文檔一致性與 `doctor` 狗食 | NFR-01 | `python yscb.py dev test core -j 2`、`python yscb.py dev test dev -j 2`、`python yscb.py kdb docs check`、`python yscb.py doctor` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / FT-02** | Passed | `python yscb.py dev test core -j 2` -> `[PASS] core (passed=117, failed=0, errors=0, skipped=0, 21081.3ms)` | 2026-12-30 18:47 |
| **FT-03** | Passed | `python yscb.py dev test dev -j 2` -> `[PASS] dev (passed=84, failed=0, errors=0, skipped=0, 59770.7ms)` | 2026-12-30 18:47 |
| **ET-01** | Passed | `python yscb.py dev check --all --strict` -> `10/10 [PASS]`（含 `workspace-launcher`，`fails=0, warns=0`）；`doctor --cold` / `status --cold --json` 皆 `rc=0` | 2026-12-30 18:47 |
| **RT-01** | Passed | `kdb docs check` -> `gen=1315, 已檢核託管文檔=48, errors=0, warns=0`；`python yscb.py doctor` -> `[OK]`（Core + 7/7 Modules） | 2026-12-30 18:47 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依據已簽核之母計畫 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼停靠豁免授權，本中繼子計畫標記 `[跳過/免測]`，統一留待母計畫 `aw.batch-review` 總驗收。
