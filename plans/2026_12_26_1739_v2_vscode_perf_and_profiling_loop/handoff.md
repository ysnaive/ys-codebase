# 中斷現場凍結交接快照 (Handoff Snapshot)

> **凍結時間**：2026-12-27 01:16 UTC  
> **當前前沿步階**：`code.perf-review`（已停駐 `WAITING_APPROVAL`，等待開發者 `§4` 簽核）  
> **狀態帳本**：[plan.md](./plan.md)  

> **閱後即焚交接機制**：本檔專供跨對話交接暫存高密度上下文；新對話執行 `python yscb.py aw plan resume` 讀取後系統將自動焚毀清除本檔並推進至後續步階，請勿將長期規格僅留存於此處。

---

## 1. 當前進度與已完成事實 (Current Progress)

- **已落檔與通過步階**：
  - `code.perf-preflight` `[x]`（[perf_charter.md](./perf_charter.md) 簽核 `[授權啟動]`）。
  - `code.perf-run` `[x]`（[experiment_log.md](./experiment_log.md) 記滿 6 大波次／24 輪／25 筆 KEEP Commit／0 REVERT；[deferred_audit.md](./deferred_audit.md) 登記 9 筆 Exit B 條目 `EB-01`–`EB-09`）。
  - `code.perf-review` 產物 [perf_summary.md](./perf_summary.md) 已寫妥並通過 `aw plan check` 驗證（停駐 `WAITING_APPROVAL`，0 errors、0 `TEMP_GOAL_RESIDUAL`）。
  - 最終全量回歸全綠（**`274/274 Passed`**，含 `-W error::ResourceWarning`）：TS `11/11`、`vscode-support` `19/19`、`knowledge-db` `16/16`、`agents-workflow-coding` `7/7`、`agents-workflow` `39/39`、`ast` `58/58`、`dev` `75/75`、`core` 非 symlink 套件 `49/49`、`dev check --all --strict` `8/8 PASS`、`kdb docs check --strict --cold` `44/44` 0 errors、`aw compile` 0 warnings；`git diff core_v2..HEAD -- '*/tests/*'` 實證 0 刪除行（純增量 `tests-strengthen-only`）。
  - `AGENTS.md` 之 `YSCB_TEMP_LOOP_GOAL` 暫態區塊已完整清除（`git diff core_v2..HEAD -- AGENTS.md` 完全為空）；全部 7 個模組均已打包並熱部署 `@build`；變更已落於獨立分支 `perf/v2-vscode-profiling-loop`（切自 `core_v2` `2ee89b1b`）並推送遠端。
- **已解決之關鍵邊界**：
  - Wave 1 `vscode-support`（Py+TS）與 `aw` VS Code 整合層經 3 輪盲眼深審達 `P0_COUNT=0`。
  - Wave 2 採強制 `no-ast-kdb` 補齊全倉 7 模組零開銷 Profiling 埋點，揭露並攻克 `dev check --all`（`-91.0%`）、`vscode status`（`-33.3%`）、`kdb docs check`（`-33.1%`）、`core.status CreateKernel`（`-37.2%`，`Storage/Migrate` `-99.5%`）、`ast grep`（`-21.6%`）與多項次級真 BUG。

---

## 2. 未完事項與關鍵上下文 (Pending Items & Key Context)

- **未完成／進行中細項**：
  - 僅剩 [perf_summary.md](./perf_summary.md) `§4` 開發者最終驗收簽核（`[驗收通過]` 或 `[退回重修]`），以及開發者對 Exit B（`EB-01`–`EB-09`）、分支併回（`perf/v2-vscode-profiling-loop -> core_v2`）與 `aw.close` 結案歸檔之處置指示。
  - 另前序母計畫 `plans/2026_12_26_1335_vscode_support_v2_migration/` 目前維持 `PAUSED: aw.handoff#01`（`sub_01`–`sub_03` 均已 `CLOSED`），待本效能閉環收尾後可按開發者指示決定是否續作或結案。
- **踩坑與阻塞警示 (Gotchas & Blockers)**：
  - **嚴禁未獲開發者明示即自行勾選 `perf_summary.md §4`、自動合併分支或執行 `aw.close`／`plan archive`**。
  - Linux 容器 `/workspace` 為 Windows 宿主 `virtiofs` 掛載：`dev test` 必帶 `-j 2`；`core` 之 `os.symlink` / 非 UTF-8 目錄 / `chmod 0o555` 案例屬已知容器宿主限制（Windows NTFS 或 `tmpfs` 原生環境再跑全量 `core` 確認）。
  - 每次 `install <mod>@build --force` 會改寫 `yscb.config.json` 的 `installed_at` 時間戳；提交前勿誤 stage `yscb.config.json`。
- **壓縮脈絡與關鍵座標**：
  - 隔離實驗分支：`perf/v2-vscode-profiling-loop`（基準 `core_v2` `2ee89b1b`，25 筆 KEEP Commit：`21380683`..`10cced1b` + 收官 `717b21a1`）。
  - 待簽核簽核框：`plans/2026_12_26_1739_v2_vscode_perf_and_profiling_loop/perf_summary.md` `§4`（L96-103）。
  - 最高優先 Exit B 建議：`EB-01`（`yscb/config/core/contribute.json` 的 `module_source.exclude` 補 `"node_modules"` + `python yscb.py ast sync --rebuild`，可移除 63.7% AST 符號膨脹、縮減 `ast/index.db` ~170 MB 並再降 `ast grep` ~45ms）；其餘 `EB-02`–`EB-09` 詳見 [deferred_audit.md](./deferred_audit.md)。

---

## 3. 接手下一步明確指令 (Immediate Next Actions)

- **第 1 步重啟行動**：執行 `python yscb.py aw plan resume --model "<Model>"` 消費本檔恢復前沿至 `code.perf-review`，閱讀 [perf_summary.md](./perf_summary.md) `§1`–`§4` 與 [deferred_audit.md](./deferred_audit.md)，直接向開發者請示：① `§4` 裁決（`[驗收通過]` 或 `[退回重修]`）② `EB-01`–`EB-09` 處置 ③ 是否將 `perf/v2-vscode-profiling-loop` 合併回 `core_v2` 並以 `aw.close` 封口（及是否接續 `2026_12_26_1335_vscode_support_v2_migration`）。
