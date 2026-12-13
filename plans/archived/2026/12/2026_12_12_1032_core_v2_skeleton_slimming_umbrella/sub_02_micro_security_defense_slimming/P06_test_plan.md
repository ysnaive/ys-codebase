# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 敵對微觀安全防線瘦身（第 2 刀：`metadata` / `packaging` / `filesystem` / `system_module`）  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Passed  
> 模型：Gemini 4 Neon (High)  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態門禁 / AST | Gate 0 雙向 1:1 活規格簽名對齊（`config.md` 18 符號、`fs.md` 移除 `skip_non_utf8`）、零 `Any`/`print`/`getattr`、單向 DAG、移除廢棄 `_IMMUTABLE_GLOBAL_CALLS`（`-B` 與 `-O -B` 雙模） | FR-01, FR-06, NFR-02 | `python -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite gate0` 及 `-O -B` 雙模 |
| **FT-02** | 靜態指標稽核 | 生產碼淨瘦身 $\ge 1,800$ LOC、`atomic.py` 0 處 Win32 `ctypes` DACL、`provider.py` 0 處 `ipaddress`/Pinned Socket、`matrix.py` 0 處 `_RxAnalyzer`/`has_regex_redos_risk`；`foundation/` 與 1.x 主線零異動 | FR-01..04, NFR-01, NFR-02 | PowerShell `Select-String` / `git diff --stat HEAD -- core_v2/` |
| **FT-03** | 架構拔除回歸 | 6 大功能域自頂向下 15 階段實體拔除（`unplug`）無反向耦合 | FR-06, NFR-02 | `python -O -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite unplug` |
| **FT-04** | 單元與邊界測試 | `filesystem.fs` 原子寫入、`ensure_private_dir`（POSIX `0o700` / 檔目碰撞）、`is_symlink_or_reparse`（含 Windows Junction）、`is_contained_nonsymlink_path` 與並發鎖（`-B` 與 `-O -B` 雙模） | FR-03, EC-03, NFR-02 | `python -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite foundation_fs` 及 `-O -B` 雙模 |
| **FT-05** | 整合與邊界測試 | `ScopedVfs.import_tree_dereferencing_symlinks` 精簡版（循環連結阻斷、相對解參照、邊界防逃逸）、15 協議 VFS、`/readonly`、SQLite WAL 與並發原子讀寫（`-B` 與 `-O -B` 雙模） | FR-03, FR-04, EC-03, EC-04, NFR-02 | `python -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite vfs_storage_space` 及 `-O -B` 雙模 |
| **FT-06** | 整合與契約測試 | `ConfigStore`（2x2 組態、Schema `re.compile()` + 512 長度上限、`secret_field` `[REDACTED]`）、`ContributesAggregator`、`ProviderClient`/`UpdateChecker` 標準 HTTP Opener（非 loopback 拒明文 HTTP、非法重導向 Scheme 阻斷與 `fp.close()`）（`-B` 與 `-O -B` 雙模） | FR-01, FR-02, EC-01, EC-02, NFR-02 | `python -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite metadata_packaging` 及 `-O -B` 雙模 |
| **FT-07** | SDK 與端對端 E2E | `core.surface.sdk` 契約回歸（`-B`/`-O -B`）與 `surface_cli_e2e`（驗證同倉 `core.status`/`core.list`/`core.env.list`/`core.uri.*`/`core.file_lock.*` 實體路徑可見 + `site_packages_uris` 保留、跨倉嚴格遮蔽與私有／控制面授權守門不變） | FR-05, FR-06, EC-05, NFR-02 | `python -B/-O -B ... --suite surface_sdk` 與 `python -B ... --suite surface_cli_e2e` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `gate0` `-B`（48.22s，末次複核）與 `-O -B`（50.86s）雙模全綠（0 `ResourceWarning` / 0 `SyntaxWarning`），活規格 1:1 簽名與測試 AST 自審全過。 | 2026-12-12 |
| **FT-02** | `Passed` | `core_v2/` 共 19 檔變更，淨刪 **3,023 行**（`+275 / -3,298`，其中生產碼淨刪 ~2,520 行，遠超 NFR-01 $\ge 1,800$）；`atomic_ctypes=0`、`provider_ssrf=0`、`matrix_redos=0`；`foundation/` 與 1.x 主線零異動。 | 2026-12-12 |
| **FT-03** | `Passed` | `unplug`（`-O -B`）15 階段實體拔除全綠（15.66s，0 `ResourceWarning`）。 | 2026-12-12 |
| **FT-04** | `Passed` | `foundation_fs` `-B`（5.55s）與 `-O -B`（3.28s）雙模全綠（0 `ResourceWarning`）。 | 2026-12-12 |
| **FT-05** | `Passed` | `vfs_storage_space` `-B`（21.33s）與 `-O -B`（19.16s）雙模全綠（0 `ResourceWarning`），完整覆蓋 Windows 並發原子讀寫與 `import_tree_dereferencing_symlinks` 精簡版。 | 2026-12-12 |
| **FT-06** | `Passed` | `metadata_packaging` `-B`（54.11s）與 `-O -B`（63.16s）雙模全綠（0 `ResourceWarning`）。 | 2026-12-12 |
| **FT-07** | `Passed` | `surface_sdk` `-B`（11.22s）& `-O -B`（11.34s）與 `surface_cli_e2e` `-B`（675.38s）全量回歸全綠（0 `ResourceWarning`），完整驗證同倉實體路徑可見與跨倉嚴格遮蔽。 | 2026-12-12 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 檢視 `sub_02` 瘦身成果（淨刪 3,023 行、0 `ctypes` DACL / 0 NAT64 SSRF / 0 ReDoS 代數分析、同倉實體路徑放開且保留跨倉隔離與 `site_packages_uris`、7 套件雙模全綠），確認是否准予進入 Phase 07 結案與提交 | `[跳過/免測]` | 開發者於 2026-12-12 明確指示免測結案並 commit |
