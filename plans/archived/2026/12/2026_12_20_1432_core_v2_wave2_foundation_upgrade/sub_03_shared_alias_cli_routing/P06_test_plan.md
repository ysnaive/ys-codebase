# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：共用模組別名 Prefix-Trie 虛擬聚合路由與惰性碰撞攔截 (`REV-03`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | CLI E2E | 三模組家族共用別名 `aw` 直通跨模組共享群組 (`aw plan list`/`ls`/`verify-gate`)、`aw session-trace`、`aw verify`（正式子命令勝過他模組子別名）、空根 `aw` 回傳 `HELP`，且 `aw_sdk_only` 不參與共享節點 | FR-01, FR-02, FR-03, EC-01, EC-06 | `dev test core --no-check --no-contract --e2e -k test_zero_import_help_and_parser` (`_verify_shared_alias_family_and_help`) |
| **FT-02** | CLI E2E | 3 模組葉碰撞 (`aw doctor` / `aw doctor --help`) 與 3 模組子別名碰撞哨兵 (`aw sh` / `aw sh --help`) 惰性拋 `CODEC_VALIDATION_FAILED` 並動態列出全部 3 模組全名呼叫範例；`cli_main` `--json` 退出碼 2 與 `GATED` 審批綁定正式 `TaskId` | FR-03, FR-04, EC-06, EC-07 | `_verify_shared_alias_family_and_help` |
| **FT-03** | CLI E2E | `HelpRenderer` 雙模 (`HUMAN_TTY` & `AGENT`)：頂層 `yscb --help` 隱藏虛擬 `aw` 節點並保留成員 `(aw)` 無重複；`aw -h` 與 `aw plan -h` 渲染橫幅、`Modules  :`、`(owner_module)`、`[AMBIGUOUS]` 摘要與非預設 `group_summaries`（無 `"Command group '"`） | FR-05 | `_verify_shared_alias_family_and_help` |
| **ET-01** | 邊界測試 | 防劫持（正式 `beta`、`core` 保留字 `status`/`init` 100% 獨佔）、單模組重複 `module_aliases` 去重維持 `alias_to_child`、對稱掛載順序 (`mod-a`/`mod-z` 正反序) 下帶參數葉 vs 群組碰撞阻塞下鑽、非尾端 `--json` 單/雙階段保留、重複 `ModuleTasksIndex` 葉保留與單模組 DN-13 無誤撞 | FR-01, FR-02, FR-03, FR-04, EC-01, EC-02, EC-03, EC-04 | `_verify_shared_alias_anti_hijack_and_symmetric_collisions` |
| **ET-02** | 邊界測試 | 根預設任務 `cli=()` 三態：單無參 `cli=()` 直通；雙無參 `cli=()` + 第三模組子命令時 `rz`/`rz bogus` 拋無尾隨空格歧義錯、`rz --help` 輸出 `[AMBIGUOUS]` 警語、`rz check` 無歧義直通；帶參 `cli=()` + 他模組子命令全面阻塞並於 `ra --help` 顯示警語 | FR-03, FR-04, FR-05, EC-05 | `_verify_shared_alias_root_defaults` |
| **RT-01** | 架構與活規格守門 | Gate 0 (`test_core_architecture` 8/8)、`verify_repo_meta.py --launcher` 與 18 份 Core 活規格（含 `surface/cli.md` `CliCommandNode` 1:1 AST）零漂移、零 `Any`/私有屬性違規/票號註解與 Py3.11+ f-string 相容 | FR-06, NFR-01, NFR-02 | `dev test core --no-check --no-contract -k test_core_architecture` + `verify_repo_meta.py` |
| **RT-02** | 核心與 CLI 全回歸 | `core` 非 E2E 全套（70/70，含 `test_surface_sdk` 57/38 符號鎖與 `test_unplug`）與 `test_surface_cli` 全套 E2E（14/14）於 `-O -B -W error::ResourceWarning -W error::SyntaxWarning` 全綠無退化 | NFR-01, NFR-02, NFR-03 | `dev test core --no-check` + `dev test core --no-check --e2e -k test_surface_cli` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `test_zero_import_help_and_parser` `1/1 PASS` (6.6s，最終修正後重跑通過) | 2026-12-20 16:23 |
| **FT-02** | `Passed` | `test_zero_import_help_and_parser` `1/1 PASS`（含 `--json` exit 2 與 `GATED` 正式 `TaskId` 驗證） | 2026-12-20 16:23 |
| **FT-03** | `Passed` | `test_zero_import_help_and_parser` `1/1 PASS`（`HUMAN_TTY` 與 `AGENT` 雙模渲染全通過） | 2026-12-20 16:23 |
| **ET-01** | `Passed` | `test_zero_import_help_and_parser` `1/1 PASS`（含非尾端 `--json` 單/雙階段與重複索引葉保留驗證） | 2026-12-20 16:23 |
| **ET-02** | `Passed` | `test_zero_import_help_and_parser` `1/1 PASS`（三態 `cli=()` 根預設與無尾隨空格歧義報錯全通過） | 2026-12-20 16:23 |
| **RT-01** | `Passed` | `test_core_architecture` `8/8 PASS` (18.2s)；`verify_repo_meta.py --launcher` `PASS`；`18_CORE_SPECS_OK`；Pre-UX 盲審 `REVIEW_STATUS: PASSED` | 2026-12-20 16:23 |
| **RT-02** | `Passed` | `dev test core --no-check` `70/70 PASS` (20.2s)；`dev test core --no-check --e2e -k test_surface_cli` `14/14 PASS` (107.7s)；零 `ResourceWarning` / `SyntaxWarning` | 2026-12-20 16:19 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `HelpRenderer` 針對共用模組別名（`yscb aw --help` 之 `YS-Codebase Shared Alias: aw`、`Modules  :`、`(owner_module)` 與 `[AMBIGUOUS]` 文案）與歧義報錯（`Ambiguous command 'yscb aw <subpath>'` + `remediation` 改用模組全名範例）之呈現符合預期，或選擇免測直進 P07 結案 | `[跳過/免測]` | 開發者指示免測結案並 commit |
