# 效能優化閉環總驗收報告 (Performance Loop Summary)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：`python yscb.py aw plan check` 將嚴格核驗 ① 宿主入口檔零殘留 `YSCB_TEMP_LOOP_GOAL` 暫態錨點 ② §1 最終全量回歸驗收證據完備且無未解決之 Pending/Failed ③ §2 具累計量化成果與 KEEP Commit 清單 ④ §4 獲開發者確認後勾選單一二元裁決（`[驗收通過]` 或 `[退回重修]`）。

---

## 1. 最終全量回歸驗收證據 (Final Regression Verification)

- **長任務暫態目標錨點清理**：已完整移除根目錄 `AGENTS.md` 中之 `<!-- === YSCB_TEMP_LOOP_GOAL BEGIN/END === -->` 區段；`git diff core_v2..HEAD -- AGENTS.md` 與 `git diff -- AGENTS.md` 皆為空（零殘留）。
- **全量回歸指令與結果**：
  - `python yscb.py dev check --all --strict`：**10/10 PASS**（0 fails, 0 warns）
  - `python yscb.py dev test vscode-support -j 2`：**21/21 PASS**（4881.0ms，Logical + Contract，`-W error::ResourceWarning`）
  - `python yscb.py dev test gdrive-workspace -j 2`：**28/28 PASS**（6323.0ms，Logical + Contract，`-W error::ResourceWarning`）
  - `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm test`：**15/15 PASS**（913.3ms，TypeScript 零錯誤，`assets/extension/dist/extension.js = 134,459 B < 200 KiB`，`bundle_manifest.json` 100% 同步）
- **測試不變性核查**：
  - 契約口徑為 `tests-strengthen-only`。執行 `git diff core_v2..HEAD -- yscb/source/vscode-support/tests/ yscb/source/gdrive-workspace/tests/ yscb/source/vscode-support/extension_src/test/` 負向差異掃描：**刪除行數 = 0**，既有有效斷言放寬／刪除計數 = **0**；純新增 +166 行防回歸測試（`vscode-support` Py 20 -> 21、TS 13 -> 15、`gdrive-workspace` 28/28 擴充 4 組防回歸斷言）。
  - Public API 簽名與外部業務語意 100% 不變。
- **隔離分支與差異摘要**：
  - 隔離分支：`perf/vscode-gdrive-loop`（切自基準 `core_v2` `29f0c97b`；未擅自合併或刪除分支）
  - `git diff --stat core_v2..HEAD`：**21 files changed, 1086 insertions(+), 720 deletions(-)**，嚴格收斂於 `yscb/source/vscode-support/`（14 檔）與 `yscb/source/gdrive-workspace/`（7 檔）；零碰觸他模組、`.vscode/settings.json` 與 `manifest.json` `version`。

---

## 2. 累計量化成果總覽 (Cumulative Quantitative Results)

- **迭代與收斂統計**：
  - 共執行 **4 波**（Wave 0 埋點不計入 ＋ Wave 1~3 滿上限 3 Waves，Wave 3 雙路零錨定盲眼終審全數回報 `REVIEW_STATUS: PASSED` 收斂停機）。
  - **KEEP：6 筆原子 Commit**｜**REVERT：0 筆**｜**反方事前攔截假陽性／高危項：4 項**（G4/G5/V4 局部/V5 局部）｜**Exit B 登記：4 筆**（`DA-01` ~ `DA-04`）。
- **核心指標前後對比（Step 0 基線 vs. 最終實測，1 warmup + 7 runs 中位數）**：
  - `rpc:gdrive-workspace.vscode_view`（`opted_in_files = 585 -> 586`）：P50 **107.76 ms -> 58.79 ms (-45.4%)**（獨佔單測 57.29ms / P95 368.88ms -> 65.58ms -82.2%），逼近 `gdrive-workspace.status`（52.98ms）物理下界。
  - `rpc:gdrive-workspace.vscode_status_bar`：P50 **8.41 ms -> 4.93 ms (-41.4%)**。
  - `vscode-support.sync --dry-run`（`projected_schemas=17, bridged=8, views=2`）：Task P50 **39.89 ms -> 36.20 ms (-9.3%)**（`StubBridge/DiscoverRoots` 1.74ms -> **0.65ms, -62.6%**）。
  - `vscode-support.status`：Task P50 **7.18 ms -> 6.38 ms (-11.1%)**（`StubBridgeStatus` 2.51ms -> **1.50ms, -40.2%**；`VerifyExtension` 3.86ms -> **1.08ms, -72.0%**）。
  - TS 端與運行期消除：**100% 消除** `daemonProfiling` 每 2s 無效重繪與隱藏態 log 目錄掃描、**100% 消除** Dashboard 展開確定性 2× double-fetch（每次省 ~57ms）、**100% 消除**上線 2s 全量重刷風暴與無關模組設定觸發之 40ms `vscode sync`；`buildContribDashboardHtml` 0.067ms -> **0.038ms (-43.3%)**；`dist/extension.js = 134,459 B`（< 200 KiB）。
  - **新增零開銷 Profiling 埋點**：20+ 個粗／中粒度 Span 全面解開 `Vscode/{StubBridge*,SchemaProjector,ExtSynthesizer,SchemasAndExtStatus}` 與 `Gdws/{VscodeView/*,VscodeStatusBar,VscodeDiagnostics,VscodeRefreshSnapshots/WriteSnapshots,StatusRoot,Status/*,Sync,PersistConflicts,Watcher/*}` 黑盒（零熱迴圈插樁）。
  - **實質 BUG 修復（9 項）**：Daemon 預建 `state.db` 致 `vscode_view` UNBOUND/rebind 炸毀 TreeView（P0）、局部目錄／`.` 同步衝突無法清除卡死 UI（P1）、403 有效未過期 Token 60s Watch 震盪（P1）、Core 快照 `source_task`/`resource_key`/`venv_group` 欄位錯配（P1）、`hsTimer` 無限重連迴圈＋port 校驗（P1）、`DaemonRefreshTracker` 並發上線預算洩漏＋`TASK_TIMEOUT` 錯誤碼失配（P1）、`open_git_diff` 阻斷已刪除檔（P1）、`run_sync` 過時未同步警告（P1）、`.breadcrumb` 右鍵 context 串汙＋Config Webview dispose 防護＋Dashboard dispose 可見性歸零（P2）。
- **保留之 KEEP Commit 清單**：
  1. `46ebc55c` — `perf(vscode-support,gdrive-workspace): add Wave 0 zero-overhead profiling spans`
  2. `e2cddaf5` — `perf(gdrive-workspace): single-pass vscode_view, DB reuse, UNBOUND/rebind guard, and dead code cleanup`
  3. `6ca4b68f` — `perf(vscode-support): fail-open config_changed filter, cut redundant VFS/SHA I/O, and drop stale sync warning`
  4. `c3d99351` — `perf(vscode-support): split profiling dedup/visibility gate, fix Core field mapping/RPC/tracker/git-diff bugs`
  5. `c48565ee` — `fix(gdrive-workspace): handle prefix/root conflict clearing and prevent 403 watch pause-resume loop`
  6. `7159655f` — `perf(vscode-support): eliminate dashboard double-fetch, fix concurrent startup tracker and timeout guard`

---

## 3. Deferred Audit (Exit B) 審計處置清單 (Exit B Disposition)

詳見 [deferred_audit.md](./deferred_audit.md)，共 4 筆項目供開發者裁決後續去向：

1. **`DA-01`（`vscode-support` 廢棄 TreeView 建構器／舊 Perf 讀取器／未渲染欄位與舊測試清理，~310 LOC）**：建議另立輕量 `aw.revision` 或記入 `TODO.md`，或維持現狀。
2. **`DA-02`（`vscode-support.sync` 中 4 筆 `core.*` 跨模組 RPC 批次化）**：建議維持現狀（`vscode sync` 屬低頻配置操作，36ms 體感已極快），日後 Core 若規劃中繼資料快照再併入。
3. **`DA-03`（`gdrive-workspace.status` 之 `core.space.files` 31ms 與 `git check-ignore` 9.8ms 外部下界）**：建議維持現狀，列為系統物理參考下界。
4. **`DA-04`（`gdrive-workspace sync` 收尾 `refresh_vscode_snapshots` 複用 `run_reconcile`）**：反方實證有寫前快照過時與簽名耦合風險，建議維持現狀（drop）。

---

## 4. 開發者驗收簽核 (Developer Acceptance Sign-Off)

> **嚴禁代理自行簽核**：請呈現 §1~§3 回歸證據、量化成果與 Exit B 清單給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [x] `[驗收通過]`：確認全量回歸全綠、不變性未破、暫態錨點已清除且量化成果達標，通過 `code.perf-review` 驗收（不含自動合併實驗分支或 `aw.close` 授權）。
- [ ] `[退回重修]`：驗收未通過，退回補齊回歸證據或修正效能／合規缺口。
