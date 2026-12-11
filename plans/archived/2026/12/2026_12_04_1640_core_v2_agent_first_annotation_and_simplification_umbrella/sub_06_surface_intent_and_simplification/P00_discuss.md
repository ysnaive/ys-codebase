# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Wave 6 (L5 `surface` 15 檔 + `core_v2/yscb.py`) 四層繁中意圖標註與確定性內部收斂 (sub_06)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依主計畫拓樸順序推進最後一波 Wave 6 (L5 `surface` 15 檔 + 啟動腳本 `core_v2/yscb.py` 共 16 檔)：完成 Agent-First 四層繁體中文無歧義標註，並依開發者全域指令「直接收斂確定性，非確定性皆先以保留門面收斂內部，先把所有模塊都跑一遍」完成確定性內部瘦身與子計畫結案。
- **核心目標**：
  1. **Step 1（已完成）**：完成 `core.surface`（`sdk`、`cli`、`bootstrap` 共 15 檔）與 `core_v2/yscb.py` 啟動器共 16 檔（`16` 份模組級 Docstring + `947` 個類別／函式／方法符號 = **`963` 個符號 100% 覆蓋**，Step 1 標註行數 `20,426 -> 21,374` LOC）之四層繁體中文無歧義意圖標註，經 `strip_docstrings` AST 比對驗證 **100% 執行語意等價**，且 `Gate 0` 禁用詞彙正則 **0 命中**。
  2. **Step 2 & Step 3（已完成）**：在 100% 保留公開 `__all__` 與四大活規格（`sdk.md`、`sdk_advanced.md`、`cli.md`、`composition_and_bootstrap.md`）前提下，執行 `SRF-01`～`SRF-08` 確定性內部瘦身（`21,374 -> 21316` LOC，最終 `959` 個符號），並完整整理 `SRF-C01`～`SRF-C05` 契約級候選供開發者統一審閱。
- **既有組件復用與查重 (Reuse Discovery)**：對齊 `sub_module_design/surface/*.md` 及 `tests/test_gate0.py` 對 `surface.sdk`、`surface.cli`、`surface.bootstrap` 與 `yscb.py` 單向依賴白名單（含 `_BOOT_DELEGATE_FNS` 延遲匯入例外）。
- **邊界排除 (Explicitly Excluded)**：保留所有公開門面與活規格不變；嚴禁破壞 `yscb.py` 零第三方依賴啟動自癒、DNS 釘選防 SSRF、4x3 安全審批閘門與 `WorkspaceKernel` 六域組裝回滾不變量。
- **架構影響範圍**：`core_v2/source/core/core/surface/{__init__.py, sdk/**, cli/**, bootstrap/**}` 與 `core_v2/yscb.py` 共 16 檔。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] Step 1 四層繁體中文無歧義標註驗收結果**：
  - 涵蓋 `surface` 15 檔與 `yscb.py` 共 16 檔、`963/963` 個模組／類別／函式符號 100% 繁中標註覆蓋，通過 AST `strip_docstrings` 等價性與 `Gate 0` 審查。
- **[P00:DR-02] Step 2/3 確定性內部收斂與契約級候選分流**：

### A. `【內部瘦身】` 已執行項目（`SRF-01`～`SRF-08`：100% 保留公開 API 與四大活規格）

| 編號 | 檔案與位置 | 目標符號 | 冗餘根因與收斂實作 |
| :--- | :--- | :--- | :--- |
| `SRF-01` | `sdk/client.py` | `_build_sdk_sandbox_env` | 單一呼叫點 1 行純轉發包裝 `return read_flight_log_env()`；直接於呼叫端內聯移除多餘跳轉。 |
| `SRF-02` | `cli/parser.py` | `_suggest_closest_command` | 僅供 `_raise_unknown_command_error` 單點呼叫之 3 行編輯距離輔助函式；內聯合併消除私有層級跳轉。 |
| `SRF-03` | `cli/entrypoint.py` | `main` 標準流 UTF-8 重設區塊 | 連續兩段對 `sys.stdout` 與 `sys.stderr` 完全對稱之 `TextIOWrapper.reconfigure` 樣板；合併為雙元素迴圈。 |
| `SRF-04` | `bootstrap/factory.py` | `WorkspaceKernel._effective_raw_env_locale` | 連續兩個 `if` 分支回傳完全相同之 `self._raw_env_locale_override if ... else None`；合併條件式消除重複分支。 |
| `SRF-05` | `bootstrap/factory.py` | `_LazyCliKernelSession.ensure_kernel` | `if profiler is not None:` 與 `else:` 分支重複撰寫 10 參數 `WorkspaceKernel(...)` 建構呼叫；改以 `nullcontext()` 合併為單一建構點。 |
| `SRF-06` | `bootstrap/system_module.py` | `_verify_space_cursor_owner_access` / `_verify_fs_ack_cursor_access` | 游標權限驗證手寫重複 4 分支字串前綴判斷，改復用同檔 `_is_caller_owned_cursor_name`；並內聯單點 1 行包裝 `_verify_fs_ack_cursor_access`。 |
| `SRF-07` | `core_v2/yscb.py` | `_reconfigure_utf8_standard_streams` / `_deploy_configurable_templates` | 合併 `stdout`/`stderr` 重複 UTF-8 重設區塊；移除 `_validate_zip_member_segments(out_rel)` 後永不可達之重複 `if not out_parts:` 拋錯死分支。 |
| `SRF-08` | `core_v2/yscb.py` | `_has_later_standalone_host_dir` | 單一呼叫點手寫索引迴圈；於 `_extract_host_dir_flag` 呼叫處收斂為具名語意清晰之 `any(...)` 生成器表達式。 |

### B. `【契約級調整】` 保留門面待開發者拍板項目（`SRF-C01`～`SRF-C05`）

| 編號 | 檔案與目標符號 | 跨領域引用統計 | 現況說明與後續門面整併建議 |
| :--- | :--- | :---: | :--- |
| `SRF-C01` | `sdk/advanced/__init__.py` 重匯出底層擴充符號（`MigrationRequest`、`YscbModule`、`TaskMetadata`、`BoundTask`、`LifecycleHooks` 等） | `ext=0` | 屬提供高階插件作者使用之官方進階門面（對應 `sdk_advanced.md`），雖核心內無外部模組依賴，建議維持獨立 `advanced` 分層或按插件實際需求精簡。 |
| `SRF-C02` | `cli/caller_mode.py`：`detect_caller_mode` | `ext=0` | `entrypoint.py` 直接呼叫 `detect_caller_environment` 同時取得 `mode`、`dialect` 與 `isatty`；此便捷函式列於 `cli.md`，後續可評估是否保留為外部測試便捷入口。 |
| `SRF-C03` | `cli/parser.py`：`extract_global_flags`、`resolve_cli_invocation` | `ext=0` (`tst=27/24`) | 生產路徑 `entrypoint.py` 直接組合預建樹與 `extract_contextual_global_flags` / `resolve_cli_invocation_with_tree`；兩組高階包裝供單元測試與獨立呼叫使用，已依 `cli.md` 保留。 |
| `SRF-C04` | `bootstrap/factory.py`：`ModuleProviderAdapter`、`open_sdk_child_dispatcher_pool` | `ext=0` | 僅於 `bootstrap` 組裝根內部與 SDK 子派發池註冊使用，列於 `composition_and_bootstrap.md`；後續可評估收斂為 `bootstrap` 內部私有符號。 |
| `SRF-C05` | `bootstrap/system_module.py`：45 組內建任務輸入 DTO 與 `TaskGroup` 類別（`SetDynamicSpaceInput`..`EnvTaskGroup`） | 多數 `ext=0` | 供 `CoreSystemModule` 宣告式反射與 `compile_tasks_index` 編譯 CLI 規格使用，目前已同步匯出於 `bootstrap/__init__.py`；後續可評估僅匯出 `CoreSystemModule`、`SystemKernelPort`、`SystemResultView` 與內核綁定函式。 |

### C. `【必留保命】` 關鍵安全與啟動防線（嚴禁誤刪）
- **單檔純標準庫啟動器防線（`yscb.py`）**：DNS 釘選與來源網段預算（`_PinnedHttpConnection` / `_SafeRedirectHandler` 防重綁與 HTTPS 降級）、Zip 解壓大小寫摺疊碰撞與特殊屬性攔截（`_BootstrapZipCollisionTracker`）、`init` / `self-update` 跨進程鎖與原子替換、以及轉交微內核前 `sys.path` 淨化。
- **CLI 4x3 安全閘門與組態損毀防降級（`cli/approval.py`、`cli/caller_mode.py`、`cli/entrypoint.py`）**：顯式 `YSCB_CALLER_MODE` 嚴禁於 Agent/CI/非 TTY 環境偽裝升級為 `HUMAN_TTY`；安全組態層損毀時強制 Fail-Closed 降級為 `NON_TTY`；飛行日誌落盤前強制抹除 `--approve` 權杖明文。
- **跨模組組裝根橋接輔助函式（`system_module.py` `_bind_system_kernel_internal` 等）**：供 `WorkspaceKernel` 在 `_InternalKernelBuildGuard` 保護下完成內核生命週期註冊與解綁，不觸發外部表面特權守衛誤判，必須保留。

## 3. 開放議題與確認紀錄

- [x] 已完成本波 Step 1 全量標註（100% AST 等價）與 Step 2/3 確定性內部收斂，依使用者全域授權指令標記為 `Confirmed`。
