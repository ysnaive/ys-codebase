# 修訂紀錄書 (Revision Log)

> 功能名稱：sub_01 `core.foundation.dag` 偏序原語、SDK 57 符號擴容與內核拓樸收斂
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 狀態：Completed
> 模型：Unknown

> 模板版本：v1.0

---

## 1. 修訂紀錄清單 (Revision Entries)

### [REV-01] `dev/releaser.py` 批次發布拓樸排序收斂至 `core.surface.sdk.compile_dag`
- **修訂類別**：DX / Internal Normalization（零 API 變更、零新依賴、淨減 16 行）
- **涉及檔案**：
  - `core_v2/source/dev/dev/releaser.py`
- **修訂摘要**：將 `_topological_sort_modules`（`L626-660`）手寫 DFS `visiting` 拓樸排序與環路檢測改為直接自 `core.surface.sdk` 匯入 `DagNodeSpec`、`DagCycleError`、`compile_dag` 委派執行，遇環時維持轉譯為 `YscbError(ErrorCode.BUSINESS_FAILURE, "Cyclic module dependency detected: ...")`，完成主 SDK DAG 原語之首個下游實機 Dogfooding。
- **驗證結果**：`dev check dev` 通過（`files=27, contract=ok, fails=0, warns=0`）；`dev test dev --all-scopes -k test_release` 通過（`10/10 PASS`）。

---

## 2. 結案與合規檢核 (Completion & Compliance Checklist)

- [x] **修訂與驗證完畢**：所有修訂項目均已實作並通過測試或驗證，無殘留死代碼或除錯資訊。
- [x] **日誌與文檔同步**：已同步更新計畫內 `changelog.md`（內部實作正規化，無需變動外部文檔或 `CHANGELOG.md`）。
- [x] **標頭狀態更新**：完成上述檢核並將本清單其餘項勾選 `[x]` 後，將頂部標頭 `> 狀態：` 更新為 `Completed`。
- [x] **結構合規檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_20_1432_core_v2_wave2_foundation_upgrade/sub_01_dag_primitive_and_sdk_expansion` 驗證 100% Passed。
