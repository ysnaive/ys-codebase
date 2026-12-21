# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 下游解鎖、運行時加固與結構純化 (`sub_07_core_hardening_and_refactor`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：針對 4 路獨立冷眼審計檢出之 Core 2.0 P0/P1 下游阻斷、運行時退化與結構債，拆分為 `sub_07`（Core）→ `sub_08`（AST）→ `sub_09`（Dev）三支單模組子計畫連續推進，並直接於 `core_v2/` 執行實機 dogfooding 測試。
- **核心目標**：於啟動 `agents-workflow 2.0` / `knowledge-db 2.0` / `vscode-support 2.0` / `gdrive-support 2.0` 前，徹底清零 Core 2.0 全部下游 P0 阻斷（FTS5、Config 本地遮蔽與 Schema 預設值、聯集空間與 `config://` 可見性、跨空間 `space.scan`、`core.compile_contracts` 讀源碼）、運行時退化（Watcher 輪詢節奏/忽略與 `patch_paths` 真增量、實證背景回收偵測、`WorkerMemoryHealthMonitor`）以及結構債（Domain 3 後門遷出、9 處 `WeakKeyDictionary` 清除與 `system_module.py`/`factory.py` 模組化拆分）。
- **既有組件復用與查重 (Reuse Discovery)**：
  - `WorkerMemoryHealthMonitor` 復用 v1 `server/master.py` 三維度演算法與 `core/foundation/proc.py` 既有頂層平台守衛 `ctypes` 控制柄。
  - Domain 3 後門遷出復用 `core/surface/sdk`（比照 `core/surface/cli.register_cli_kernel_factory`）與 `core/execution/runtime/services.py`（緊鄰 `active_step_invocation_scope` 與 `_HostDialectRegistry`）。
  - `ConfigStore` 預設層復用既有 `extract_json_schema_defaults()`（`core/metadata/config/matrix.py`）。
- **邊界排除 (Explicitly Excluded)**：
  - 不對 Tier 0 `core` 引入第三方 `watchdog` 依賴（維持純 stdlib）。
  - 不動 `module_slot.py` 之 Tier 0 `builtins.__import__` 機制，亦不拆分其餘 ~2,000L 次大檔。
  - 零觸碰 1.x 主線（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`、`AGENTS.md`、`.agents/**`）與 `.vscode/settings.json`。
- **架構影響範圍**：`core_v2/yscb/source/core/`、`core_v2/yscb.py`、`core_v2/_meta/sub_module_design/{foundation,execution,metadata,surface}/*.md`（同步活規格 1:1 校驗）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** **執行順序先結構後功能**：① 先放寬 Gate 0 同檔友元規則並移除 9 處同檔 `WeakKeyDictionary` → ② 將 Domain 3 (`metadata/contributes`) 29 個 Runtime/Surface 註冊表遷回 `surface/sdk` 與 `execution/runtime` 並修正 `YscbClient` 匯入順序陷阱 → ③ 拆分 `system_module.py`（6 檔）與 `factory.py`（5 檔）→ ④ 實作 Core P0/P1 功能與 `WorkerMemoryHealthMonitor`。
- **[P00:DR-02]** **Config 跨模組遮蔽與預設層策略 (`A2`)**：`_cfg_redact_merged_node` 僅遮蔽 Schema 標記為 secret（`writeOnly`/`x-yscb-secret`）或敏感鍵名之欄位，非機敏 `config.local.json` 覆寫回傳真值；`ConfigStore` 讀取路徑統一以 `extract_json_schema_defaults()` 作為最低預設層墊底。
- **[P00:DR-03]** **純 stdlib Watcher 與 `patch_paths` 真增量 (`C4`)**：維持零 `watchdog` 依賴，將預設 `effective_poll_interval_sec` 調為 `1.0s`（保留 `poll_interval_sec` 覆寫供測試加速）、前景忙碌讓步、補齊 `.yscb`/`.modules`/`.storage.local`/`.config.local`/`.snapshots`/`.mirror`/`.pytest_cache`/`__pycache__` 與 `yscb_root` 忽略清單，並修復 `SpaceScanner.patch_paths()` 支援新增檔、多入口與聯集空間真 $O(k)$ 增量且不對無快照空間急切全掃。
- **[P00:DR-04]** **聯集空間與 JIT 掃描開放 (`A3`/`A4`)**：同工作區非 `core` 模組允許讀取並 JIT 掃描聯集空間（`owner == ""`，排除 `gitignore`/`readonly`）與可見外部空間，且 `config://`（公開專案組態）不列入 `hidden_schemes`，維持 `config.local://` 與跨工作區嚴格隔離。
- **[P00:DR-05]** **直接 `core_v2` Dogfooding 實機驗收**：本子計畫起全面直接於 `core_v2/` 執行 `dev build core` → `install core@build` → `dev test core` 與 `verify_repo_meta.py`，不再額外拉取獨立 `/tmp` 環境；並獲特別授權連續推進 `sub_07` → `sub_08` → `sub_09`。

---

## 3. 開放議題與確認紀錄

- 開發者已確認採三支單模組子計畫（`sub_07`～`sub_09`）、同意全部推薦預設解（`[D1]`～`[D3]`），並下達 `/goal` 特別授權連續推進至 `sub_09` 實機驗收。
