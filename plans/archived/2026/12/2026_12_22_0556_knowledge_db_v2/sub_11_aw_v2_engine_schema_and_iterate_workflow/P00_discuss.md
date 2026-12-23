# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_11_aw_v2_engine_schema_and_iterate_workflow  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：先於引擎與 Schema 層徹底對齊純 2.0 `Plan × Step × Workflow × Wire` 原語模型，補齊 `aw.sub-plan`、`aw.close`、`code.iterate`、`<step-id>[@<param>][#<key>]` 實例契約、`plan.md`（`Timeline` + 相對連結 + `Changelog`）、Skill `kind`/`trigger` 元資料與編譯期目錄巨集，作為下一波全倉 21 顆 Skill 心智重構的穩固地基。
- **核心目標**：
  1. 全棧 Schema 與程式碼統一使用 `steps` / `workflows` / `wires`（取代 `actions` / `composites`）。
  2. 全生態系 Step / Workflow ID 統一全小寫 `kebab-case`（`aw.research-frame`..`conclude`、`aw.sub-plan`、`aw.close`、`code.p01`..`p07`、`code.r-verify-api`、`code.r-impact`、`code.iterate-dev`、`code.iterate`、`kdb.sync-docs`）。
  3. 實裝 `<step-id>[@<param>][#<key>]` 實例契約：`@param` 為外部語義、`#key` 由下游 `prepare` task 自主分配，引擎僅守 `instance_id` 唯一性不變量。
  4. 計畫帳本定名為 `plan.md`（退役 `changelog.md` 與 `umbrella_overview.md`）：`## 1. Timeline` 僅留勾選狀態 + Step 實例 + `0..N` `[檔名](./相對路徑)` 相對連結（零敘述）；`## 2. Changelog` 僅記時間 / 事件 / 模型 / 摘要（零載體座標重複）。
  5. 實裝一等 Step `aw.sub-plan@<slug>#<NN>`（JIT + 預規劃雙路徑、父子 Gate 聯動、最多兩層硬上限）與 `aw.close[#<NN>]`（0 檔案純收關門禁，明確區分 `ACTIVE` / `IDLE` / `CLOSED` 三態）。
  6. 引入 `agents-workflow-coding` 第三條 Workflow `code.iterate`（`code.iterate-dev` 多輪短循環 `[REV-XX]` 豁免 P01~P05 與百行上限 → 直通 `code.p06` → 自動織入 `kdb.sync-docs` → `code.p07`；`gate_p06` 支援追溯 `[REV-XX]`）。
  7. 擴充 Skill 宣告 `kind` / `trigger`（與是否進 `AGENTS.md` 正交）與編譯期 Stage-2 目錄巨集 `@{aw.workflows_catalog}()`（自動依已註冊 `workflows` / 獨立 `steps` / `wires` 渲染目錄表）。
- **既有組件復用與查重 (Reuse Discovery)**：複用 `agents-workflow` 既有 `plan_engine.py`、`plan_ledger.py`、`workflow_dag.py`、`builtins_plan_hooks.py`、`builtins_macros.py`、`compiler.py`、`dev_validator.py`、`agents-workflow-coding/gates.py`、`knowledge-db` contributes 與 `core_v2/yscb/config/`。
- **邊界排除 (Explicitly Excluded)**：
  - 本子計畫不重寫 21 顆 Skill 提示詞內文與重命名現有 Skill 目錄（保留舊 Skill 目錄與舊 Skill 名稱可通過編譯測試，全部 Skill 重構與更名移交 `sub_12`）。
  - 零觸碰 1.x 主線（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`/`AGENTS.md`/`.agents/**`/`CHANGELOG.md`、`.vscode/settings.json`）。
- **架構影響範圍**：`core_v2/yscb/source/{agents-workflow,agents-workflow-coding,knowledge-db,ast,dev}/`、`core_v2/yscb/config/` 與 `core_v2/_meta/specs/` 活規格（同步維持 `verify_repo_meta.py` 1:1 門禁）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 三大核心名詞與全棧 Schema 統一：`Plan`（執行計畫容器）、`Step`（執行步驟，Schema key `"steps"`）、`Workflow`（集成標準步驟流，Schema key `"workflows"`）＋ `Wire`（跨模組自動織入，Schema key `"wires"`）；所有 Step/Workflow ID 統一全小寫 `kebab-case`（包含 `code.p01`~`code.p07`）。
- **[P00:DR-02]** Step 實例語法鎖定為 `<step-id>[@<param>][#<key>]`：`@param` 由外部填入業務語義，`#key` 由下游註冊者 `prepare` task 依業務規則分配（`aw.revision` 必配有順序無中斷遞增 `#01/#02`、`aw.todo` 跟隨 `#TODO-XX`、`aw.handoff` 與 `aw.close` 遞增 `#01/#02`、`aw.sub-plan` 遞增 `#01/#02` 對應 `sub_01_<slug>/`、`code.full`/`code.iterate` 不配 `#key` 天然拒重複），引擎僅守唯一鍵不變量。
- **[P00:DR-03]** 計畫帳本定名為 `plan.md`（退役 `changelog.md` 與 `umbrella_overview.md`）：`## 1. Timeline` 只留狀態、`instance_id` 與 `0..N` 個 `[檔名](./相對路徑)` 相對連結（零文字敘述）；`## 2. Changelog` 只放時間、事件、模型與摘要（不重複載體座標）。
- **[P00:DR-04]** 新增 `aw.sub-plan@<slug>#<NN>`（支援 `plan add` JIT 建子目錄與 `plan new --parent` 預規劃雙向同步，父子 Gate 聯動，子計畫內禁止再掛 `aw.sub-plan`）與 `aw.close[#<NN>]`（0 檔案純收關門禁，明確區分 `ACTIVE` / `IDLE` / `CLOSED` 三態；`plan archive` 與父計畫 `aw.sub-plan` 過站皆以 `CLOSED` 為準）。
- **[P00:DR-05]** `agents-workflow-coding` 新增 `code.iterate` Workflow（`code.iterate-dev` → `code.p06` → `code.p07`），`kdb.sync-docs` Wire 同時覆蓋 `["code.full", "code.iterate"]`；`code.iterate-dev` 於單一 `revision_log.md` 支援多輪 `[REV-XX]` 累積並透過結束勾選進入 `code.p06`；`gate_p06` 支援在無 `P01` 時驗證 `[REV-XX]` 追溯。
- **[P00:DR-06]** Skill 宣告擴充 `kind`（`command`/`protocol`/`standard`/`manual`/`how`/`specialist`/`meta`）與 `trigger`（`explicit`/`passive`/`hybrid`，與是否進 `AGENTS.md` 正交）；新增編譯期 Stage-2 巨集 `@{aw.workflows_catalog}()` 依註冊之 `workflows` / 獨立 `steps`（`standalone`）/ `wires` 自動渲染可用目錄表。

---

## 3. 開放議題與確認紀錄

- 所有架構設計與拆分粒度（`sub_11` 引擎與 Schema 層 + `sub_12` 全倉 21 顆 Skill 重構）已獲開發者確認並授權 Full Track + `/auto` 連續推進至 `P06` 驗收守門。
