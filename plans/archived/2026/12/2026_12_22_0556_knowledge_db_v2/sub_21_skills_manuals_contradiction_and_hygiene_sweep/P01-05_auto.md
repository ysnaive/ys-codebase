# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> 功能名稱：sub_21_skills_manuals_contradiction_and_hygiene_sweep  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：無（開發者於 Layer B Round 5 檢討與 4 路全倉盲審後顯式定案清零全部 P0 + P1 + P2 並再次盲審）  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 |
| :--- | :--- | :--- | :---: |
| **FR-01** | Round 5 兩處探索與結案分流小修 | ① `knowledge-db` 路由表補入「架構／技術調研盤點既有設計文檔前」；② `research.md` `aw.research-analyze` 廣域盤點明示優先執行已掛載領域取證指引；③ `code_p07_walkthrough.md` 與 `plan_engine.py` 對齊 `IDLE -> aw.close` 顯式結案分流。 | P0 |
| **FR-02** | 清零全倉 P0 自相矛盾與權限／契約衝突（17 項） | 逐項修復 `auto`（單次檢核與 `aw.batch` 免測例外）、`workflow-batch`（簽核後先 `plan check` 再 `plan insert`）、`P07_walkthrough.tmpl.md`（移自鎖核取框）、`P05`/`PXX-YY_auto`（`TASK-DOC` 限縮微觀 Docstrings）、`discuss.md`（停駐卡片時序）、`revision.md`（熔斷 `override --skip` 與 `revision_log` 衝突）、`plan/SKILL.md`（`BACKPROP` 合法重驗與 `aw.todo@`/`#` 分際）、`code_p03_api_spec.md`（對齊範本兩節）、`code_iterate_dev.md`（`kdb.sync-docs` 與 `IDLE` 語意）、`code_auto_fastpath.md`（`/manual-kdb` 路由）、`code-audit`（移除實作期殘留）、`how-to-yscb`（`ast clean` `[GATED]` 與 `kdb model download` 授權）、`standards-testing`（內建 `ResourceWarning`）、`author_guide_and_checklist.md`（補 `source_paths`/`kdb docs check`）、`SkillDesignStandards`／`YscbSkillDesignToolStandards`（統一門檻、目錄與門禁順序）及 `.storage.local`/`.config.local` 路徑去點化。 | P0 |
| **FR-03** | 清零全倉 P1 無意義跳轉、結構錯層與舊詞殘留（17 項） | 消除 `workflow-catalog`、`pause`/`continue`↔`handoff`、`standards-docs`↔`coding-docs`/`manual-kdb`、`registered-spaces.md` 等無意義或循環跳轉；統一 `HOW_TO_YSCB_MODULES` 標題層級與插槽名；清理 `blind-subagent` 雙 H1 與回報契約、`skill-audit`/`code-audit` 舊階段／舊檔名殘留、`manual-yscb-cli` `<cli_prefix>`、`roadmap` 虛擬 URI、`T-XX`→`TASK-XX`、`[P00:DR-01]`→`[P01:DR-01]` 等全部 P1 項目。 | P0 |
| **FR-04** | 清零全倉 P2 同義空話重複與輕微漂移（13 項） | 裁剪各技能與正文重複之 `常見踩坑指南` 與跨檔重複章節，修補 `skill-creator` `(EC-02)`、`workflow-batch` 內部函式名、`plan`/`handoff` 範本「前線」→「前沿」、`code_p06` `code.iterate` 說明、`aw target list` 統稱等 P2 項目。 | P1 |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `testing="off"` 與 `subagents="off"` 4 宿主編譯裁剪 | 任何新增或修改之 `@{skill}`、`@{path}`、`@{task}` 跨檔引用於 `testing="off"` / `subagents="off"` 與 4 宿主編譯下均須 0 Error / 0 Warning。 |
| **EC-02** | 二度 `/blind-subagent` 零錨定全倉覆審 | 重新物化乾淨編譯版後由 4 路盲審覆核，目標 0 P0 / 0 P1 殘留。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 合規與測試全綠 | 零觸碰 1.x 主線與 `.vscode/settings.json`；`dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` PASS、`aw compile` 0 warnings、受影響模組測試全數 PASS。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- `aw.todo` 實碼契約為「CLI 傳入 `aw.todo@TODO-XX` → 帳本正規化為 `aw.todo#TODO-XX`」；`core_v2` 實體目錄為無前導點之 `storage.local/` 與 `config.local/`；`code_p07_walkthrough.md` 條件子代理區塊已有 `@{if.begin}` 守門。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

- 橫跨 `core_v2/yscb/source/{agents-workflow,agents-workflow-coding,knowledge-db,ast,dev}/` 與母倉 `core_v2/yscb/config/agents-workflow/snippets/project_role.md` 之純資產與文檔契約對齊（外加 `plan_engine.py` 單行 `IDLE` 提示句與必要之 `registered-spaces` 內嵌／參考調整），不變更既有狀態機與 CLI 公開契約。
- **測試策略歸類**：`純文檔與組態／資產純化`（含 `plan_engine.py` 單行訊息微調）→ 跑通既有全量編譯與受影響模組回歸測試（`agents-workflow`、`agents-workflow-coding`、`knowledge-db`、`dev`、`ast`）。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/{agents_workflow/plan_engine.py,assets/**}` | Modify | 修復 `plan`/`auto`/`discuss`/`revision`/`research`/`pause`/`continue`/`todo`/`roadmap`/`workflow-batch`/`blind-subagent`/`how-to-*`/`standards-docs`/`skill-audit`/`skill-creator`/`manual-yscb-cli` 與標準／模板 P0~P2 |
| `core_v2/yscb/source/agents-workflow-coding/{contributes/agents-workflow.json,assets/**}` | Modify | 修復 `code_auto_fastpath`/`code_p01..p07`/`code_iterate_dev`/`code_perf_run`/`standards-testing`/`code-audit`/`coding-docs`/`P03`/`P05`/`P06`/`P07`/`PXX-YY_auto` P0~P2 |
| `core_v2/yscb/source/knowledge-db/{contributes/agents-workflow.json,assets/**}` | Modify | 修復 `AGENTS_SKILL_ROUTING`、`manual-kdb`（內嵌 `registered-spaces` 消跳板）、`doc-governance-guide.md`、`usage_guide.md`、`config_guide.md` |
| `core_v2/yscb/source/{ast,dev}/assets/**` | Modify | 修復 `ast/assets/usage_guide.md`（`ast clean` `[GATED]`）、`dev/assets/skills/manual-yscb-dev/SKILL.md`（裁剪重複踩坑） |
| `core_v2/yscb/config/agents-workflow/snippets/project_role.md` | Modify | `.storage.local`/`.config.local` 去前導點對齊 Core 2.0 實體目錄 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- `[P02:DR-01]`：`manual-kdb` 直接內嵌 `@{kdb.spaces_table}()` 並移除僅 9 行之 `references/registered-spaces.md` 跳板，同步更新 `knowledge-db/contributes/agents-workflow.json`（若有宣告）與測試斷言。
- `[P02:DR-02]`：`SkillDesignStandards.md` 統一建議行數門檻為 `≤ 120 行（硬上限 500 行）`，`audit-rubric` / `skill-creator` / `extension-guide` 全數對齊單一真理。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- 無 Public API 簽名變更；`PlanCheckOutput.message`（`IDLE` 態）補充顯式結案接續提示並保留 `"All queued steps passed (IDLE)."` 前綴相容。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- 逐模組批次修補後，於孤立 ext4 跑通 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile`（含 4 宿主與 `testing="off"`）及全量模組測試，隨後以乾淨物化結果派發 4 路 `/blind-subagent` 零錨定覆審確認無殘留矛盾與跳板。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- 屬 `core_v2/` 艙內技能與模板資產純化，零觸碰 1.x `docs/` 與根目錄 `CHANGELOG.md`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Implementation Tasks)

- [x] **TASK-01**：完成 Round 5 4 處小修（`knowledge-db` 路由、`research.md`、`code_p07_walkthrough.md`、`plan_engine.py`）（FR-01）
- [x] **TASK-02**：清零 `agents-workflow` 模組全部 P0 + P1 + P2（FR-02, FR-03, FR-04）
- [x] **TASK-03**：清零 `agents-workflow-coding` 模組全部 P0 + P1 + P2（FR-02, FR-03, FR-04）
- [x] **TASK-04**：清零 `knowledge-db`、`ast`、`dev` 與 `core_v2/yscb/config/` 全部 P0 + P1 + P2（FR-02, FR-03, FR-04）
- [x] **TASK-05**：孤立 ext4 全量驗證（`dev check --strict`、`verify_repo_meta.py`、`aw compile`、受影響模組測試）並以乾淨物化樹執行二度 4 路 `/blind-subagent` 覆審與殘項收口（EC-01, EC-02, NFR-01）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 將 `SubagentStandards.md` §1~§3 抽至共用片段 `_subagent_core_fragment.md`，讓 `SubagentStandards` 與 `BlindSubagentStandards` 皆為單一 H1 且零額外跳轉 | 已通過 `dev check --strict` 與 35/35 測試 |
| TASK-04 | Minor | 保留 `manual-kdb/references/registered-spaces.md`（保護 `test_governance_and_e2e.py` 及大倉 15+ 空間場景不膨脹主檔），改清除其內部巨集語法洩漏 | 已通過 `knowledge-db` 28/28 測試 |
| TASK-05 | Minor | 二度 4 路盲審檢出 `skill-creator` §4→§3、`audit-rubric` TOC 錨點等 R1 裁剪衍生項與 20 處細部對齊，原地一併修補並重跑全量回歸全綠 | 已全數收口並重驗通過 |
