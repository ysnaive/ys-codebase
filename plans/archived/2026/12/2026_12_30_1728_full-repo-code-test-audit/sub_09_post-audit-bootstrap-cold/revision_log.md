# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-31  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件受開發者顯式授權啟動 `code.iterate`（承接 `sub_08` 輕量 Delta Post-Audit 與母倉 Day-0 冷自舉實測排查），涵蓋三項核准變更：
1. **Delta Post-Audit 缺陷修補（`REV-01`）**：修正 `core/execution/runtime/step_host.py::run_parallel_with_inherited_tls` `--profile` 父層重複計帳缺陷（`scope_relative(profile_group)` 外包 `ThreadPoolExecutor` 與 `merge_subtree`），並於 `core.space.status_batch` 補齊取消檢查與強化單元測試。
2. **母倉 Day-0 冷自舉根治（`REV-02`）**：修正 `scripts/bootstrap_cabin.py` 採兩階段冷自舉（Phase 1 隔離 `core`+`dev` 防 `auto_restore_on_drift` 劫持；Phase 2 依拓撲序為其餘 `yscb/source/` 模組執行 `dev build [--release]` 並以 `restore` 完整落地），並於 `core/packaging/installer/provider.py` 保留嚴格 SHA-256 守門同時改善缺失預編譯 `.zip` 之可執行診斷提示。
3. **模組生命週期指令全面 `COLD_ONLY` 化（`REV-03`）**：將 `dev` 全部 14 支模組生命週期 CLI 任務（`create`/`check`/`build`/`test`/`change.*`/`manifest.*`/`release_check`/`bump`/`index_patch`，僅保留 `dev.health_check` 為 `HYBRID` 供 `doctor` 呼叫）與 `core.fs.clean` 全面升級為 `DispatchMode.COLD_ONLY`（`core` 套件與環境生命週期任務如 `install`/`update`/`restore`/`remove`/`purge`/`rollback`/`reload`/`env.{repair,gc}` 原已為 `COLD_ONLY`）。

---

## 1. 迭代紀錄清單 (Short-Cycle Iterations)

### [REV-01] `sub_08` Delta Post-Audit 修補：Profiler `scope_relative` 包裹範圍與 `status_batch` 取消檢查
- **異動檔案**：
  - `yscb/source/core/core/execution/runtime/step_host.py`
  - `yscb/source/core/core/surface/bootstrap/system_module.py`
  - `yscb/source/core/tests/test_surface_bootstrap.py`
- **變更摘要**：
  - `run_parallel_with_inherited_tls` 改以 `parent_prof.scope_relative(profile_group)`（否則 `nullcontext()`）外包整段 `ThreadPoolExecutor` 與 `merge_subtree` 迴圈，使外層父訊框（如 `Task/core.doctor`）正確扣除平行等待牆鐘耗時，消除 `--profile` 重複計帳。
  - `CoreSystemModule.get_space_status_batch` 迴圈內補齊 `ctx.cancel_token.raise_if_cancelled()`，與 `files_batch`/`diff_batch`/`scan_batch` 100% 對稱。
  - `test_doctor_parallel_probes_deterministic_order_and_tls_propagation` 補上外層 `prof.scope_relative("OuterDoctor")` 驗證 `OuterDoctor.self_ms < DoctorProbes.total_ms`。

### [REV-02] 母倉 Day-0 冷自舉兩階段完整契約建置與 `provider.py` SHA-256 診斷強化
- **異動檔案**：
  - `scripts/bootstrap_cabin.py`
  - `yscb/source/core/core/packaging/installer/provider.py`
  - `yscb/source/core/tests/test_packaging_installer.py`
- **變更摘要**：
  - `scripts/bootstrap_cabin.py` 改採兩階段冷自舉：Phase 1 暫時僅將 `core`+`dev` 寫入 `yscb.config.json`（異常時原子回滾原文），完成種子、路由索引編譯、`dev build core/dev` 與解包替換，徹底防止 `yscb.py` `auto_restore_on_drift` 中途劫持；Phase 2 依 `dependencies`/`optional` 拓撲序為原 `yscb.config.json` 其餘源碼模組執行 `dev build <mod> --release --no-check`（若源碼已修改致 SHA-256 與 `index.json` 不符或原即釘選 `@build` 則自動走 `dev build <mod> --no-check`），最後呼叫 `yscb.py --cold restore` 完整物化全部模組與 Tier-1 `.venv`。
  - `provider.py` 於本機預編譯 `<ver>.zip` 缺失並退回 `_package_source_dir_to_temp_zip` 時維持嚴格 Fail-Closed SHA-256 校驗，但改給出明確診斷訊息與 `dev build <mod> --release` / `@build` 修復指引；於 `test_packaging_installer.py` 新增 `shafail` 負向回歸斷言。
  - 隔離暫存倉 3 場景實測全綠：`main` 正式版釘選（`rc=0`，9 模組、0 漂移、`MISSING tasks.index.json: []`、零 stderr）、`HEAD` `@build` 釘選（`rc=0`，9 模組全契約零錯誤）、CI 空清冊 `--force-reseed`（`rc=0`，2 模組零額外開銷）。

### [REV-03] 模組生命週期 CLI 指令全面 `COLD_ONLY` 化與雙層文檔同步
- **異動檔案**：
  - `yscb/source/dev/module_entry.py`、`yscb/source/dev/tests/test_sdk.py`
  - `yscb/source/core/core/surface/bootstrap/system_groups.py`
  - `docs/dev/reference.md`、`docs/core/reference.md`、`docs/core/packaging.md`、`docs/_project/GUIDE.md`
- **變更摘要**：
  - 將 `dev` 全部 14 支模組生命週期 CLI 任務（`dev.{create,check,build,test,change.*,manifest.*,release_check,bump,index_patch}`）與 `core.fs.clean` 全面切換為 `DispatchMode.COLD_ONLY`（保留 `dev.health_check` 為 `HYBRID` 供 `doctor` 呼叫），並於 `dev/tests/test_sdk.py` 補齊 14+1 支 `dispatch_mode` 契約斷言。
  - 同步更新 `docs/dev/reference.md`、`docs/core/reference.md`、`docs/core/packaging.md`、`docs/_project/GUIDE.md`。

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

- [x] 開發者已核准本次三項修復與升級並授權完成全量驗證後推進至 `code.p06` 驗收
