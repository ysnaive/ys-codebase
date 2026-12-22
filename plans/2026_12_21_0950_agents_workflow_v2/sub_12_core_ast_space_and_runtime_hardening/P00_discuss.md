# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 與 AST 2.0 零預設空間收斂與運行時 P0 真蟲加固  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Bug Fix  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依 `sub_11` Round 3 實機歷史重演 A/B 調研結果與架構盤點決議，收斂 `ast` 與 `core` 預設空間邊界，並根治實機抓出的兩大底層 P0 真蟲（`core.watcher` 因果閉環、`ast` 空庫大倉前景阻塞 139s 與搶占連坐 `transport_lost`）。
- **核心目標**：
  1. `ast` 模組零預設空間（移除 `ast/source` 預設綁定 `project://`，交由下游專案與模組按需貢獻），未配置空間時 L0 照常運作、L1 優雅回報引導。
  2. `core` 內建 `core/workspace` 改為 `watch=False`，避免下游編譯產物觸發整倉盲目監聽。
  3. 修復 `ast.bg_sync` 訂閱 `core.space_updated` 後重複呼叫 `ctx.spaces.scan` 引發的 `Event causal cycle detected: core.space_updated -> core.space_updated`。
  4. 修復 `ast` 空庫（`ast_gen == 0`）遇大倉（`pending_dirty > auto_sync_max_dirty_files`）時無視門檻強行前景同步阻塞，改為快速回報 `is_stale=True`（並由掃描事件自然喚起背景 `ast.bg_sync`）；同時於解析迴圈每檔檢查 `ctx.cancel_token` 以合作退出 `TASK_PREEMPTED`，防止搶占觸發 `worker_pool` 強殺造成 `Peer socket closed before CALL_RESULT.`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 沿用 `core.space` 既有的專案／模組貢獻機制（`config://core/contribute.json` + `config://ast/contribute.json`）與 `QueryNodesOutput`/`TraverseEdgesOutput` 既有 `is_stale` / `pending_dirty_files` 呈現契約。
- **邊界排除 (Explicitly Excluded)**：
  - 嚴禁觸碰 1.x 主線（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py` / `AGENTS.md` / `.agents/**`）與外部未提交檔（`.vscode/settings.json`、`core_v2/_meta/verify_repo_meta.py`、`core_v2/_meta/sub_module_design/knowledge-db/`）。
  - 調研步階命名與 `agents-workflow` UX 改進歸於 `sub_13`，不混入本子計畫。
- **架構影響範圍**：
  - `core_v2/yscb/source/core/`（`registry.py` 與測試）
  - `core_v2/yscb/source/ast/`（`contributes/`、`sdk.py`、`module_entry.py`、`ast_engine/{grammar_registry,sync_engine,engine,l0_service}.py`、`configurable/`、`README.md` 與測試）
  - `core_v2/yscb/config/ast/config.project.json`、`core_v2/_meta/sub_module_design/ast/ast.md`

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `ast` 零預設空間與 `core/workspace` 關閉自動監聽**：刪除 `ast/contributes/core.json` 之 `ast/source` 與 `ast/contributes/ast.json` 之預設 `spaces`，將 `AstConfig.default_spaces` 與 `AstContributesSpec.spaces` 預設收斂為 `()`；母倉明確對齊 `project/module_source`；`core/workspace` 改 `watch=False`。
- **[P00:DR-02] 大倉空庫不卡前景（方案 1）**：`_ensure_snapshot_ready` 統一遵守 `auto_sync_max_dirty_files` 門檻（含首次空庫 `ast_gen == 0`）；當 `space_gen == 0` 先行輕量 `ctx.spaces.scan` 取得真實 `pending_dirty`（常駐 Daemon 下同步觸發背景 `ast.bg_sync`），若超過門檻且未帶 `--sync` 則立即回傳 `is_stale=True` 不阻塞前景。
- **[P00:DR-03] 因果閉環根治與合作取消**：`ast.bg_sync` 以 `skip_scan=True` 呼叫 `sync_index` 杜絕 `core.space_updated` 自循環；`sync_index` / `_parse_dirty_files` / `L0Service.parse_files` 每檔與每批檢查 `ctx.cancel_token.raise_if_cancelled()`，確保 `ast:db` 搶占優雅回傳 `TASK_PREEMPTED` 不殺 worker socket。

---

## 3. 開放議題與確認紀錄

- [x] **確認 ①**：開發者已明確拍板 `ast` 零預設空間、`core/workspace` `watch=False`、方案 1 大倉非阻塞與開工授權 `/auto /goal`。
