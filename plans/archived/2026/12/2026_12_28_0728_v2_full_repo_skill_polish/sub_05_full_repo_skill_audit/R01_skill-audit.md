# 專題調研與分析報告 (Research Report)

> **調研主題**：2.0 全倉 Skill 與 `AGENTS.md` 五維靜態審計（`skill-audit`）  
> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；`§2` 採完全自由格式排版，依主題性質客觀呈現實證與分析，嚴禁硬湊無意義陪跑方案。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：`sub_04_skill_audit_polish` 已依 2025–2026 實證研究將 `SkillDesignStandards.md`、`YscbSkillDesignToolStandards.md`、`skill-audit` 與 `aw` 編譯器（目標感知 `disable-model-invocation: true` 硬鎖與 `trigger: "hybrid"` 分級）升級為最新第一性原則 SSOT。本子計畫（`sub_05`）須對 `ys-codebase` 全倉 36 個已編譯技能與根目錄 `AGENTS.md` 執行首次全面五維只讀靜態審計與反事實消融（Tier-1 Counterfactual Ablation），找出所有 `Critical` / `Warning` / `Suggestion` 缺口、常駐預算瓶頸與兄弟技能整併候選，作為 2.0 發版前最終精修的實證依據。
- **調研範疇與約束條件**：
  - **目標範疇**：根目錄 `AGENTS.md`、全部 36 個已編譯技能（`.agents/skills/` 與各 host 輸出，如 `.claude/skills/`）及其對應原始碼（`yscb/source/{agents-workflow,agents-workflow-coding,dev,gdrive-workspace,knowledge-db}/assets/`、`yscb/config/agents-workflow/` 及各模組 `contributes/agents-workflow.json` 與注入片段）。
  - **信任範疇（Trust Scope）**：1st-Party 第一方內部倉（適用 `Honest-but-Buggy` 威脅模型與 D5 通用安全基線；不套用外部／不受信任套件之深度 DDIPE 與 Risk Tier 審查）。
  - **評估維度與硬性約束**：嚴格對照 `SkillDesignStandards.md` 與 `audit-rubric.md` 五大維度（D1 Metadata／`agentskills.io` Schema／觸發精準度、D2 Context 經濟學／Deterministic-First／Anti-Over-Exploration／漸進揭露、D3 自由度與跨宿主可攜性、D4 工作流護欄與驗證閉環、D5 全套件通用安全基線）＋ Tier-1 反事實消融與偽陽性反詰。**審計期間嚴格只讀，拍板前禁止改動任何正式技能或設定檔。**
  - **4 分片互斥分工（`/swarm` 並行只讀審計）**：
    1. **Shard 1 (`audit-aw`)**：`AGENTS.md` 整體結構與常駐預算 ＋ `yscb/source/agents-workflow` 17 個技能與標準文件一致性。
    2. **Shard 2 (`audit-coding`)**：`yscb/source/agents-workflow-coding` 7 個技能、全部 `references/` 與 `CodeQualityStandards.md`。
    3. **Shard 3 (`audit-eco`)**：生態模組 4 個技能（`manual-yscb-dev` 含 4 份參考、`gdrive-workspace`、`manual-kdb`、`standards-docs`）及 `core`/`dev`/`ast`/`knowledge-db`/`gdrive-workspace`/`vscode-support` 模組 `contributes/` 注入片段。
    4. **Shard 4 (`audit-project`)**：專案層 8 個技能（7 個 `dev-mod-*` ＋ `release-modules`）與 `yscb/config/agents-workflow/`，外加全倉 36 技能常駐字元／位元組量化量測、多宿主硬鎖投影核對與跨套件兄弟技能整併盤點。
    5. **交叉反詰與彙整 (`audit-falsifier`)**：於四分片回報後啟動，逐條驗證數據、反詰偽陽性，並彙整分級審計報告寫入 `§2` 與 `§3`。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 全倉常駐預算、多宿主投影與嚴格 Schema 實測總表

經跨四分片彙整並以只讀腳本全量復測根目錄 `AGENTS.md` 與 `.agents/skills/` 全部 **36 個已編譯技能**（含 37 份 `references/*.md`、8 個含 `contributes/agents-workflow.json` 之生態模組與 5 份專案片段），實測基線如下：

| 指標項目 | 實測數值 | 門檻基準 | 狀態 | 備註 |
| :--- | :--- | :--- | :---: | :--- |
| `AGENTS.md` 常駐體積 | **`64L` / `7,667 B` (`7.49 KB`)** | `≤ 150L` 且 `≤ 12 KB` | PASS | 來源 `AgentsStandards.md` (`43L`) + 專案片段 |
| 全部 36 技能 `description` 總計 | **`7,751 chars` / `7,751 B` (`7.57 KB`)** | 單項依分級控管 | WARNING | `31` 項 `dmi=false` (`6,991 B`) + `5` 項 `dmi=true` (`760 B`) |
| **全倉總常駐載荷** | **`15,418 B` (`15.06 KB`)** | 愈精簡愈佳 | WARNING | 排除 5 個 `dmi=true` 後為 **`14,658 B` (`14.31 KB`)**；7 個 `dev-mod-*` 佔 **`3,330 B` (`21.6%`)** |
| 觸發分級分佈（Layer-1 註冊表） | `14 passive` / `17 hybrid` / `5 explicit` | 明確對應分級 | WARNING | `hybrid` 同時混用 `B-Assist` 與 `Track A` 寫法（見 `W-02`） |
| 多宿主 DMI 硬鎖投影 | **`36 / 36` 精準**（`5` 項 `dmi=true`） | `explicit` 必鎖 | PASS | 目前 `release_targets=["antigravity"]`；無 `.claude/skills/`、`.opencode/skills/` |
| 嚴格 YAML 1.2 純量 `: ` 檢查 | **`21 / 36` 違規 (`58.3%`)** | `0` 違規 | **CRITICAL** | 跨分片反詰補抓 Shard 4 全部 7 個 `dev-mod-*`（見 `C-01`） |
| `description` 含禁用 `<` / `>` | **`2 / 36` 違規** | `0` 違規 | **CRITICAL** | `manual-ast` (`>150L`)、`workflow-code-iterate` (`->` ×2) |
| `description` 超出分級預算 | **`15 / 36` 違規** | `explicit≤100` / `hybrid≤180` / `passive≤300` | WARNING | `explicit` 4/5、`passive` 1/14、`hybrid` 10/17（含 6 項 Track-A 語氣） |
| `SKILL.md` 超出 `120L` 建議上限 | **`1 / 36` 違規** | `≤ 120L`（硬上限 `500L`） | WARNING | `how-to-yscb` (`123L`)；另 `how-to-config-yscb` 達 `113L` |
| `references/*.md > 100L` 缺 TOC | **`2 / 37` 份** | 須含 `## Contents` | SUGGESTION | `manual-yscb-dev` 兩份參考（`120L`、`162L`） |
| 零違規健康基線 | `0` 孤兒／斷鏈／多層鏈／未知鍵／`README.md` | `0` 違規 | PASS | D5 第一方安全基線 **PASS**（僅 1 項 D4/D5 交互確認缺口見 `W-10`） |

**4 分片與宿主投影明細摘要**：
- **Shard 1 (`agents-workflow`, 17 技能)**：`description` 總計 `3,117 B`（15 項 `dmi=false` 為 `2,888 B`）；`auto`/`skill-audit` 正確投影 `dmi=true`；9 技能有未引號 `: `；`how-to-yscb` 編譯後 `123L`。
- **Shard 2 (`agents-workflow-coding`, 7 技能 + 4 參考 + `CodeQualityStandards.md`)**：`description` 總計 `1,520 B`；`code-audit`/`test-audit` 正確投影 `dmi=true`；4 技能有未引號 `: `、2 技能含禁用 `>`；三態 `subagents` 與雙態 `testing` 條件巨集保護完整。
- **Shard 3 (生態模組 4 技能 + 模組 `contributes/`)**：`manual-yscb-dev`（`311c` + 未引號 `: `）、`gdrive-workspace`（`210c`）、`manual-kdb`（`263c`）、`standards-docs`（`188c`）；後三者因原始檔已加雙引號而通過嚴格 YAML 檢查。反詰另補審 `gcp-support/contributes/agents-workflow.json`，確認其 `config_guide.md` 與 `gdrive-workspace`、`vscode-support` 存在相同 H3 標題劫持與硬編碼 CLI 問題。
- **Shard 4 (專案層 8 技能 + 5 片段)**：7 個 `dev-mod-*`（`1,936 B`，皆含未引號 `Trigger when: `）+ `release-modules`（`206c`，`dmi=true`）。內建 4 目標 DMI 矩陣為 `antigravity`（`.agents/skills`, `supports_dmi=true`）、`claude`（`.claude/skills`, `supports_dmi=true`）、`opencode`（`.opencode/skills`, `supports_dmi=false`）、`codex`（`.agents/skills`, `supports_dmi=false`）。

---

### 2.2 五維分級審計發現（去重彙整）

以下按嚴重度（`Critical` → `Warning` → `Suggestion`）完成跨分片去重，並明確區分 **「編譯器決定性修復」** 與 **「Layer-1 原始資產修復」**。

#### Critical（2 類，影響 21 個技能）

1. **`C-01` `[D1]` 未加引號之 YAML 純量 `: `（colon-space）破壞嚴格 YAML 1.1/1.2 解析器（`21 / 36` 技能）**
   - **影響範圍**：
     - `yscb/source/agents-workflow/assets/skills/{discuss,manual-yscb-cli,plan,queue,roadmap,skill-audit,todo,workflow-batch,workflow-research}/SKILL.md:3`（9 項）
     - `yscb/source/agents-workflow-coding/assets/skills/{manual-ast,workflow-code-full,workflow-code-iterate,workflow-code-perf-loop}/SKILL.md:3`（4 項）
     - `yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md:3`（1 項）
     - `yscb/config/agents-workflow/skills/dev-mod-{ast,aw,aw-coding,core,dev,kdb,vscode-support}/SKILL.md:3`（7 項，跨分片反詰補抓）
   - **實證與根因**：上述 21 份檔案的 `description:` 純量皆未包覆引號卻含 `: `（如 `Trigger when: ...`、`retrieval: ...`、`code.full: ...`）。`yscb/source/agents-workflow/agents_workflow/frontmatter.py:51-73`（`_parse_scalar`）僅擋開頭 `@` 並截斷 ` #`，未檢核 YAML 1.2 §7.3.3 禁用之純量 `: `，使缺陷於 Antigravity 寬鬆載入器下被掩蓋，一旦啟用 `claude`／`codex`／`opencode`（`PyYAML`／`js-yaml`／`gray-matter`／`serde_yaml`）將直接解析失敗。
   - **處方**：
     - **【編譯器決定性修復】** 於 `frontmatter.py` 嚴格拒絕未引號 `: `／尾端 `:`（或於 `compiler.py` 輸出階段安全序列化引號），並同步修正 `SkillDesignStandards.md:15`（補齊內文 `: ` 規範）與 `skill-audit/references/refactoring-patterns.md:29,32`。
     - **【原始資產修復】** 將 21 份 Layer-1 `SKILL.md:3` 的 `description:` 統一加引號（含 `@{skill}("...")` 時優先用單引號 `'...'` 避免衝突）。
2. **`C-02` `[D1]` `description` 含禁用角括號 `>` 違反 `agentskills.io` Schema（`2 / 36` 技能）**
   - **影響範圍**：`yscb/source/agents-workflow-coding/assets/skills/manual-ast/SKILL.md:3`（`(>150L)`）與 `workflow-code-iterate/SKILL.md:3`（`revision_log.md -> P06 -> P07` 共 2 處）。
   - **實證與根因**：違反 `SkillDesignStandards.md §1.1`（`NEVER < or >`）；在 `<skills>` XML 封裝中會被轉義為 `&gt;` 或遭嚴格 Schema 拒載，且 `compiler.py:1746-1765` 目前未設 `<`/`>` 與 `>1024c` 攔截。
   - **處方**：**【編譯器決定性修復】** 於 `compiler.py` 新增 `<`/`>` 及 `>1024c` 硬驗證；**【原始資產修復】** 改為 `(over 150L)` 與 `revision_log.md to P06 to P07`。

#### Warning（11 項，已跨分片去重）

1. **`W-01` `[D1]` `explicit`（B-Strict）`description` 超出 `≤ 100c` 預算且未採防誤觸公式（`4 / 5` 違規）**
   - **來源**：`yscb/config/agents-workflow/skills/release-modules/SKILL.md:3`（`206c`）、`yscb/source/agents-workflow-coding/assets/skills/{test-audit,code-audit}/SKILL.md:3`（`169c`、`156c`）、`yscb/source/agents-workflow/assets/skills/auto/SKILL.md:3`（`144c`）；僅 `skill-audit`（`85c`）合規。
   - **處方**：改寫為 `'Explicit @{skill}("<id>") ONLY (NEVER auto-trigger): <短標籤>.'`（`≤ 100c`），移除內部代碼（`D1-D5`/`T-01..T-06`），在無 `dmi` 宿主提供縱深防禦並淨省約 **`~310 B`** 常駐預算。
2. **`W-02` `[D1]` `passive`/`hybrid` `description` 超預算與 `hybrid` 分類語意漂移（`11 / 31` 違規）**
   - **來源**：
     - `passive`（`≤ 300c`）：`yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md:3`（`311c`，名詞開頭）。
     - 真 `B-Assist`（`≤ 180c`）：`how-to-config-yscb`（`212c`）、`skill-creator`（`210c`）、`workflow-code-iterate`（`213c`）、`blind-subagent`（`199c`）。
     - `Track-A 語氣但標為 trigger: "hybrid"`（均 `199–273c`，超過 `180c` 但低於 `300c`）：`workflow-code-perf-loop`（`273c`）、`discuss`（`245c`）、`workflow-research`（`238c`）、`workflow-code-full`（`224c`）、`plan`（`207c`）、`workflow-batch`（`199c`）。
   - **處方**：於 `YscbSkillDesignToolStandards.md:84` 明確區分「`hybrid` 之 Track-A 雙模式（`≤ 300c`）」與「`B-Assist` 明確請求型（`≤ 180c`）」；將 `manual-yscb-dev` 壓至 `≤ 280c` 並動詞前置，將 4 個真 `B-Assist` 壓至 `≤ 180c`（改用 `explicit invocation` 取代冗長巨集重複），並將 `workflow-code-full`/`workflow-code-perf-loop` 統一為動詞前置（或重標 `passive`）。
3. **`W-03` `[D2]` `how-to-yscb` 編譯後突破 `120L` 上限（`123L`），`how-to-config-yscb` 瀕臨臨界（`113L`）**
   - **來源**：`yscb/source/agents-workflow/assets/skills/how-to-yscb/SKILL.md:52`（`@{slot}("HOW_TO_YSCB_MODULES")` 內聯展開 63L 至 `123L`）與 `how-to-config-yscb/SKILL.md`（因 `HOW_TO_CONFIG_MODULES` 膨脹至 `113L`）。
   - **處方**：將兩個模組清單槽位下沉至 `./references/module-cards.md` 與 `./references/module-config-checklists.md`，於 Angle C／Step 1 才按需載入，使兩者主體穩定於 `~60–65L`。
4. **`W-04` `[D2]` 7 個 `dev-mod-*` 與 `AGENTS.md` 路由表雙重常駐冗餘（`3,330 B` = `21.6%` 全倉常駐）及內文重複樣板**
   - **來源**：`yscb/config/agents-workflow/snippets/dev_mod_routing.md:1-7`（編譯 `AGENTS.md:45-51` 佔 `1,394 B`）＋ 7 份 `dev-mod-*/SKILL.md:3`（`1,936 B`）每回合重複相同括號關鍵字；且 `dev-mod-{ast,core,dev,kdb,vscode-support}` 重複 `manifest.json /readonly`、`STALE_CONTRACT_ARTIFACT` 與通用 Track A 流程（~25–35L，已屬 `manual-yscb-dev` 與 `dev check` 職責）。
   - **處方**：建議採 §2.3 樞紐整併方案（淨省 `~2,800–3,000 B`）；若維持分拆，至少移除 `dev_mod_routing.md` 重複括號清單並將共用發版／檢查步驟改指 `@{skill}("manual-yscb-dev")`。
5. **`W-05` `[D3]` 三個生態模組於 `HOW_TO_CONFIG_MODULES` 使用 `###` 標題，破壞 `how-to-config-yscb` 大綱並劫持兄弟模組**
   - **來源**：`yscb/source/{gcp-support,gdrive-workspace,vscode-support}/assets/config_guide.md:1`（編譯 `.agents/skills/how-to-config-yscb/SKILL.md:51-89`）。
   - **實證**：三個 `### ... Configuration Checklist` 標題與 `### Step 1`/`### Step 2` 同級，致使後繼之 `knowledge-db`（L72-75）與 `agents-workflow-coding`（L77）清單項目被錯誤歸屬至 `### gdrive-workspace Configuration Checklist` 下。
   - **處方**：三份檔案皆改為扁平清單（`- **`<mod>` (...)**:`），對齊 `ast`/`dev`/`knowledge-db`。
6. **`W-06` `[D3]` 跨宿主可攜性缺陷：硬編碼 CLI／斜線前綴與 Antigravity 專屬工具參數**
   - **來源**：
     - 硬編碼／重複 CLI：`gdrive-workspace/assets/usage_guide.md:5-7`（編譯出雙重命令）、`gdrive-workspace/assets/config_guide.md:5`、`vscode-support/assets/{usage_guide,config_guide}.md`、`gcp-support/assets/config_guide.md:7`（裸 `yscb config set`）、`dev-mod-ast:43`、`dev-mod-core:57-59`、`dev-mod-dev:47-49`。
     - 硬編碼 `/release-modules`：`yscb/config/agents-workflow/skills/release-modules/SKILL.md:3,9,14,33`（未用 `@{skill}("release-modules")`，破壞 `opencode`/`codex` 前綴）。
     - 宿主專屬參數：`yscb/config/agents-workflow/snippets/engineering_standards.md:5`（`Append=True` 注入 `AGENTS.md:60`）與 `devcontainer_guardrails.md:6`（`WaitMsBeforeAsync` 注入 `manual-yscb-cli:47`）。
   - **處方**：CLI 一律改用 `@{task}(...)`、技能引用改用 `@{skill}(...)`、工具參數改為宿主中立措辭或以 `@{if.begin}(target="antigravity")` 條件包裹。
7. **`W-07` `[D3]` `code-audit` 跨檔搜尋契約衝突（`grep_search` vs `ast.grep`）與內部槽位外洩**
   - **來源**：`yscb/source/agents-workflow-coding/assets/skills/code-audit/SKILL.md:26`、`references/diagnostic-matrix.md:20`、`references/exploration-and-delegation.md:24` 要求跨倉驗證使用 `@{task}("ast.refs")` + `@{locale}("agent_tool.grep_search")`（編譯為 `grep_search`），直接與 `AGENTS.md:44`（"`grep_search` is single-file only"）衝突；另 `diagnostic-matrix.md:23` 外洩未展開內部槽位字面 ``+ `CODE_AUDIT_STANDARDS` ``。
   - **處方**：3 處改用 `@{task}("ast.grep")`（註明原生 grep 僅限未建索引檔），並將 `` `CODE_AUDIT_STANDARDS` `` 改為 `project-injected audit standards (if present in SKILL.md)`。
8. **`W-08` `[D2/D3]` 中央標準文件重複抄寫與 Deterministic-First 違規**
   - **來源**：`manual-yscb-dev/references/contributes_and_skill_packs.md:135-157`（23L 重複 `YscbSkillDesignToolStandards.md §2.2` 巨集表）；`manual-yscb-dev/references/acceptance_and_release.md:9-19`（逐字傾倒 47 條 `KNOWN_RULE_IDS`，重複決定性 `dev check --strict`）；`code-audit/references/refactoring-playbook.md:5-14`（10L 重複 `CodeQualityStandards.md:32-41`）；`manual-kdb/references/doc-governance-guide.md:3-8`（重複 `standards-docs/SKILL.md:24-28`）。
   - **處方**：改以 `@{path}("aw.standard://...")` 或 `@{skill}(...)` 連結 SSOT（保留 `doc-governance-guide.md` 以維持 `kdb.sync-docs` 掛載）；`acceptance_and_release.md` 僅留 6 大類與 ~5 條非直覺陷阱。
9. **`W-09` `[D2]` Anti-Over-Exploration 與子代理缺少內聯降級保護**
   - **來源**：`yscb/source/agents-workflow/assets/skills/context-init/SKILL.md:14,22` 無條件要求以 `view_file` 重讀已在系統提示預載的 `AGENTS.md`（重複耗用 `~7.5 KB`）；`yscb/source/agents-workflow/assets/skills/discuss/SKILL.md:36` 在 Mode B Step 2 直接要求派發盲審子代理卻無不可用時之內聯降級指引。
   - **處方**：`context-init` 改為條件讀取（未預載時才讀）；`discuss:36` 補齊無子代理時降級為零假設窄讀之條款。
10. **`W-10` `[D4/D5]` 高風險／繞過隔離區操作缺確認卡（Confirmation Card）與 End Turn 護欄**
    - **來源**：`yscb/source/gdrive-workspace/module_entry.py:98` 定義 `--delete` 為 `"Directly delete instead of moving to quarantine"`，然 `gdrive-workspace/SKILL.md:15,17-18,22-24` 既未警示 `--delete` 繞過隔離區，也未要求 `init --rebind`／live `clean` 前先 `--dry-run` 並經確認卡 + End Turn；另 `manual-yscb-dev/SKILL.md:36-38` 與 `references/acceptance_and_release.md:45-62` 之不可逆 Track B `[GATED]` 發版流程亦缺結構化確認卡 + End Turn。
    - **處方**：於兩者補齊精簡確認卡 + End Turn，並於 `gdrive-workspace` 明確標註 `--delete` 繞過隔離區與 `--dry-run` 先行規則。
11. **`W-11` `[D2/D4]` 專案邊界與發版同步清單過期漂移**
    - **來源**：`yscb/config/agents-workflow/snippets/project_role.md:1-2`（編譯 `AGENTS.md:8-9`）僅列 6 模組，漏列已存在 `yscb/source/` 且於 `AGENTS.md:51` 主動路由之 `vscode-support` 及 `gcp-support`、`gdrive-workspace`；`yscb/config/agents-workflow/skills/release-modules/SKILL.md:61` 僅對 5 模組觸發 `aw compile && aw release --force`，漏列同樣具 `contributes/agents-workflow.json` 的 `gdrive-workspace`、`vscode-support`、`gcp-support`。
    - **處方**：`project_role.md` 補齊全部 9 模組（或泛化為 `yscb/source/*`）；`release-modules:61` 改為依「模組是否含 `contributes/agents-workflow.json`」動態判斷。

#### Suggestion（6 項）

1. **`S-01` `[D2]` `> 100L` 參考檔缺頂部 `## Contents` 目錄（`2 / 37`）**：補齊 `yscb/source/dev/assets/skills/manual-yscb-dev/references/{sdk_and_cli_contract.md (120L), contributes_and_skill_packs.md (164L 源 / 162L 編譯)}` 頂部 TOC。
2. **`S-02` `[D4]` 底部 `## Common Gotchas` 補齊與標題統一**：為 `dev-mod-core`（`64L`）、`dev-mod-vscode-support`（`43L`）、`manual-ast`（`26L`，並補 1 行非受管空間只讀退路）與 `gdrive-workspace`（`24L`）提煉 2–3 條高殺傷力陷阱至底部 `## Common Gotchas`；將 `code-audit`、`test-audit`、`workflow-code-*` 之 `## Gotchas` 統一改為 `## Common Gotchas`。
3. **`S-03` `[D3]` 殘餘裸命令／跨技能參考與工作區相對連結一致性**：`workflow-code-full:17-19`、`code-audit:25`、`test-audit:15`、`workflow-code-perf-loop:24` 改用 `@{task}`／`@{path}`；7 個 `dev-mod-*` 中以 `[spec.md](docs/<mod>/spec.md)`（39 處）包裝 `@{path}("kdb.docs://...")` 的寫法可改用反引號 `` `@{path}("...")` ``，避免相對技能目錄解析被標準 Markdown 檢核器誤判斷鏈；`workflow-code-perf-loop:18` 補 `"if charter-authorized"` 對齊 `code_perf_run.md:16`。
4. **`S-04` `[D1/Standards]` 標準文件與檢查清單微調**：`skill-audit/SKILL.md:24` 巨集檢查項補列 `@{task}`（對齊 `audit-rubric.md:29`）；`SkillDesignStandards.md:23` 之 `≤ 250–300 chars` 收斂為 `≤ 300 chars (target ≤ 250)`；`how-to-yscb:3` 與 `standards-docs:3` 改為動詞前置（且 `standards-docs:3` 將內部 URI `kdb.docs://` 換為 `docs/`）。
5. **`S-05` `[D1]` 選填 `compatibility` 宣告**：對具非顯然執行環境依賴的技能（如 `gdrive-workspace` 需 `gcp-support` OAuth + `"gdws_sync"`、`manual-ast` 需 Tier-1 `ast` venv）可視需要加入精簡 `compatibility`。
6. **`S-06` `[D2]` 低成本冗餘清理**：移除 `yscb/source/dev/contributes/agents-workflow.json:7-12` 冗餘的同技能 `references` 顯式列舉（編譯器已自動探索）；移除 `AgentsStandards.md:40-41`（`AGENTS.md:53-54` 常駐維護者 `[!NOTE]`）、`devcontainer_guardrails.md:5`（與 `manual-yscb-cli:13` 重複 Warm/Cold 說明）與 `skill-creator/references/extension-guide.md:24-43`（靜態 15 列槽位表重複 Step 2 的 `aw list slots`）。

---

### 2.3 Tier-1 反事實消融與兄弟技能整併評估

#### 高報酬消融點（Tier-1 Counterfactual Ablation）
1. **7 個 `dev-mod-*` 樞紐整併（全倉最高常駐 ROI）**：目前 7 個 `dev-mod-*` 技能合計佔用 **`3,330 B`（`21.6%` 全倉常駐載荷）**。各模組內部獨有的領域不變量（6-domain DAG、`virtiofs`/WAL 防護、`scanned_spaces`、雙水位、`ANTI_TAMPER`、三態 `subagents`／雙態 `testing`、`null`-overlay PTY/`stubPath`）均屬 **高價值 KEEP**（無之則前沿模型必犯錯）；真正可消融的是雙重關鍵字表與共用 `dev check`/`/readonly` 樣板。
2. **`code-audit` ↔ `CodeQualityStandards.md` 四重重複（最高啟動上下文 ROI）**：`refactoring-playbook.md:5-14`（10L）、`code-audit/SKILL.md:14`、`diagnostic-matrix.md:7-13` 與 5 項死碼排除規則（跨 4 檔重複）可收斂為單一 SSOT 指標；`code-audit` 與 `test-audit` 之清單＋緊接編號重複說明可合併（各省 ~6–8L）。
3. **`manual-yscb-dev` 參考與主體瘦身**：移除 `contributes_and_skill_packs.md` 巨集表（-23L）與 `dev create` 靜態目錄樹（-14L）、精簡 `acceptance_and_release.md` 47 規則傾倒（-11L）、合併 `SKILL.md` 三次重複之 `@build`／不重測原則（-6~8L）。
4. **核心工作流重複敘述收斂**：One-Topic-Per-Turn 規則跨 3 檔重複（`AgentsStandards.md:14-16`、`discuss:21-23`、`plan/references/discuss.md:20-21`）；`aw.sub-plan` JIT 與 `max depth 2` 跨 4 檔重複；`how-to-config-yscb` 兩層設定切分同檔重複 3 次；`queue`/`todo`/`roadmap` 中已由 CLI 決定性攔截的單行守則（0-based index、已結案重推、跨檔推升）與重複引號守則可精簡；`workflow-code-iterate`／`workflow-code-perf-loop` 可比照 `workflow-code-full`（25L）瘦身為純入口卡片。

#### 跨套件兄弟技能整併決策矩陣（全倉 36 技能）

| 兄弟技能群組 | 建議處置 | 依據與預估效益 |
| :--- | :---: | :--- |
| 7 個 `dev-mod-*`（`3,330 B` 常駐） | **強烈建議整併** | 整併為 1 個樞紐技能 `dev-mod-guardrails` + 7 份單層 `./references/<mod>.md`（`AGENTS.md` 僅留 1 列路由）。技能數 **`36 → 30`（-6）**，淨省 **`~2,800–3,000 B`（全倉常駐降 ~18–19%）**，且未來 `gcp-support`/`gdrive-workspace` 新增護欄零常駐膨脹 |
| `manual-yscb-dev` vs `dev-mod-*` | **維持分離** | 權屬邊界清晰：`manual-yscb-dev` 為 `dev` 模組釋出予下游倉之通用 SDK 手冊；`dev-mod-*` 屬 `ys-codebase` 倉內私有實作護欄 |
| `how-to-yscb` (`123L`) vs `how-to-config-yscb` (`113L`) | **維持分離、各自下沉槽位** | 只讀引導 vs 變更設定稽核（含 `aw release`）意圖迥異；僅須將兩者模組槽位下沉至 `references/`（W-03）並精簡後者 `description`（W-02） |
| `standards-testing` vs `test-audit` | **維持分離、標記連動 SSOT** | 6 大測試不變量與 `T-01..T-06` 呈 1:1 鏡像，但分離有助漸進揭露（皆 `≤ 47L`）且 `test-audit` 具 `dmi=true` 硬鎖；編輯時視為連動雙檔防漂移 |
| `plan`/`auto`/`continue`/`pause`/`context-init`/`discuss`、`queue`/`todo`/`roadmap`、`code-audit`/`test-audit`/`skill-audit`、`workflow-*` (5 檔) | **健康特化、維持分離** | 各自對應獨立生命週期、產物（`QUEUE.md`/`TODO.md`/`plans/roadmap/`）或硬鎖隔離；僅須修正 `description` 預算與 `hybrid` 分級規則 |

---

### 2.4 反向反詰與偽陽性／偽陰性紀錄

1. **補抓 Shard 4 偽陰性（升級回 `C-01`）**：Shard 4 原報告全倉 `YAML/unknown keys = 0` 違規，經反詰腳本全量復測 36 份已編譯 `SKILL.md`，實證全部 7 個 `dev-mod-*` 的未引號 `description:` 皆含 `Trigger when: `，將全倉嚴格 YAML `: ` 違規由 14 項精準修正為 **`21 / 36`（`58.3%`）**。
2. **補齊 Shard 3 漏審模組（納入 `W-05`、`W-06`）**：Shard 3 漏列 `yscb/source/gcp-support/contributes/agents-workflow.json`，經反詰實測確認 `gcp-support/assets/config_guide.md` 亦以 `###` 破壞 `how-to-config-yscb` 結構（L51）並硬編碼裸 `yscb config set`（L57）。
3. **排除 `codex` 共用 `.agents/skills` 抑制 `dmi=true` 之偽陽性（維持 PASS）**：檢核 `yscb/source/agents-workflow/agents_workflow/compiler.py:1767-1775` 證實，當同一目錄同時配置 `antigravity`（`supports_dmi=true`）與 `codex`（`supports_dmi=false`）時，編譯器以 `all(...)` 保守省略 `disable-model-invocation` 屬刻意的跨宿主相容設計，非編譯器缺陷（但更凸顯 `W-01` B-Strict 描述防誤觸公式之必要性）。
4. **排除 `skill-audit/references/refactoring-patterns.md:65` 多層鏈偽陽性（維持 PASS）**：該行 `ref_a -> ref_b` 僅為反模式教學範例，非真實跨檔引用；全倉真實多層參考鏈為 `0`。
5. **保留 `dev-mod-*` 領域不變量與 `doc-governance-guide.md` 檔案殼（防過度消融）**：前者經反事實檢驗皆為倉內高咬合力陷阱（不可刪除，僅搬入樞紐 `references/`）；後者由 `kdb.sync-docs` 掛載為 `refs.docs`，須保留檔案並僅瘦身重複段落。
6. **第一方 D5 安全基線維持 PASS**：全倉 36 技能、37 份參考、標準文件與模組注入片段均為 1st-Party 受信任資產，實測 0 金鑰外洩、0 提示詞注入、0 `allowed-tools` 誤用為沙盒、0 未授權敏感路徑讀取。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  - **總體評級（Graded Audit Report Card）**：**`Critical Risk Found（須精修後發版）`**（信任範疇：`1st-Party`；實測常駐總載荷：`AGENTS.md` `64L / 7,667 B` + 36 技能 `description` `7,751 B` = **`15,418 B / 15.06 KB`**，排除 5 個 `dmi=true` 後為 **`14,658 B / 14.31 KB`**；檢出 **Critical 2 類（影響 21 技能）、Warning 11 項、Suggestion 6 項**，D5 安全基線 **PASS**）。
  - **三大核心瓶頸**：
    1. **跨宿主嚴格 Schema 相容性阻斷（Critical）**：`21 / 36`（`58.3%`）技能因未引號 YAML 純量含 `: `（`C-01`）且 `2 / 36` 技能含禁用 `>`（`C-02`），雖在 Antigravity 寬鬆解析器下暫可運作，但一旦投射至 `claude`／`codex`／`opencode` 嚴格 YAML 解析器即會直接失敗；根本原因在於 `frontmatter.py`／`compiler.py` 缺少決定性攔截。
    2. **常駐預算失衡與觸發分級漂移（Warning）**：7 個 `dev-mod-*` 與 `AGENTS.md` 路由表雙重重複關鍵字即吞掉全倉 **`21.6%`（`3,330 B`）** 常駐空間（`W-04`）；`15 / 36` 技能超出分級 `description` 預算（`W-01`、`W-02`），主因包含 4/5 `explicit` 技能未套 B-Strict 短公式及 `hybrid` 同時混載 `B-Assist` 與 `Track A` 兩類語意。
    3. **跨模組槽位污染、工具契約衝突與高風險確認缺口（Warning）**：`gcp-support`／`gdrive-workspace`／`vscode-support` 的 `###` 標題破壞 `how-to-config-yscb` 大綱並劫持兄弟模組（`W-05`）；`how-to-yscb` 內聯展開破 `120L`（`W-03`）；`code-audit` 強制跨檔 `grep_search` 與 `AGENTS.md` 單檔限制衝突並外洩 `CODE_AUDIT_STANDARDS`（`W-07`）；`gdrive-workspace --delete`/`--rebind`/`clean` 與 `manual-yscb-dev` Track B 缺確認卡 + End Turn（`W-10`）。
  - **正向健康基線**：`AGENTS.md` 體積健康（`64L / 7.49 KB`）、DMI 硬鎖投影 `36 / 36` 精準、全倉 `0` 孤兒／斷鏈／多層參考鏈／未知鍵、D5 第一方安全基線零高危缺口。

- **後續建議（選填）**：建議於開發者拍板後，依風險與報酬拆為 **4 條可獨立選採之精修軌道**（單模組以 `aw.revision`、跨模組批量以 `aw.batch` 推進），每軌完成後依序執行 `python yscb.py aw compile` → `python yscb.py dev check <mod> --strict`（模組層）→ `python yscb.py aw release` 驗收：
  1. **Track 1 — 阻斷性 Schema 與高風險契約修復（建議必選）**：
     - 編譯器決定性閘門：於 `frontmatter.py`／`compiler.py` 新增未引號 `: `、`<`/`>`、`>1024c` 攔截（或輸出安全序列化引號）並補齊單元測試。
     - Layer-1 資產修復：修正 `C-01`（21 技能加引號）、`C-02`（2 技能移除 `>`）、`W-05`（3 模組 `config_guide.md` 改扁平清單）、`W-07`（`code-audit` 改 `ast.grep` 並消除槽位字面外洩）、`W-10`（`gdrive-workspace` 與 `manual-yscb-dev` 補確認卡 + End Turn）、`W-11`（對齊 `project_role.md` 與 `release-modules:61` 模組清單）。
  2. **Track 2 — 常駐預算、觸發分級與跨宿主可攜性（強烈建議）**：
     - 釐清 `YscbSkillDesignToolStandards.md` 之 `hybrid` 雙軌邊界並修正 `W-01`（4 項 `explicit` 壓至 `≤ 100c`，省 `~310 B`）與 `W-02`（`manual-yscb-dev` 與 4 項真 `B-Assist` 壓回預算）。
     - 修正 `W-03`（`how-to-yscb`／`how-to-config-yscb` 模組槽位下沉至 `references/`）、`W-06`（全倉硬編碼 CLI／斜線／宿主參數改為 `@{task}`／`@{skill}`／宿主中立措辭）、`W-09`（`context-init` 條件讀取、`discuss` 子代理降級保護）。
  3. **Track 3 — 高 ROI 整併與去重消融（強烈建議）**：
     - 將 7 個 `dev-mod-*` 整併為單一樞紐 `dev-mod-guardrails` + 7 份 `./references/<mod>.md`（技能數 `36 → 30`，全倉常駐淨降 **`~2,800–3,000 B` / ~18–19%**，並消除 `W-04` 雙重關鍵字與重複樣板）。
     - 落地 `W-08` 與 §2.3 消融：`code-audit` ↔ `CodeQualityStandards.md` 去四重重複、`manual-yscb-dev` 參考瘦身（-48L）、`doc-governance-guide.md` 去重。
  4. **Track 4 — 維護性微調（選採）**：執行 `S-01`～`S-06`（`>100L` 參考補 TOC、底部 `## Common Gotchas` 統一、殘餘裸命令與相對連結清理、低成本冗餘刪除）。
  5. **驗證深度建議**：預設採 **Tier-1 反事實消融 ＋ 決定性編譯／靜態檢核**（`aw compile` + `dev check --strict` + 嚴格 YAML 腳本復測）即可滿足 Track 1–4；僅對 **Track 3 `dev-mod-*` 樞紐整併**（涉及路由結構重組）與 **Track 2 `W-01`/`W-02` 觸發改寫**，建議抽樣執行輕量 **Tier-2 A/B 觸發回歸驗證**（依 `ab-eval-guide.md` 確認 0 漏觸發、0 誤觸發）。

- **開發者拍板決議（2026-12-28）**：
  1. **採納範圍**：Track 1–4 全部採納（含編譯器嚴格 YAML／`<`/`>`／`>1024c` 決定性閘門、7 個 `dev-mod-*` 整併為單一樞紐 `dev-mod-guardrails` + 7 份 `./references/<mod>.md`，以及全數 `C-01`–`C-02`、`W-01`–`W-11`、`S-01`–`S-06` 修復與消融）。
  2. **`hybrid` 觸發與預算政策（方案 A）**：確立 1:1 映射 — `passive`（Track A, `≤ 300c`）／`hybrid`（僅限 B-Assist 明確請求型, `≤ 180c`）／`explicit`（B-Strict 硬鎖, `≤ 100c`）；將 8 個日常雙入口工作流改標為 `passive`。
  3. **執行容器與驗證深度（選項 1）**：直接於 `sub_05` 接續追加 `code.full`（採 `/swarm` 並行實作＋獨立驗收），本輪執行 Tier-1 消融＋全量決定性閘門；Tier-2 抽樣 A/B 觸發回歸留待本輪確認結案後獨立開立 `sub_06` 計畫。

- [x] 確認開發者對調研結論與後續方向之拍板
