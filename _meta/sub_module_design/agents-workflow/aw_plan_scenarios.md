# `agents-workflow` (`aw 2.0`) — 實際案例在新版 Plan 機制的使用過程與帳本呈現規格書 (`S01`～`S08`)

> **配套基礎架構規格**：`aw_plan_mechanism.md`（v3.3 定案版：第零公理 + 三鉤子 `prepare / gates / on_resume` 全 `@task` 委派 + `Composite@{param}` 參數廣播 + 純四態產物簽核門禁 + 本機顯式焦點快取）與 `aw_coding.md`（v1.0 定案版）
> **實證基準**：100% 對齊 `YS-Codebase` 363 個歷史執行單元（134 頂層計畫 + 229 `sub_XX` 子計畫）之真實研發型態與邊界情境
> **呈現慣例**：每個案例依時間軸逐幀列出 **① Agent 與開發者動作（含磁碟檔案變化）**、**② 調用 CLI 指令與終端輸出**、**③ 當下 `changelog.md` 真實樣貌**

## 0. 八大實證案例涵蓋機制總覽矩陣

| 案例編號與主題 | 對應歷史高頻場景 | 重點檢驗之 `aw 2.0` 核心機制 |
| :--- | :--- | :--- |
| **`S01`：標準 `/auto` 全流程與中途搶佔討論** | 頂層與子計畫主力型態（12 月獨立執行案占 100%） | `plan current` 空值回傳 `none`、`plan new` 預設 `aw.discuss@init`、`plan add code.full` 尾端展開、`P01-05_auto.md` 貪婪連過、`plan insert aw.discuss@{topic}` 熔斷搶佔、`P06` `§3` 未勾選觸發 `IN_PROGRESS` 停駐與正常 `plan check` 簽核過關、無檔案 `kdb.docs` 連過、`archive` 清空焦點 |
| **`S02`：前期逐步分檔對齊與一般化 `P{XX}-{YY}_auto.md` 雙模切換** | 高風險底層重構（先審分檔或 `P01-04_auto.md`，再連續推進實作） | 零工作流切換指令、獨立分檔 `P02` 強制伴隨預排 `P06_test_plan.md` 草案（雙產物回報）、後半段 `P03-05_auto.md` 自動分流匹配、`gate_p06` 透過 `LedgerStepSnapshot.files` 跨形態對帳 |
| **`S03`：單步快速迭代推進（`aw.revision`）與越界熔斷升級 `code.full`** | 百行內零 Public API 變更之局部修復與快速試錯 | 免開多步規格直接以 `aw.revision` 立項（`@REV-01` 單步完成實作與回歸測試留證）；中途若觸及公開 API 變更則原地 `plan add code.full` 無縫升級 |
| **`S04`：儲備遷入、中途併入 `TODO` 尾端必驗與選配佇列** | `roadmap / todo promote` 立項與實作中途順手清同檔舊債 | `roadmap promote` 物理搬移、`todo promote` 自動 `plan add aw.todo@TODO-XX` 尾端必驗防遺忘、選配無侵入 `queue`（空佇列零檔案，取空自動清除） |
| **`S05`：`code.research@{topic}` 差量插隊調研、`R{NN}_{topic}.md` 與三出口流轉** | 多主題 `R01..RN` 技術實證探索、附帶評測數據目錄或提前中止 | `Composite@{param}` 向下廣播展開 7 步（基座 5 步 + `code.r_verify_api` / `code.r_impact`）、自動配號 `R01_{topic}.md` / `R02_{topic}.md`、`bench_raw/` 附件目錄共存、`research_conclude` `IN_PROGRESS` 出口裁決與 `plan override --truncate` 截尾 |
| **`S06`：滾動增殖母傘、跨流程混編與母傘批次免測預授權直通** | 43 案母傘統籌（32.1%）+ 大型多模組審計 `sub_01..1X` 連續推進 | 依 `sub_*/changelog.md` 即時動態聚合（零雙重母傘帳本）、`code.full` 與 `aw.revision` 子案混編、母計畫顯式批次免測預授權時各子案合法勾選 `[跳過/免測]` 直通 `P07` 零死鎖 |
| **`S07`：非單調返工防偽重驗、手改退回與完工後連續小步迭代** | 後期回改 `P01` 漏補測試、IDE 手改退回、結案前 `REV-01..02` 打磨 | `plan check` 前置 `[x]` 防偽重驗自動降級、VS Code 手改 `[x] → [ ]` 下游拓撲自動正規化、`prepare_revision` 自動遞增 `@REV-0N` 追加章節與動態帳本敘述 |
| **`S08`：跨視窗 `handoff` 閱後即焚與無預警恢復膠囊** | 長任務跨對話換模型（`/pause` → `/continue`）與突發 Compaction | `plan insert aw.handoff`、`on_resume` 鉤子停駐 `(Paused)`、`plan resume` 執行 `resume_handoff` 物理閱後即焚並更新帳本敘述、無交接檔時 `markdown_cst` 萃取確定性恢復膠囊 |

## 1. 案例 `S01`：標準 `/auto` 研發全流程、實作中途 `insert` 熔斷討論與純四態 `P06` 簽核

**模擬背景**：為 `knowledge-db` 新增符號別名查詢（案名：`kdb_symbol_alias`）。開局先對齊目標決策，拍板後展開 `code.full` 走 `/auto` 產出 `P01-05_auto.md`，實作中途撞上跨模組別名碰撞問題以 `plan insert` 緊急熔斷討論，最後於 `P06` 透過 `IN_PROGRESS → PASS` 正常簽核並經無檔案 `kdb.docs` 守門結案封存。

### `T0`（14:30）— 探測本機焦點為 `none`，立項觸發 `prepare_discuss` 自動配號 `@init`

1. **Agent 與開發者動作**：
   - 開發者提出需求討論。Agent 先執行 `plan current` 確認當前無鎖定計畫（回傳 `none` 且 `EXIT 0`）。
   - Agent 呼叫 `plan new kdb_symbol_alias`（預設掛載 `aw.discuss`）：內核調用 `agents-workflow.prepare_discuss`，自動產出 `resolved_param="init"`、由 `discuss.tmpl.md` 建立無可變狀態標頭的 `discuss_init.md`、回傳 `files=("discuss_init.md",)`，並將本機 `cache://agents-workflow/active_plan.json` 鎖定至本案。
2. **調用 CLI**：
   ```bash
   yscb aw plan current
   # stdout -> none  (EXIT 0)

   yscb aw plan new kdb_symbol_alias --model "Gemini 3.1 Pro"
   # stdout -> [Active] 2026_12_20_1430_kdb_symbol_alias (frontier: aw.discuss@init)
   ```
3. **當下的 `changelog.md`**：
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_1430_kdb_symbol_alias`
   > **建立日期**：2026-12-20 14:30

   ## 1. 工作流步階清單 (Workflow Steps)

   - [/] `aw.discuss@init` — 目標對齊與決策討論 (`discuss_init.md`)

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 14:30 | `new` (`aw.discuss@init`) | `Gemini 3.1 Pro` | 初始化計畫目錄、綁定本機焦點並建立 `discuss_init.md` |
   ```

### `T1`（14:48）— 開局討論定案（含軟體五軸紅隊探針），以 `plan add code.full` 尾端排入完整研發流程

1. **Agent 與開發者動作**：
   - 雙方依 `discuss.md`（含 `aw-coding` 注入之軟體架構五軸探針）鎖定 `DR-01`、`DR-02` 並勾選待辦閉合；開發者拍板走 `code.full` 並用 `/auto` 推進。
   - Agent 執行 `plan check` 過掉 `aw.discuss@init`，接著執行 `plan add code.full` 將攤平後的 8 顆研發節點（`code.P01`～`code.P07` + `knowledge-db` 接線的 `kdb.docs`）排入帳本尾端，`code.P01` 成為新前沿 `[/]`（零預倒空殼檔案）。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成開局目標對齊，鎖定 DR-01 與 DR-02"
   yscb aw plan add code.full --model "Gemini 3.1 Pro"
   ```

### `T2`（15:05）— `/auto` 批次 A 寫出 `P01-05_auto.md` 鎖定規格與待辦，貪婪連過 `P01`～`P04`

1. **Agent 與開發者動作**：
   - Agent 依兩階段 JIT 讀模板即落盤紀律讀取 `template://PXX-YY_auto.tmpl.md`，立即寫出 `P01-05_auto.md`（填妥 `## 1.`～`## 4.` 規格與 `## 5.1` 未勾選 `- [ ]` 實作任務，免在 `P02` 預建空白 `P06`）並完成動刀前 `Pre-Code Analyze Gate`。
   - 呼叫 `plan check`：`gate_p01`～`gate_p04` 皆匹配 `P01-05_auto.md` 對應章節回傳 `PASS`；探測至 `code.P05` 時 `gate_p05` 見 `## 5.1` 任務尚未勾選，回傳 `IN_PROGRESS` 與 `files=("P01-05_auto.md",)`，內核連環打勾前四關並平穩停駐於 `[/] code.P05`（`EXIT 0`）。
2. **調用 CLI 與 `changelog.md`（§1 節錄）**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成 P01-04 合併規格與 P05 任務拆解"
   ```
   ```markdown
   - [x] `aw.discuss@init` — 目標對齊與決策討論 (`discuss_init.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01-05_auto.md`)
   - [x] `code.P02` — 架構設計與影響面盤點 (`P01-05_auto.md`)
   - [x] `code.P03` — 介面與例外契約規格 (`P01-05_auto.md`)
   - [x] `code.P04` — 實作步驟與文檔衝擊定稿 (`P01-05_auto.md`)
   - [/] `code.P05` — 任務實作與偏差紀錄 (`P01-05_auto.md`)
   - [ ] `code.P06` — 自動化測試與實機驗收守門
   ```

### `T3`（15:18～15:25）— 實作中途撞上跨模組別名碰撞，以 `plan insert` 即時搶佔熔斷

1. **Agent 與開發者動作**：
   - **15:18（熔斷搶佔）**：Agent 改碼時發現不同模組可能註冊同名短別名，呼叫 `plan insert aw.discuss@alias_collision` 建立 `discuss_alias_collision.md` 接管唯一 `[/]`。
   - **15:25（解除熔斷）**：開發者拍板採完整限定名前綴優先（`DR-03`），Agent 閉合 `discuss_alias_collision.md` 並執行 `plan check`，前沿自動交還給 `[/] code.P05`。
2. **調用 CLI**：
   ```bash
   yscb aw plan insert aw.discuss@alias_collision --model "Gemini 3.1 Pro"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "鎖定跨模組別名碰撞裁決規則 (DR-03)"
   ```

### `T4`（15:40～15:45）— 完成實作、`P06` 追溯門禁增量落盤與 `IN_PROGRESS → PASS` 正常簽核（零 `override` 濫用）

1. **Agent 與開發者動作**：
   - **15:40**：Agent 完成源碼與單元測試、勾完 `P01-05_auto.md` `## 5.1` 並寫出 `P06_test_plan.md`（`§3` 維持 `- [ ] Pending`），執行 `plan check` 時因漏映射 `FR-03` 被 `gate_p06` 回傳 `FAIL` 攔下——內核**先將已過關的 `code.P05` 增量落盤為 `[x]`**，停在 `[/] code.P06` 回傳 `EXIT 1` 與 `TRACEABILITY Fix Hint`。
   - **15:43**：Agent 補齊 `FT-03` 並通過 Pre-UX 盲審後重跑 `plan check`：`gate_p06` 驗過追溯與測試日誌無誤，見 `§3` 開發者簽核欄未勾選 `- [ ]`，回傳 **`IN_PROGRESS`**（`EXIT 0`），平穩停駐於 `[/] code.P06` 輸出狀態卡等待確認。
   - **15:45**：開發者於對話回覆「純後端查詢免 UX 實測，進 P07 結案吧」——Agent 將 `P06_test_plan.md` `§3` 更新為 `- [x] 開發者驗收簽核：[跳過/免測]（純後端索引查詢免 UI 操作）`、撰寫 `P07_walkthrough.md` 並同步 `docs/` 與 Docstrings，執行**標準 `SAFE` 指令 `plan check`**，單次完整驗過並連過 `code.P06`、`code.P07` 與 `kdb.docs`（全案 `10/10` 達 `Completed`，全程無須動用 `GATED` `plan override`）。
2. **調用 CLI 與封存落盤之最終 `changelog.md`**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成符號別名實作與單元測試"          # P05 -> [x], P06 缺 FR-03 -> EXIT 1
   yscb aw plan check --model "Gemini 3.1 Pro" -m "補齊 FR-03 測試映射，待開發者驗收簽核"  # P06 IN_PROGRESS -> EXIT 0
   # （獲開發者回覆免測後，更新 P06 §3 為 - [x] [跳過/免測] 並完成 P07 與文檔）
   yscb aw plan check --model "Gemini 3.1 Pro" -m "登錄免測簽核、完成 P07 總結並通過三層文檔守門"
   yscb aw plan archive kdb_symbol_alias
   ```
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_1430_kdb_symbol_alias`
   > **建立日期**：2026-12-20 14:30

   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `aw.discuss@init` — 目標對齊與決策討論 (`discuss_init.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01-05_auto.md`)
   - [x] `code.P02` — 架構設計與影響面盤點 (`P01-05_auto.md`)
   - [x] `code.P03` — 介面與例外契約規格 (`P01-05_auto.md`)
   - [x] `code.P04` — 實作步驟與文檔衝擊定稿 (`P01-05_auto.md`)
   - [x] `aw.discuss@alias_collision` — 目標對齊與決策討論 (`discuss_alias_collision.md`)
   - [x] `code.P05` — 任務實作與偏差紀錄 (`P01-05_auto.md`)
   - [x] `code.P06` — 自動化測試與實機驗收守門 (`P06_test_plan.md`)
   - [x] `code.P07` — 完工總結與雙層文檔結案 (`P07_walkthrough.md`)
   - [x] `kdb.docs` — 雙層文檔與符號對齊守門（核對 9 個公開符號）

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 15:58 | `archive` | `Human` | 全節點終局重驗通過，歸檔至 `archived/2026/12/` |
   | 2026-12-20 15:55 | `pass` (`code.P06`..`kdb.docs`) | `Gemini 3.1 Pro` | 登錄免測簽核、完成 P07 總結並通過三層文檔守門 |
   | 2026-12-20 15:43 | `in_progress` (`code.P06`) | `Gemini 3.1 Pro` | 補齊 FR-03 測試映射，待開發者驗收簽核 |
   | 2026-12-20 15:40 | `pass` (`code.P05`) | `Gemini 3.1 Pro` | 完成符號別名實作與單元測試 |
   | 2026-12-20 15:25 | `pass` (`aw.discuss@alias_collision`) | `Gemini 3.1 Pro` | 鎖定跨模組別名碰撞裁決規則 (DR-03) |
   | 2026-12-20 15:18 | `insert` (`aw.discuss@alias_collision`) | `Gemini 3.1 Pro` | 搶佔前沿插入跨模組別名碰撞討論 |
   | 2026-12-20 15:05 | `pass` (`code.P01`..`code.P04`) | `Gemini 3.1 Pro` | 完成 P01-04 合併規格與 P05 任務拆解 |
   | 2026-12-20 14:48 | `add` (`code.full`), `pass` (`aw.discuss@init`) | `Gemini 3.1 Pro` | 完成開局目標對齊 (DR-01, DR-02) 並展開 `code.full` |
   | 2026-12-20 14:30 | `new` (`aw.discuss@init`) | `Gemini 3.1 Pro` | 初始化計畫目錄、綁定本機焦點並建立 `discuss_init.md` |
   ```

## 2. 案例 `S02`：前期逐步分檔對齊（`P01`、`P02`），架構拍板後中途切換 `P03-05_auto.md`（兼支援 `P01-04_auto.md`）

**模擬背景**：強化 `core.filesystem` 符號連結防越界檢查（案名：`vfs_symlink_guard`）。因涉及底層安全邊界，開發者要求先逐步分檔審查 `P01` 與 `P02`（含同步預排 `P06` 測試草案），確認架構無誤後，後半段 `P03`～`P05` 直接以 `P03-05_auto.md` 一次推進（同理，若開發者要求「先把規格一次開到 `P04` 停下來審閱、點頭後再寫 `P05`」，只需寫出 `P01-04_auto.md`，`plan check` 即自動連過 `P01..P04` 並平穩停駐於 `[/] code.P05`）。

### `T0`～`T2`（09:00～09:46）— 獨立分檔 `P01` 與 `code.P02` 條件式伴隨草案守門

1. **Agent 與開發者動作**：
   - 完成 `discuss_init.md`、`plan add code.full` 與獨立檔 `P01_requirements_spec.md` 後停駐於 `[/] code.P02`。
   - **09:42**：Agent 僅寫完獨立分檔 `P02_architecture_plan.md` 就跑 `plan check`——`gate_p02` 偵測到當前載體為獨立分檔（分步審查模式），強制要求同步存在 `P06_test_plan.md` 測試草案，回傳 `FAIL [COMPANION]`（`EXIT 1`）。
   - **09:46**：Agent 補建 `P06_test_plan.md` 測試案例草案，重跑 `plan check` 通過並回報雙產物 `files=("P02_architecture_plan.md", "P06_test_plan.md")`，停駐於 `[/] code.P03`。
2. **調用 CLI**：
   ```bash
   yscb aw plan new vfs_symlink_guard --model "Claude Opus 4.6"
   yscb aw plan check --model "Claude Opus 4.6" -m "鎖定 O_NOFOLLOW 防越界邊界 (DR-01)"
   yscb aw plan add code.full --model "Claude Opus 4.6"
   yscb aw plan check --model "Claude Opus 4.6" -m "完成 P01 獨立需求規格書 (FR-01~04, EC-01)"
   yscb aw plan check --model "Claude Opus 4.6" -m "完成 P02 架構設計"                        # 缺 P06 草案 -> EXIT 1
   yscb aw plan check --model "Claude Opus 4.6" -m "完成 P02 架構設計並預排 P06 測試案例骨架"  # PASS -> EXIT 0
   ```

### `T3`（10:20）— 中途零指令切換 `P03-05_auto.md` 連過三關，並跨形態完成 `P01 <-> P06` 對帳

1. **Agent 與開發者動作**：
   - 開發者審閱 `P02` 無誤後授權後半段改走 `/auto`。Agent 直接建立 `P03-05_auto.md`（僅填 `## 3.`～`## 5.`）、完成源碼與單元測試、勾選 `## 5.1` 任務並回填 `P06_test_plan.md` `§2` 實測數據（`§3` 維持 `- [ ] Pending`），呼叫 `plan check`。
   - `gate_p03`～`gate_p05` 自動匹配 `P03-05_auto.md` 對應章節回傳 `PASS`；`gate_p06` 從 `req.ledger_steps` 讀出 `code.P01` 綁定的 **`P01_requirements_spec.md`** 完成 1:1 對帳並回傳 `IN_PROGRESS`，平穩停駐於 `[/] code.P06` 等待開發者簽核。
2. **10:20 當下的混搭產物 `changelog.md`（§1 節錄）**：
   ```markdown
   - [x] `aw.discuss@init` — 目標對齊與決策討論 (`discuss_init.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01_requirements_spec.md`)
   - [x] `code.P02` — 架構設計與影響面盤點 (`P02_architecture_plan.md`, `P06_test_plan.md`)
   - [x] `code.P03` — 介面與例外契約規格 (`P03-05_auto.md`)
   - [x] `code.P04` — 實作步驟與文檔衝擊定稿 (`P03-05_auto.md`)
   - [x] `code.P05` — 任務實作與偏差紀錄 (`P03-05_auto.md`)
   - [/] `code.P06` — 自動化測試與實機驗收守門：自動化測試與追溯通過，待開發者驗收簽核 (`P06_test_plan.md`)
   - [ ] `code.P07` — 完工總結與雙層文檔結案
   - [ ] `kdb.docs` — 雙層文檔與符號對齊守門
   ```

## 3. 案例 `S03`：單步快速迭代推進（`aw.revision`）與越界熔斷升級 `code.full`

**模擬背景**：修復非互動管道下 ANSI 色碼殘留（案名：`cli_tty_color_fix`，修改 24 行、0 Public API 變更、0 跨模組新依賴）。依 `/new-plan` 二元選軌規則，直接以基座 `aw.revision` 立項單步閉合（免除舊版 `Fast Track` 單檔連停 3 次卡摩擦），並對比越界時之升級路徑。

### `T0` & `T1`（16:00～16:12）— 直接以 `aw.revision` 立項，單步完成實作與回歸測試留證

1. **Agent 與開發者動作**：
   - **16:00**：Agent 執行 `plan new cli_tty_color_fix aw.revision`：`prepare_revision` 自動配號 `aw.revision@REV-01` 並建立 `revision_log.md`（含 `### [REV-01]` 三要素骨架）。
   - **16:12**：Agent 遵循 `revision.md`（含 `aw-coding` 注入之 `WORKFLOW_REVISION_GUIDES` 守則）完成 24 行修復、於既有子系統測試檔 `test_cli_renderer.py` 擴充負向測試並跑通回歸，將實測結果填入 `### [REV-01]` 驗證清單勾選 `- [x]`，單次 `plan check` 直接達 `1/1 Completed`（全目錄僅 `changelog.md` 與 `revision_log.md` 兩檔）。
   - *(越界升級對照：若動刀中途發現必須在 `yscb.core.sdk` 新增公開參數，Agent 依熔斷線立即將當前預備調查結算或回退，呼叫 `plan insert aw.discuss@api_change` 對齊後執行 `plan add code.full`，在原目錄無縫轉入正式研發與 `kdb.docs` 守門。)*
2. **調用 CLI 與封存落盤之 `changelog.md`**：
   ```bash
   yscb aw plan new cli_tty_color_fix aw.revision --model "Gemini 3.1 Pro"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成非 TTY 管道 ANSI 色碼自動剝離修復與子系統回歸驗證"
   yscb aw plan archive cli_tty_color_fix
   ```
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_1600_cli_tty_color_fix`
   > **建立日期**：2026-12-20 16:00

   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `aw.revision@REV-01` — 快速迭代推進：非互動管道自動剝離 ANSI 色碼 (`revision_log.md`)

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 16:14 | `archive` | `Human` | 全節點終局重驗通過，歸檔至 `archived/2026/12/` |
   | 2026-12-20 16:12 | `pass` (`aw.revision@REV-01`) | `Gemini 3.1 Pro` | 完成非 TTY 管道 ANSI 色碼自動剝離修復與子系統回歸驗證 |
   | 2026-12-20 16:00 | `new` (`aw.revision@REV-01`) | `Gemini 3.1 Pro` | 初始化快速迭代計畫並建立 `revision_log.md` |
   ```

## 4. 案例 `S04`：長期儲備立項、中途併入 `TODO` 尾端必驗與選配短期佇列 (`queue`)

**模擬背景**：由長期儲備啟動 `kdb_cjk_tokenizer`，實作中途順手併入同檔案舊債 `TODO-14` 至隊尾防遺忘，同時透過 `/queue` 記下一棒獨立 Benchmark 進選配 `plans/QUEUE.md`。

### `T0`～`T3`（10:00～11:25）— `roadmap promote`、`todo promote` 隊尾必驗與 `queue pop` 取空自刪

1. **Agent 與開發者動作**：
   - **10:00～10:50**：執行 `roadmap promote kdb_cjk_tokenizer` 物理搬移為 `roadmap.md` 並預設起手 `aw.discuss`；推進至 `[/] code.P05` 中途執行 `todo promote TODO-14`（自動排入隊尾 `[ ] aw.todo@TODO-14`；若帶 `--slug` 開新案則預設起手 `aw.discuss` + `aw.todo@TODO-14`），並以 `queue add` 登記下一棒任務。
   - **11:15**：Agent 完成主功能、`P06` 簽核、`P07` 與文檔卻忘記勾選 `todo.md` 內的 `TODO-14`，執行 `plan check` 時連過 `code.P06`、`code.P07` 與 `kdb.docs`，在最後一關 `[/] aw.todo@TODO-14` 被 `IN_PROGRESS` 攔下提醒。
   - **11:22～11:25**：補完 `TODO-14` 過關歸檔；終端提示 `QUEUE.md` 下一棒，隨後 `queue pop` 取出開新案，`QUEUE.md` 取空後自動物理刪除。
2. **調用 CLI 與封存時之 `changelog.md`（§1 尾段節錄）**：
   ```bash
   yscb aw roadmap promote kdb_cjk_tokenizer --model "Gemini 3.1 Pro"
   yscb aw todo promote TODO-14 --model "Gemini 3.1 Pro"
   yscb aw queue add "執行 kdb 百萬行語料分詞 Benchmark"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成 P07 總結與三層文檔同步"          # 停駐於 [/] aw.todo@TODO-14
   yscb aw plan check --model "Gemini 3.1 Pro" -m "補齊 TODO-14 全形引號切分修復與測試"  # 10/10 Completed
   yscb aw plan archive kdb_cjk_tokenizer
   yscb aw queue pop --slug kdb_corpus_bench --model "Gemini 3.1 Pro"
   ```
   ```markdown
   - [x] `code.P06` — 自動化測試與實機驗收守門 (`P06_test_plan.md`)
   - [x] `code.P07` — 完工總結與雙層文檔結案 (`P07_walkthrough.md`)
   - [x] `kdb.docs` — 雙層文檔與符號對齊守門（核對 6 個公開符號）
   - [x] `aw.todo@TODO-14` — 併入待辦事項閉合驗收：修正全形引號切分邊界 (`todo.md`)
   ```

## 5. 案例 `S05`：`code.research@{topic}` 差量插隊調研、`R{NN}_{topic}.md` 輸出與三種收尾流轉

**模擬背景**：評估純標準庫環境下之 WASM 外掛沙盒可行性（案名：`wasm_plugin_spike`）。由 `/research` 二級調研路由表選用 `code.research`，驗證 `Composite@{param}` 參數向下廣播、自動配號 `R01_{topic}.md` / `R02_{topic}.md`、`bench_raw/` 附件目錄共存與 `--truncate` 強制截尾。

### `T0` & `T1`（13:00～14:15）— 兩輪 `code.research@{topic}` 展開 7 步並產出 `R01` / `R02`

1. **Agent 與開發者動作**：
   - **13:00**：呼叫 `plan new wasm_plugin_spike code.research@runtime_survey`：內核將 `@runtime_survey` 向下廣播至攤平後之 7 顆節點（`aw.research_frame` → `aw.research_evidence` → `code.r_verify_api` → `aw.research_analyze` → `aw.research_challenge` → `code.r_impact` → `aw.research_conclude`），首步 `prepare_research` 自動配號建立 **`R01_runtime_survey.md`**。
   - **13:35**：Agent 一口氣完成內部符號與外部 Runtime 真實 API 查證、反方風險拷問與衝擊預檢，寫妥 `R01_runtime_survey.md` `§1`～`§5`（`§5` 出口裁決維持 `- [ ]`），執行 `plan check` 連過前 6 步並以 `IN_PROGRESS` 平穩停駐於 `[/] aw.research_conclude@runtime_survey`。
   - **13:40～14:15**：開發者拍板再追測子行程 IPC 開銷，勾選 `R01` 出口並執行 `plan add code.research@ipc_overhead`（自動配號建立 **`R02_ipc_overhead.md`**，實測 CSV 存入無帳本附件目錄 `bench_raw/cold_start_samples.csv`）完成第二輪調研簽核。
2. **調用 CLI**：
   ```bash
   yscb aw plan new wasm_plugin_spike code.research@runtime_survey --model "Gemini 3.1 Pro"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成主流 WASM Runtime 實證盤點，待裁決下一步"  # 停駐 research_conclude WAITING_APPROVAL
   # （開發者指示加測 IPC 開銷後勾選 R01 §5 並追加第二輪調研）
   yscb aw plan check --model "Gemini 3.1 Pro" -m "確認 R01 結論，續追測子行程橋接開銷"
   yscb aw plan add code.research@ipc_overhead --model "Gemini 3.1 Pro"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成子行程橋接冷啟動實測（數據存於 bench_raw/）並確認出口"
   ```

### `T2`（14:20～15:10）— 三種收尾流轉對照（直接封存 / 原地接 `code.full` / `override --truncate` 截尾）

1. **Agent 與開發者動作**：
   - **出口 ①（原地轉入實作）**：執行 `yscb aw plan add code.full`，於同目錄無縫往下推進。
   - **出口 ② / ③（轉入 `roadmap` 或純調研直接封存）**：帳本 `14/14 [x]` 已全部閉合，直接 `yscb aw plan archive wasm_plugin_spike` 封存。
   - **中途放棄截尾（`plan override --truncate`）**：假設在出口 ① 展開 `code.full` 並過完 `code.P01` 後，於 `[/] code.P02` 發現 Windows Job Object 沙盒維護成本過高決定中止實作——開發者執行 `GATED` 指令 **`plan override --truncate`**，直接截除 `code.P02..kdb.docs` 未執行尾段並記帳於 `§2`，隨即乾淨封存。
2. **截尾封存之 CLI 與最終 `changelog.md`（§1 節錄）**：
   ```bash
   yscb aw plan override --truncate --model "Human" -m "Windows Job Object 沙盒成本過高，轉入 roadmap 並截除 P02~kdb.docs"
   yscb aw plan archive wasm_plugin_spike
   ```
   ```markdown
   - [x] `aw.research_frame@runtime_survey` — 命題拆解與評估判準定錨 (`R01_runtime_survey.md`)
   - [x] `aw.research_evidence@runtime_survey` — 現況基線與第一手取證 (`R01_runtime_survey.md`)
   - [x] `code.r_verify_api@runtime_survey` — 內外部實際 API 與既有源碼基線核實 (`R01_runtime_survey.md`)
   - [x] `aw.research_analyze@runtime_survey` — 核心剖析與方案權衡 (`R01_runtime_survey.md`)
   - [x] `aw.research_challenge@runtime_survey` — 反方壓力測試與風險邊界審視 (`R01_runtime_survey.md`)
   - [x] `code.r_impact@runtime_survey` — 架構相容性與呼叫端衝擊預檢 (`R01_runtime_survey.md`)
   - [x] `aw.research_conclude@runtime_survey` — 結論收斂與流轉出口裁決 (`R01_runtime_survey.md`)
   - [x] `aw.research_frame@ipc_overhead`..`aw.research_conclude@ipc_overhead` — 軟體技術與架構實證調研（7 步全過） (`R02_ipc_overhead.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01_requirements_spec.md`)
   ```
   *(註：實際 `changelog.md` §1 逐列展開全部 15 顆葉節點，此處第 8 行僅為排版示意折疊。)*

## 6. 案例 `S06`：滾動增殖母傘、跨流程混編與母傘批次免測預授權連續 `/auto` 直通

**模擬背景**：大型儲存引擎二期重構（案名：`storage_v2`）。母計畫僅維護根層 `changelog.md`（子案進度由 `sub_*/changelog.md` 即時動態聚合，零雙重帳本），涵蓋母層調研（`code.research@mmap_win32` → `R01_mmap_win32.md`）、兩個 `code.full` 子計畫（`sub_01`、`sub_02`）與一個輕量 `aw.revision` 子計畫（`sub_03`）；且開發者於母計畫拍板時顯式下達**「連續 `/auto` 免單步人工測跑完 `sub_01`～`sub_03`，最後統一總驗收」**。

### `T0`～`T3`（09:00～15:00）— 批次免測預授權直通 `P06 → P07`、即時聚合看板與整包歸檔

1. **Agent 與開發者動作**：
   - 母計畫 `storage_v2` 完成 `aw.discuss@init` 與 `code.research@mmap_win32`（`R01_mmap_win32.md`），開發者授權展開 `sub_01`～`sub_03` 並批次免單步人工 UX 驗收。
   - Agent 連續推進 `sub_01_wal_engine`（`code.full`）與 `sub_02_mmap_reader`（`code.full`）：在純四態產物簽核機制下，各子案於自動化測試全綠後直接於 `P06_test_plan.md` `§3` 合法填寫 `- [x] [跳過/免測]（依母計畫 storage_v2 批次授權免單步人工驗收）`，單次 `plan check` 直接連過 `P06 → P07 → kdb.docs` 無死鎖推進下一子案，最後完成 `sub_03_cli_stats`（`aw.revision`）並統一呈報總驗收歸檔。
2. **調用 CLI 與即時聚合看板輸出（執行中途快照）**：
   ```bash
   yscb aw plan new storage_v2 --model "Claude Opus 4.6"
   yscb aw plan add code.research@mmap_win32 --model "Claude Opus 4.6"
   yscb aw plan new wal_engine code.full --parent storage_v2 --model "Claude Opus 4.6"
   yscb aw plan new mmap_reader code.full --parent storage_v2 --model "Claude Opus 4.6"
   yscb aw plan new cli_stats aw.revision --parent storage_v2 --no-active --model "Claude Opus 4.6"
   yscb aw plan
   ```
   ```text
     2026_12_20_0900_storage_v2                 [8/8 steps] Completed (1/3 subs completed)
       sub_01_wal_engine                        [8/8 steps] Completed
   *   sub_02_mmap_reader                       [5/8 steps] -> [/] code.P06
       sub_03_cli_stats                         [0/1 steps] -> [/] aw.revision@REV-01
   ```

## 7. 案例 `S07`：非單調返工防偽重驗、VS Code 手改退回與完工後連續小步迭代 (`aw.revision@REV-0N`)

**模擬背景**：RPC 連線逾時重試（案名：`rpc_timeout_retry`），連續驗證三種非線性返工與結案前連續小步迭代行為。

1. **`T1`（後期回改 `P01` 漏補 `P06` 測試被防偽重驗自動降級）**：計畫走到 `[/] code.P07` 時回頭在 `P01-05_auto.md` 新增 `FR-05` 卻漏補 `P06` 測試即跑 `plan check` → 內核重驗既有 `[x]` 時 `gate_p06` 回傳 `FAIL`，自動將 `code.P06` 降級退回唯一 `[/]`（`code.P07` 退回 `[ ]`）；補齊 `FT-05` 後重跑普通 `plan check` 即連過 `P06`、`P07` 與 `kdb.docs`。
2. **`T2`（VS Code 手改 `code.P05` 由 `[x]` 退回 `[ ]`）**：下次執行指令時內核自動將 `code.P05` 正規化為唯一前沿 `[/]`，並將下方舊 `[x]` 重置回 `[ ]` 待重驗。
3. **`T3`（完工後連續兩次 `plan add aw.revision` 小步迭代）**：全案 `9/9 [x]` 尚未封存前，連續執行兩次 `plan add aw.revision`（自動配號 `aw.revision@REV-01`、`@REV-02` 追加於同一份 `revision_log.md`）：
   ```markdown
   - [x] `code.P07` — 完工總結與雙層文檔結案 (`P07_walkthrough.md`)
   - [x] `kdb.docs` — 雙層文檔與符號對齊守門（核對 4 個公開符號）
   - [x] `aw.revision@REV-01` — 快速迭代推進：微調預設退避基底為 50ms (`revision_log.md`)
   - [x] `aw.revision@REV-02` — 快速迭代推進：於逾時例外訊息補印重試次數 (`revision_log.md`)
   ```

## 8. 案例 `S08`：跨視窗 `handoff` 閱後即焚（`on_resume` 鉤子）與無預警 Compaction 恢復膠囊

**模擬背景**：WAL 分段壓縮實作（案名：`wal_segment_compaction`），對比主動 `/pause`（`plan insert aw.handoff`）換模型接手與無預警 Compaction 恢復。

1. **`T1`（Session A 凍結現場）**：於 `[/] code.P05` 中途執行 `plan insert aw.handoff`（配號 `aw.handoff@01` 建立 `handoff.md`），填妥後 `plan check` 因該節點具 `on_resume` 鉤子而停駐於 `[/] aw.handoff@01` `(Paused)`。
2. **`T2`（Session B 新模型 `plan resume` 閱後即焚）**：執行 `yscb aw plan resume --model "Claude Opus 4.6"`，內核調用 `agents-workflow.resume_handoff` 印出並**物理刪除 `handoff.md`**，更新帳本列為 `- [x] aw.handoff@01 — 中斷現場凍結交接（已消費清除）`（空 `files=()`），恢復 `[/] code.P05` 為唯一前沿並印出 `skill://workflow-sop/references/code_p05_task.md` 指引。（若未及寫 `handoff.md` 即發生 Compaction，`plan resume` 則透過 `markdown_cst` 自動萃取已確認 `DR-XX` 與未勾選 `- [ ]` 任務組裝為確定性恢復膠囊。）
