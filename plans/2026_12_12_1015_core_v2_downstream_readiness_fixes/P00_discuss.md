# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 下游對接前置修復（背景脫鉤事件訂閱與 `core.env.list` 語意 URI 輸出）  
> 建立日期：2026-12-12  
> 所屬主計畫：獨立計畫（承接 Core 2.0 Wave 1.2 封版基線）  
> 狀態：Confirmed  
> 模型：Gemini 4 Neon (High)  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：分析 Core 2.0 從 `vscode-support`、`ast`、`knowledge-db` 三個下游視角的完備度後，開發者指示：「現在先擬定修復，暫時排除 `dev 2.0`，其餘問題先解決」。
- **核心目標**：在不破壞 Core 2.0 六域單向 DAG、53+38 雙層 SDK 精簡邊界與既有實體路徑安全遮罩的前提下，補齊下游模組對接前最後兩項內核接縫：
  1. **事件訂閱背景脫鉤派發（`@on_event(..., background_only=True)`）**：解決重型事件消費者（如 `knowledge-db` 之 ONNX 向量化）訂閱 `core.space_updated` / `ast.updated` 時，於前景 Turn 內同步排空（Steps 3~5）造成前景 CLI／SDK 請求被迫乾等之阻塞問題。
  2. **`core.env.list` 同倉語意 URI 輸出（`site_packages_uris`）**：保留既對非 `core` 模組與跨倉呼叫之實體路徑遮罩（`env_dir=None`、`site_packages_dirs=[]`），新增同倉可見之語意 URI 清單 `site_packages_uris`（`yscb.venv://<dirname>/...`），供 `vscode-support` 無須繞路即可精準投影所有活躍 Tier 1 `.venv` 之 `site-packages`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - **事件管線復用**：直接擴充既有 `core.execution.event`（`EventSubscriptionSpec` / `BoundEventSubscription`）、`core.execution.runtime`（`SubscriptionRouteSpec` / `RuntimeDispatcher`）、`core.execution.daemon`（既有 `_active_bg_turns` 背景 Turn 調度器與 `execute_event_turn`）、`core.surface.sdk`（`@on_event`）與 `core.surface.cli`（`tasks.index.json` 序列／反序列化），**零新增平行事件佇列或背景執行緒池**。
  - **環境列舉復用**：直接於 `core.surface.bootstrap.system_module.CoreSystemModule.env_list` 既有掃描邏輯內同步產出 `yscb.venv://` 語意 URI，零新增獨立任務或重複掃描。
- **邊界排除 (Explicitly Excluded)**：
  - **排除 Wave 1.3 (`dev 2.0`) 與 `TODO-35`**：`tasks.index.json` / `config.schema.json` / `contributes/_schema.json` 外部編譯工具鏈留待 Wave 1.3 處理（本計畫僅維持 `core` 自身 `compile_tasks_index` 契約同步）。
  - **排除重型模組 `READY` 後非阻塞背景預熱**：維持 `ContainerState.WARMING -> READY` 既有狀態機簡潔性，`knowledge-db` 重型 ONNX 模型採 lazy 載入 + BM25 即時降級。
  - **排除跨模組跨 `storage.local://` 唯讀資料交換權杖**：維持 `storage.local://` 嚴格模組隔離與 `64 MiB` RPC 硬上限，Wave 3 `ast -> knowledge-db` 全量同步改採游標分頁批次 `TaskRef` 拉取。
  - **排除動態專案級 `pip` 與跨模組外部 Python 解析器載入**：嚴守 `DR-04` 不可變 `.venv` 與 `ProtectedModuleLoader` 隔離憲法；`ast` 擴充語法改走獨立語法模組包 + `venv_group` 共置，外部解析器改由 `contributes/ast.json` 登記 `TaskRef` 經 `ctx.call` 調用。
  - **排除新增 `core.*` 強型別系統任務 DTO / `yscb.core.sdk`**：維持 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）精簡規模零膨脹。
  - **排除 1.x 主線異動**：`ys_codebase/source/**`、`docs/**` 與 `.vscode/settings.json` 全程零改動。
- **架構影響範圍**：
  - `core_v2/source/core/core/execution/event/`（`engine.py`）
  - `core_v2/source/core/core/execution/runtime/`（`contracts.py`、`dispatcher.py`、`module_slot.py`、`route_index.py`）
  - `core_v2/source/core/core/execution/daemon/`（`service.py`）
  - `core_v2/source/core/core/surface/sdk/`（`declarative.py`）
  - `core_v2/source/core/core/surface/cli/`（`index.py`）
  - `core_v2/source/core/core/surface/bootstrap/`（`system_module.py`）
  - 對應 Active Living Specs（`event.md`、`runtime.md`、`daemon.md`、`sdk.md`、`cli.md`、`composition_and_bootstrap.md`）與 `core_v2/tests/`（含 `Gate 0` 雙向校驗）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 訂閱端宣告 `@on_event(..., background_only=True)` 背景脫鉤語意**：
  - 預設 `background_only: bool = False`（100% 向下相容，對既有事件訂閱與無頭測試零副作用）。
  - **Daemon 熱態前景 Turn (`HOT_FOREGROUND`)**：命中 `background_only=True` 之訂閱者不於前景 Turn Steps 3~5 同步執行，而是保留完整 `RawEventRecord`（含 `CausalLineage` 防跨 Turn 環路）交由 Daemon 既有的背景 Turn 通道（納入 `_active_bg_turns`、受 `QUIESCE` / `DRAINING` / Idle TTL 統一管理）非同步派發，前景請求立即返回。
  - **Daemon 熱態背景 Turn (`HOT_BACKGROUND`)**：本就處於背景執行脈絡，直接於該背景 Turn 內依既有管線執行，避免重複轉發。
  - **冷模式 (`COLD`，無常駐 Daemon 或 `--cold`)**：不於前景同步執行 `background_only=True` 訂閱者，改為確定性略過並於 `event_diagnostics`（或結構化非致命診斷紀錄）留存可觀測紀錄，由下次 Daemon 啟動追平或開發者顯式執行對應指令完成追平。
  - **跨切面不變量約束**：`background_only` 屬性須全鏈路一致透傳至 `EventSubscriptionSpec`、`BoundEventSubscription`、`SubscriptionRouteSpec`、`@on_event` 與 `tasks.index.json`（舊版缺省鍵反序列化預設 `False`），且 `emit_imm` 仍保留明確規則（須於 P01/P02 釐清並覆蓋測試）。
- **[P00:DR-02] `core.env.list` 新增同倉可見之 `site_packages_uris` 並保留實體路徑遮罩**：
  - 維持 `env_dir` 與 `site_packages_dirs` 既有安全遮罩不變（對非 `core` 業務模組與跨倉呼叫回傳 `None` / `[]`，100% 保留 `test_surface_cli_e2e.py` 安全斷言）。
  - 新增 `site_packages_uris: list[str]` 欄位，格式為標準語意 URI（如 `yscb.venv://<dirname>/Lib/site-packages`、`yscb.venv://<dirname>/lib/python3.12/site-packages`）；**同倉呼叫（含 `core`、CLI 與同倉業務模組如 `vscode-support`）皆可見**，**跨工作區呼叫（`is_active_cross_workspace_call() == True`）仍嚴格遮蔽為 `[]`**。
- **[P00:DR-03] 鎖定 Core 2.0 憲法邊界（零破例擴充）**：
  - 確認 `kdb` 預熱採 lazy + BM25 降級、`ast -> kdb` 採游標分頁批次 `TaskRef`、`ast` 擴充語法採獨立模組 + `venv_group` 共置、外部解析器採 `contributes` 登記 `TaskRef` 回呼，以上皆屬 Wave 2/3 下游模組設計準則，不於 Core 2.0 開設內核特例或後門。

---

## 3. 開放議題與確認紀錄

- 2026-12-12：開發者經四題架構決策訪談全數拍板定案（`[P00:DR-01]` ~ `[P00:DR-03]`），明確排除 `dev 2.0`，鎖定本次計畫範疇為 Core 2.0 兩項精準內核補強；擬採 **Full Track**（涉及多域公開契約、Living Specs 1:1 對齊與 `Gate 0` / 雙模全套件驗證）。
