# 測試驗證計畫與實機驗收報告：`sub_01_core_sdk_primitives` (Test Plan & Verification)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 驗證 `ScopedVfs.write_stream` 實體多塊寫入、回傳位元組數、`VfsEchoGuard` 登記、`MemoryVfsProvider.write_stream_atomic` 等價行為與 `owner_only=True` / `config.local://` 權限與隔離 | FR-01, FR-03 | `yscb/source/core/tests/test_vfs_storage_space.py::TestVfsStorageSpace.test_write_stream_atomic_and_owner_only_isolation` |
| **FT-02** | 整合測試（新增） | 驗證 `CORE_CONFIG_SET_REF`、`ConfigSetInput`、`ConfigSetOutput` 強型別呼叫往返、`JsonObject` 匯出與 `interactive_tty=True` 下 `ctx.tty_write`/`tty_read_line`/`tty_read_secret` | FR-02, FR-04 | `yscb/source/core/tests/test_surface_sdk.py::TestSurfaceSdk.test_core_config_set_ref_and_controlled_tty_io` |
| **ET-01** | 邊界／異常測試（新增） | 驗證 `write_stream` 迭代器中斷拋錯 `.tmp_` 零殘留且保留舊檔、非 `bytes` 塊拋 `ValueError`、唯讀空間拋 `READONLY_VIOLATION`；非 `interactive_tty` 任務呼叫 `tty_*` 拋 `ErrorCode.TTY_REQUIRED` | EC-01, EC-02 | 同 `FT-01` / `FT-02` 負向斷言組 |
| **RT-01** | 子系統回歸 | 驗證 `core` 靜態憲法全檢、SDK 60/45 互斥斷言、架構 DAG 守門與全量 168 案例回歸（`-W error::ResourceWarning`） | NFR-01 | `python yscb.py dev check core --strict`、`python yscb.py dev test core --all-scopes -j 2`、`python yscb.py dev test core -k test_core_architecture` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / ET-01** | Passed | `dev test core --no-build --no-check -k "test_write_stream_atomic_and_owner_only_isolation or test_core_config_set_ref_and_controlled_tty_io or test_sdk"` → `4/4 PASS (7.2s, 0 ResourceWarning)` | 2026-12-27 13:45 |
| **FT-02 / ET-01** | Passed | 同上 4/4 全綠；`CORE_CONFIG_SET_REF` 寫入 `config.local` 並強型別解碼 `ConfigSetOutput`，非互動任務觸發 `ErrorCode.TTY_REQUIRED` | 2026-12-27 13:45 |
| **RT-01** | Passed | `dev check core --strict` → `PASS (140 files, 0 fails, 0 warns)`；全量 `dev test core --all-scopes -j 2` 先行 `166/168 PASS`，修正 `core.foundation.__all__` 與 `_IMMUTABLE_GLOBAL_CALLS` 後復驗 `test_core_architecture` `10/10 PASS`（合計全量 168/168 全綠，0 `ResourceWarning`） | 2026-12-27 13:56 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：中繼子計畫依已簽核母計畫藍圖 [batch_blueprint.md](../batch_blueprint.md) §3 預先批次授權豁免逐站人工停靠，統一於 `aw.batch-review` 總驗收 `[跳過/免測]`
