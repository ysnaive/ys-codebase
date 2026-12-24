# 效能閉環與 2.0 首次大修掃蕩契約 (`perf_charter.md`)

> 計畫名稱：sub_02_v2_hardening_and_perf_loop  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：Confirmed  
> 模型：Unknown  
> 建立時間（UTC）：2026-12-23T19:50:45Z  
> 獨立分支：`feat/v2-hardening-and-perf`（起點 `core_v2 @ ca03ba2`）  

---

## 1. 三項專案前置自檢 (Pre-Flight Readiness)

- [x] **測試防護網**：`core_v2` 全 6 模組具備完整單元/E2E 回歸集（`dev test <mod> --all-scopes`）＋ `dev check --all --strict` ＋ `core_v2/_meta/verify_repo_meta.py` ＋ `aw compile`。階段 1 收尾將建立全綠基線。
- [x] **可重現效能剖析與量測能力**：以 `/workspace/_yscb_ABTest/v2/`（`yslib.net` 真實大倉，~50k symbols / 172 managed docs）搭配獨立腳本 `scratch/bench_v2.py` 執行預熱＋多輪中位數量測，並搭配 `--profile` / `perf/*.jsonl` 細粒度剖析樹。
- [x] **Git 隔離與乾淨工作樹**：已自乾淨提交 `ca03ba2` 切出獨立分支 `feat/v2-hardening-and-perf`（`.vscode/settings.json` 零觸碰且禁入 commit）；嚴禁合併回 `core_v2` 或 `git push`。

---

## 2. 授權範疇與雙軌不變性紅線

- **In-Scope**：`core_v2/yscb/source/{core,dev,ast,knowledge-db,agents-workflow,agents-workflow-coding}/` 與入口檔 `core_v2/yscb.py`，以及 `/workspace/_yscb_ABTest/harness/scripts/snapshot_and_reset.py`。
- **Out-of-Scope（絕對零觸碰）**：1.x 主線（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`、`.agents/**`、`CHANGELOG.md`、`.vscode/settings.json`）、`dev bump-*` / `dev release` / `git merge` / `git push`。
- **已獲開發者顯式授權項目**：
  1. 階段 1 完成已知 4 項確定性 Bug 修復與 `ast` CLI 選項擴充後落地乾淨基線 commit。
  2. 階段 2 先攻克實測三大熱點（① `core.watcher`/`ast.bg_sync`/`kdb.bg_sync`/`WriteTx`/`core.space.files`、② `kdb search`/`kdb docs check`/`aw plan check` 前景延遲、③ `Launcher`+`OpenSession` 啟動固定稅），隨後針對全 6 模組與 `core_v2/yscb.py` 執行地毯式掃蕩。
  3. **`core_v2/_meta` 明定 Bug 直修授權**：若掃描發現實作偏離 `core_v2/_meta/` 明定業務行為之確定性 Bug，允許於獨立分支直接修復並**新增**回歸測試（嚴禁刪除或放寬既有測試斷言），於 `experiment_log.md` 標註 `[BUGFIX @ _meta/<file>]`。
  4. **Exit B 分流**：凡觸及 `_meta` 未定義行為、Public API 破壞性變更或高風險設計取捨者，一律零改碼登記至 `deferred_audit.md`。
  5. **熱部署與壓測沙盒授權**：允許自主執行 `core_v2` 及 `/workspace/_yscb_ABTest/v2/` 之 `<mod>@build --force`（含兩段式 `--approve=<token>`）與 `aw release`；終檢收尾前將 `/workspace/_yscb_ABTest/v2/` 還原乾淨並更新無 `-wal`/`-shm` 之 `_db_baselines/v2`。

---

## 3. 停止條件與 KEEP/REVERT 門檻

- [x] **時間上限**：總執行時長達 **8 小時**（UTC 硬上限：`2026-12-24T03:50:45Z`）。
- [x] **連續收斂停機**：三大熱點與地毯式掃蕩期間，**連續 5 輪無有效 KEEP** 即停機進入終檢回歸。
- **KEEP 保留門檻**：
  - `[PERF]`：目標路徑多輪中位數改善 **≥ 5%**（或具顯著記憶體/I/O/O(N²) 複雜度降階且無副作用）＋ `dev check --all --strict`、`verify_repo_meta.py`、受影響模組 `dev test --all-scopes` 100% 全綠 → 立即原子 commit。
  - `[BUGFIX @ _meta/...]`：明確修復 `core_v2/_meta` 明定行為缺陷 ＋ 新增回歸測試且受影響模組 100% 全綠 → 立即原子 commit。
  - **REVERT**：未達門檻、收益在雜訊內或引入任何回歸 → 立即 `git checkout` 還原源碼並保留 `experiment_log.md` 失敗洞察。

---

## 4. 啟動簽核

- [x] `[授權啟動]` — 開發者已於 2026-12-23T19:50:45Z 顯式下達 `/goal` 啟動本次 8 小時長任務閉環。
