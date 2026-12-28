# 延後審計清單 (Deferred Audit — Exit B)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

> **Exit B 分流紀律**：凡於 `code.perf-run` 剖析中發現之高收益優化機會，若其作法會觸及底層業務邏輯、語意契約、Public API 或既有測試斷言，**嚴禁於閉環內修改代碼**，須立即登記於本文件並轉往下一個合規熱點；留待 `code.perf-review` 統一由開發者裁決後續去向。若全程無 Exit B 項目，請於下方明載「無待審計項目」。

---

## 1. 待審計總覽表 (Deferred Audit Summary)

| 編號 | 類別 | 目標模組 / 符號 | 實測熱點摘要 | 觸及不變性原因 | 預估效益 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| DA-01 | 測試調整 / 導出清理 | `vscode-support`：`viewCoordinator.ts::buildDaemonRuntimeNodes`、`offlineStore.ts::readRecentPerfLogs`、`dashboardWebview.ts::ttlPercent/ttlText/uptimeSub`、`safetyRouter.ts::resolveSandboxedUri(_allowNonExistent)` | ~310 LOC 廢棄 TreeView 建構器、舊日誌讀取器與未渲染欄位仍由舊單元測試鎖定 | 刪除或改簽名須移除／修改 `extension.test.mjs` 既有有效測試斷言，違反 `tests-strengthen-only` 紅線 | 精簡 ~310 LOC 死碼與舊測試維護成本 |
| DA-02 | 跨模組 API 擴展 | `vscode-support/vscode_support/{schema_projector,stub_bridge,ext_synthesizer}.py` ↔ `core` | `vscode-support.sync` 中 4 次 `ctx.call("core.*")`（`schema.inspect` ~8ms、`env.check` ~4.7ms、`config.get` + `uri.list` ~1.2ms）佔總耗時 ~35–46% | 須於 Out-of-Scope 之 `core` 模組擴充合併／批次只讀查詢介面 | 預估可減少 `vscode sync` 10–15ms |
| DA-03 | 跨模組／外部進程限制 | `gdrive-workspace`：`reconciler.py::scan_local_workspace` (`core.space.files`) 與 `git_probe.py::resolve_branch_keys` (`git check-ignore`) | `gdrive-workspace.status`（53–57ms）中 `core.space.files` 佔 ~37ms（65%）、`git check-ignore` 佔 ~9.8ms（17%） | `core.space.files` 屬 Out-of-Scope 之 Core Space 引擎；自寫 `.gitignore` 或跨呼叫快取會破壞 Model B+ 路由正確性 | 屬架構上限，若未來 Core 提供唯讀索引快取可再縮短 ~25–30ms |
| DA-04 | 語意耦合與過時風險 | `gdrive-workspace`：`module_entry.py::_run_sync_internal` 收尾 `refresh_vscode_snapshots` vs `reconciler.py::run_reconcile` | 寫入型 `sync` 收尾重跑一次離線快照（熱 `hash_cache` 下約數十 ms，遠低於遠端 Drive RTT） | `run_reconcile` 在 pull/delete/quarantine 變更**前**掃描 `local_files`、`req.paths` 下剪枝略過雜湊，且回傳簽名被既有測試解包；強行複用易致快照過時與高耦合 | 收益低（僅影響非 dry-run 寫入 `sync` 尾端），建議維持現狀 |

---

## 2. 詳細條目 (Detailed Entries)

### DA-01：`vscode-support` 廢棄 TreeView 建構器、舊 Perf 讀取器與未渲染 Payload 欄位清理
- **目標模組 / 符號**：`yscb/source/vscode-support/extension_src/src/viewCoordinator.ts::buildDaemonRuntimeNodes`（含 `buildUriSpacesNode`/`buildLogShortcutNodes`，~283 LOC）、`offlineStore.ts::readRecentPerfLogs`（29 LOC）、`dashboardWebview.ts::DaemonDashboardPayload.{ttlText,ttlPercent,uptimeSub}`、`safetyRouter.ts::resolveSandboxedUri` 第 3 參 `_allowNonExistent`
- **實測瓶頸證據**：`sub_04` 全面改用 Dashboard WebviewView 後，上述函式在生產碼皆為 0 呼叫，僅存於 `extension.test.mjs:142,149,150,501,595,609,647,655,656,1215` 之既有單元測試。
- **為何觸及不變性（Exit B 依據）**：直接刪除會導致既有有效測試斷言失敗，違反本閉環 `tests-strengthen-only` 與導出簽名不變底線。
- **建議後續處置**：若同意清理，另開輕量 `aw.revision` 或 `code.iterate` 同步移除廢棄導出與對應舊測試。

### DA-02：`vscode-support.sync` 之 Core 多次子 RPC 批次化
- **目標模組 / 符號**：`yscb/source/vscode-support/vscode_support/{schema_projector,stub_bridge,ext_synthesizer}.py` 呼叫 `core.schema.inspect` / `core.env.check` / `core.config.get` / `core.uri.list`
- **實測瓶頸證據**：Wave 0/1 剖析實測 `vscode sync --dry-run`（~40ms）中 4 筆 `core.*` 內部任務佔 ~14–16ms（~35–46%）。
- **為何觸及不變性（Exit B 依據）**：涉及 Out-of-Scope 之 `core` 模組公開任務契約擴充。
- **建議後續處置**：維持現狀（`vscode sync` 屬低頻配置同步，40ms 體感已極快），或日後 Core 規劃中繼資料快照 API 時一併整合。

### DA-03：`gdrive-workspace.status` 之 `core.space.files` 與 `git check-ignore` 下界
- **目標模組 / 符號**：`yscb/source/gdrive-workspace/gdrive_workspace/{reconciler.py::scan_local_workspace,git_probe.py::resolve_branch_keys}`
- **實測瓶頸證據**：`gdrive-workspace.status`（53–57ms，`opted_in_files=586`）與 `rpc:gdrive-workspace.vscode_view`（優化後 57ms）剩餘 80%+ 耗時由 `core.space.files`（~37ms）與單次批次 `git check-ignore`（~9.8ms，僅對跨分支歧義檔執行）構成。
- **為何觸及不變性（Exit B 依據）**：`core.space.files` 屬 Out-of-Scope Core 模組；`git check-ignore` 為 Model B+ 路由權威來源，自行解析或跨呼叫快取會引入語意漂移。
- **建議後續處置**：維持現狀，列為系統參考下界；若未來 Core Space 層新增只讀目錄快取則兩模組自然同步受惠。

### DA-04：`gdrive-workspace sync` 收尾 `refresh_vscode_snapshots` 複用 `run_reconcile` 結果
- **目標模組 / 符號**：`yscb/source/gdrive-workspace/module_entry.py::_run_sync_internal`、`gdrive_workspace/reconciler.py::run_reconcile`
- **實測瓶頸證據**：寫入型 `sync` 完成後 `refresh_vscode_snapshots` 會執行一次離線狀態掃描以更新 `vscode_view.json` / `vscode_status_bar.json`（不影響 `status` 或 `vscode_view` 輪詢）。
- **為何觸及不變性（Exit B 依據）**：`run_reconcile` 在 pull/quarantine/delete 寫入前掃描且於 `req.paths` 下剪枝，強行複用會使寫後快照過時且須變動內部回傳簽名（既有測試直接解包）。
- **建議後續處置**：維持現狀（安全正確優先於數十 ms 寫入收尾）。
