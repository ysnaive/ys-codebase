# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_12_fullstack_v2_skill_architecture_refactor  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：建立在 `sub_11` 引擎與 Schema 地基上，徹底重構 `core_v2` 全倉 21 顆 Skill、參考手冊、`AGENTS.md` 底座與範本，消除所有 v1 計畫模式殘留與底座軟體領域滲漏，補齊 Phase 2 八項 v1 實戰不變量防線，使 2.0 提示詞完全貫徹 `Plan × Step × Workflow × Wire` 原生心智。
- **核心目標**：
  1. 實裝 Skill 五大正交命名系列（共 21 顆）：無前綴日常指令/協議（`plan`、`auto`、`pause`、`continue`、`context-init`、`discuss`、`research` 退役併入 Workflow、`todo`、`roadmap`、`queue`）、`standards-*`（`standards-testing`、`standards-docs`）、`manual-*`（`manual-yscb-cli`、`manual-kdb`、`manual-ast`）、`how-*`（`how-to-yscb`、`how-to-config-yscb`）、`<target>-<role>`（`blind-subagent`、`code-optimizer`、`test-optimizer`、`skill-creator`、`skill-optimizer`）。
  2. 合一 `new-plan` + `workflow-sop` 為單一 `plan` Skill，內嵌 `@{aw.workflows_catalog}()` 編譯期目錄與下游尺度插槽；退役頂層 `research` Skill（將 `research.md` 與 `code_research_guides.md` 下沉為 `plan/references/` JIT 參考手冊）。
  3. `AGENTS.md` 極簡 3 條取代原生工具攔截路由（`plan`、`manual-kdb`、`manual-ast`），徹底零污染計畫細項與非搶跑技能。
  4. `standards-docs` 底座 100% 去軟體領域滲漏（軟體工程 7 維度與雙層對齊移入 `agents-workflow-coding` 的 `references/coding-docs.md`）；同步清理 `auto`、`discuss.tmpl.md`、`revision_log.tmpl.md`、`how-to-yscb`、`context-init`、`roadmap`、`BlindSubagentStandards.md` 之領域滲漏與 v1 遺毒。
  5. 完整錨定 Phase 2 八項 v1 實戰不變量防線（寬泛反問＋JIT 先定案後排程、晉升原地復用、`discuss` 雙場景分流與 Two-Strike 熔斷、`research` 零污染 vs `revision` 四門禁與 `code.iterate` 邊界、`/auto` 跨步/跨子計畫零偽停靠與測試前必讀 `standards-testing`、軟體追溯鏈、`code-optimizer`/`test-optimizer` 2.0 銜接、全域基線防呆五件套）。
- **既有組件復用與查重 (Reuse Discovery)**：全面複用 `sub_11` 落地之 `steps`/`workflows`/`wires`、`plan.md`、`aw.sub-plan`、`aw.close`、`code.iterate`、Skill `kind`/`trigger` 與 `@{aw.workflows_catalog}()` 編譯器管線。
- **邊界排除 (Explicitly Excluded)**：零觸碰 1.x 主線與 `.vscode/settings.json`；本計畫不包含 `sub_06` A/B 實跑（待 `sub_11`+`sub_12` Windows 驗收通過後再恢復 `sub_06`）。
- **架構影響範圍**：`core_v2/yscb/source/{agents-workflow,agents-workflow-coding,knowledge-db,ast,dev}/`、`core_v2/yscb/config/` 與 `core_v2/_meta/specs/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 頂層 Skill 精簡收斂為 21 顆五大正交系列：`command`/`protocol` 無前綴（`plan` 合一取代 `new-plan`+`workflow-sop`；退役頂層 `research` 併入 `aw.research`/`code.research` Workflow）、`standards-*`（`standards-testing`、`standards-docs`）、`manual-*`（`manual-yscb-cli`、`manual-kdb`、`manual-ast`）、`how-*`（`how-to-yscb`、`how-to-config-yscb`）、`specialist`/`meta`（`blind-subagent`、`code-optimizer`、`test-optimizer`、`skill-creator`、`skill-optimizer`）。
- **[P00:DR-02]** `AGENTS.md §2` 路由表嚴格只收「取代原生工具 / 一偏差即失效」極簡 3 條：`plan`、`manual-kdb`、`manual-ast`；`kind` 與進不進 `AGENTS.md` 完全正交，並於 `skill-creator` 與插槽規範鎖定此門檻防日後灌水。
- **[P00:DR-03]** `agents-workflow` 底座 100% 領域無關純淨化：`standards-docs` 軟體 7 維度與雙層對齊下沉至 `agents-workflow-coding` 的 `references/coding-docs.md`；移除 `discuss.tmpl.md` 「計畫類型」與所有底座硬編碼軟體詞彙／`P01~P07`/`code.full`。
- **[P00:DR-04]** 全面補齊 Phase 2 八項 v1 實戰不變量防線，並對 `code.iterate` 補齊 `plan/references/code_iterate_dev.md` 執行手冊，完成全倉 `dev check --all --strict`、`aw compile` 0 warning 與全模組測試回歸。

---

## 3. 開放議題與確認紀錄

- 本子計畫排定於 `sub_11` 引擎與 Schema 層完成後接續推進至 `P06`，與 `sub_11` 一併於 Windows 原生 NTFS 統一全棧回歸驗收。
