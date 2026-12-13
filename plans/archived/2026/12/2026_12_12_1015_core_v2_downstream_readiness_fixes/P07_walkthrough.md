# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 下游對接前置修復（背景脫鉤事件訂閱與 `core.env.list` 語意 URI 輸出）  
> 建立日期：2026-12-12  
> 所屬主計畫：獨立計畫（承接 Core 2.0 Wave 1.2 封版基線）  
> 狀態：Completed  
> 模型：Gemini 4 Neon (High)  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  1. **事件訂閱背景脫鉤派發（`@on_event(..., background_only=True)`）**：貫通 `event`、`runtime`、`daemon`、`sdk` 與 `cli`（`tasks.index.json`）全鏈路 `background_only: bool = False` 契約；Daemon 熱前景 Turn（含 `COALESCE` 與 `emit_imm`）將命中之 `background_only=True` 訂閱者封裝為定向 `DeferredBackgroundSubscriberBatch` 交由單飛背景排空佇列（支援 `UNORDERED` 折疊、`QUIESCE` 無損等待、`DRAINING` 收斂與跨 Turn `CausalLineage` 環路偵測）於獨立 `HOT_BACKGROUND` Turn 執行，前景請求立即返回不被重型訂閱者阻塞；熱背景直接內聯執行；冷模式先過濾並優先（早於 `DAEMON_ONLY` 跳過）確定性略過且記錄非致命 `ErrorCode.DAEMON_UNAVAILABLE` 診斷。
  2. **`core.env.list` 同倉語意 URI 輸出（`site_packages_uris`）**：保留既有對非 `core` 業務模組與跨倉呼叫之實體路徑遮罩（`env_dir=None`、`site_packages_dirs=[]`），新增同倉可見、跨倉嚴格遮蔽之 `site_packages_uris`（標準 `yscb.venv://<dirname>/...` 語意 URI），解鎖 `vscode-support` 零繞路投影活躍 `.venv` 路徑。
  3. **憲法紅線零破壞**：嚴守 `execution.runtime` 0 行匯入 `execution.daemon`、`execution.daemon` 0 行匯入 `execution.event`、控制面符號納入 `_FORBIDDEN_BUSINESS_RUNTIME_ATTRS`、`core.surface.sdk`（53+38 符號）精確不變，且 1.x `ys_codebase/source/**`、`docs/**` 與 `.vscode/settings.json` 全程零異動。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/execution/event/engine.py` | Modify | `BoundEventSubscription` 與 `EventSubscriptionSpec` 新增 `background_only: bool = False` 與 `require_pure_bool` 校驗 |
| `core_v2/source/core/core/execution/runtime/{contracts,module_slot,__init__}.py` | Modify | 擴充 `SubscriptionRouteSpec.background_only`、新增 `DeferredBackgroundSubscriberBatch`（含 `is_unordered` 與 `merge_with`）與 `DeferredBackgroundEventScheduler`，並納入 `_FORBIDDEN_BUSINESS_RUNTIME_ATTRS` 控制面封鎖 |
| `core_v2/source/core/core/execution/runtime/dispatcher.py` | Modify | 落地 `bind_daemon_background_event_scheduler`、`run_deferred_background_subscriber`、獨立 `is_daemon_host` 兜底背景佇列與 `run_event_step`/`_dispatch_immediate_event` 三態分流 |
| `core_v2/source/core/core/execution/daemon/service.py` | Modify | 持 `daemon.lock` 綁定 `_enqueue_deferred_bg_event`、停機解綁為 `None`，新增 `_deferred_ev_queue` 與單飛背景排空執行緒 |
| `core_v2/source/core/core/surface/sdk/{declarative,client}.py` | Modify | `@on_event(..., background_only=False)` 宣告支援與 `_parse_subscription_specs` 解析校驗 |
| `core_v2/source/core/core/surface/cli/index.py` | Modify | `CliSubscriptionSpec` 支援 `background_only` 序列化與向下相容預設 `False` |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | `CoreSystemModule.env_list` 新增同倉可見、跨倉遮蔽之 `site_packages_uris` |
| `core_v2/sub_module_design/{execution/{event,runtime,daemon},surface/{sdk,cli,composition_and_bootstrap}}.md` | Modify | 1:1 同步 6 份 Active Living Specs 契約與行為說明 |
| `core_v2/tests/{_boot,test_surface_sdk,test_runtime_daemon,test_surface_cli_e2e}.py` | Modify | 補齊 `background_only` 與 `site_packages_uris` 正負雙向與 E2E 驗證 |
| `CHANGELOG.md`、`core_v2/handoff.md` | Modify | 更新專案宏觀變更日誌與 Core 2.0 交接快照 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：受影響與憲法守門套件 100% 通過（`0 ResourceWarning`、`0 SyntaxWarning`）：`gate0`（`-B` `62.69s` / `-O -B` `74.58s`）、`unplug` 15 階段物理拔除（`-O -B` `46.17s`）、`surface_sdk`（`-B` `30.59s` / `-O -B` `39.84s`）、`runtime_daemon`（`-B` `72.44s`；`-O -B` 新增案例 `0.81s` + `quiesce` `12.31s`）、`surface_cli_e2e`（`-B` `987.75s`）。
- **實機 UX / 人工驗證**：`UX-01` 標定 `[跳過/免測]`（依開發者 2026-12-12 顯式指示跳過 Pre-UX 盲審並免測直接結案）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md`、`core_v2/handoff.md` | 已交付 | 追加本計畫發布摘要與最新交接狀態 |
| **中觀 (Meso)** | `core_v2/sub_module_design/{execution/{event,runtime,daemon},surface/{sdk,cli,composition_and_bootstrap}}.md` | 已交付 | 6 份 Active Living Specs 通過 `Gate 0` 1:1 公開簽名與 DAG 雙向校驗 |
| **中觀 (Meso)** | `docs/**`（1.x 主線知識庫） | 免更 | 本計畫嚴格隔離於 `./core_v2/` 潔淨室，零異動 1.x 主線 |
| **微觀 (Micro)** | Core 2.0 受影響源碼 Docstrings | 已交付 | 公開契約與內部方法 Docstring 完整同步，無任何工單編號註解 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack、`git status` 零測試殘留。
- [x] **測試完整覆蓋**：新增正負雙向、黑箱與 E2E 測試 100% 歸戶既有子系統測試檔且全數通過，無放寬或跳過既有斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core-v2): add background_only event deferral and same-workspace env site_packages_uris
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：實機執行 `python yscb.py agents-workflow plan verify 2026_12_12_1015_core_v2_downstream_readiness_fixes` 驗證 100% Passed。
