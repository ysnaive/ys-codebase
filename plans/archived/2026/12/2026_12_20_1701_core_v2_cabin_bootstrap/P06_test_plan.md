# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 艙內自舉整備（真實母倉鏡像佈局與原生 2.0 CLI 閉環）  
> 建立日期：2026-12-20  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 元稽核與活規格守門 | `core_v2/yscb.py` pure-stdlib / Py3.11 f-string 相容（含 `bootstrap_cabin.py`）與 19 份活規格 1:1 對齊（含 `sdk.md`/`runtime.md` 移除 `TODO-39` 後之對齊） | FR-01, FR-05, FR-09, NFR-01, NFR-02 | `python3 -O -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/_meta/verify_repo_meta.py` |
| **FT-02** | 艙內冷自舉與冪等驗證 | 清空 `.modules/.build/.cache/storage.local` 後執行 `bootstrap_cabin.py` 與 `gitignore sync` 成功退出 0；於 `virtiofs` 上零 SIGBUS；覆寫前偵測 `daemon.json` 優雅停機；重跑 `bootstrap_cabin.py` 不改寫 `yscb.config.json` 且 `git status` 無運行期殘留 | FR-02, FR-04, FR-06, FR-07, EC-01, EC-02, EC-03, NFR-03 | `python3 -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/_meta/bootstrap_cabin.py && python3 -B core_v2/yscb.py --cold gitignore sync && git status --short` |
| **FT-03** | 艙內靜態與 Contributes 契約 | `dev check dev` 34 條靜態紅線 0 fail / 0 warn；`contributes check` 驗證 `core` 與 `dev`（含 `core_v2/yscb/config/core/contribute.json`）0 issues | FR-02, NFR-02 | `python3 -O -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/yscb.py --cold dev check dev && ... contributes check` |
| **RT-01** | Core 2.0 完整核心回歸 | 於本機檔案系統驗證全量 70 項 `core` 測試（含 Gate 0、`test_vfs_storage_space` `?mode=rw + query_only` 與拒寫驗證、`test_surface_sdk` 57/38 鎖與 `TODO-39` 清理、`_paths.py`/`_boot.py` 向上尋址與 15 階段物理拔除） | FR-03, FR-07, FR-09, EC-04, NFR-02 | 於 `/tmp` 鏡像副本執行 `bootstrap_cabin.py` 後跑 `yscb.py --cold dev test core --no-check` |
| **FT-04** | 啟動器 `@build` 健康檢查回歸 | 驗證 `yscb.py:1507` `_is_installed_core_healthy` 對同 triple `X.Y.Z.build` 放行、對不同 triple `9.9.9.build` 拒絕，並覆蓋既有啟動器安全與鏡像回退測試 | FR-08, NFR-02 | 於 `/tmp` 鏡像副本執行 `yscb.py --cold dev test core --no-check --e2e -k test_yscb_bootstrapper_security_and_mirror_fallback` |
| **RT-02** | Dev 2.0 全範圍回歸 | 驗證 `dev` 模組所有 55 項測試（含腳手架、建置器、檢查器、測試沙盒與發布管線）在真實 `yscb` 鏡像艙內全綠且 0 Warning | FR-02, FR-04, NFR-01, NFR-02 | 於 `/tmp` 鏡像副本執行 `yscb.py --cold dev test dev --all-scopes` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `[PASS] launcher pure-stdlib, globals & Python 3.11 f-string compatibility audit` + `[PASS] living-spec 1:1 parity audit`（exit 0, 0 ResourceWarning/SyntaxWarning） | 2026-12-20 17:25 |
| **FT-02** | `Passed` | 首次冷自舉 `core@2.0.0.0.build` (122 files) + `dev@2.0.0.0.build` (32 files) + `Gitignore sync modified=True (core:13, project:3)` 全程在 `/workspace` (`virtiofs`) 零 SIGBUS（11s）；第二次冪等重跑（17s）exit 0、`yscb.config.json` 未異動、`git status` 零未預期殘留 | 2026-12-20 17:25 |
| **FT-03** | `Passed` | `[PASS] dev (files=27, contract=ok, fails=0, warns=0)`；`Contributes validation ok=True` (`core: 0 issues`, `dev: 0 issues`) | 2026-12-20 17:21 |
| **RT-01** | `Passed` | `[PASS] core (passed=70, failed=0, errors=0, skipped=0, 16800.7ms)`，0 ResourceWarning / 0 SyntaxWarning | 2026-12-20 17:23 |
| **FT-04** | `Passed` | `[PASS] core (passed=1, failed=0, errors=0, skipped=0, 23120.8ms)`（含新增 matching-triple / mismatched-triple `@build` 斷言） | 2026-12-20 17:24 |
| **RT-02** | `Passed` | `[PASS] dev (passed=55, failed=0, errors=0, skipped=0, 57510.1ms)`，0 ResourceWarning / 0 SyntaxWarning | 2026-12-20 17:25 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 於 Windows 原生 NTFS 環境執行 `python core_v2/_meta/bootstrap_cabin.py`、`python -O -B -W error::ResourceWarning core_v2/_meta/verify_repo_meta.py` 與 `python -O -B -W error::ResourceWarning core_v2/yscb.py --cold dev test core --no-check`，確認跨平台艙內自舉與原生測試全綠且 `git status` 無多餘異動。 | `[測試通過]` | Windows 原生自舉與 Linux 產出一致 SHA-256；首跑命中 `test_vfs_storage_space.py:2907-2913` Windows CRLF 問題，補齊 `newline="\n"` 後複測 `1/1 PASS`（70/70 全過）且 `verify_repo_meta.py` 全綠。 |
