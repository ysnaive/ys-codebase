# 測試驗證計畫與實機驗收報告：`sub_03_gdrive_workspace_v2` (Test Plan & Verification)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試（新增） | 劇本 E（換綁柵欄 Fail-Closed 與新 clone 離線 `status` 零網路零 DB 寫入）、劇本 F（雙邊遮罩防 `.env` 倒灌與 `exclude` 不刪遠端）、劇本 G（>2 MiB 分批路由 + 大檔版控雙態告警 + LFS 豁免 + 0 Git 早退）、劇本 K（NFC + 大小寫碰撞 + Windows 保留名） | FR-02, FR-03, EC-01 | `yscb/source/gdrive-workspace/tests/test_classifier_git_and_state.py::TestClassifierGitAndState.*` |
| **FT-02** | 整合測試（新增） | 劇本 A（本地回滾衝突）、劇本 B（多端 `git pull` 快轉）、劇本 C（無 `If-Match` 雙機併發 + 雙狀態檔合併 + 403 revisions 降級 + `s: null` 防復活）、劇本 D（分支刪後重建 `(main - tombstones) ⊕ overlay` + `--pull` 待刷刪除列保護）、劇本 H（`--pull`/`--push` 隔離 + 局部游標守衛）、劇本 J（Resumable 410 `GcpResumableSessionExpiredError` 恢復） | FR-01, FR-04, EC-01 | `yscb/source/gdrive-workspace/tests/test_remote_state_and_reconciler.py::TestRemoteStateAndReconciler.*` |
| **FT-03** | 整合測試（新增） | 劇本 I（`ancestry_cache` folder 事件動態失效 + `canTrash=False` 降級 `_quarantine/`）與公開 `TaskRef` 契約驗證 | FR-05, EC-01 | `yscb/source/gdrive-workspace/tests/test_watcher_and_cli.py::TestWatcherAndCli.test_scenario_i_ancestry_cache_dynamic_invalidation_and_cantrash_fallback` |
| **RT-01** | 模組全量回歸 | 0 豁免 `dev check gdrive-workspace --strict`、`<auto-contract>` 編解碼契約與全測試套件（`-W error::ResourceWarning`） | NFR-01 | `python yscb.py dev check gdrive-workspace --strict`、`python yscb.py dev test gdrive-workspace --all-scopes` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 ~ FT-03 / RT-01** | Passed | 首輪執行時劇本 D 精準暴露 `prune_workspace_state` 誤剪僅含墓碑之 Sparse Overlay 分支缺陷；於 `remote_state.py` 修復保留 `active_branch` 與含活躍墓碑之分支後復驗：`dev check gdrive-workspace --strict` `PASS (17 files, 0 fails, 0 warns)`，`dev test gdrive-workspace --all-scopes` `13/13 PASS (0 ResourceWarning)` | 2026-12-27 14:20 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：中繼子計畫依已簽核母計畫藍圖 [batch_blueprint.md](../batch_blueprint.md) §3 預先批次授權豁免逐站人工停靠，統一於 `aw.batch-review` 總驗收 `[跳過/免測]`
