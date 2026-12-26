# Wave 10 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`8911965b`（`poc/wave9_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `f5467af6`、BUG `13334dd1`、潔淨度 `fa236c0a`）
- **候選總數**：10 項（效能 **0 項 — `AUDIT_CONVERGED: 0 FINDINGS`**、BUG 3 項、潔淨度 7 項）

---

## A. 效能候選 (0 項 — 已收斂)

- 獨立盲眼效能審計確認：全倉 10 大基準場景已無任何合規 Exit A 單項熱點可達 ≥ 5% 淨加速且超越 IQR（所有殘留微項均 ≤ 3.63%）；其餘 ≥ 5% 主導瓶頸皆屬 Exit B 並已登錄 `deferred_audit.md`（`DA-04`、`DA-07`、`DA-08`、`DA-09`、`DA-11`）。

---

## B. BUG 候選 (3 項)

### `W10-BUG-01` [P1] — `core/surface/cli/index.py:981-1009`（連帶 `entrypoint.py:1240-1255`）: `cli_load_index_for_argv` 單模組快路徑破壞共用模組別名碰撞偵測與 `core`／正式 `ModuleId` 優先序
- **缺陷**：遍歷快取 `raw_mods` 時僅用單一 `matched_doc` 記錄最後一個命中 `mid == first_tok or first_tok in raw_al` 的模組並回傳單元素 tuple，導致：(A) ≥2 模組共用別名且子命令碰撞時由字典序後者靜默覆寫，繞過 `build_cli_command_tree` 衝突檢查；(B) 後續模組別名覆寫正式 `ModuleId`；(C) 外掛別名（如 `status`/`rm`）繞過 `core` 頂層指令優先序。
- **修法**：先比對 `core_doc` 頂層保留詞（含頂層命令、`aliases`、`{"init", "self-update"}`）；再分開追蹤 `exact_mod_doc` 與 `alias_docs`——命中 `exact_mod_doc` 直接採用，僅 1 個 `alias_docs` 採用之，≥2 個 `alias_docs` 回傳 `None` 交由 `load_all()` 建構聚合節點。

### `W10-BUG-02` [P2] — `agents-workflow/agents_workflow/plan_engine.py:801-810, 1357-1365`: `plan check` 與 `plan archive` 防偽重驗迴圈未跳過已消費之 `on_resume` 步階
- **缺陷**：`_run_plan_check_scoped` 與 `_verify_plan_ready_for_archive` 僅跳過 `st.state != "passed"`，漏調 `plan_ledger.is_consumed_on_resume_step(st, on_resume_steps)`；下游模組宣告 `StepSpec.on_resume` 閱後即焚步階於 `plan resume` 後會誤觸 `ANTI_TAMPER` 或永久阻斷 `plan archive`。
- **修法**：匯入 `is_consumed_on_resume_step`，於兩處重驗迴圈新增 `if is_consumed_on_resume_step(st, on_resume_steps): continue`。

### `W10-BUG-03` [P2] — `core/packaging/installer/update_checker.py:446-452` (+ `engine.py` / `yscb.py:2010-2038`): `UpdateChecker` 12 小時節流快取於套件異動或 `self-update` 後未過濾／失效
- **缺陷**：`check_if_due(force=False)` 在 12 小時視窗內原樣回傳 `prev_cands` 與 `prev_drift`，且 `install`/`update`/`remove`/`rollback`/`self-update` 均未清除 `.cache/core/update_check.json`，導致升級或移除完成後持續誤報過期 `[Update Available]`／`[Launcher Update]`（`_cli_e2e_suite.py:2085` 甚至被迫手動刪快取）。
- **修法**：(1) 節流命中時無網路 I/O 地依當前 `host_cfg.installed_modules` 過濾 `prev_cands`（剔除已移除／已升至 `>= latest_version`／跨 Major／切 `@build`），並記錄本機 `yscb.py` 簽章於異動時清除 `yscb_host_drift`；(2) 於 `OfflinePackageEngine` 異動完成與 `yscb.py::_handle_self_update` 寫入成功後清除 `.cache/core/update_check.json`。

---

## C. 程式碼潔淨度候選 (7 項)

- **`W10-H-01`** (`yscb.py:2190-2205` ↔ `2231-2246`): 抽出 `_check_core_bootstrap_protocol(core_dir, json_mode)` 消除 16L × 2 協定版號檢查重複。
- **`W10-H-02`** (`core/execution/runtime/worker_pool.py:1828-1841, 1933-1946, 1972-1985`): 抽出 `HotWorkerPool._spawn_hot_worker` 消除 14L × 3 `_WorkerSpawnOpts` 建構重複。
- **`W10-H-03`** (`core/filesystem/fs/atomic.py:928-999`): 將 `_walk_nonsymlink_dir_tree_impl` 直接更名為 `walk_nonsymlink_dir_tree`（原簽名不變），消除 14L 純透傳薄轉發殼並更新同檔 L657/L756。
- **`W10-H-04`** (`core/execution/runtime/module_slot.py:900-903`): 移除私有 1 行薄轉發 `_ensure_finder`，將同類 L929/L970 改直呼 `_ensure_scoped_finder()`。
- **`W10-H-05`** (`core/packaging/installer/{engine.py:930, update_checker.py:269}`, `core/surface/cli/approval.py:148`): 移除 3 處全倉 0 讀取之私有只寫欄位（`_vfs`、`_yscb_root`、`_cache_dir`）。
- **`W10-H-06`** (`core/tests/{_harness.py, test_rc_e2e_{a,b}.py, test_runtime_daemon_{a,b}.py}`): 於 `_harness.py` 抽取 `_IsolatedVenvE2EFixture(LogicalTestFixture)` 消除 23L × 4 = 92L E2E 生命週期骨架重複。
- **`W10-H-07`** (`knowledge-db/tests/test_governance_and_e2e.py:601`): `fp_p, _, fqn_p = sel.partition("::")` 改為 `fp_p, _, _ = sel.partition("::")` 消除最後 1 處未使用局部變數。
