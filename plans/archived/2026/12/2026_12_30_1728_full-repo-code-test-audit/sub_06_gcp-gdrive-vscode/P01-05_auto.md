# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-30  
> **上游討論**：[../R01_code-audit.md](../R01_code-audit.md)、[../R02_test-audit.md](../R02_test-audit.md)、[../batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `gcp-support` 5 項生產 P0、P1、DR-02 與測試 P0 修復 | 修 `HTTPError` `exc.close()` socket 洩漏、`GcpTransport` 單例 `_cached_grant` 原子讀寫＋`POST`/`PATCH`/upload/download 401 換票重試、`_upload_resumable` 捕獲 `(URLError, TimeoutError, OSError)` 與短讀防無窮迴圈、`oauth_loopback` `_CallbackHandler.timeout` 與 `_post_form_token` 捕獲 `TimeoutError`/`OSError`；保留 `GCP_REST_CALL_REF`/`GCP_POLL_OPERATION_REF`（DR-02）並補齊呼叫測試與 CSRF/401 `T-06`。 | DR-02, R01 §2.6, R02 §2.3 | P0 |
| **FR-02** | `gdrive-workspace` 9 項生產 P0、`S6`/`D2` 與測試 1:1 淨化 | 修 `classifier` 大小寫不敏感安全遮罩、`remote_state` 併發同序號不假成功丟刪除、`watcher` 區分 `TRANSPORT_LOST` 與 410、`module_entry` 解包 `core.daemon.status` `SystemResultView.data`＋6 欄位併發安全與有界 `_seen_large_warnings`＋`init --rebind` 先寫 config 再清 DB、`reconciler` 蒸發空子夾／合併重複頂層夾／3 軸 `S6` 拆檔、`CleanInput.days < 0` 守衛；修 `gdws/tests` 3 項 P0（補 `FakeDriveClient.list_children_batch` 移生產 `isinstance`、清 `importlib.reload` 污染）並 1:1 拆檔。 | R01 §2.6, R02 §2.3 | P0 |
| **FR-03** | `vscode-support` 8 項 P1 收斂與 `T-06` 補測 | 修 `_paths.py` 不吞錯、`stub_bridge.py` 改 `sysconfig` 與正規路徑、`workspace_sync.py` 裁切與 `UnicodeDecodeError`、`ext_synthesizer.py` 扁平化與 `ValueError` 降級；清 0-read 內部 dataclass 欄位（保留 JSON 鍵 `"package_json_sha256"`）；純邏輯測試遷回 `LogicalTestFixture` 並補齊 validator/JSONC `T-06`。 | R01 §2.6, R02 §2.3 | P1 |
| **NFR-01** | 全倉 9 模組全量檢核零錯誤 | `dev check --all --strict` 10/10 `[PASS]`、`dev test` 三模組 100% 通過、`kdb docs check --strict` 0 errors/0 warns、`doctor` `[OK]`，三模組 `@build` 熱部署完成。 | R01 §2.6 | P0 |

- **既有踩坑與限制備忘**：遵守 `ISOLATION/FORBIDDEN_THREADING_LOCK`（業務模組採原子單參照快照替換與有界 `dict+deque`）；`vscode-support` JSON 輸出鍵 `"package_json_sha256"` 仍由 `extension.ts` 與 `workspace_sync.py:233` 消費，不可移除。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：`gdrive-workspace/reconciler.py`（2,097L）拆出掃描去重子模組與唯讀狀態投影子模組，核心三方對帳機依 No-Split Gate 維持內聚；`gcp-support` `GcpTransport` 統一 401 換票重試與 `HTTPError` 資源釋放。
- **測試策略歸類**：Bug 修正 ＋ 結構重構 → 強化 `gcp-support/tests/`（3 檔）、1:1 拆分 `gdrive-workspace/tests/`（5→8 檔）與補強 `vscode-support/tests/`（4 檔）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/gcp-support/**` & `docs/gcp-support/**` | Modify | 修復 5 P0 + P1、保留並補測 DR-02 `GCP_*_REF` 與 401/CSRF `T-06` |
| `yscb/source/gdrive-workspace/**` & `docs/gdrive-workspace/**` | New / Modify / Delete | 修復 9 P0 + `D2`、`reconciler.py` `S6` 拆檔、3 測試 P0 修復與 1:1 拆檔 |
| `yscb/source/vscode-support/**` & `docs/vscode-support/**` | Modify | 修復 8 P1、清理內部 0-read dataclass 欄位並補齊 `T-06` |

- **ADR-01**：為 `FakeDriveClient` 補齊 `list_children_batch()` 使生產碼 `reconciler.py` 徹底移除 `isinstance(drive, DriveClient)` 測試繞道，同時讓對帳測試真實覆蓋批次掃描路徑。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：保留 `GCP_REST_CALL_REF`、`GCP_POLL_OPERATION_REF`（DR-02）及 `vscode-support` JSON 輸出鍵 `"package_json_sha256"`；移除 `gdrive-workspace` 雙檢 0-ref `DriveClient.drive_id`/`WM_LAST_ACTIVE_BRANCH`/`classify_eligibility`/`compute_status` 與 `vscode-support` 0-read 內部 Python dataclass 欄位。

```python
# gcp-support/sdk.py (DR-02 retained public TaskRefs)
GCP_REST_CALL_REF: Final[TaskRef[GcpRestRequest, GcpRestResponse]]
GCP_POLL_OPERATION_REF: Final[TaskRef[GcpPollOperationRequest, GcpOperationResult]]
```

- **錯誤與例外契約**：`GcpTransport` 對 HTTP 401 執行單次換票重試（含 `POST`/`PATCH`/upload/download），`_upload_resumable` 將網路／逾時／OS 異常統一映射為 `ErrorCode.TRANSPORT_LOST`，短讀立即報錯不無窮迴圈；`classifier.py` 大小寫不敏感攔截所有硬排除檔。
- **Bottom-Up 實作順序**：(1) `sub06-gcp`、`sub06-gdws`、`sub06-vscode` 並行實作 → (2) `gcp-support@build` 熱部署後驗證 `gdrive-workspace` → (3) `sub06-verifier` 全量檢核。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：`gdrive-workspace` 直接消費 `gcp-support` `GcpTransport` 與 `ErrorCode.TRANSPORT_LOST`；故先熱部署 `gcp-support@build` 再跑 `dev test gdrive-workspace -j 2` 確認跨模組接縫 100% 相容。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/{gcp-support,gdrive-workspace,vscode-support}/*.md` | Modify | 同步 `reconciler` 拆檔 `source_paths`、401 換票契約與內部欄位清理 |
| **微觀 (Docstrings)** | 新增與異動之三模組源碼 | Modify | 補齊 Docstring（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：完成 `gcp-support` 5 項生產 P0 + P1、DR-02 保留並補測與 2 項測試 P0 修復
- [x] **TASK-02**：完成 `gdrive-workspace` 9 項生產 P0、`reconciler` `S6`、`D2` 清理與測試 3 P0 / 1:1 拆分
- [x] **TASK-03**：完成 `vscode-support` 8 項 P1 收斂與測試 `T-06` 補齊
- [x] **TASK-DOC**：同步三模組 `docs/`、熱部署 `@build` 並全量通過 `dev check --all --strict`、三模組 `dev test -j 2`、`kdb docs check --strict`、`doctor`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | 新增 `yscb/source/gcp-support/tests/_test_helpers.py` 收斂重複替身與 VFS 佈置輔助 | 已通過 15/15 測試 |
| TASK-02 | Minor | `gdrive-workspace/tests/` 1:1 拆為 9 檔（含 `__init__`、`_fake_drive` 與 7 支 `test_*.py`），子系統歸屬更清晰 | 已通過 36/36 測試 |
| TASK-DOC | Minor | `docs/vscode-support/` 5 份託管文檔未引用已清之內部 dataclass 欄位且 `kdb docs check --strict` 零誤警，免做無意義編輯 | 已驗證通過 |
