# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 第二輪盲審實證缺陷精準修復、契約對齊與假綠測試純化  
> 建立日期：2026-12-05  
> 所屬主計畫：無（獨立標準軌計畫）  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態守門與母倉 Gitignore 物化測試 | 驗證 18 份活規格與實作 AST 100% 同步、零工單註解違規，且真實母倉 `ys_codebase/config/core/contribute.json` 經 `GitignoreMaterializer.render_managed_block()` 實際產出 `ys_codebase/release/**/*.zip` 等 3 條規則 | FR-05, NFR-01 | `PYTHONPATH=core_v2:core_v2/source/core python3 -P -B -W error::ResourceWarning core_v2/tests/test_gate0.py` |
| **FT-02** | 單段多星號線性匹配與監看大小寫測試 | 驗證 `compile_posix_glob_matcher('*a*a*a*a*a*a*a*a*b')` 對 60 字元字串毫秒級完成且 `[z-a]` 拋 `ValueError`；模擬 Windows 下 `PollingDirectoryWatcher` 檢出 `Foo.py -> foo.py` 純大小寫更名 | FR-01, FR-02, EC-01 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite foundation_fs` |
| **FT-03** | UNC 唯讀資料庫、修補路徑與方案 1A 測試 | 驗證 `ModuleDatabase` 唯讀 URI 將 Windows UNC 轉為 `file:////<server>/...?mode=ro`、`SpaceScanner._patch_paths_locked` 寫入正名 `actual_abs`、以及 `project/gitignore` 允許 `yscb_root/release/**` 而阻擋第三方模組與 `!` 豁免 | FR-02, FR-05, EC-03 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite vfs_storage_space` |
| **FT-04** | 未錨定正則、JSON UNC、`mod_<id>`、`remove` 與假綠純化 | 驗證 `has_regex_redos_risk(..., unanchored_search=True)` 攔截 `[a-z]+@` / `(?m)^[a-z]+@` 並放行 `^[a-z]+@$`；攔截外部 JSON 跨 Share UNC `HostPath`；驗證 `SnapshotVault` 刪檔失敗完整回滾、`venv_group=None -> mod_<id>`、`remove()` 物化存活兄弟 `.venv` 與同 tick 等長覆寫 `_schema.json` 快取失效 | FR-01, FR-02, FR-03, FR-05, EC-02, EC-04 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite metadata_packaging` |
| **FT-05** | Tier 0 脫鉤閘門與 Daemon 簽章快取鎖競爭測試 | 驗證 `_run_tier0_bounded` 逾時脫鉤期間維持 `host_step_scope` 阻擋提前 `quiesce` 並傳遞 `call_tree_id` TLS；修正 `.cache/daemon/core_sig_cache.json` 鎖競爭測試路徑並增設釋鎖正控制組 | FR-04, FR-05 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite runtime_daemon` |
| **FT-06** | 真實子行程管道關閉、`init` 鎖內審批與雙模全量回歸 | 驗證真實 `os.pipe()` 關閉讀端下 CLI 與啟動器 `returncode == 0` 且 `stderr == b""`；`_handle_init` 鎖內攔截並發 `AGENT` 覆寫；`_resolve_tier0_disk_output_type` 鎖外載入無死鎖；全 9 大套件於 `-B` 與 `-O -B` 共 18 趟 `100% Pass` 且 `0 ResourceWarning` | FR-04, FR-05, EC-05, NFR-02 | `python3 -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | 獨立 `-P -B` 執行 `test_gate0.py`（`50.73s` + 第三輪收斂複驗全綠，`0 ResourceWarning`），實證 18 份活規格雙向同步與母倉 `contribute.json` 渲染出 3 條 `ys_codebase/release/*` 規則 | 2026-12-05 |
| **FT-02** | Passed | `foundation_fs` 於 `-B`（`1.29s`）與 `-O -B`（`1.36s`）全數通過，驗證單段多星號線性匹配毫秒內收斂及目錄／單檔監看根大小寫更名偵測 | 2026-12-05 |
| **FT-03** | Passed | `vfs_storage_space` 於 `-B`（`3.53s`）與 `-O -B`（`3.59s`）全數通過，驗證四斜線 UNC 唯讀 URI、修補路徑正名、共置與子目錄方案 `1A` 及組合空間防提權 | 2026-12-05 |
| **FT-04** | Passed | `metadata_packaging` 於 `-B`（`22.25s`）與 `-O -B`（`30.35s`）全數通過，驗證方案 `3A` 未錨定正則攔截、遞迴／泛型 `HostPath` 詞法 UNC 攔截、快照回滾、`mod_<id>`、`remove()` 物化與 `_schema.json` `(-1,-1,-1)`/`st_ino` 快取 | 2026-12-05 |
| **FT-05** | Passed | `runtime_daemon` 於 `-B`（`15.95s`）與 `-O -B`（`28.16s`）全數通過，驗證 `_run_tier0_bounded` 脫鉤閘門／TLS 與 `.cache/daemon/core_sig_cache.json` 真實鎖競爭正負控制組 | 2026-12-05 |
| **FT-06** | Passed | 全套 9 大套件於 `-B`（`396.75s`）與 `-O -B`（`446.36s`）共 `18/18` 100% 通過（`0 ResourceWarning`），空白工作區本地 Release Provider 全 CLI 煙霧測試（`7.76s`）與真實管道預關閉（`rc=0, stderr=""`）全綠 | 2026-12-05 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 雲端 Linux VM 雙模（`-B` 與 `-O -B`）執行全套 9 大驗證套件、獨立 `-P` `test_gate0.py`、真實預關閉管道與模擬空白工作區 `yscb.py init` 全 CLI 煙霧驗證 | `[跳過/免測]` | 已由代理於雲端 VM 實機完成 `18/18` 雙模全綠驗證（`0 ResourceWarning`）與三輪雙盲審查收斂，非開發者本地端實機驗收（本地端可透過 `python yscb.py gdrive pull` 拉取執行發布前驗收） |
