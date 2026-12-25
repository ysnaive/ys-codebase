### Dev Container / IDE 終端執行防呆指南

在 Dev Container 與 IDE Agent 控制平面下執行本倉 `yscb` CLI 指令時，遵循以下終端紀律：

1. **暖熱與冷啟動派發特性**：`yscb.py` 支援常駐 Daemon 熱派發（`warm`）與單次冷派發（`--cold`），一般查詢與檢核皆於百毫秒級完成；維護類與高危指令自動採冷派發隔離。
2. **同步等待門檻設定**：調用 `@{locale}("agent_tool.run_command")` 時建議給予充足同步等待餘裕（如 `WaitMsBeforeAsync: 10000`），避免容器冷握手或測試沙盒初始化被誤掛起至背景任務。
3. **Linux 容器 `virtiofs` 測試並發提醒**：於 Windows 宿主掛載之 `/workspace`（`virtiofs`）執行 `@{task}("dev.test")` 全量測試時，優先附帶 `-j 2` 以降低檔案系統並發 stat/WAL 競態；原生 symlink 測試於 Windows NTFS 或容器內 `tmpfs` 環境驗證。
