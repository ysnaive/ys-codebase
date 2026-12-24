# Exit B 待審計清單 (`deferred_audit.md`)

> 計畫名稱：sub_02_v2_hardening_and_perf_loop  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：Confirmed  
> 模型：Unknown  
> 說明：凡大修掃蕩與效能閉環期間發現、但涉及 `core_v2/_meta` 未定義行為、Public API 破壞性變動、或需開發者裁決權衡之候選項目，一律零改碼登記於此，留待終檢統一處置。

---

## 待審計項目

### [EXIT-B-01] ~~`core` CLI `Option` 長旗標別名機制（如 `ast find --kind` 作為 `--kinds` 別名）~~ **[RESOLVED]**
- **來源**：階段 1 檢視 `Neon Medium` 實測摩擦（模型自然猜測 `ast find --kind=class,interface,struct`）。
- **決議與處置**：經開發者討論確認不做 `--*` 長旗標別名系統（避免雙拼法並存歧義與介面發散），維持嚴格單一長旗標並於 `core/surface/cli/parser.py` 補上 `_raise_unknown_option_error`（複用 `difflib.get_close_matches` 輸出 `Did you mean '--kinds'?` 與 `--no-<bool>` 提示）及 `_cli_e2e_suite.py` 正負向回歸測試，實測 `ast find Foo --kind=class` 精準提示 `Did you mean '--kinds'?`。

### [EXIT-B-02] Windows 宿主 `virtiofs` 容器環境下 `dev test` 沙盒目錄位於 `core_v2/yscb/.cache/`（`virtiofs`）之環境限制
- **來源**：階段 1 執行 `core` `TestVfsStorageSpace` 與多進程冷啟動 `dev test` 時實證觀測。
- **現象**：本容器僅為 1.x `ys_codebase/.cache` 掛載 `tmpfs`，`core_v2/yscb/.cache` 位於 Windows 宿主 `virtiofs` 上，導致 `os.symlink`（6 處 `PermissionError`）、non-UTF-8 目錄名（1 處）失敗，且多組並行冷啟動 worker 密集建立/刪除 `-shm` 時仍有極低機率（~2–3%）撞上 `virtiofs` 宿主頁快取競態。
- **建議處置**：於 devcontainer / CI 設定比照 1.x 為 `core_v2/yscb/.cache` 掛載 `tmpfs`，或於 `dev test` 支援透過環境變數/組態將暫存沙盒導向本地原生檔案系統（如 `/tmp`）。

### [EXIT-B-03] ~~`core.execution.runtime` 門面急切匯入造成所有熱 CLI 指令固定啟動稅（~338ms）~~ **[RESOLVED]**
- **來源**：Round 6 前對 `yscb.py ast status` 執行 `python3 -O -B -X importtime` 實證剖析。
- **決議與處置**：經開發者核准採受控 PEP 562 方案——於 `test_core_architecture.py` 增設 `_ALLOWED_PEP562_FACADE_INITS` 白名單（8 個門面 `__init__.py`：`runtime`、`space`、`vfs`、`fs`、`config`、`contributes`、`sdk`、`cli`）與 `_LAZY_EXPORTS == __all__` 雙向校驗，並於 `core_v2/_meta/verify_repo_meta.py` 補上 `_get_facade_members` 維持 100% 活規格 1:1 簽名對齊（零放寬 `dev/ast_rules.py`）。實測熱 CLI `Launcher` 由 `593.9ms` 降至 **`484.3ms`**，`ast_status` 888.4→**724.0ms**、`ast_slice` 846.1→**725.5ms (min 703.7ms)**、`kdb_search_clean` 1,108.5→**991.6ms**、`kdb_docs_check_dirty1_md` 1,309.4→**1,198.2ms (11.43×)**、`aw compile` 872.1→**828.8ms**。

### [EXIT-B-04] ~~`core` `config.local` 非機密覆寫脫敏語意與舊 E2E 測試斷言不一致（`test_cli_obs_and_greenfield_group`）~~ **[RESOLVED]**
- **來源**：Phase 3 `core` 地毯式審計執行 `test_surface_cli_e2e_obs.py::test_cli_obs_and_greenfield_group`（`_cli_e2e_suite.py:8072`）複現失敗。
- **現象**：Commit `766f435`（`sub_07`）於 `core/metadata/config/matrix.py:1139` 刻意變更 `_cfg_redact_merged_node` 為「僅對 Schema 機密標記、點號私密鍵、敏感鍵名與內嵌機密字串遮罩，放行 `config.local` 非機密覆寫明文可見」，但既有 E2E 測試 `_cli_e2e_suite.py:8072` 仍斷言 `config set secmod endpoint '"https://local.override"' --local` 輸出必須包含 `[REDACTED]` 且不含 `local.override`。
- **處置結果**：經開發者確認屬測試斷言滯後偏差，已更新 `_cli_e2e_suite.py` 拆驗機密欄位（`api_token` 持續強制 `[REDACTED]` 且不外洩 `sk-live-999`）與非機密 `config.local` 覆寫（`endpoint` 於 `set`/`get`/`list`/`inspect` 放行明文可見），實跑 `dev test core --all-scopes --no-build --no-check -k "test_surface_cli_e2e_obs"` 與 `dev check core --strict` **1/1 PASS**。
