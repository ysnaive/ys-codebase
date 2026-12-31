# 效能優化閉環總驗收報告 (Performance Loop Summary)

> **建立日期**：2026-12-31  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：依已簽核之 [batch_blueprint.md](../batch_blueprint.md) §3 批次授權條款，本子計畫於完成全套回歸、不變性核查與量化彙整後封存並併入母計畫 `aw.batch-review` 統一驗收（含 `DA-01`、`DA-02` Exit B 裁決）。

---

## 1. 最終全量回歸驗收證據 (Final Regression Verification)

- **長任務暫態目標錨點清理**：全程未寫入 `YSCB_TEMP_LOOP_GOAL`；實測 `git diff 74845c7e..HEAD -- AGENTS.md` 為空、`grep -n "YSCB_TEMP_LOOP_GOAL" AGENTS.md` 零命中，宿主入口檔零殘留。
- **全量回歸指令與結果（100% 全綠，合計 549/549 PASS，0 failed / 0 errors / 0 skipped）**：
  - `python yscb.py dev check --all --strict`：**10/10 PASS**（`total_files=376, fails=0, warns=0`）。
  - `python yscb.py kdb docs check --strict`：**PASS**（`gen=1850`, 託管文檔 `48` 篇, `errors=0, warns=0`）。
  - `python yscb.py aw compile && python yscb.py aw release --dry-run`：**PASS**（`artifacts=109, skills=31, written=0, unchanged=109, warnings=0`）。
  - `python yscb.py doctor --cold`：**`[OK]`**（Core Checks OK ＋ 7/7 Module Health Checks OK）。
  - 9 模組全量測試（`-j 2`）：`core --all-scopes` **203/203**、`dev` **89/89**、`agents-workflow` **69/69**、`ast` **65/65**、`gdrive-workspace` **44/44**、`vscode-support` **27/27**、`knowledge-db` **25/25**、`gcp-support` **15/15**、`agents-workflow-coding` **12/12**。
- **測試不變性核查（契約授權 `tests-strengthen-only`）**：
  - 掃描 `git diff 74845c7e..HEAD -- ':(glob)yscb/source/*/tests/**'`（9 份既有測試檔合計新增 `+2,911` 行，零碎片測試檔）：全部刪除行僅為 `core/tests/test_execution_core.py` 兩行**收緊**之斷言（`len(fp_calls) >= 1` → `fp_calls == [1]`）、`gdrive-workspace/tests/_fake_drive.py` 7 行 Python 3.11 `rmtree` 相容替換與 `test_reconciler.py` 2 行 import 擴展；**既有有效斷言 0 放寬、0 刪除，Public API 0 破壞**。
- **隔離分支與差異摘要**：
  - 分支：`refactor/full-repo-audit-20261230`；基準 Commit：`74845c7e`；最新程式碼 Commit：`a5c49108`。
  - `git diff --stat 74845c7e..HEAD`：`37 files changed, 6995 insertions(+), 1499 deletions(-)`，工作樹零暫存檔或死碼殘留。

---

## 2. 累計量化成果總覽 (Cumulative Quantitative Results)

- **迭代與收斂統計**：共 **20 輪**（執行時段 `2026-12-30T21:16Z` → `2026-12-31T00:55Z`，耗時 **3h 39m**，觸發「連續 2 輪無 `KEEP`」自然停機）：
  - **Phase 1（`profiling-hotspot`，R01–R06）**：**5 `KEEP`** / **1 `REVERT`**（R01 lazy import 僅位移開銷 <3%）/ **2 `Exit B`**（`DA-01`, `DA-02`）。
  - **Phase 2（原始碼直讀 Bug／潔淨度／測試審計，R07–R20）**：**12 `KEEP`**（7 筆真實 Bug／跨版本修復 + 5 筆高信噪比 `D1–D3`/`T-06` 重構）/ **2 `NO_FINDING`**（R19 298 生產檔二階反查 + R20 77 測試檔與跨模組接縫盲檢皆 0 候選）。
- **核心指標前後對比（Step 0 `74845c7e` vs. Final `a5c49108`，`perf_bench.py --warmup 1 --runs 5`）**：
  - **`B6 dev_check_all`**（`targets=10, files 374→376`）：`573.46 → 308.02 ms`（**-46.3%**；`Dev/CheckWalkAndAudit` `-83.8%`）。
  - **`B3a ast_grep_warm`**（`files 703→708, matches 108→117`）：`281.35 → 236.47 ms`（**-16.0%**，隔離二測 `224.63 ms / -20.2%`；`Ast/GrepScanFiles` `-90.2%`）。
  - **`B7 doctor_cold`**（`module_checks=7`）：`1557.57 → 1358.30 ms`（**-12.8%**；`gdws.health_check` `-78.6%`、`aw.health_check` `-74.6%`）。
  - **`B5 aw_compile`**（`artifacts=109, skills=31`）：`155.23 → 146.45 ms`（**-5.7%**；`core.config.inspect` `24× → 0×`）。
  - **`B1` / `B3b` / `B4`**：`470.23→479.38 ms`、`168.44→171.59 ms`、`210.62→217.00 ms`（雜訊範圍零退化）；`B2` 行程啟動波動下 `core.status` 內部耗時僅 `197.75 ms`。
  - **新增零開銷 Profiling 埋點**：`gdws.health_check`（`Status/BaselineUnion`）、`aw.health_check`（`HealthLoadManifest` / `HealthFastShortCircuit` + 5 子段）、`dev.check`（`WalkTree` / `AuditEntries` / `CheckManifest`）。
- **保留之 17 筆 KEEP Commit 清單**：
  1. `db0143e8` (R02): `gdrive-workspace` 離線 hash-miss 短路與 `_space_matcher.py` 批次空間比對
  2. `3511fb81` (R03): `agents-workflow` VFS 綁定 `_VfsGenState` 基底編譯與 `config.inspect` 記憶化
  3. `e3c264c3` (R04): `agents-workflow` `health_check` 埋點與 `fast_meta_fingerprint` 短路
  4. `cb808ac0` (R05): `ast` VFS 綁定無鎖有界 `GrepCache` 與 URI 收集優化
  5. `5d3161bd` (R06): `dev` `CheckWalkAndAudit` 埋點與 `DevCheckWarmCache` / `os.scandir` 快路徑
  6. `93729a6c` (R07): `core` `HotWorkerPool` 複用 `_GroupBootFlight` 指紋與 SDK 目錄消除雙重雜湊與 TOCTOU
  7. `1c1c3398` (R08): `dev/checker.py` 補齊 `S_ISREG` 過濾與 Win32 `st_ino == 0` 快取對齊
  8. `f3020df0` (R09): `dev/checker.py` 拆解 `check_single_module`（615L/8層 → 126L/4層）＋ 5× 非 `.py` 骨架收斂與 `T-06` 補測
  9. `ea01ce2f` (R10): `core/contract_compiler.py` 收斂 11× `cache_lock` 重複分支（`_build_compile_sdk_catalog` 9層 → 2層）
  10. `eea0eadb` (R11): `agents-workflow` 修復同 `ScopedVfs` 組態突變 `_VfsGenState` 中毒與 `release` 假新鮮鎖死
  11. `46fe0e20` (R12): `gdrive-workspace` 補強 `SyncSpaceFastMatcher` 空 `include`、`YscbError`、Win32 大小寫與 `yscb/` 守衛
  12. `ae3b6635` (R13): `ast` `_GrepCacheState.put_blob` 修復覆寫膨脹 FIFO 孤兒鍵與並發位元組漂移回復
  13. `f780390c` (R14): `gdrive-workspace` 改採單任務 `GcpTransport` 消除 Warm Daemon 跨任務舊憑證殘留
  14. `e5aef371` (R15): `gdrive-workspace` `poll_remote_periodic` 補齊 `enforce_rebind_fence` 封堵舊 Drive 輪詢
  15. `faef64fd` (R16): `gdrive-workspace/tests/_fake_drive.py` 修復 Python 3.11 `shutil.rmtree(onexc/onerror)` 跨版本相容
  16. `cddda455` (R17): `ast` `grep_service.py::execute_space_grep` 階段拆解（306L/7層 → 75L/3層）
  17. `a5c49108` (R18): `ast` `sync_engine.py::sync_index` 階段拆解（474L/6層 → 132L/2層）

---

## 3. Deferred Audit (Exit B) 審計處置清單 (Exit B Disposition)

詳見 [deferred_audit.md](./deferred_audit.md)，兩筆 Exit B 架構候選併入母計畫 [batch_summary.md](../batch_summary.md) 供開發者統一裁決：
- **`DA-01`（API 擴展 — Core 批次 `core.space.{files,scan,diff}` RPC 契約）**：預估可再降 `B4 kdb_docs_check` `-15~20ms` 與 `B3a ast_grep_warm` `-8~12ms`；建議處置：**轉入 `/roadmap` 或另立 `code.full` 計畫**。
- **`DA-02`（語意／併發契約 — `doctor --cold` 模組並行載入與 Tier-1 `ast` 延遲啟動）**：預估可再降 `B7 doctor_cold` `-150~250ms`；建議處置：**轉入 `/roadmap` 評估冷啟動並行模型**。

---

## 4. 開發者驗收簽核 (Developer Acceptance Sign-Off)

> 依已簽核之 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼授權，豁免本子計畫獨立停靠，併入母計畫 `aw.batch-review` 總驗收報告統一由開發者拍板。

- [x] `[驗收通過]`：確認全量回歸全綠（549/549 PASS）、不變性未破、暫態錨點零殘留且累計量化成果與收斂條件達標，通過 `code.perf-review` 驗收（依 `batch_blueprint.md` §3 批次授權封存並併入母計畫總驗收；不執行合併分支或 `git push`）。
- [ ] `[退回重修]`：驗收未通過，退回補齊回歸證據或修正效能／合規缺口。
