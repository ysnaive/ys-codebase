# 中斷現場凍結交接快照 (Handoff Snapshot)

> **凍結時間**：2026-12-26 17:34  
> **當前前沿步階**：`aw.handoff#01`（原狀態：`IDLE 3/3`，`sub_01`～`sub_03` 全數 `CLOSED` 並已提交 `core_v2` `977061a7`）  
> **狀態帳本**：[plan.md](./plan.md)  

> **閱後即焚交接機制**：本檔專供跨對話交接暫存高密度上下文；新對話執行 `python yscb.py aw plan resume` 讀取後系統將自動焚毀清除本檔並推進至後續步階，請勿將長期規格僅留存於此處。

---

## 1. 當前進度與已完成事實 (Current Progress)

- **已落檔與通過步階**：
  - `sub_01_vscode_support_v2_core`（`CLOSED 9/9`，commit `eaa802a7`）：Core 2.0 擴充點與 `vscode-support 2.0` Python 靜態投影器＋路線 A 本地 TS 擴充骨架落地。
  - `sub_02_core_daemon_monitor_and_rollout`（`CLOSED 9/9`，commit `301445d6`）：Core Daemon 全遙測、VS Code Settings 風格雙層 Config GUI、`hidden_modules`、品牌圖示（`yscb-icon.png` / `yscb-activity.svg`）、`core` 預設 `idle_timeout_sec=600.0`、`dev-mod-vscode-support` 攔截技能與母倉 `.vscode/settings.json` 2.0 接管。
  - `sub_03_aw_vscode_integration`（`CLOSED 9/9`，commit `977061a7`）：Core 狀態列 0px 固定 `<icon> YSCB` 與 `RELOAD` 修復、`Modules & Config` 置底、`views[].when: "!yscb.hidden.<owner>"` 零重載隱藏 foldout、`ViewNodeCommand.preview` Markdown Preview、`agents-workflow` 軟依賴文件結構 `Workflow & Plans` 視圖（版型 B＋日期前綴裁剪）＋純唯讀前沿 `YSCB Active Plan Gates` 診斷＋離線快照、`YSCB Console & Live Activity Stream`（方案 A，`dist/extension.js = 78,788 B`）以及方案 B 提案入庫 `plans/roadmap/vscode_daemon_live_stream.md`。
- **已解決之關鍵邊界**：
  - 遠端跨模組設計參考分散實施，不一次綁死全模組；`agents-workflow` 僅採 `"optional"` 依賴 `vscode-support >= 2.0.0.0`，無 `status_bar` 膠囊、無 AI 工作流轉態誤擊按鈕。
  - 雙模組最新 `@build`（`vscode-support@build`、`agents-workflow@build`）已熱部署、`vscode sync`（`views=1`）完成、`kdb docs check --strict --cold` 44 篇託管文檔 0 errors / 0 warns；工作樹於 `core_v2` `977061a7` 乾淨（僅本交接變更未提交）。

---

## 2. 未完事項與關鍵上下文 (Pending Items & Key Context)

- **未完成／進行中細項**：
  - 本傘計畫暫停原因：開發者先切換進行新一輪 `code.perf-loop` 效能與多軸體檢。
  - 本傘計畫後續候選子計畫（尚未立項，待復工後與開發者確認優先順序）：`knowledge-db`（文檔樹／詞典／D1-D4 Problems 診斷）、`ast`（索引狀態／大檔熱點／符號概覽）、`dev`（模組開發與測試整合）、`agents-workflow-coding`（若有額外需求）；以及全部完成後之傘計畫 `aw.close` + `archive`（大路線尚有 `gdrive-support` 重構 → CI → 併回 `main`）。
- **踩坑與阻塞警示 (Gotchas & Blockers)**：
  - 修改 `vscode-support/sdk.py` 後（例如新增 DTO 欄位）須**先** `dev build vscode-support && install vscode-support@build --force` 更新本機 `.modules/vscode-support/`，再跑依賴該 SDK 的下游模組（如 `agents-workflow`）沙盒測試，否則下游沙盒會讀到舊版 `sdk.py`。
  - 修改 `extension_src/src/*.ts` 必跑 `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test` 同步更新 `assets/extension/dist/extension.js`（`< 200 KiB`）與 `bundle_manifest.json`；若有新增純 Node 測試檔必同步加入 `extension_src/build.mjs` 的 `pureEntries`。
  - `virtiofs` 容器下 `dev test` 建議帶 `-j 2`；`install @build` 若剛改檔觸發 `ast.bg_sync` 偶遇短暫 `daemon_busy` 重試一次即可通過。
  - 本傘計畫新增 `handoff.md` 與 `plan.md` 凍結紀錄**尚未 `git commit`**；若要切換乾淨工作樹開新實驗分支進行 `code.perf-loop`，請先確認是否先提交本凍結點或直接於新分支帶入。
- **壓縮脈絡與關鍵座標**：
  - `yscb/source/vscode-support/sdk.py`（L70-250：`ViewProtocol v1`、`ViewNodeCommand.preview`、`VSCODE_EXTENSION_POINTS`）
  - `yscb/source/vscode-support/vscode_support/ext_synthesizer.py`（視圖排序 `Daemon & Runtime` → 貢獻視圖含 `when: "!yscb.hidden.<owner>"` → `Modules & Config` 置底、`tasks.index.json` 動作元資料合成）
  - `yscb/source/vscode-support/extension_src/src/activityConsole.ts`（`YSCB Console` EOF `PerfLogTailer`、`ConsolePidTracker`、`[ SDK ]` / `[HOT] ` 等寬格式化）
  - `yscb/source/agents-workflow/agents_workflow/vscode_providers.py`（下游模組接入範本：無頭回退 DTO + 純唯讀視圖／診斷 + 離線快照）
  - `plans/roadmap/vscode_daemon_live_stream.md`（方案 B Core Daemon 實時推播儲備提案）

---

## 3. 接手下一步明確指令 (Immediate Next Actions)

- **第 1 步重啟行動**：執行 `python yscb.py aw plan resume -p 2026_12_26_1335_vscode_support_v2_migration --model "<Model>"` 消費本凍結快照回到 `IDLE`（3/3），隨後與開發者確認下一個要接入 `vscode-support` 的目標模組（如 `knowledge-db` / `ast` / `dev`）並以 `python yscb.py aw plan add aw.sub-plan@<slug>` 立項 `sub_04`，或確認本傘計畫已滿足需求後執行 `aw.close` 結案。
