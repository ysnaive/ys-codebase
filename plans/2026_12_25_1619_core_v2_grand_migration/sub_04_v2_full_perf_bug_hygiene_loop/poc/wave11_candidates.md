# Wave 11 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`c814d7dc`（`poc/wave10_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `fd42bc18`、BUG `1ffb940a`、潔淨度 `dccee3ce`）
- **候選總數**：7 項（效能 **0 項 — 連續第 2 輪 `AUDIT_CONVERGED: 0 FINDINGS`**、BUG 2 項、潔淨度 5 項，全屬 `core` 模組）

---

## A. 效能候選 (0 項 — 連續 2 Wave 數學收斂)

- 獨立盲眼效能審計確認：全 10 場景已無任何合規 Exit A 單項熱點可達 ≥ 5% 淨加速且超越 IQR（所有 ≥ 5% 主導瓶頸均已登錄於 `deferred_audit.md` `DA-04`/`DA-07`/`DA-08`/`DA-09`/`DA-11`）。

---

## B. BUG 候選 (2 項)

### `W11-BUG-01` [P1] — `core/surface/cli/entrypoint.py:335-347`: `_read_optional_core_layer_doc` 靜默吞掉損毀 JSON，破壞 Fail-Closed 安全守門契約
- **缺陷**：`read_json_dict(hp)`（`atomic.py:986-1000`）捕獲所有損毀／非物件／無效 UTF-8／超限錯誤並回傳 `None`；`_read_optional_core_layer_doc` 在 `os.path.lexists(str(hp))` 為 `True` 後直接 `return (False, read_json_dict(hp))`，將損毀的 `yscb.config*.json`、`config/core/contribute.json` 與缺 schema 時的 `config.project/local.json` 全部誤報為 `(False, None)`，導致繞過 `corrupt_security_config=True` 降級與 `gated_allow_rules` Fail-Closed 封鎖（違背 `docs/core/DESIGN_NOTES.md:83` 與 `docs/core/surface.md:84`）。
- **修法**：`doc = read_json_dict(hp); return (True, None) if doc is None else (False, doc)`。

### `W11-BUG-02` [P2] — `core/surface/bootstrap/space_sync.py:582-606`: `notify_dynamic_space_mutation` 未處理 `call_ephemeral_daemon_rpc` 回傳 `None`，於 Daemon 退場／拒收時拋出未捕獲 `AttributeError`
- **缺陷**：`call_ephemeral_daemon_rpc` 契約宣告回傳 `Optional[RemoteCallOutcome]`（不可達／退場時回 `None`），但 `space_sync.py:588` 直接解參 `rpc_out.transport_lost` 且 `except (OSError, ValueError, YscbError)` 未捕獲 `AttributeError`，中斷 `set_dynamic_space`/`clear_dynamic_spaces`/`WorkspaceKernel.close()`。
- **修法**：L588 前新增 `if rpc_out is None: notify_failed = probe_daemon_endpoint(cache_dir, yscb_root) is not None`。

---

## C. 程式碼潔淨度候選 (5 項，全屬 `core` 同檔／同子包 Copy-Paste 去重；死碼／未用匯入／只寫欄位／薄轉發／吞錯持續 0)

- **`W11-H-01`** (`core/execution/runtime/dispatcher.py:788-870, 896-922, 1325-1347, 1358-1419, 1545-1566`): 抽取 `RuntimeDispatcher._record_flight_start` 與 `_emit_execution_trace` 消除 3 處飛行日誌／追蹤組裝重複（~85–100L）。
- **`W11-H-02`** (`core/packaging/installer/{models.py:909-978,1006-1022, deployer.py:121-209}`): 於 `models.py` 定義 `_INS_ZIP_PARSE_ERRORS`（子包共用）與串流解壓驗證輔助（搭配選配寫檔 sink），由 `ins_verify_zip_archive` 與 `_extract_verified_zip_into_staging` 共用（~55L）。
- **`W11-H-03`** (`core/surface/cli/entrypoint.py:1278-1331` ↔ `1400-1452`): 抽取 `_emit_pre_dispatch_error` 消除 `main()` 內 2 段 52L 派發前 `KeyboardInterrupt`/`YscbError` 處置重複（~45L）。
- **`W11-H-04`** (`core/metadata/contributes/aggregator.py:1582-1645` ↔ `1720-1780`): 抽取 `_ctb_filter_owner_spaces_point` 消除 `_ctb_validate_core_builtin_extras` 內模組 donor 與專案覆寫 `"spaces"` 驗證及 `readonly` 閉包稽核重複（~42L）。
- **`W11-H-05`** (`core/execution/rpc/channel.py:1915-1966`): 於 `PersistentRpcSession.call_with_reachability` 抽取局部輔助 `_abort_if_cancelled_or_expired` 消除連線缺失迴圈內 3 處取消／逾時回傳重複（~30L）。
