# `agents-workflow` (`aw 2.0`) — 實際案例在新版 Plan 機制的使用過程與帳本呈現規格書 (`S01`～`S08`)

> **配套基礎架構規格**：`aw_plan_mechanism.md`（v3.0 定案版：第零公理 + 三鉤子 `prepare / gates / on_resume` 全 `@task` 委派 + `{id}@{param}` 連續實例識別符 + 本機顯式焦點快取）
> **實證基準**：100% 對齊 `YS-Codebase` 363 個歷史執行單元（134 頂層計畫 + 229 `sub_XX` 子計畫）之真實研發型態與邊界情境
> **呈現慣例**：每個案例依時間軸逐幀列出 **① Agent 與開發者動作（含磁碟檔案變化）**、**② 調用 CLI 指令與終端輸出**、**③ 當下 `changelog.md` 真實樣貌**

## 0. 八大實證案例涵蓋機制總覽矩陣

| 案例編號與主題 | 對應歷史高頻場景 | 重點檢驗之 `aw 2.0` 核心機制 |
| :--- | :--- | :--- |
| **`S01`：標準 `/auto` 全流程與中途搶佔討論** | 頂層與子計畫主力型態（12 月獨立執行案占 100%） | `plan current` 空值回傳 `none`、`plan new` 預設 `aw.discuss@init`、`plan add code.full` 尾端展開、`/auto` 貪婪連過、`plan insert aw.discuss@{topic}` 熔斷搶佔、`plan override --pass` 人工放行、無檔案 `kdb.docs` 連過、`archive` 清空焦點 |
| **`S02`：前期逐步分檔對齊後中途無縫切換 `/auto`** | 高風險底層重構（先審 `P01/P02` 再以 `P03-05_auto.md` 衝刺） | 零工作流切換指令、雙產物回報 `files=("P02_...", "P06_...")`、下游 `gate_p03..05` 自動分流匹配合併檔章節、`gate_p06` 透過 `LedgerStepSnapshot.files` 跨形態對帳 |
| **`S03`：快速軌道（`code.fast`）單檔三步分段推進** | 小於等於 100 行且零公開 API 變更之輕量修補（43 案） | 免開討論直接以 `code.fast` 立項、`prepare` 自動建 `fast_track_plan.md`、`gate_fp01..03` 同檔四態分段停駐（`PASS` vs. `IN_PROGRESS`）與單次一氣呵成連過相容 |
| **`S04`：儲備遷入、中途併入 `TODO` 尾端必驗與選配佇列** | `roadmap / todo promote` 立項與實作中途順手清同檔舊債 | `roadmap promote` 物理搬移、`todo promote` 自動 `plan add aw.todo@TODO-XX` 尾端必驗防遺忘、選配無侵入 `queue`（空佇列零檔案，取空自動清除） |
| **`S05`：開放式多主題技術調研與三種收尾出口** | 多檔 `R01..RN` 技術探索、附帶評測數據目錄或提前中止 | `aw.research@{topic}` 多實例、無 `changelog.md` 之 `bench_raw/` 附件目錄自然共存、直接封存 vs. 原地 `plan add code.full` vs. `plan override --truncate` 強制截尾 |
| **`S06`：滾動增殖母傘、跨流程混編與完工後衍生子案** | 43 案母傘統籌（32.1%）+ 7 案混種主計畫（5.2%） | 廢除 `umbrella_overview.md` 雙重帳本、依 `sub_*/changelog.md` 即時動態聚合、`plan set-active` 顯式切換母子焦點、`--no-active` 預開子案、母計畫整包歸檔防漏守門 |
| **`S07`：非單調返工防偽重驗、手改退回與多輪事後修訂** | 後期回改 `P01` 漏補測試、IDE 手改退回、單檔 `REV-01..06` | `plan check` 前置 `[x]` 防偽重驗自動降級、VS Code 手改 `[x] → [ ]` 下游拓撲自動正規化、`prepare_revision` 自動遞增 `@REV-0N` 追加章節與動態帳本敘述 |
| **`S08`：跨視窗 `handoff` 閱後即焚與無預警恢復膠囊** | 長任務跨對話換模型（`/pause` → `/continue`）與突發 Compaction | `plan insert aw.handoff`、`on_resume` 鉤子停駐 `(Paused)`、`plan resume` 執行 `resume_handoff` 物理閱後即焚並更新帳本敘述、無交接檔時 `markdown_cst` 萃取確定性恢復膠囊 |

## 1. 案例 `S01`：標準 `/auto` 研發全流程與實作中途 `insert` 熔斷討論

**模擬背景**：為 `knowledge-db` 新增符號別名查詢（案名：`kdb_symbol_alias`）。開局尚未確定規模先做討論，拍板後展開 `code.full` 走 `/auto` 合併規格，實作中途撞上跨模組別名碰撞問題以 `plan insert` 緊急熔斷討論，最後經 `P06` 簽核與無檔案 `kdb.docs` 守門結案封存。

### `T0`（14:30）— 探測本機焦點為 `none`，立項觸發 `prepare_discuss` 自動配號 `@init`

1. **Agent 與開發者動作**：
   - 開發者提出需求邊界討論。Agent 先執行 `plan current` 確認當前無鎖定計畫（回傳 `none` 且 `EXIT 0`）。
   - Agent 呼叫 `plan new kdb_symbol_alias`（未帶節點參數時預設掛載 `aw.discuss`）：內核調用 `agents-workflow.prepare_discuss`，自動產出 `resolved_param="init"`、由 `discuss.tmpl.md` 建立無可變狀態標頭的 `discuss_init.md`、回傳 `files=("discuss_init.md",)`，並將本機 `cache://agents-workflow/active_plan.json` 鎖定至本案。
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

   - [/] `aw.discuss@init` — 需求對齊與議題決策討論 (`discuss_init.md`)

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 14:30 | `new` (`aw.discuss@init`) | `Gemini 3.1 Pro` | 初始化計畫目錄、綁定本機焦點並建立 `discuss_init.md` |
   ```

### `T1`（14:48）— 開局討論定案，以 `plan add code.full` 尾端排入完整研發流程

1. **Agent 與開發者動作**：
   - 雙方於 `discuss_init.md` 鎖定 `DR-01`、`DR-02` 並勾選待辦閉合；開發者拍板走標準流程並用 `/auto` 推進。
   - Agent 執行 `plan check` 過掉 `aw.discuss@init`，接著執行 `plan add code.full` 將攤平後的 8 顆研發節點（`code.P01`～`code.P07` + `knowledge-db` 接線的 `kdb.docs`）排入帳本尾端，`code.P01` 自動成為新前沿 `[/]`（注意：`code.P01..07` 未掛 `prepare` 建檔鉤子，不會預先倒出 7 個空檔案）。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成開局需求對齊，鎖定 DR-01 與 DR-02"
   yscb aw plan add code.full --model "Gemini 3.1 Pro"
   ```
3. **當下的 `changelog.md`**：
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_1430_kdb_symbol_alias`
   > **建立日期**：2026-12-20 14:30

   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `aw.discuss@init` — 需求對齊與議題決策討論 (`discuss_init.md`)
   - [/] `code.P01` — 需求規格轉譯
   - [ ] `code.P02` — 架構設計與測試草案預排
   - [ ] `code.P03` — 介面與資料契約規格
   - [ ] `code.P04` — 實作步驟規劃
   - [ ] `code.P05` — 任務實作與偏差紀錄
   - [ ] `code.P06` — 自動化測試與實機 UX 驗收
   - [ ] `code.P07` — 完工總結與決策歸檔
   - [ ] `kdb.docs` — 三層文檔與符號對齊守門

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 14:48 | `add` (`code.full`) | `Gemini 3.1 Pro` | 尾端展開附加 `code.full`（共 8 步階） |
   | 2026-12-20 14:48 | `pass` (`aw.discuss@init`) | `Gemini 3.1 Pro` | 完成開局需求對齊，鎖定 DR-01 與 DR-02 |
   | 2026-12-20 14:30 | `new` (`aw.discuss@init`) | `Gemini 3.1 Pro` | 初始化計畫目錄、綁定本機焦點並建立 `discuss_init.md` |
   ```

### `T2`（15:05）— `/auto` 產出合併規格與測試草案，貪婪連過 `P01`～`P04`

1. **Agent 與開發者動作**：
   - Agent 建立 `P01-05_auto.md`（填妥 `## 1.`～`## 4.` 規格與 `## 5.` 未勾選之實作任務清單）與 `P06_test_plan.md`（測試草案預排）。
   - 呼叫 `plan check`：`gate_p01`～`gate_p04` 皆回傳 `PASS` 與各自命中的 `files`；探測至 `code.P05` 時 `gate_p05` 見 `## 5.1` 任務尚未勾選，回傳 `IN_PROGRESS` 與 `files=("P01-05_auto.md",)`，內核連環打勾前四關並平穩停駐於 `[/] code.P05`（`EXIT 0`）。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成 P01-04 合併規格、P05 任務拆解與 P06 測試草案預排"
   ```
3. **當下的 `changelog.md`（§1 節錄）**：
   ```markdown
   - [x] `aw.discuss@init` — 需求對齊與議題決策討論 (`discuss_init.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01-05_auto.md`)
   - [x] `code.P02` — 架構設計與測試草案預排 (`P01-05_auto.md`, `P06_test_plan.md`)
   - [x] `code.P03` — 介面與資料契約規格 (`P01-05_auto.md`)
   - [x] `code.P04` — 實作步驟規劃 (`P01-05_auto.md`)
   - [/] `code.P05` — 任務實作與偏差紀錄 (`P01-05_auto.md`)
   - [ ] `code.P06` — 自動化測試與實機 UX 驗收
   ```

### `T3`（15:18～15:25）— 實作中途撞上跨模組別名碰撞，以 `plan insert` 即時搶佔熔斷

1. **Agent 與開發者動作**：
   - **15:18（熔斷搶佔）**：Agent 改碼時發現不同模組可能註冊同名短別名，需請開發者拍板優先序，呼叫 `plan insert aw.discuss@alias_collision`。`prepare_discuss` 建立 `discuss_alias_collision.md`，新節點插在 `code.P05` 正上方接管唯一 `[/]`，原 `code.P05` 暫退為 `[ ]`（保留已綁定檔名）。
   - **15:25（解除熔斷）**：開發者拍板採完整限定名前綴優先（`DR-03`），Agent 閉合 `discuss_alias_collision.md` 並執行 `plan check`，前沿自動交還給 `[/] code.P05`。
2. **調用 CLI**：
   ```bash
   yscb aw plan insert aw.discuss@alias_collision --model "Gemini 3.1 Pro"
   # （討論定案寫妥 discuss_alias_collision.md 後）
   yscb aw plan check --model "Gemini 3.1 Pro" -m "鎖定跨模組別名碰撞裁決規則 (DR-03)"
   ```
3. **15:18 搶佔當下 vs. 15:25 解除後的 `changelog.md`（§1 對照）**：
   ```markdown
   # [15:18 搶佔熔斷中]
   - [x] `code.P04` — 實作步驟規劃 (`P01-05_auto.md`)
   - [/] `aw.discuss@alias_collision` — 需求對齊與議題決策討論 (`discuss_alias_collision.md`)
   - [ ] `code.P05` — 任務實作與偏差紀錄 (`P01-05_auto.md`)

   # [15:25 討論過關後，自動恢復 code.P05 為唯一前沿]
   - [x] `code.P04` — 實作步驟規劃 (`P01-05_auto.md`)
   - [x] `aw.discuss@alias_collision` — 需求對齊與議題決策討論 (`discuss_alias_collision.md`)
   - [/] `code.P05` — 任務實作與偏差紀錄 (`P01-05_auto.md`)
   ```

### `T4`（15:40～15:45）— 完成實作、`P06` 追溯門禁增量落盤與 `plan override --pass` 人工放行

1. **Agent 與開發者動作**：
   - **15:40**：Agent 完成源碼與單元測試、勾完 `P01-05_auto.md` `## 5.1`，執行 `plan check` 時因 `P06_test_plan.md` 漏映射 `FR-03` 被 `gate_p06` 回傳 `FAIL` 攔下——內核**先將已過關的 `code.P05` 增量落盤為 `[x]`**，停在 `[/] code.P06` 回傳 `EXIT 1` 與 `TRACEABILITY Fix Hint`。
   - **15:43**：Agent 補齊 `FT-03` 後重跑 `plan check`，`gate_p06` 回傳 `PASS`，因 `human_checkpoint=True` 平穩停駐於 `[/] code.P06`（`EXIT 0`）。
   - **15:45**：開發者確認純後端檢索無須額外人工 UI 操作，執行 `GATED` 指令 `plan override --pass` 強制放行 `code.P06` 為 `[x]`，前沿推進至 `[/] code.P07`。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成符號別名實作與單元測試"          # P05 -> [x], P06 缺 FR-03 -> EXIT 1
   yscb aw plan check --model "Gemini 3.1 Pro" -m "補齊 FR-03 測試映射，待人類驗收拍板"  # 停駐 human_checkpoint -> EXIT 0
   yscb aw plan override --pass --model "Human" -m "純後端索引查詢免實機 UX 驗收，確認放行"
   ```

### `T5` & `T6`（15:55～15:58）— 連過 `P07` 與無檔案 `kdb.docs`，封存並自動清空焦點快取

1. **Agent 與開發者動作**：
   - **15:55**：Agent 撰寫 `P07_walkthrough.md` 並同步 `docs/knowledge-db/` 文檔後執行 `plan check`，單次連過 `code.P07` 與無計畫檔之 `kdb.docs`（`verify_plan_docs` 回傳 `summary="三層文檔與符號對齊守門（核對 9 個公開符號）", files=()`），全案 10/10 達 `Completed`。
   - **15:58**：開發者執行 `plan archive kdb_symbol_alias`（`GATED`），終局全節點重驗通過後移入 `plans/archived/2026/12/`，本機 `active_plan.json` 自動歸零為 `none`。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成 P07 完工總結並同步三層文檔"
   yscb aw plan archive kdb_symbol_alias
   yscb aw plan current
   # stdout -> none  (EXIT 0)
   ```
3. **封存落盤的最終完整 `changelog.md`**：
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_1430_kdb_symbol_alias`
   > **建立日期**：2026-12-20 14:30

   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `aw.discuss@init` — 需求對齊與議題決策討論 (`discuss_init.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01-05_auto.md`)
   - [x] `code.P02` — 架構設計與測試草案預排 (`P01-05_auto.md`, `P06_test_plan.md`)
   - [x] `code.P03` — 介面與資料契約規格 (`P01-05_auto.md`)
   - [x] `code.P04` — 實作步驟規劃 (`P01-05_auto.md`)
   - [x] `aw.discuss@alias_collision` — 需求對齊與議題決策討論 (`discuss_alias_collision.md`)
   - [x] `code.P05` — 任務實作與偏差紀錄 (`P01-05_auto.md`)
   - [x] `code.P06` — 自動化測試與實機 UX 驗收 (`P06_test_plan.md`)
   - [x] `code.P07` — 完工總結與決策歸檔 (`P07_walkthrough.md`)
   - [x] `kdb.docs` — 三層文檔與符號對齊守門（核對 9 個公開符號）

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 15:58 | `archive` | `Human` | 全節點終局重驗通過，歸檔至 `archived/2026/12/` |
   | 2026-12-20 15:55 | `pass` (`code.P07`, `kdb.docs`) | `Gemini 3.1 Pro` | 完成 P07 完工總結並同步三層文檔 |
   | 2026-12-20 15:45 | `override --pass` (`code.P06`) | `Human` | 純後端索引查詢免實機 UX 驗收，確認放行 |
   | 2026-12-20 15:43 | `checkpoint` (`code.P06`) | `Gemini 3.1 Pro` | 補齊 FR-03 測試映射，待人類驗收拍板 |
   | 2026-12-20 15:40 | `pass` (`code.P05`) | `Gemini 3.1 Pro` | 完成符號別名實作與單元測試 |
   | 2026-12-20 15:25 | `pass` (`aw.discuss@alias_collision`) | `Gemini 3.1 Pro` | 鎖定跨模組別名碰撞裁決規則 (DR-03) |
   | 2026-12-20 15:18 | `insert` (`aw.discuss@alias_collision`) | `Gemini 3.1 Pro` | 搶佔前沿插入跨模組別名碰撞討論 |
   | 2026-12-20 15:05 | `pass` (`code.P01`..`code.P04`) | `Gemini 3.1 Pro` | 完成 P01-04 合併規格、P05 任務拆解與 P06 測試草案預排 |
   | 2026-12-20 14:48 | `add` (`code.full`) | `Gemini 3.1 Pro` | 尾端展開附加 `code.full`（共 8 步階） |
   | 2026-12-20 14:48 | `pass` (`aw.discuss@init`) | `Gemini 3.1 Pro` | 完成開局需求對齊，鎖定 DR-01 與 DR-02 |
   | 2026-12-20 14:30 | `new` (`aw.discuss@init`) | `Gemini 3.1 Pro` | 初始化計畫目錄、綁定本機焦點並建立 `discuss_init.md` |
   ```

## 2. 案例 `S02`：前期逐步分檔對齊（`P01`、`P02`），架構拍板後中途切換 `P03-05_auto.md`

**模擬背景**：強化 `core.filesystem` 符號連結防越界檢查（案名：`vfs_symlink_guard`）。因涉及底層安全邊界，開發者要求先逐步分檔審查 `P01` 與 `P02`（含預排 `P06` 測試草案），確認架構無誤後，後半段 `P03`～`P05` 直接以 `P03-05_auto.md` 一次推進，全程零工作流切換指令。

### `T0` & `T1`（09:00～09:25）— 開局討論後展開 `code.full`，先獨立完成 `P01_requirements_spec.md`

1. **Agent 與開發者動作**：
   - 完成 `discuss_init.md` 並執行 `plan add code.full`。
   - Agent 撰寫獨立檔 `P01_requirements_spec.md` 後執行 `plan check`：`gate_p01` 驗過整檔標題與需求表回傳 `PASS` 及 `files=("P01_requirements_spec.md",)`；往後探測 `code.P02` 時 `gate_p02` 回傳 `NOT_STARTED`，內核平穩停駐於 `[/] code.P02`（`EXIT 0`）。
2. **調用 CLI**：
   ```bash
   yscb aw plan new vfs_symlink_guard --model "Claude Opus 4.6"
   yscb aw plan check --model "Claude Opus 4.6" -m "鎖定 O_NOFOLLOW 防越界邊界 (DR-01)"
   yscb aw plan add code.full --model "Claude Opus 4.6"
   # （撰寫獨立檔 P01_requirements_spec.md 後）
   yscb aw plan check --model "Claude Opus 4.6" -m "完成 P01 獨立需求規格書 (FR-01~04, EC-01)"
   ```

### `T2`（09:42～09:46）— `code.P02` 雙產物守門（漏建 `P06` 測試草案被攔 → 補齊過關）

1. **Agent 與開發者動作**：
   - **09:42**：Agent 僅寫完 `P02_architecture_plan.md` 就跑 `plan check`，`gate_p02` 檢查發現缺少同步預排的 `P06_test_plan.md`，回傳 `FAIL`（`EXIT 1`）與 `Fix Hint`。
   - **09:46**：Agent 補建 `P06_test_plan.md` 測試案例草案（執行結果維持 `Pending`，`gate_p02` 允許草案未執行），重跑 `plan check` 通過並回報雙產物 `files=("P02_architecture_plan.md", "P06_test_plan.md")`，停駐於 `[/] code.P03`。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Claude Opus 4.6" -m "完成 P02 架構設計"                        # 缺 P06 草案 -> EXIT 1
   yscb aw plan check --model "Claude Opus 4.6" -m "完成 P02 架構設計並預排 P06 測試案例骨架"  # PASS -> EXIT 0
   ```

### `T3`（10:20）— 中途零指令切換 `P03-05_auto.md` 連過三關，並跨形態完成 `P01 <-> P06` 對帳

1. **Agent 與開發者動作**：
   - 開發者審閱 `P02` 架構無誤後授權後半段改走 `/auto`。Agent 直接建立 `P03-05_auto.md`（撰寫 `## 3.`、`## 4.`、`## 5.`）、完成源碼與單元測試、勾選 `## 5.1` 任務並填妥 `P06_test_plan.md` 測試結果，呼叫同一個 `plan check`。
   - `gate_p03`～`gate_p05` Python 邏輯自動匹配 `P03-05_auto.md` 對應章節並回傳 `PASS`；接著 `gate_p06` 直接從 `req.ledger_steps` 讀出 `code.P01` 帳本綁定的 **`P01_requirements_spec.md`** 與 `P06_test_plan.md` 完成 1:1 需求對帳，平穩停駐於 `[/] code.P06` 等待人類放行。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Claude Opus 4.6" -m "以 P03-05_auto.md 完成介面定稿、防越界實作與單元測試全綠"
   ```
3. **10:20 當下的混搭產物 `changelog.md`**：
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_0900_vfs_symlink_guard`
   > **建立日期**：2026-12-20 09:00

   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `aw.discuss@init` — 需求對齊與議題決策討論 (`discuss_init.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01_requirements_spec.md`)
   - [x] `code.P02` — 架構設計與測試草案預排 (`P02_architecture_plan.md`, `P06_test_plan.md`)
   - [x] `code.P03` — 介面與資料契約規格 (`P03-05_auto.md`)
   - [x] `code.P04` — 實作步驟規劃 (`P03-05_auto.md`)
   - [x] `code.P05` — 任務實作與偏差紀錄 (`P03-05_auto.md`)
   - [/] `code.P06` — 自動化測試與實機 UX 驗收 (`P06_test_plan.md`)
   - [ ] `code.P07` — 完工總結與決策歸檔
   - [ ] `kdb.docs` — 三層文檔與符號對齊守門

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 10:20 | `pass` (`code.P03`..`code.P05`), `checkpoint` (`code.P06`) | `Claude Opus 4.6` | 以 P03-05_auto.md 完成介面定稿、防越界實作與單元測試全綠 |
   | 2026-12-20 09:46 | `pass` (`code.P02`) | `Claude Opus 4.6` | 完成 P02 架構設計並預排 P06 測試案例骨架 |
   | 2026-12-20 09:25 | `pass` (`code.P01`) | `Claude Opus 4.6` | 完成 P01 獨立需求規格書 (FR-01~04, EC-01) |
   | 2026-12-20 09:10 | `add` (`code.full`), `pass` (`aw.discuss@init`) | `Claude Opus 4.6` | 鎖定 O_NOFOLLOW 防越界邊界 (DR-01) 並展開 `code.full` |
   | 2026-12-20 09:00 | `new` (`aw.discuss@init`) | `Claude Opus 4.6` | 初始化計畫目錄、綁定本機焦點並建立 `discuss_init.md` |
   ```

## 3. 案例 `S03`：快速軌道（`code.fast`）— 三步共用單一 `fast_track_plan.md` 分段推進

**模擬背景**：修復非互動管道下 ANSI 色碼殘留（案名：`cli_tty_color_fix`，修改 24 行、零公開 API 變更）。直接以 `code.fast` 立項，`FP01..FP03` 三步共用同一份 `fast_track_plan.md`。

### `T0` & `T1`（16:00～16:06）— 免討論直接以 `code.fast` 立項，先過 `FP01` 資格四門禁停於 `FP02`

1. **Agent 與開發者動作**：
   - **16:00**：Agent 執行 `plan new cli_tty_color_fix code.fast`：首步 `code.FP01` 的 `prepare`（`scaffold_outputs`）自動建立 `fast_track_plan.md`。
   - **16:06**：Agent 勾選 `### 1.1` 四大資格守門並於 `### 1.3` 列好待執行之 `- [ ] TASK-01 / FT-01 / RT-01`，改碼前先跑 `plan check`。`gate_fp01` 驗證 `### 1.1` 已閉合回傳 `PASS`；`gate_fp02` 見 `### 1.3` 任務尚為 `- [ ]` 回傳 `IN_PROGRESS`，平穩停駐於 `[/] code.FP02`（`EXIT 0`）。
2. **調用 CLI**：
   ```bash
   yscb aw plan new cli_tty_color_fix code.fast --model "Gemini 3.1 Pro"
   # （填妥 fast_track_plan.md §1 規劃後）
   yscb aw plan check --model "Gemini 3.1 Pro" -m "確認符合 Fast Track 四大資格守門並完成測試案例規劃"
   ```

### `T2` & `T3`（16:15～16:18）— 實作測試與結案審查一次連過 `FP02`、`FP03` 與 `kdb.docs` 並封存

1. **Agent 與開發者動作**：
   - Agent 完成 24 行修復與單元測試，勾完 `fast_track_plan.md` `### 1.3`、填妥 `## 2.` 測試日誌與 `## 3.` SOP 審查清單，執行一次 `plan check` 直接連過 `code.FP02`、`code.FP03` 與 `kdb.docs`（4/4 `Completed`），隨後由開發者 `plan archive` 封存（全目錄僅 `changelog.md` 與 `fast_track_plan.md` 兩檔）。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成 TTY 色碼自動降級實作、回歸測試與結案審查"
   yscb aw plan archive cli_tty_color_fix
   ```
3. **封存落盤的最終完整 `changelog.md`**：
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_1600_cli_tty_color_fix`
   > **建立日期**：2026-12-20 16:00

   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `code.FP01` — 敏捷資格四門禁與實作規劃 (`fast_track_plan.md`)
   - [x] `code.FP02` — 敏捷實作與回歸測試驗證 (`fast_track_plan.md`)
   - [x] `code.FP03` — SOP 品質審查與結案交付 (`fast_track_plan.md`)
   - [x] `kdb.docs` — 三層文檔與符號對齊守門（核對 2 個公開符號）

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 16:18 | `archive` | `Human` | 全節點終局重驗通過，歸檔至 `archived/2026/12/` |
   | 2026-12-20 16:15 | `pass` (`code.FP02`, `code.FP03`, `kdb.docs`) | `Gemini 3.1 Pro` | 完成 TTY 色碼自動降級實作、回歸測試與結案審查 |
   | 2026-12-20 16:06 | `pass` (`code.FP01`) | `Gemini 3.1 Pro` | 確認符合 Fast Track 四大資格守門並完成測試案例規劃 |
   | 2026-12-20 16:00 | `new` (`code.fast`) | `Gemini 3.1 Pro` | 以 `code.fast` 初始化計畫、綁定焦點並建立 `fast_track_plan.md` |
   ```

## 4. 案例 `S04`：長期儲備立項、中途併入 `TODO` 尾端必驗與選配短期佇列 (`queue`)

**模擬背景**：由長期儲備啟動 `kdb_cjk_tokenizer`，實作中途順手併入同檔案舊債 `TODO-14` 至隊尾防遺忘，同時按需記下一棒獨立 Benchmark 進選配 `queue`。

### `T0` & `T1`（10:00～10:35）— `roadmap promote` 立項與中途 `todo promote` 尾端排隊

1. **Agent 與開發者動作**：
   - **10:00**：執行 `roadmap promote kdb_cjk_tokenizer` 物理搬移 `plans/roadmap/kdb_cjk_tokenizer.md` 為新計畫目錄下的背景種子檔 `roadmap.md`，預設啟動 `aw.discuss@init` 並設為 `active`。討論定案後 `plan add code.full` 推進至 `[/] code.P05`。
   - **10:35**：改碼時發現全域 `plans/TODO.md` 的 `TODO-14`（「修正全形引號切分邊界」）位於同檔，獲授權執行 `todo promote TODO-14`（未帶 `--slug` 自動併入當前 `active` 計畫）：剪切寫入 `todo.md`，並自動執行 `plan add aw.todo@TODO-14` 排在帳本尾端（不打斷當前 `[/] code.P05`）。
   - **10:50（選配佇列）**：開發者敲定本案歸檔後下一棒獨立跑百萬行語料 Benchmark，Agent 呼叫 `queue add`（此時才首次建立 `plans/QUEUE.md`）。
2. **調用 CLI**：
   ```bash
   yscb aw roadmap promote kdb_cjk_tokenizer --model "Gemini 3.1 Pro"
   # （推進至 code.P05 中途併入同檔待辦，並順手記一筆選配下一棒佇列）
   yscb aw todo promote TODO-14 --model "Gemini 3.1 Pro"
   yscb aw queue add "執行 kdb 百萬行語料分詞 Benchmark"
   ```

### `T2` & `T3`（11:15～11:25）— 終點前漏勾 `TODO-14` 被隊尾節點攔下，補齊封存並接棒

1. **Agent 與開發者動作**：
   - **11:15**：Agent 完成主功能、`P07` 與文檔卻忘記處理 `todo.md` 內的 `TODO-14`，執行 `plan check` 時連過 `code.P07` 與 `kdb.docs`（增量落盤 `[x]`），在最後一關 `aw.todo@TODO-14` 停駐提醒（`check_todo` 見 `[TODO-14]` 未勾選回傳 `IN_PROGRESS`）。
   - **11:22～11:25**：補完 `TODO-14` 測試勾選過關後執行 `plan archive`；終端順手提示 `QUEUE.md` 下一棒，隨後 `queue pop` 取出開新案，`QUEUE.md` 取空後自動物理刪除。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成 P07 總結與三層文檔同步"          # 停駐於 [/] aw.todo@TODO-14
   yscb aw plan check --model "Gemini 3.1 Pro" -m "補齊 TODO-14 全形引號切分修復與測試"  # 10/10 Completed
   yscb aw plan archive kdb_cjk_tokenizer
   # stdout -> [Archived] 2026_12_20_1000_kdb_cjk_tokenizer (active -> none)
   # stdout -> [Next Up]  Q-01: 執行 kdb 百萬行語料分詞 Benchmark

   yscb aw queue pop --slug kdb_corpus_bench --model "Gemini 3.1 Pro"
   ```
3. **`kdb_cjk_tokenizer` 封存時的 `changelog.md`（§1 節錄）**：
   ```markdown
   - [x] `code.P06` — 自動化測試與實機 UX 驗收 (`P06_test_plan.md`)
   - [x] `code.P07` — 完工總結與決策歸檔 (`P07_walkthrough.md`)
   - [x] `kdb.docs` — 三層文檔與符號對齊守門（核對 6 個公開符號）
   - [x] `aw.todo@TODO-14` — 併入待辦驗收：修正全形引號切分邊界 (`todo.md`)
   ```

## 5. 案例 `S05`：開放式多主題技術調研與三種收尾流轉（含 `--truncate` 強制截尾）

**模擬背景**：評估純標準庫環境下之 WASM 外掛沙盒可行性（案名：`wasm_plugin_spike`），展示多主題調研、非計畫附件數據目錄共存與三種收尾路徑。

### `T0` & `T1`（13:00～14:15）— 連續兩輪主題調研與 `bench_raw/` 實測數據目錄共存

1. **Agent 與開發者動作**：
   - 以 `aw.research@runtime_survey` 立項過關後，再 `plan add aw.research@ipc_overhead` 追加第二份調研，並將實測 CSV 存入 `bench_raw/cold_start_samples.csv`。因 `bench_raw/` 無 `changelog.md`，第零公理自動視其為靜態附件目錄。
2. **調用 CLI**：
   ```bash
   yscb aw plan new wasm_plugin_spike aw.research@runtime_survey --model "Gemini 3.1 Pro"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成主流 WASM Runtime 依賴盤點"
   yscb aw plan add aw.research@ipc_overhead --model "Gemini 3.1 Pro"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成子行程橋接冷啟動實測（數據存於 bench_raw/）"
   ```

### `T2`（14:20～15:10）— 三種收尾流轉對照（直接封存 / 原地接實作 / `override --truncate` 截尾）

1. **Agent 與開發者動作**：
   - **出口 A（純調研直接封存）**：決定暫不實作、寫入 `plans/roadmap/` 後，因帳本兩顆調研節點本就 `2/2 [x]`，直接 `yscb aw plan archive wasm_plugin_spike` 即可封存。
   - **出口 B（原地轉入實作）**：決定直接落地，執行 `yscb aw plan add code.full`，在同目錄無縫往下走 `code.P01..kdb.docs`。
   - **出口 C（走到 `code.P01` 後決定中止後續實作，強制截尾）**：假設在出口 B 展開 `code.full` 並過完 `code.P01`（`[x]`），於 `[/] code.P02` 發現 Windows 權限沙盒成本過高決定放棄實作——開發者執行 **`plan override --truncate`**，直接截除 `code.P02..kdb.docs` 未執行尾段並記帳於 `§2`，隨即乾淨封存。
2. **出口 C 之 CLI 與截尾後最終 `changelog.md`**：
   ```bash
   yscb aw plan override --truncate --model "Human" -m "Windows Job Object 沙盒成本過高，轉入 roadmap 並截除 P02~kdb.docs"
   yscb aw plan archive wasm_plugin_spike
   ```
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_1300_wasm_plugin_spike`
   > **建立日期**：2026-12-20 13:00

   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `aw.research@runtime_survey` — 深度技術調研 (`research_runtime_survey.md`)
   - [x] `aw.research@ipc_overhead` — 深度技術調研 (`research_ipc_overhead.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01_requirements_spec.md`)

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 15:10 | `archive` | `Human` | 全節點終局重驗通過，歸檔至 `archived/2026/12/` |
   | 2026-12-20 15:08 | `override --truncate` (`code.P02`..`kdb.docs`) | `Human` | Windows Job Object 沙盒成本過高，轉入 roadmap 並截除 P02~kdb.docs |
   | 2026-12-20 14:40 | `pass` (`code.P01`) | `Gemini 3.1 Pro` | 完成沙盒橋接需求規格轉譯 |
   | 2026-12-20 14:20 | `add` (`code.full`) | `Gemini 3.1 Pro` | 調研通過，尾端展開附加 `code.full` |
   | 2026-12-20 14:15 | `pass` (`aw.research@ipc_overhead`) | `Gemini 3.1 Pro` | 完成子行程橋接冷啟動實測（數據存於 bench_raw/） |
   | 2026-12-20 13:42 | `add` (`aw.research@ipc_overhead`) | `Gemini 3.1 Pro` | 追加子行程冷啟動開銷調研 |
   | 2026-12-20 13:40 | `pass` (`aw.research@runtime_survey`) | `Gemini 3.1 Pro` | 完成主流 WASM Runtime 依賴盤點 |
   | 2026-12-20 13:00 | `new` (`aw.research@runtime_survey`) | `Gemini 3.1 Pro` | 初始化調研計畫並建立 `research_runtime_survey.md` |
   ```

## 6. 案例 `S06`：滾動增殖母傘、跨流程混編與一般計畫完工後原地衍生 `sub_01`

**模擬背景**：大型儲存引擎二期重構（案名：`storage_v2`）。母計畫無須維護 `umbrella_overview.md` 雙重帳本，立項先開 `sub_01`，完成後切回母層插 `aw.research@mmap_win32`，再混編加開 `sub_02`（`code.full`）與 `sub_03`（`code.fast`）。

### `T0` & `T1`（09:00～12:10）— 母層開局衍生 `sub_01`，完工後 `set-active` 切回母層補做調研

1. **Agent 與開發者動作**：
   - 母計畫 `storage_v2` 完成 `aw.discuss@init` 後，以 `--parent storage_v2` 開立 `sub_01_wal_engine`（本機 `active` 自動切進 `sub_01`）。
   - `sub_01` 跑完 `8/8 [x]` 後，呼叫 `plan set-active storage_v2` 顯式將焦點切回母計畫，執行 `plan add aw.research@mmap_win32` 實測過關。
2. **調用 CLI**：
   ```bash
   yscb aw plan new storage_v2 --model "Claude Opus 4.6"
   yscb aw plan check --model "Claude Opus 4.6" -m "確立儲存引擎二期總體邊界 (DR-01~03)"
   yscb aw plan new wal_engine code.full --parent storage_v2 --model "Claude Opus 4.6"
   # （sub_01 跑完 8/8 Completed 後，顯式切回母計畫追加調研）
   yscb aw plan set-active storage_v2
   yscb aw plan add aw.research@mmap_win32 --model "Claude Opus 4.6"
   yscb aw plan check --model "Claude Opus 4.6" -m "完成 Windows mmap 句柄釋放延遲實測"
   ```

### `T2` & `T3`（12:15～15:00）— 混編加開 `sub_02` / `sub_03`、即時聚合看板與整包歸檔防漏

1. **Agent 與開發者動作**：
   - 開立 `sub_02_mmap_reader`（`code.full`，自動對焦）並以 `--no-active` 預開 `sub_03_cli_stats`（`code.fast`，不搶焦點）。無參數 `yscb aw plan` 即時掃描所有 `sub_*/changelog.md` 渲染聚合看板（同理，一般獨立計畫跑完 `8/8 [x]` 後臨時下 `--parent` 補一顆 `sub_01`，亦零轉型指令直接生效）。
   - 待 `sub_01..03` 全數 `Completed` 後，執行 `plan archive storage_v2` 整包原子封存。
2. **調用 CLI 與即時聚合看板輸出**：
   ```bash
   yscb aw plan new mmap_reader code.full --parent storage_v2 --model "Claude Opus 4.6"
   yscb aw plan new cli_stats code.fast --parent storage_v2 --no-active --model "Claude Opus 4.6"
   yscb aw plan
   ```
   ```text
     2026_12_20_0900_storage_v2                 [2/2 steps] In Progress (1/3 subs completed)
       sub_01_wal_engine                        [8/8 steps] Completed
   *   sub_02_mmap_reader                       [0/8 steps] -> [/] code.P01
       sub_03_cli_stats                         [0/4 steps] -> [/] code.FP01
   ```
3. **封存時母計畫的最終 `changelog.md`**：
   ```markdown
   # 計畫狀態與變更帳本 (Plan Changelog)

   > **計畫名稱**：`2026_12_20_0900_storage_v2`
   > **建立日期**：2026-12-20 09:00

   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `aw.discuss@init` — 需求對齊與議題決策討論 (`discuss_init.md`)
   - [x] `aw.research@mmap_win32` — 深度技術調研 (`research_mmap_win32.md`)

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-20 15:00 | `archive` (含 `sub_01`..`sub_03`) | `Human` | 母計畫與 3 個子計畫終局重驗通過，歸檔至 `archived/2026/12/` |
   | 2026-12-20 12:16 | `spawn` (`sub_03_cli_stats`) | `Claude Opus 4.6` | 衍生子計畫 `sub_03_cli_stats` (`code.fast`) |
   | 2026-12-20 12:15 | `spawn` (`sub_02_mmap_reader`) | `Claude Opus 4.6` | 衍生子計畫 `sub_02_mmap_reader` (`code.full`) |
   | 2026-12-20 12:10 | `pass` (`aw.research@mmap_win32`) | `Claude Opus 4.6` | 完成 Windows mmap 句柄釋放延遲實測 |
   | 2026-12-20 11:32 | `add` (`aw.research@mmap_win32`) | `Claude Opus 4.6` | 尾端追加跨平台記憶體映射調研 |
   | 2026-12-20 09:30 | `spawn` (`sub_01_wal_engine`) | `Claude Opus 4.6` | 衍生子計畫 `sub_01_wal_engine` (`code.full`) |
   | 2026-12-20 09:28 | `pass` (`aw.discuss@init`) | `Claude Opus 4.6` | 確立儲存引擎二期總體邊界 (DR-01~03) |
   | 2026-12-20 09:00 | `new` (`aw.discuss@init`) | `Claude Opus 4.6` | 初始化母計畫並建立 `discuss_init.md` |
   ```

## 7. 案例 `S07`：非單調返工防偽重驗、VS Code 手改退回與多輪事後微修訂 (`aw.revision@REV-0N`)

**模擬背景**：RPC 連線逾時重試（案名：`rpc_timeout_retry`），連續驗證三種非線性返工與結案後微調行為。

### `T1`（14:05）— 後期回頭修改 `P01` 卻漏補 `P06` 測試，被前置防偽重驗自動降級攔截

1. **Agent 與開發者動作**：
   - 計畫已走到 `[/] code.P07`，Agent 應要求回頭在 `P01-05_auto.md` 新增 `FR-05` 並寫完 `P07_walkthrough.md`，卻忘記在 `P06_test_plan.md` 補對應測試就跑 `plan check`。
   - 內核重驗既有 `[x]` 節點時，`gate_p06` 回傳 `FAIL`；內核自動將 `code.P06` 降級退回為唯一活躍前沿 `[/]`（其下方 `code.P07` 退為 `[ ]`）並回傳 `EXIT 1`。補齊 `FT-05` 並經 `plan override --pass` 重簽後順利連過 `P07` 與 `kdb.docs`。
2. **調用 CLI**：
   ```bash
   yscb aw plan check --model "Gemini 3.1 Pro" -m "完成 P07 完工總結"  # gate_p06 重驗 FAIL -> 退回 [/] code.P06 (EXIT 1)
   # （補齊 FT-05 測試後）
   yscb aw plan check --model "Gemini 3.1 Pro" -m "補齊 FR-05 測試案例 FT-05"
   yscb aw plan override --pass --model "Human" -m "確認新增 FR-05 測試通過"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "連過 P07 與三層文檔守門"
   ```

### `T2`（14:30）— 開發者於 VS Code 直接將 `code.P05` 由 `[x]` 手改為 `[ ]` 強制退回

1. **Agent 與開發者動作**：
   - 開發者在編輯器直接把 `changelog.md` 的 `code.P05` 改回 `[ ]`。下次執行 `yscb aw plan resume` 時，內核自動將 `code.P05` 正規化為唯一前沿 `[/]`，並將其下方的舊 `[x]`（`code.P06..kdb.docs`）同步重置回 `[ ]` 待重驗，杜絕上游重寫後下游假綠。

### `T3`（15:10～16:08）— 完工後連續兩次 `plan add aw.revision`（`prepare_revision` 自動遞增與動態標題）

1. **Agent 與開發者動作**：
   - 全案 `9/9 [x]` 後尚未封存前，先後兩次執行 `plan add aw.revision`（免填 `@param`）：`prepare_revision` 自動掃描帳本配號為 `aw.revision@REV-01` 與 `aw.revision@REV-02`，在同一份 `revision_log.md` 尾端追加 `### [REV-02]` 區塊鷹架；過關時 `check_revision` 自動擷取區塊子標題回傳為帳本 `summary`！
2. **調用 CLI 與最終 `changelog.md`（§1 節錄）**：
   ```bash
   yscb aw plan add aw.revision --model "Gemini 3.1 Pro"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "微調預設退避基底由 100ms 改為 50ms"

   yscb aw plan add aw.revision --model "Gemini 3.1 Pro"
   yscb aw plan check --model "Gemini 3.1 Pro" -m "於逾時例外訊息補印重試次數"
   yscb aw plan archive rpc_timeout_retry
   ```
   ```markdown
   - [x] `code.P07` — 完工總結與決策歸檔 (`P07_walkthrough.md`)
   - [x] `kdb.docs` — 三層文檔與符號對齊守門（核對 4 個公開符號）
   - [x] `aw.revision@REV-01` — 事後微修訂：微調預設退避基底為 50ms (`revision_log.md`)
   - [x] `aw.revision@REV-02` — 事後微修訂：於逾時例外訊息補印重試次數 (`revision_log.md`)
   ```

## 8. 案例 `S08`：跨視窗 `handoff` 閱後即焚（`on_resume` 鉤子）與無預警 Compaction 恢復膠囊

**模擬背景**：WAL 分段壓縮實作（案名：`wal_segment_compaction`），對比「主動 `/pause` 建立交接快照換模型接手」與「來不及寫交接檔即觸發自動 Compaction」兩種恢復路徑。

### `T1`（Session A · 18:10）— 搶佔插入 `aw.handoff`，驗過結構後停駐 `(Paused)`

1. **Agent（Session A）與開發者動作**：
   - 於 `[/] code.P05` 實作中途執行 `plan insert aw.handoff`：`prepare_handoff` 自動配號 `aw.handoff@01` 並生成 `handoff.md`。
   - 填妥五大交接章節後執行 `plan check`：`check_handoff` 驗證標題與佔位符清零（允許 `## 2.` 保留未完成 `- [ ]` 待辦）回傳 `PASS`；因 `aw.handoff` 註冊了 `on_resume` 鉤子，內核保持停駐於 `[/] aw.handoff@01`（看板顯示 `(Paused)`）。
2. **調用 CLI**：
   ```bash
   yscb aw plan insert aw.handoff --model "Gemini 3.1 Pro"
   # （寫妥 handoff.md 後驗證凍結）
   yscb aw plan check --model "Gemini 3.1 Pro" -m "凍結 P05 分段壓縮現場，待新視窗接手 CRC 校驗"
   # stdout -> [PAUSED] handoff.md 結構檢核通過，計畫已凍結於 aw.handoff@01
   ```
3. **18:10 凍結當下的 `changelog.md`（§1 節錄）**：
   ```markdown
   - [x] `code.P04` — 實作步驟規劃 (`P01-05_auto.md`)
   - [/] `aw.handoff@01` — 中斷現場凍結交接（待接續） (`handoff.md`)
   - [ ] `code.P05` — 任務實作與偏差紀錄 (`P01-05_auto.md`)
   ```

### `T2`（Session B · 隔天 09:05）— 新模型執行 `plan resume` 觸發 `resume_handoff` 閱後即焚解鎖

1. **Agent（Session B）與開發者動作**：
   - 開新視窗切換為 `Claude Opus 4.6`，呼叫 `yscb aw plan resume`：內核調用 `agents-workflow.resume_handoff` `@task`，完整輸出並**物理刪除 `handoff.md`**，回傳更新後 `summary="中斷現場凍結交接（已消費清除）"` 與空 `files=()`；內核將 `aw.handoff@01` 標為 `[x]`、恢復 `[/] code.P05` 為唯一前沿，並同步印出 `code.P05` 的必讀 `refs` 路徑。
2. **調用 CLI 與接棒後 `changelog.md`**：
   ```bash
   yscb aw plan resume --model "Claude Opus 4.6"
   ```
   ```markdown
   ## 1. 工作流步階清單 (Workflow Steps)

   - [x] `aw.discuss@init` — 需求對齊與議題決策討論 (`discuss_init.md`)
   - [x] `code.P01` — 需求規格轉譯 (`P01-05_auto.md`)
   - [x] `code.P02` — 架構設計與測試草案預排 (`P01-05_auto.md`, `P06_test_plan.md`)
   - [x] `code.P03` — 介面與資料契約規格 (`P01-05_auto.md`)
   - [x] `code.P04` — 實作步驟規劃 (`P01-05_auto.md`)
   - [x] `aw.handoff@01` — 中斷現場凍結交接（已消費清除）
   - [/] `code.P05` — 任務實作與偏差紀錄 (`P01-05_auto.md`)
   - [ ] `code.P06` — 自動化測試與實機 UX 驗收
   - [ ] `code.P07` — 完工總結與決策歸檔
   - [ ] `kdb.docs` — 三層文檔與符號對齊守門

   ## 2. 變更與過站紀錄 (Audit Log)

   | 日期時間 | 動作 / 步階 | 模型 | 摘要 |
   | :--- | :--- | :--- | :--- |
   | 2026-12-21 09:05 | `resume` (`aw.handoff@01`) | `Claude Opus 4.6` | 消費並清除 `handoff.md`，恢復 `code.P05` 實作前沿 |
   | 2026-12-20 18:10 | `freeze` (`aw.handoff@01`) | `Gemini 3.1 Pro` | 凍結 P05 分段壓縮現場，待新視窗接手 CRC 校驗 |
   | 2026-12-20 18:05 | `insert` (`aw.handoff@01`) | `Gemini 3.1 Pro` | 搶佔插入中斷交接節點 |
   ```

### `T3`（延伸對照 · 10:20）— 無 `handoff.md` 突發 Compaction 時之確定性恢復膠囊

1. **Agent 與開發者動作**：
   - 於 `[/] code.P05` 施工途中未寫 `handoff.md` 即發生自動上下文壓縮；甦醒後呼叫同一顆 `yscb aw plan resume`，內核見前沿無 `on_resume` 鉤子，直接以 `markdown_cst` 掃描帳本綁定產物，萃取「當前前沿 + 已鎖定 `DR` 決策索引 + 當前綁定檔未勾選 `- [ ]` 任務 + 當步必讀 `refs`」輸出至終端，零盲讀恢復施工。
2. **調用 CLI 與終端恢復膠囊輸出**：
   ```bash
   yscb aw plan resume
   ```
   ```text
   [Recovery Capsule] 2026_12_20_1640_wal_segment_compaction
   • 當前前沿   : [/] code.P05 — 任務實作與偏差紀錄 (綁定產物: P01-05_auto.md, 已完成 6/10 步)
   • 已鎖定決策 :
     - [DR-01] (discuss_init.md) 壓縮分段採雙緩衝原子 rename，不阻塞唯讀查詢
     - [P02:DR-01] (P01-05_auto.md) CRC32 校驗尾塊固定 16 bytes 對齊
   • 當步未完項 (P01-05_auto.md §5.1 剩餘 1/4 項未勾選) :
     - [ ] TASK-04: 補齊損毀尾塊自動截斷恢復單元測試
   • 當步必讀指引 (Next Step Lens) :
     - skills : .agents/skills/testing-sop/SKILL.md
     - docs   : .agents/skills/development-sop/references/phase_05_task.md
   ```
