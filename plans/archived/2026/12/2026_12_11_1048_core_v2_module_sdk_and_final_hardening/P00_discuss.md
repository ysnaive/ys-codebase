# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 模組公開 SDK 單向純淨拓樸引用、啟動器鎖檔原地回退與 @periodic 持久化收尾補強  
> 建立日期：2026-12-11  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Confirmed  
> 模型：Gemini 4 Neon (High)  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 Wave 1.2 封版複核歸檔後，針對 Core 2.0 進入 Wave 1.3（`dev 2.0`）與 Wave 2/3 下游移植前之最後細節，拍板執行 **C-1（模組公開 `sdk` 單向純淨拓樸引用）+ C-2（`yscb.py` Windows 鎖檔原地同步回退 + `contracts.py` `mod_` 大小寫對齊）+ C-3（`TODO-37` `@periodic` 持久化排程基準、長週期 Idle TTL 豁免與背景錯誤明細檢視）**。
- **核心目標**：
  1. **C-1（閉環 `TODO-36`）**：於 `execution.runtime`（`ProtectedModuleLoader` / `ModuleDescriptor` / `LocalModuleSlotRegistry`）與 `surface.bootstrap` 實作跨模組公開 `sdk` 之單向純淨拓樸匯入通道（`yscb.<mod>.sdk`），使下游模組無需重複手抄 DTO／`TaskRef`／`EventMetadata` 即可跨 Tier／跨 `.venv` 安全引用直接上游公開契約，同時維持私有實作物理隔離與 `DR-01` 單點派發。
  2. **C-2**：於 `core_v2/yscb.py` `_deploy_core_from_provider` 補齊 Windows `.modules/core` 遭句柄鎖定時之原地逐檔原子覆寫與異常回滾回退；同步將 `contracts.py:1718` `ModuleDescriptor.venv_group` 校驗對齊為大小寫不敏感 `lower().startswith("mod_")`。
  3. **C-3（閉環 `TODO-37`）**：於 `execution.daemon`（`PeriodicTriggerLoop`、`IdleTtlMonitor`、`WorkspaceDaemon`、`DaemonStatusSnapshot`）實作 `@periodic` 上次完成 UTC 時間戳原子持久化（`.cache/daemon/periodic_state.json`）、長週期任務（`interval > idle_ttl`）自動豁免 Idle TTL 停機，以及於 `DaemonStatusSnapshot`（`yscb daemon status`）唯讀暴露近期背景錯誤環形明細（上限 16 筆）。
- **既有組件復用與查重 (Reuse Discovery)**：
  - **C-1**：直接擴充既有 `ProtectedModuleLoader`、`_ScopedModuleFinder`、`_global_dunder_import`、`ModuleDescriptor` 與 `bootstrap/factory.py` 之 `ModuleManifest -> ModuleDescriptor` 轉接器（既有 `manifest.dependencies` / `manifest.optional` 與 `solver.py` 無環驗證直接復用，零另起平行模組載入器）。
  - **C-2**：對齊既有 `packaging/installer/deployer.py` 之鎖檔偵測＋同目錄寫入探針＋備份逐檔原子覆寫與回滾策略，精簡移植至單檔純標準庫 `core_v2/yscb.py`。
  - **C-3**：直接復用既有 `PeriodicTriggerLoop`、`IdleTtlMonitor`、`atomic_write_json` / `read_json_dict`、`DaemonStatusSnapshot` 與 `WorkspaceDaemon._bg_error_diags`，無須另建排程資料庫或背景執行緒。
- **邊界排除 (Explicitly Excluded)**：
  - 維持 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）精確零增減（不變更雙層 SDK 符號表）。
  - 嚴禁修改 1.x `ys_codebase/source/**`、`docs/**` 與工作區既定未追蹤異動 `.vscode/settings.json`。
  - 不納管 `C-4`（`TODO-32` `yscb diag` 與 `TODO-33` Daemon 活體鎖／佇列檢視）、`dev 2.0`（Wave 1.3 `TODO-35`）與 `vscode-support` IDE `.pyi` 投影（歸屬 Wave 2）。
- **架構影響範圍**：`core_v2/source/core/core/execution/{runtime,daemon}/`、`core_v2/source/core/core/surface/bootstrap/`、`core_v2/yscb.py`、對應活規格（`execution/{runtime,daemon}.md`）、`core_v2/tests/`、`plans/roadmap/TODO.md`、`CHANGELOG.md` 與 `core_v2/{handoff,ROADMAP}.md`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] C-1 命名空間與檔案約定（`yscb.<mod>.sdk`）**：
  - 採用階層虛擬命名空間 **`yscb.<mod_pkg>.sdk`**（`ModuleId` 連字號 `-` 正規化為 `_`，如 `from yscb.ast.sdk import AST_OUTLINE_REF, OutlineIn`、`from yscb.agents_workflow.sdk import ...`），對應模組目錄下 `sdk.py` 或 `sdk/__init__.py`（避開標準庫 `ast` 碰撞且不註冊全域 `sys.path`）。
  - 實作須妥善隔離宿主 `sys.modules["yscb"]`（例如測試環境或冷啟動進程已匯入 `core_v2/yscb.py` 作為啟動器模組時），由 `_global_dunder_import` 對業務模組之 `yscb.<mod>.sdk`（及其子模組）透明分流至受管虛擬命名空間，零碰撞且零污染宿主 `launcher_mod`。
- **[P00:DR-02] C-1 嚴格單向直接依賴 DAG、純契約守門與重載連動**：
  - 呼叫模組 `B` 僅允許匯入自身 `manifest.dependencies` 或已安裝之 `manifest.optional` 中**直接宣告**之上游 `yscb.<A>.sdk`（禁止跳層遞移引用與自引私有實作，循環依賴於載入期顯式阻斷）；同時支援 Tier 0 內核與 Tier 1 Worker 子進程雙端一致解析（經 `WorkerBootPayload` / `ModuleDescriptor` 傳遞直接上游 SDK 座標）。
  - **純契約憲法**：模組 `sdk.py` / `sdk/` 載入時套用嚴格匯入守門——僅允許匯入 Python 標準庫、`core.surface.sdk`、`core.foundation.{primitives,errors}` 與自身直接上游 `yscb.<dep>.sdk`；嚴禁匯入自身私有實作模組（如相對匯入 `..indexer`）或任何第三方 `pip_dependencies`，確保 100% 跨 Tier / 跨 `.venv` 安全。
  - **熱重載連動**：上游模組 `A` 重載或卸載時，連帶清理其公開 SDK 快取並沿反向依賴 DAG 失效受影響之下游槽位（對齊全域 `QUIESCE -> reload_all`），杜絕舊／新 class 身分漂移。
- **[P00:DR-03] C-3 `@periodic` 持久化、長週期 Idle TTL 豁免與背景錯誤明細（`TODO-37`）**：
  - 於 `.cache/daemon/periodic_state.json`（透過無連結 `atomic_write_json`）持久化每個 `@periodic` 任務上次完成之 UTC epoch 時間戳；Daemon 重啟載入時，若 `now_utc < last_done_utc + interval` 則等待剩餘秒數不重複重跑，若已逾期或無紀錄則於啟動就緒後立即排程補跑一次（時鐘大幅回撥則安全夾限防永遠不觸發）。
  - **Idle TTL 協調**：當存在至少一個已啟用之長週期任務且其 `interval > eff_idle_ttl`（排除測試短間隔 `interval <= eff_idle_ttl`，100% 保留 `RC-04`/`RC-05` 既有短 TTL 停機契約），Daemon 自動豁免 Idle TTL 停機（仍完全服從 `daemon stop`、`SIGINT`/`SIGTERM`/`SIGBREAK` 與 `QUIESCE`），並於 `DaemonStatusSnapshot` 如實反映 `idle_ttl_remaining_sec: None`。
  - **背景錯誤可觀測**：於 `WorkspaceDaemon` 維護獨立只讀環形緩衝（上限 16 筆，經脫敏）並暴露於 `DaemonStatusSnapshot.recent_background_errors`（同步呈現於 `yscb daemon status`），完全不破壞既有 `drain_background_errors()` 消費語意。
- **[P00:DR-04] C-2 `yscb.py` 鎖檔原地同步回退與 `contracts.py` 對齊**：
  - `core_v2/yscb.py` `_deploy_core_from_provider` 於 `target_dir`（`.modules/core`）目錄 `os.replace(target_dir, backup_dir)` 遭 `PermissionError` 時，啟動同目錄寫入探針、建立備份映射並逐檔原子覆寫（刪除多餘舊檔，異常時依備份回滾），確保 Windows 鎖檔下 `init --fix` / 核心自癒可安全收斂。
  - 同步修正 `core_v2/source/core/core/execution/runtime/contracts.py:1718` `ModuleDescriptor.venv_group` 檢查為 `self.venv_group.lower().startswith("mod_")`，與 `manifest.py:135` 保持 100% 一致。

---

## 3. 開放議題與確認紀錄

- 全部 4 項核心邊界（`[P00:DR-01]` ~ `[P00:DR-04]`）皆已由開發者於本輪確認拍板，無未決開放議題；分流為 **Full Track**（跨 `execution.{runtime,daemon}`、`surface.bootstrap`、`core_v2/yscb.py` 與活規格契約擴充）。
