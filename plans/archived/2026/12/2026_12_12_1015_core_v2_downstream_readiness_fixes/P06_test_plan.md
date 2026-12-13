# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 下游對接前置修復（背景脫鉤事件訂閱與 `core.env.list` 語意 URI 輸出）  
> 建立日期：2026-12-12  
> 所屬主計畫：獨立計畫（承接 Core 2.0 Wave 1.2 封版基線）  
> 狀態：Completed  
> 模型：Gemini 4 Neon (High)  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 契約與黑箱單元測試 | 驗證 `@on_event(..., background_only=True)` 契約透傳至 `EventSubscriptionSpec`/`SubscriptionRouteSpec`/`CliSubscriptionSpec`/`compile_tasks_index`、舊版缺鍵預設 `False` 與 `YscbClient.local` 磁碟 `tasks.index.json` 載入生效 | FR-01 | `python -B / -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite surface_sdk` |
| **FT-02** | 常駐整合測試 | 驗證 Daemon 熱前景（`HOT_FOREGROUND`）發射事件與 `emit_imm` 時，`background_only=True` 訂閱者以獨立 `HOT_BACKGROUND` Turn 非同步執行（前景立即返回不被阻塞）、同步訂閱者僅執行一次、且背景訂閱者衍生下游事件完整排空 | FR-02, NFR-03 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite runtime_daemon` |
| **FT-03** | 冷熱分流與診斷測試 | 驗證 `HOT_BACKGROUND` 直接於背景內聯執行 `background_only=True`；冷模式（`COLD`）下先套用過濾並優先略過 `background_only=True`（含 `DAEMON_ONLY` + `background_only=True`）且記錄非致命 `ErrorCode.DAEMON_UNAVAILABLE` 至 `event_diagnostics` | FR-03 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite runtime_daemon` |
| **FT-04** | E2E 與遮罩契約測試 | 驗證 `core.env.list` 對 CLI/`core` 公開實體路徑與 `site_packages_uris`；對同倉業務模組保留 `env_dir=None`/`site_packages_dirs=[]` 並公開可讀 `yscb.venv://.../site-packages` 語意 URI | FR-04 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite surface_cli_e2e` |
| **ET-01** | 邊界負向測試 | 驗證非純布林 `background_only`（`1`/`0`/`"true"`/`None`）於 `@on_event`、`EventSubscriptionSpec`、`SubscriptionRouteSpec`、`CliSubscriptionSpec` 皆拋 `ValueError`；驗證 `DeferredBackgroundSubscriberBatch` 拒絕 `ORDERED` 合併、錯配目標與空負載 | EC-01 | `surface_sdk`（`-B` / `-O -B`） |
| **ET-02** | 跨 Turn 環路與佇列折疊測試 | 驗證前景 $\to$ 脫鉤背景構成循環觸發 `EVENT_CYCLE_DETECTED` 並收錄於 `recent_background_errors`；驗證 `UNORDERED` 脫鉤佇列高頻折疊為 `[1, 2]` 單批；驗證獨立 `is_daemon_host=True` 兜底佇列零殘留停機；驗證 `emit_imm(strict=True)` 冷模式不崩潰；驗證 `_FORBIDDEN_BUSINESS_RUNTIME_ATTRS` 阻斷沙盒匯入控制面符號 | EC-02, EC-03, EC-04, EC-05 | `runtime_daemon`（`-B`）及 `-O -B` 直接呼叫 `_verify_background_only_event_subscriptions` |
| **ET-03** | 跨工作區隔離測試 | 驗證跨工作區呼叫 `core.env.list` 時 `env_dir`、`site_packages_dirs` 與 `site_packages_uris` 全數嚴格遮蔽為 `None` / `[]` | EC-06 | `surface_cli_e2e`（`-B`） |
| **RT-01** | 架構憲法與物理拔除回歸 | 驗證六域單向 DAG（`daemon` 零匯入 `event`）、6 份 Active Living Specs 1:1 簽名對齊、53+38 SDK 符號數不變、0 `Any`/0 `SyntaxWarning`/0 `ResourceWarning` 與 15 階段物理拔除零反向耦合 | NFR-01, NFR-02 | `python -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite gate0,unplug` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / ET-01** | `Passed` | `surface_sdk` 於 `-B`（`30.59s`）與 `-O -B`（`39.84s`）雙模全數通過，`0 ResourceWarning` | 2026-12-12 |
| **FT-02 / FT-03 / ET-02** | `Passed` | `runtime_daemon` 全套件於 `-B` 100% 通過（`72.44s`, `0 ResourceWarning`）；`-O -B` 下 `_verify_background_only_event_subscriptions`（`0.81s`）與 `_verify_global_quiesce_and_controls`（`12.31s`）100% 通過 | 2026-12-12 |
| **FT-04 / ET-03** | `Passed` | `surface_cli_e2e` 全套件於 `-B` 100% 通過（`987.75s`, `0 ResourceWarning`），含同倉模組 `site_packages_uris` 存在性與跨倉三欄全遮蔽驗證 | 2026-12-12 |
| **RT-01** | `Passed` | `gate0`（`-B`: `62.69s`；`-O -B`: `74.58s`）與 `unplug` 15 階段物理拔除（`-O -B`: `46.17s`）全數通過，`0 ResourceWarning`、`0 SyntaxWarning` | 2026-12-12 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 本次變更多為 Core 2.0 內核契約補強（`@on_event(background_only=True)` 與 `core.env.list` JSON 欄位 `site_packages_uris`），供 Wave 2/3 下游模組消費 | `[跳過/免測]` | 2026-12-12 開發者顯式指示「跳過忙審 & P06 免測，直接結案」 |
