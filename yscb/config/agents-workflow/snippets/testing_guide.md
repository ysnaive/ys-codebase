## 4. 母倉測試執行與沙盒規範

- **兩階靶向跑測與 `--all-scopes` 紅線**：
  - **開發與除錯期間強制靶向跑測**：日常迭代、修紅字或剛補寫完新測時，先以 `@{task}("dev.test") <module> -k <pattern> --no-check`（僅改測試碼可再加 `--no-build`）秒級單點驗綠，確認無 import／斷言筆誤後再跑模組回歸，避免中途空耗整包跑測。
  - **日常收尾採預設軌道，禁止無差別 `--all-scopes`**：日常開發與 `code.p06` 最終回歸一律使用預設軌道 `@{task}("dev.test") <module> -j 2`（執行 `Logical + Contract`，內建強制 `-W error::ResourceWarning`）搭配 `@{task}("dev.check") --all --strict`；**僅在大幅跨模組變動且牽涉該模組核心邏輯／業務契約改變時**，始得對該受波及模組執行靶向定點 `@{task}("dev.test") <module> --all-scopes -j 2`（嚴禁例行全倉或多模組通跑完整 E2E）。
  - **跨平台 `virtiofs` / SQLite WAL 說明**：在 Linux 容器 `virtiofs` 掛載（`/workspace`）執行沙盒測試時，建議附加 `-j 2` 避免高並發 stat/WAL 競態；完整無跳過 symlink 與 Tier 1 模組終測統一於 Windows 原生 NTFS 或原生 Linux 檔案系統環境驗證。
- **測試歸戶與隔離基底**：
  - 模組測試集中於 `yscb/source/<module>/tests/test_<subsystem>.py`，繼承 `dev.testing` 之 `LogicalTestFixture` 或 `WorkspaceTestFixture`，並搭配 `@requires(...)` 與 `@e2e_test` / `@test_timeout(...)` 宣告軌道與隔離契約。
