# 目標對齊與決策討論 (Mode B Blocker Triage: Sandbox Locale Leak)

> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與問題定義 (Context & Problem Statement)

- **觸發原因**：Scope Creep / Out-of-Scope Pre-Existing Failure（`sub_01` 全量執行 `python yscb.py dev test core -j 2` 時，`test_surface_sdk.py::TestSurfaceSdk.test_wave12_sdk_extensions` 失敗；113/114 通過，與本次 URL 變更無關）。
- **5-Whys 根因鏈**：
  1. `test_wave12_sdk_extensions` 建立空白 `config/core` 與 `locales/zh.json` 之隔離工作區，預期預設語系鏈 `("zh", "en")` 回傳 `"你好世界"`，卻回傳未翻譯鍵值。
  2. 單獨執行該函式直接通過；透過 `YSCB_LOCALE=zh,en python yscb.py --cold dev test core -k test_wave12_sdk_extensions` 亦立即通過（100% 證實為環境變數污染）。
  3. 追蹤源碼：`core/surface/cli/entrypoint.py:L1642` 會將宿主工作區的 `core.locale` 寫入 `caller_env["YSCB_LOCALE"]`；而本倉 `yscb/config/core/config.project.json` 於先前提交 `fb210855` 由 `["zh", "en"]` 改為 `["zh-TW", "en"]`（且 `core` 刻意不做父語系猜測），導致宿主傳出的 `YSCB_LOCALE` 為 `nouns-antigravity,zh-TW,en`（不含 `zh`）。
  4. `core/execution/runtime/contracts.py::_build_run_process_env()` 會將 `ctx.caller_env` 透傳給 `ctx.run_process()` 子行程。
  5. `dev/tester.py::_build_worker_env()` 雖注入 `YSCB_TEST_SANDBOX=1` 建立隔離測試 Worker，卻未清除繼承自宿主工作區的 `YSCB_LOCALE`，導致任何配置非 `zh` 語系的宿主工作區皆會污染受測模組的隔離沙盒測試。

---

## 2. 決策紀錄與確認清單 (Decision Records)

- **Option A（推薦）**：擴張 `sub_01` 納入兩項小修正——(1) 於 `yscb/source/dev/dev/tester.py::_build_worker_env()` 顯式設 `env["YSCB_LOCALE"] = ""` 切斷宿主語系外洩（並補 1 條防洩漏單元測試）；(2) 將 `yscb/config/core/config.project.json` 之 `locale` 補齊為 `["zh-TW", "zh", "en"]` 讓本倉 `zh.json` 正常回退。
- **Option B**：僅於 `yscb/source/dev/dev/tester.py::_build_worker_env()` 設 `env["YSCB_LOCALE"] = ""` 並補測，不動 `yscb/config/core/config.project.json`。
- **明確排除邊界**：不改動 `core` 顯式語系鏈契約（維持不做父語系猜測，對齊 `core.md` §1）；不改動 `test_wave12_sdk_extensions` 既有斷言。

- **DR-S01-01（採納 Option A）**：擴張 `sub_01` 納入兩項修正：(1) 於 `yscb/source/dev/dev/tester.py::_build_worker_env()` 顯式注入 `env["YSCB_LOCALE"] = ""` 隔離宿主工作區 `core.locale` 外洩並於 `dev/tests/test_runner.py` 補測；(2) 將本倉 `yscb/config/core/config.project.json` 之 `locale` 補齊為 `["zh-TW", "zh", "en"]`。

- [x] 確認採納方案（Option A），回寫 `P02-05_auto.md` 並繼續完成 `sub_01` 驗證與 `P06` 閘門
