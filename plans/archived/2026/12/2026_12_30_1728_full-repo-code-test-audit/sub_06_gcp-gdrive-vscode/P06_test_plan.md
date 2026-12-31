# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元與契約測試（補強） | `gcp-support` `HTTPError.close()`、GET/POST/PATCH/upload/download 401 換票重試、`_upload_resumable` 短讀與 308 守衛、CSRF/error/timeout/cancel、DR-02 `GCP_REST_CALL_REF`/`GCP_POLL_OPERATION_REF` | FR-01 | `yscb/source/gcp-support/tests/{test_credentials_and_oauth,test_transport_and_cli,_test_helpers}.py` |
| **FT-02** | 單元與整合測試（1:1 拆分） | `gdrive-workspace` 大小寫不敏感 `.ENV`/`SERVER.PEM`、併發 `next_seq` 不丟刪除、`watcher` 410 vs `TRANSPORT_LOST`、`SystemResultView.data` 解包、`init --rebind` 順序、巢狀 overlay 蒸發、頂層重複資料夾、負 `days` 拒收、`FakeDriveClient.list_children_batch` | FR-02 | `yscb/source/gdrive-workspace/tests/{test_classifier_git_and_state,test_drive_client,test_module_entry_cli,test_reconciler,test_remote_state,test_vscode_providers,test_watcher}.py` |
| **FT-03** | 單元與邊界測試（補強） | `vscode-support` validator 5 條失敗規則、`status_bar`/`diagnostics`、JSONC 單行/CRLF/非托管鍵拒改/`pyproject.toml` 衝突/`dry_run=True`/orphan 裁剪與純邏輯測試遷回 `LogicalTestFixture` | FR-03 | `yscb/source/vscode-support/tests/{test_ext_synthesizer,test_jsonc_and_projector}.py` |
| **RT-01** | 全量回歸與文檔守門 | 全倉 `dev check --all --strict`、三模組 `dev test -j 2`、`kdb docs check --strict`、`doctor` | NFR-01 | `python yscb.py dev check --all --strict`、`python yscb.py dev test {gcp-support,gdrive-workspace,vscode-support} -j 2`、`python yscb.py kdb docs check --strict`、`python yscb.py doctor` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `python yscb.py dev test gcp-support -j 2` -> `15/15 [PASS]`（3293.3ms） | 2026-12-30 21:11 |
| **FT-02** | Passed | `python yscb.py dev test gdrive-workspace -j 2` -> `36/36 [PASS]`（8505.4ms） | 2026-12-30 21:11 |
| **FT-03** | Passed | `python yscb.py dev test vscode-support -j 2` -> `27/27 [PASS]`（6125.4ms） | 2026-12-30 21:11 |
| **RT-01** | Passed | `dev check --all --strict` 10/10 `[PASS]`；`kdb docs check --strict` 48 份 0 errors/0 warns；`doctor` `[OK]` | 2026-12-30 21:11 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依據已簽核之母計畫 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼停靠豁免授權，本中繼子計畫標記 `[跳過/免測]`，統一留待母計畫 `aw.batch-review` 總驗收。
