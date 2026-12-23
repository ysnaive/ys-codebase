# 存量測試集六大病灶判準與純化手冊 (Test Smells Rubric)

本參考手冊提供 @{skill}("test-audit") 盤點 `tests/` 目錄，以及下游交付流執行歸戶純化時之 **`T-01` ~ `T-06`** 六大測試病灶判準與雙層內聚整併程序（對齊 @{skill}("standards-testing") 六大鐵律，並搭配 @{skill}("manual-ast") 查證被測生產符號現況）。

## 1. 六大測試病灶體檢矩陣 (`T-01 ~ T-06`)

| 病灶編號 | 病灶名稱 | 判定特徵與典型反模式 | 處置與純化原則 |
| :---: | :--- | :--- | :--- |
| **`T-01`** | **虛假空殼與寬容放行斷言**<br>*(Vacuous & Lenient Assertions)* | 1. 待測核心本體被 Mock。<br>2. 僅以 `assertIsNotNone(res)` 或 `assertIn(rc, (0, 1))` 充數。<br>3. 以 `if found:` 包覆關鍵斷言，缺檔時靜默過關。 | 重寫斷言驗證真實副作用（回傳值、落盤內容或狀態遷移），並補齊負向非法輸入攔截斷言。 |
| **`T-02`** | **計畫名碎片檔與零碎重複初始化**<br>*(Fragmentation & Redundant Setup)* | 1. 以單次計畫、修復工單或日期命名測試檔（如 `test_fix_xxx.py`、`test_build_decoupling.py`）。<br>2. 同元件跨多檔重複建立沙盒，或同一 API 被拆散為大量單一屬性／單一斷言微型測試方法。 | 執行**檔案級 1:1 歸戶**至 `test_<subsystem>.*`，並同步執行**方法級內聚整併**，統一套用子系統 Fixture 後刪除碎片檔。 |
| **`T-03`** | **歷史墓碑與死代碼殘留**<br>*(Tombstones & Obsolete Tests)* | 1. 刪除舊 API 後殘留 `assertFalse(hasattr(cls, "old_api"))` 墓碑測試。<br>2. 持續測試已無呼叫者之棄用函式或死代碼。 | 徹底刪除墓碑測試與死代碼測試檔，維持測試集與現行生產代碼 1:1 精確映射。 |
| **`T-04`** | **跨層反向耦合與靜態文檔搜尋**<br>*(Cross-Layer Coupling & Doc Grep)* | 1. 底層模組單元測試反向匯入或 `patch` 上層選配業務模組。<br>2. 單元測試中 grep 靜態 Markdown 取代呼叫真實管線產出。 | 解耦跨層依賴使底層測試獨立全綠；改為呼叫真實編譯／驗證／業務管線驗收結構化輸出。 |
| **`T-05`** | **工作區狀態污染與漏清理**<br>*(Workspace State Pollution)* | 1. 測試直接寫入專案 `config/` 或工作區真實路徑。<br>2. 未使用隔離沙盒，或斷言失敗時漏執行清理。 | 強制隔離於沙盒／暫存目錄；所有清理動作置於 `tearDown` 或 `try...finally`，確保 `git status` 零殘留。 |
| **`T-06`** | **高風險負向邊界與核心契約漏測**<br>*(Missing Negative Coverage)* | 1. 僅測 Happy Path，缺非法傳參、損毀資料、權限不足或超時案例。<br>2. 核心公開 API 缺少例外型別與錯誤碼斷言。 | 針對核心公開 API 補齊邊界（`ET-XX`）與負向錯誤攔截案例。 |

## 2. 雙層內聚純化程序 (File-Level & Method-Level Consolidation)

1. **檔案級 1:1 歸戶**：盤點所有測試檔並建立「現有測試檔 → 目標 `test_<subsystem>.*` → 病灶編號 → 保留／整併／刪除」映射表，置於 `R{NN}_test-audit.md` 供開發者核定。
2. **方法級內聚整併**：
   - 將分散於多檔、針對同一公開 API 的多個單屬性／單斷言微型測試，合併為語意連貫之**完整情境測試方法**（涵蓋前置狀態、主流程副作用與關鍵不變量），保留清晰的子測試標題或 `subTest` 區分邊界。
   - 收斂重複的沙盒初始化、Fixture 建構與共用斷言輔助，杜絕純粹複製貼上形成的臃腫單檔。
3. **零殘留驗證**：移除舊碎片檔後，於 `@{locale}("agent_tool.run_command")` 跑通全量回歸並核對 `git status --short` 確認零多餘殘留檔案，確保總有效覆蓋面不降反升。
