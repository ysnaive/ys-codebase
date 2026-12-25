## 4. 母倉測試執行與沙盒規範

- **兩階靶向跑測鐵律**：
  - **開發與除錯期間強制靶向跑測**：日常迭代以 `@{task}("dev.test") <module> -k <pattern>`（僅改測試碼可加 `--no-build --no-check`）單點重現與驗證，避免中途空耗全倉回歸。
  - **`code.p06` 最終回歸守門**：收尾前對受影響模組執行完整軌道回歸 `@{task}("dev.test") <module> --all-scopes`（內建強制 `-W error::ResourceWarning`）與靜態憲法全檢 `@{task}("dev.check") --all --strict`。
  - **跨平台 `virtiofs` / SQLite WAL 說明**：在 Linux 容器 `virtiofs` 掛載（`/workspace`）執行全量沙盒測試時，建議附加 `-j 2` 避免高並發 stat/WAL 競態；完整無跳過 symlink 與 Tier 1 模組終測統一於 Windows 原生 NTFS 或原生 Linux 檔案系統環境驗證。
- **測試歸戶與隔離基底**：
  - 模組測試集中於 `yscb/source/<module>/tests/test_<subsystem>.py`，繼承 `dev.testing` 之 `LogicalTestFixture` 或 `WorkspaceTestFixture`，並搭配 `@requires(...)` 與 `@e2e_test` / `@test_timeout(...)` 宣告軌道與隔離契約。
