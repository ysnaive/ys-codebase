# 批次子計畫藍圖與授權契約 (Batch Blueprint)

> **建立日期**：2026-12-30  
> **狀態帳本**：[plan.md](./plan.md)  

> **批次自治紀律**：本藍圖獲開發者簽核後，須**先執行 `python yscb.py aw plan check` 過站推前沿至 `aw.batch-review`**，再透過 `python yscb.py aw plan insert aw.sub-plan@<s1> ...` 插隊執行並由中繼子計畫各自自治選用合適工作流；各中繼子計畫仍須通過自身全套必要驗證與門禁，僅豁免中繼人工簽核停靠，最終統一收斂至 `aw.batch-review` 總驗收。

---

## 1. 批次總目標與範圍邊界 (Batch Goal & Scope)

- **批次總目標與驗收準則**：依據已簽核之 [R01_code-audit.md](./R01_code-audit.md) 與 [R02_test-audit.md](./R02_test-audit.md)（`Mode A`），在獨立本機分支 `refactor/full-repo-audit-20261230` 上以 `/swarm` 協作完成全倉 9 大第一方模組＋根目錄 `yscb.py` 的全部確定性 Bug／安全／併發／跨版本修復、共用原語收斂、`D2` 死碼清理、18 檔 `D1/S6` 正交軸拆檔與測試套件 1:1 淨化（`sub_01`–`sub_06`），並於尾部銜接不變契約多階段閉環 `code.perf-loop`（`sub_07`）。最終須全倉 `dev check --all --strict` 0 fails/0 warns、各模組 `dev test <mod> -j 2` 100% pass、`kdb docs check` 0 errors/0 warns、`aw compile && aw release` 零錯誤、且 Track A `@build` 狗食驗證 `python yscb.py doctor` `[OK]`。
- **已鎖定之 3 項跨模組契約決策**：
  - **DR-01**：刪除 `agents-workflow/sdk.py::VerifyMarkdownInput.is_sub_plan` 歷史遺留欄位，同步清理 `agents-workflow-coding/gates.py` 傳參與 `docs/agents-workflow/coding_pack.md:57`。
  - **DR-02**：保留 `gcp-support/sdk.py::GCP_REST_CALL_REF` 與 `GCP_POLL_OPERATION_REF` 公開 SDK 契約，並於 `gcp-support/tests` 補齊呼叫測試。
  - **DR-03**：`core` 三組 `Mode A` 公開別名／無狀態假類（`DaemonRunState`、`SpaceRegistry.iter_raw_files`、`DeepInfiller` → `infill_json_object`）全數收斂並同步更新全部呼叫端、測試與 `docs/`。
- **既有資產查重與復用**：復用 `core.foundation.primitives`、`core.filesystem.fs`、`yscb.agents_workflow.sdk` 作為跨倉單一原語落點；沿用 `dev.testing` `LogicalTestFixture`／`WorkspaceTestFixture` 與 `-j 2` 檔案並行粒度。
- **明確排除邊界 (Out-of-Scope)**：禁止自行執行 Track B 正式發版（`dev bump`）、禁止 `git push` 或合併回 `main`、禁止手動修改編譯產物（`.agents/skills/`、`yscb/.modules/`、`storage.local/agents-workflow/published/`）或任何第三方依賴。

---

## 2. 子計畫拆解與依賴拓撲 (Sub-Plans & Dependency Topology)

| 順序 | 子計畫 Slug | 預定工作流 | 交付目標摘要 | 前置依賴 |
| :---: | :--- | :--- | :--- | :--- |
| 01 | `shared-primitives-launcher-dev` | `code.full` | 下沉跨倉基礎原語（`primitives.is_stat_symlink_or_reparse`、`_TYPE_ALIAS_TYPES`/`SCALAR_VO_TYPES`/JSON/Agent-CI env、`fs.robust_rmtree_nofollow`）＋ `yscb.py` 跨版本 `rmtree`/懶驗證 3 連錯/協定 Fail-Closed ＋ `dev` 範本同步與全部缺陷／`dev/tests` 淨化 | 無 |
| 02 | `core-bugs-security-concurrency` | `code.full` | `core` 全部 20 項實質 P0 + P1（跨倉權限/`compile_contracts`/`doctor`、`virtiofs` SQLite、`pool.py:418`、`DN-07`、鎖序與拆卸洩漏、跨版本反射）＋ 19 組 `D2` 死碼與 DR-03 三組 Mode A 收斂 | `sub_01` |
| 03 | `core-s6-splits-and-tests` | `code.full` | 修 `core/tests` 假綠孤兒、`encode_typed` 污染與 `doctor`/drift/`FastHotCliSession` `T-06` → 依紅線同步 `contract_compiler.py` 與 `test_core_architecture.py` 完成 13 檔 `S6` 拆檔 → 完成 `core/tests` 1:1 拆解（保留 `-j 2` 並行檔案粒度） | `sub_02` |
| 04 | `ast-and-kdb` | `code.full` | `ast`（6 生產 P0 + `store`/`engine` `S6` + `D2` + `ast/tests` 4 P0 與 1:1 拆分）＋ `knowledge-db`（6 生產 P0 含 D4 FP/FN 雙錯與 watermark + `checker`/`module_entry` `S6` + 310L 死路徑 + `kdb/tests` 1:1 淨化與 `kdb.md` §2 同步） | `sub_01`–`sub_03` |
| 05 | `agents-workflow-and-coding` | `code.full` | `agents-workflow` + `aw-coding`（13 生產 P0 含三層無鎖快取、P06/iterate 圍欄簽核與繁中失敗詞、`frontmatter`/`splitlines`/Windows 路徑/歸檔/三方循環依賴、`compiler.py` `S6`、DR-01 刪 `is_sub_plan`、5 份 fence 收斂至單一 SSOT、33+ `_cli_dtos` 殼與 `awc/tests` 淨化） | `sub_04` |
| 06 | `gcp-gdrive-vscode` | `code.full` | `gcp-support`（5 生產 P0 含 socket 洩漏/401 卡死/無窮迴圈/loopback 阻塞＋DR-02 保留並補測 `GCP_*_REF` 與 401/CSRF）＋ `gdrive-workspace`（9 生產 P0 含大小寫繞過/`daemon.status`/`TRANSPORT_LOST`/併發/`reconciler` `S6`＋3 測試 P0 與 1:1 拆分）＋ `vscode-support`（8 P1 + `T-06`） | `sub_01`–`sub_05` |
| 07 | `perf-loop` | `code.perf-loop` | 基於 `sub_01`–`sub_06` 乾淨本地 commit 執行不變契約**一次一項目**循序閉環：Phase 1 以 `profiling-hotspot`（5 基準多輪中位數）優化效能＋零開銷剖析 span；顯著收斂後 Phase 2 切換至**原始碼深度閱讀**，依 `/code-audit` + `/test-audit` 標竿做 Bug 排查、潔淨度與測試強化（`tests-strengthen-only`）。**無波數上限**，達「**連續 2 輪無 `KEEP`**」或「**閉環時長達 10 小時**（不預留收尾時間，達條件後即啟動 `code.perf-review`）」停止。 | `sub_01`–`sub_06` |

---

## 3. 批次授權與雙軌熔斷協議 (Batch Waiver & Triage Policy)

- **中繼子計畫停靠授權**：經本藍圖簽核後，授權於 `/auto` 連續巡航期間豁免 `sub_01`–`sub_07` 之逐站人工簽核停靠（含中繼 `P06 §3` `[跳過/免測]` 與 `sub_07` 預授權 `[LAUNCH AUTHORIZED]` 及 `perf_summary.md` 收斂後併入總驗收），但各子計畫內部所有必要交付、靜態檢核（`dev check --strict`）、模組測試（`dev test -j 2`）、文件檢核（`kdb docs check`）與 Track A `@build` 驗證不得略過，統一收斂至母計畫 `aw.batch-review` 總驗收。
- **阻斷性異常（Blocking）紅線**：破壞跨模組 SDK／CLI 契約、基礎模組（`core`/`dev`）測試連續 2 次失敗無法定位根因（Two-Strike）、`aw release` 編譯阻斷、或需修改未授權外部契約／降級既有有效斷言時，立即停機進 `/discuss`。
- **非阻斷性異常（Non-Blocking）緩決規則**：局部低風險邊界差異、單獨可延後之 `P2` 潤飾、或 `sub_07` 發現涉及語意／Public API 變更之候選項，登記至母計畫 `deferred_issues.md`（編號 `DI-XX`）或 `sub_07/deferred_audit.md` 並繼續巡航，留待 `aw.batch-review` 統一裁決。

---

## 4. 批次藍圖簽核 (Blueprint Approval)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 子計畫清單、依賴順序與雙軌熔斷協議給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [x] 確認子計畫拆解清單、依賴拓撲、批次中繼停靠豁免授權與阻斷／非阻斷雙軌熔斷協議（2026-12-30 開發者明確授權全包執行 `sub_01`–`sub_07`，並鎖定 `sub_07` 無波數上限、連 2 輪無 `KEEP` 或 10 小時停止與 `profiling-hotspot` 收斂後轉原始碼 Bug／潔淨度／測試審計之動態切換規則）
