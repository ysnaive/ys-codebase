# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_16_layer_b_workflow_kdb_ast_core_fixes  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | `core.status` 為 `COLD_ONLY` 且三態 `Daemon` 文案（`online` / `offline (on-demand CLI ready)` / `offline (disabled by config, cold CLI only)`）與點號 `daemon.enabled` 覆寫正確 | FR-05, EC-04 | `dev test core` |
| **FT-02** | 並發回歸測試 | 線上 Daemon 4 執行緒並發唯讀 `ast find` 觸發 `ast.catch_up_sync` (`SERIALIZE`) 皆成功無 `TASK_PREEMPTED`，公開 `ast.sync` 仍維持 `PREEMPT` | FR-04, EC-03 | `dev test ast --all-scopes` |
| **FT-03** | 單元/E2E 測試 | `gate_sync_docs` 無狀態 0-error 直接 `PASS`（寫入 `P07` 推升 `ast_gen` 不卡死）、`error > 0` 回 `FAIL`、摘要附本計畫受波及託管 `docs/` 提示、需求驅動 `docs check` 精準度無退化 | FR-01, FR-02, EC-01, EC-02 | `dev test knowledge-db --all-scopes` |
| **FT-04** | 編譯/E2E 測試 | `kind="workflow"` 合法、`aw compile` 0 warnings（`skills=25`）、4 顆 `workflow-*` Skill 與 `WORKFLOW_RESEARCH_SPECIALIZATIONS` 插槽正確展開、`AgentsStandards.md` / `context-init` / `P07` 內容驗證 | FR-03, FR-05 | `dev test agents-workflow --all-scopes` + `dev test agents-workflow-coding --all-scopes` |
| **PT-01** | 大倉實測 | `yslib.net` 172 份真實文檔 `kdb docs check` 顯著提速且診斷結果維持 `0 errors / 45 warns` 100% 位元等價、`yscb status` 三態文案與 `aw release` 0 warnings | NFR-01 | `/tmp/ab_yslib_v2_ext4` 實測 `--profile` |
| **RT-01** | 全棧合規 | `dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warnings | NFR-02 | 隔離 ext4 全棧驗證 |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Pass` | ext4 `dev test core --no-build --no-check`: 89/89 PASS（`-W error::ResourceWarning`） | 2026-12-23 |
| **FT-02** | `Pass` | ext4 `dev test ast --all-scopes --no-build --no-check`: 40/40 PASS (51.6s)，含線上 Daemon 4 執行緒並發 catch-up 與 `TASK_PREEMPTED` 優雅降級 | 2026-12-23 |
| **FT-03** | `Pass` | ext4 `dev test knowledge-db --all-scopes --no-build --no-check`: 26/26 PASS (61.3s)，覆蓋無狀態 `gate_sync_docs`、`P07` 零死鎖、本計畫受波及文檔提示與需求驅動 prewarm | 2026-12-23 |
| **FT-04** | `Pass` | ext4 `agents-workflow` 33/33 PASS (94.2s) + `agents-workflow-coding` 8/8 PASS (112.9s)；`aw compile` `artifacts=84, skills=25, warnings=0` | 2026-12-23 |
| **PT-01** | `Pass` | `yslib.net` 172 份真實文檔：AST 搬運量 `35,978 -> 1,956` 符號 (**-94.6%** / 18.4×)、`ast.query_nodes` `11.0s -> 2.3s` (**4.75×**)、熱 `kdb docs check` `28.8s -> 7.8s` (**3.7×**)、冷 `docs check` `27s -> 11.6s`，維持 `0 errors / 45 warns` 100% 等價；`yscb status` 顯示 `offline (on-demand CLI ready)`；`aw release` `written=86, warnings=0` | 2026-12-23 |
| **RT-01** | `Pass` | ext4 6 模組建置安裝、`dev check --all --strict` 6/6 (0 fails/0 warns)、`verify_repo_meta.py` 2/2、`aw compile` 0 warnings（5 模組 196/196 PASS） | 2026-12-23 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生安裝 `core`/`ast`/`knowledge-db`/`agents-workflow`/`agents-workflow-coding`@build，執行 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile` 與 5 模組回歸測試全綠 | `[測試通過]` | Windows 原生實機建置安裝（`snap_20261223T063738242828Z_0060`）、`yscb status` (`offline (on-demand CLI ready)`)、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` (`artifacts=84, skills=25, warnings=0`)、`ast` 40/40、`knowledge-db` 26/26、`agents-workflow` 33/33、`agents-workflow-coding` 8/8 與 `core` 89/89 複測全綠（並依指示微調 `test_foundation_fs.py:853` 並發微基準抖動門檻至 `5.0ms`/`1.5ms`） |
