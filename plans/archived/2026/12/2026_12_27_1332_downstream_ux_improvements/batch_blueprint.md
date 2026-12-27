# 批次子計畫藍圖與授權契約 (Batch Blueprint)

> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

> **批次自治紀律**：本藍圖獲開發者簽核後，須**先執行 `python yscb.py aw plan check --auto` 過站推前沿至 `aw.batch-review`**，再透過 `python yscb.py aw plan insert aw.sub-plan@<s1> ... --auto` 插隊執行並由中繼子計畫各自自治選用合適工作流；各中繼子計畫仍須通過自身全套必要驗證與門禁，僅豁免中繼人工簽核停靠，最終統一收斂至 `aw.batch-review` 總驗收。

---

## 1. 批次總目標與範圍邊界 (Batch Goal & Scope)

- **批次總目標與驗收準則**：依據純下游視角規格書 [downstream_ux_spec.md](./downstream_ux_spec.md) 與決策紀錄 [discuss_downstream_ux_spec.md](./discuss_downstream_ux_spec.md)（`DR-01` ~ `DR-08`），分 5 個依賴有序之子計畫完整落地 YSCB 2.0 下游專案 UX 提升：
  1. 達成 Day-0 `git clone`/`init` 與常規 `restore`（`core.restore_default`）零審批順暢同步，並於 `yscb.py` 建立 3-stat 快路徑 + 6 小時週期懶驗證自動還原閘門。
  2. 消除錯誤路徑失明、事件吞錯與離線漂移無補追（Core Daemon 開機雜湊補追、`aw` `auto_sync=True` 與純唯讀 `check_release_freshness`、`vscode status` 真實漂移比對）。
  3. 建置 Core 第 5 內建擴充點 `health_checks` 與兩階段 `python yscb.py doctor`，全體下游模組註冊自身純唯讀探針（嚴守 **全模組微內核零領域偏見** `DR-08`），並於 `dev check` 守門 `manifest.json:onboarding` 指令真實性。
  4. 補齊 `ast`、`knowledge-db`、`gcp-support`、`gdrive-workspace`、`agents-workflow`、`agents-workflow-coding`、`vscode-support` 與 `core` 細部 DX 與雙層文檔（下游隨包手冊／根 `README.md` 與母倉 `docs/`）。
  - **統一總驗收門檻**：全倉 `dev check --all --strict` 0 fails / 0 warns、所有異動模組 `dev test <mod> --all-scopes -j 2` 全綠且 0 `ResourceWarning`、`kdb docs check --strict` 全綠、`aw compile` + `aw release` 0 errors / 0 warnings、實機 `python yscb.py doctor` 端對端驗證通過，且 `.vscode/settings.json` 維持未暫存、`yscb.config.json` 維持乾淨。
- **既有資產查重與復用**：復用 Core `gated_allow_rules`、`PollingDirectoryWatcher` + `config_watch_roots`、`EnvHealthProbe.check_quick`、`aw._try_short_circuit_release`、`dev` `CompileContractsOutput.tasks_index`，以及各模組既有被動攔截手冊（`dev-mod-*`）。
- **明確排除邊界 (Out-of-Scope)**：嚴格排除 ① VS Code 跨模組視覺接入（`ast`/`kdb`/`gcp`/`gdrive` 之 `contributes/vscode-support.json`）；② 阻塞式 `pre_cli_dispatch` Veto 鉤子；③ 獨立 `yscb.lock`；④ `ast` 調高 `auto_sync_max_dirty_files=5` 或空庫無條件建庫；⑤ 跨大版本自動升級；⑥ 恢復 `gdrive-workspace` `gdws` 別名。

---

## 2. 子計畫拆解與依賴拓撲 (Sub-Plans & Dependency Topology)

| 順序 | 子計畫 Slug | 預定工作流 | 交付目標摘要 | 前置依賴 |
| :---: | :--- | :--- | :--- | :--- |
| 01 | `core_env_and_cli_ux` | `code.full` | `yscb.py` 雙觸發懶驗證印記（3-stat 快路徑 + 6hr 週期）與受控自動還原；`core` 內建 `gated_allow_rules`（`core.restore_default`）；未知指令早退漂移提示＋退出碼 `3`；人類終端印 `event_diagnostics`/`teardown_diagnostics`；`status`/`daemon status` 揭露壞 `.venv`、`spawn_probe` 與 `degraded_modules`；Daemon 開機離線雜湊補追；`core` 自癒與 `.venv` 進度條及控制面 `remediation`；同步 `docs/core/` 與隨包文檔。 | 無 |
| 02 | `core_health_checks_and_doctor` | `code.full` | Core 新增第 5 內建 Contributes 2.0 擴充點 `health_checks`（`BUCKET_BY_DONOR`、Domain 1 純型別、強制同模組 `SAFE` + 非互動 + 無突變）與兩階段 `python yscb.py doctor`（`--json`/`--remote`/`--strict`，預設純本地零網路）；`dev check` 新增 `manifest.json:onboarding` 指令真實性守門（消費 `CompileContractsOutput.tasks_index`）與 `dev` 選配 `health_checks` 探針；同步 `docs/core/`、`docs/dev/` 與隨包文檔。 | `core_env_and_cli_ux` |
| 03 | `aw_and_vscode_sync_ux` | `code.full` | `agents-workflow` 新增 `auto_sync: bool = True`（含首次自動重釋出）、修復事件吞錯並持久化失敗診斷、抽離純唯讀 `check_release_freshness`（補 `locales/{lang}.json` 與動態空間驗整）、修 `_inject_managed_block` 缺 `END` 防重複與 `target` 雙重觸發、計畫引擎與多宿主 DX 補齊、註冊 `health_checks` 並對接 `context-init`；`agents-workflow-coding` Fix Hint URI 轉相對路徑；`vscode-support` 修正 `vscode status` 渲染模式與真實漂移比對、事件報錯、首同步引導、補 `onboarding` 與 `health_checks`；同步雙層文檔並 `aw release`。 | `core_health_checks_and_doctor` |
| 04 | `ast_and_kdb_downstream_ux` | `code.full` | `ast` 維持 `auto_sync_max_dirty_files=5` 與零空間不建庫契約，區分 `[INDEX NOT BUILT]` 與過期告警、`ast status` 補修復指令、`index.db` 損毀補 `ast clean` 提示並註冊純唯讀 `health_checks` 探針；`knowledge-db` `docs check` 串接 AST 失敗輸出明確警告、`kdb status` 顯示過期與未受 AST 納管自訂文檔空間提示並註冊 `health_checks` 探針；同步 `docs/ast/`、`docs/knowledge-db/` 與隨包文檔。 | `core_health_checks_and_doctor` |
| 05 | `gcp_and_gdrive_downstream_ux` | `code.full` | `gcp-support` 修正損毀 `onboarding`、`auth status` 分級指引與無頭 `--no-browser` 說明、註冊 `health_checks`；`gdrive-workspace` 揭露 `watch_paused_reason`、訂閱 `CONFIG_CHANGED_EVENT`（零改 `core` 跨行程復原認證暫停）與憑證指紋復原、`watch on` 前置健檢、0 opt-in 檔提示、衝突 `remediation` 與離線標註、補 `onboarding` 與 `health_checks`；更新根 `README.md` 與 `docs/` 總校並執行全倉端對端 `doctor` 實機驗證。 | `core_health_checks_and_doctor`, `aw_and_vscode_sync_ux`, `ast_and_kdb_downstream_ux` |

---

## 3. 批次授權與雙軌熔斷協議 (Batch Waiver & Triage Policy)

- **中繼子計畫停靠授權**：經本藍圖簽核後，授權於 `/auto` 連續巡航期間豁免各中繼 `aw.sub-plan`（`sub_01` ~ `sub_05`）之逐站人工簽核停靠（各子計畫內部所有必要交付、`dev-mod-*` 紅線查驗、`dev check --strict`、`dev test --all-scopes -j 2`、`kdb docs check --strict` 與 `@build` 熱部署驗證均不得略過），統一收斂至母計畫 `aw.batch-review` 總驗收。
- **阻斷性異常（Blocking）紅線**：凡觸及以下情形立即停手轉入 `/discuss` 模式 B 請示裁決：① 破壞 Core 6-Domain DAG、全模組零領域偏見（`DR-08`）、`--json` 單一輸出流或 Fail-Closed `GATED`/`CRITICAL` 安全紅線；② 導致 `core` / `dev` 公開契約或 `health_checks` 規格與後續子計畫衝突；③ `dev check --strict`、`dev test` 或 `kdb docs check --strict` 發生同一異常連續 2 次失敗（Two-Strike）；④ 必須修改授權範圍外之 `Out-of-Scope` 項目。
- **非阻斷性異常（Non-Blocking）緩決規則**：已實證不影響後續子計畫契約與建置基線之局部非阻斷微調（例如單一錯誤文案細節、非關鍵測試邊界補強、無關現有模組的獨立技術債），登記至母計畫 `deferred_issues.md`（編號 `DI-01`...，附來源子計畫、事實與建議處置），正常收斂子計畫至 `CLOSED` 後續推剩餘子計畫，留待 `aw.batch-review` 統一裁決。

---

## 4. 批次藍圖簽核 (Blueprint Approval)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 子計畫清單、依賴順序與雙軌熔斷協議給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [x] 確認子計畫拆解清單、依賴拓撲、批次中繼停靠豁免授權與阻斷／非阻斷雙軌熔斷協議（2026-12-27 開發者輸入 `/auto` 簽核啟動）
