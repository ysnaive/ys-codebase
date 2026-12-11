# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 遠端同步批次本地複核缺陷修復、潔淨室純化與文檔合規收斂  
> 建立日期：2026-12-11  
> 所屬主計畫：無（獨立 Full Track 計畫，接續 2026-12-05 同步批次深度評估結果）  
> 狀態：Confirmed  
> 模型：Gemini 4 Neon (High)  

> 計畫類型：Bug Fix  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：「我們先自己開一個本地計畫把找到的問題修一修吧，我確認遠端沒新進度。」並逐項拍板定案為 **1A + 2A + 3B + 4A**（完整收斂、保留 `mod_<id>` 並補強大小寫不敏感檢查、嚴守潔淨室移除 `test_gate0.py` 對 `../ys_codebase/` 讀取、維持 `iter_files` 新版 POSIX glob 語意並補齊規格與測試）。
- **核心目標**：
  1. **根治 2 項 Linux Python 3.12 實機失敗（`F-1`, `F-2`）**：修正 `packaging/installer/provider.py:762` docstring 無效跳脫字元 `\s` 引發之 `SyntaxWarning`（解除 `surface_cli_e2e` 失敗）；以實證剖析定位並根治 `runtime_daemon` 短 quiesce 租約自動恢復與 `reload_all` 異常耗時 ~3.7s（逾越 3s 門檻）之結構性根因，**嚴禁放寬測試逾時門檻敷衍**，使全 9 大套件（含 `rc_e2e`）於 `-B` 與 `-O -B` 雙模 100% 通過。
  2. **根治 3 項新 P1 缺陷（`N-1`, `N-2`, `N-3`）**：收斂 `OfflinePackageEngine.remove()` 僅驗證／物化成員變動之共置 `.venv` 群組避免遭無關模組拖累；於 `manifest.py:134` 將 `mod_` 保留前綴校驗改為大小寫不敏感（防 Windows/macOS `MOD_*` 撞目錄）並於 `env.md` 補註解；於 `CoreSystemModule` `restore` 讀組態失敗時直接中止報錯，禁止在交易前誤發 `MODULE_REMOVING` 與卸載全部模組。
  3. **根治關鍵 P2 安全／資料／並發缺陷與品質反模式**：修補非 UTF-8 檔名繞過唯讀刪除／搬移守門、`registry.py` 擁有者穿隧出錯即放行改為 Fail-Closed、`ImmutableVenvPool.ensure_env` 驅逐損壞目錄前取得 `env_dir_<dirname>.lock` 排他鎖、`SnapshotVault` 孤兒清理避免誤刪唯一活資料備份 `.tmp_prev_*`、`module_slot.py` Tier 0 ABA 重複載入與未清理洩漏、`worker_pool.py` spawn 失敗清理 `--boot-file` 暫存檔，以及清除新引入之靜默 `except Exception: pass`（`sdk/client.py` 6 處、`factory.py:3493`）。
  4. **潔淨室純化、補齊假綠／缺口回歸測試與文檔／計畫合規清理**：徹底移除 `test_gate0.py` 對 1.x 母倉 `../ys_codebase/config/core/contribute.json` 的讀取與靜默跳過，改為 `core_v2/tests/` 內建獨立 fixture 必跑；修復假綠 `SignalWakeupGuard` 測試（補呼叫 `install()`），補齊 `P1-02`/`P1-09`/`P1-10`/`P1-18` 與本計畫所有修復點之永久回歸測試，改善 `test_runtime_daemon.py:3876` `<0.43s` 脆弱牆鐘斷言；補齊 `CHANGELOG.md` 遺漏之 `1640` 條目、更新過期 `handoff.md`/`ROADMAP.md`、還原原 umbrella 模型紀錄 `Gemini 3.1 Pro`、修正 `1738` changelog 狀態與錯亂時間戳、`1120`/`1738` `UX-01` 改標 `[跳過/免測]`，並對齊 `space.md`（`iter_files`）、`env.md`、`runtime.md`（`--boot-file`）與 `composition_and_bootstrap.md`（`try_fast_hot_invoke`）。
- **既有組件復用與查重 (Reuse Discovery)**：全面復用既有 `FileLock`（`env_dir_<dirname>.lock`）、`compile_posix_glob_matcher`、`LifoResourceStack`、`DataclassCodec` 與既有 9 大測試套件基礎設施，零平行重複實作。
- **邊界排除 (Explicitly Excluded)**：
  - 嚴守 1.x Clean-Room 邊界：**零修改** `ys_codebase/source/**`、`ys_codebase/config/core/contribute.json` 與 `.vscode/settings.json`。
  - 明確排除大規模結構拆檔與功能擴張：不拆檔重構 `matrix.py` / `yscb.py` 體積、不重造 JSON Schema 未支援關鍵字（`if/then/else`/`contains` 等）引擎、不新增舊 `<id>_<py>_<hash>` `.venv` 自動遷移層、不變更 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）公開符號集合。
- **架構影響範圍**：`core_v2/source/core/core/` 跨 6 域受影響檔案、`core_v2/sub_module_design/{filesystem/space.md,packaging/env.md,execution/runtime.md,surface/composition_and_bootstrap.md}`、`core_v2/tests/{test_gate0,test_foundation_fs,test_vfs_storage_space,test_metadata_packaging,test_runtime_daemon,test_surface_cli_e2e}.py`、`CHANGELOG.md`、`core_v2/{ROADMAP,handoff}.md` 及遠端遺留之 4 份計畫文檔紀錄。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 完整收斂範疇（選項 1A，Full Track）**：採獨立 Full Track 計畫一次收斂 2 項 Linux 實機失敗（`F-1`/`F-2`）、3 項新 P1（`N-1`~`N-3`）、6+ 項關鍵 P2／反模式清理、假綠與缺口回歸測試補齊及遠端計畫／全域文檔合規修復，排除大規模拆檔重構避免過度膨脹。
- **[P00:DR-02] `mod_<id>` 預設策略（選項 2A，延續 `1738` `[P00:DR-02]`）**：因 Core 2.0 尚未正式發布無既有線上用戶相容負擔，保留 `venv_group is None -> f"mod_{id}"` 單射命名；僅修補 `manifest.py:134` 改為 `group.lower().startswith("mod_")` 防 Windows/macOS 大小寫撞目錄，並於 `env.md` 補註解。
- **[P00:DR-03] 嚴守潔淨室 Gate 0 邊界（選項 3B，兌現 `R02 §2.5.2`）**：徹底移除 `test_gate0.py` 對 `../ys_codebase/config/core/contribute.json` 的讀取與 `if real_contribute.is_file():` 靜默跳過，改以 `core_v2/tests/` 內建自足 fixture 執行 100% 必跑之空間與同步排除契約檢核。
- **[P00:DR-04] `SpaceRegistry.iter_files(pattern=...)` 語意定案（選項 4A）**：鎖定新版 POSIX glob 語意（`*` 不跨 `/`，`**` 跨段，跨平台大小寫一致），於 `sub_module_design/filesystem/space.md` 補齊契約說明並新增跨平台一致行為測試。
- **[P00:DR-05] 生命週期與異常防線不變量（五維度探針固化）**：`F-2` 必須定位並修復 3.7s 退化根因（禁改大 3s 門檻）；`restore` 失敗、`registry` 穿隧規則出錯與非 UTF-8 唯讀守門一律 Fail-Closed；`ensure_env` 與 `SnapshotVault` 刪除動作嚴守跨進程鎖與備份存活不變量。

---

## 3. 開放議題與確認紀錄

- 全部 4 項範疇與契約議題（`1A` + `2A` + `3B` + `4A`）均已獲開發者明確拍板，零未決開放議題，可推進至下一階段（或透過 `/auto` 連續實作驗證）。
