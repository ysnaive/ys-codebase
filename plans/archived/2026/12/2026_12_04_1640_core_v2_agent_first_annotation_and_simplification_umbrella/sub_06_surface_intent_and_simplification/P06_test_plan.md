# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Wave 6 (L5 `surface` 15 檔 + `core_v2/yscb.py`) 四層繁中意圖標註與確定性內部收斂 (sub_06)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | AST、`symtable` 與四大活規格靜態守門 | 驗證 `sdk.md`、`sdk_advanced.md`、`cli.md`、`composition_and_bootstrap.md` 1:1 對等、單向匯入白名單與全倉 95 檔 100% 繁中標註 | FR-01, FR-02, FR-03, EC-01 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite gate0` |
| **FT-02** | SDK 宣告式模組與 `YscbClient` 雙模實機測試 | 驗證 `@task`、`Module`、`YscbClient`、跨倉子派發池與熱拔插隔離契約 | FR-02, FR-03 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite surface_sdk` 及 `--suite unplug` |
| **FT-03** | CLI 零匯入路由、4x3 閘門與 `yscb.py` 端到端全量測試 | 驗證 CLI 說明渲染、審批權杖、飛行日誌、`init`/`self-update` 與 RC 端到端場景雙模 `0 ResourceWarning` | FR-01, FR-02, EC-02 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite surface_cli_e2e` 及 `--suite rc_e2e`（含 `-O -B` 雙模） |

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `-B` (`49.68s`) 與 `-O -B` (`51.11s`) 雙模 `gate0` 全項通過，全倉 95 檔 100% 繁中標註且零死匯入 | 2026-12-04 |
| **FT-02** | `Passed` | `-B` / `-O -B` 雙模 `surface_sdk` (`6.61s` / `7.59s`) 與 `unplug` (`7.28s` / `12.36s`) 全數通過（`0 ResourceWarning`） | 2026-12-04 |
| **FT-03** | `Passed` | `-B` / `-O -B` 雙模 `surface_cli_e2e` (`291.43s` / `300.66s`)、`rc_e2e` (`74.99s` / `88.94s`) 與其餘全套件 18/18 通過（`0 ResourceWarning`） | 2026-12-04 |

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者授權「後續皆直接收斂確定性，非確定性皆先以保留門面收斂內部，先把所有模塊都跑一遍」，由雙模全量 9 大測試套件守門，免人工逐波停頓互動驗收 | `[跳過/免測]` | 依開發者全域連續推進指令免人工手動操作，全波次完成後統一審閱 `SRF-C01`～`SRF-C05` 契約候選 |
