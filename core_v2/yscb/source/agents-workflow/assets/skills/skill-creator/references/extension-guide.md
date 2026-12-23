# YSCB 2.0 技能與工作流擴充契約 (Extension Guide)

本手冊供 @{skill}("skill-creator") 按需載入，收錄雙層物化架構、六大家族與 `kind`/`trigger` 契約、17 個基礎插槽地圖、10 大巨集正反寫法、專案與模組增量 JSON 範本及新建 Skill 檢核清單。

## 目錄 (Contents)

- [1. 雙層空間、第一層扁平路徑與六大家族契約](#1-雙層空間第一層扁平路徑與六大家族契約)
- [2. 核心 17 個基礎 Stage 1 插槽地圖 (17-Base-Slot Map)](#2-核心-17-個基礎-stage-1-插槽地圖-17-base-slot-map)
- [3. Core 2.0 十大巨集正反寫法對照表](#3-core-20-十大巨集正反寫法對照表)
- [4. 專案三軌與模組工作流 JSON 增量範本](#4-專案三軌與模組工作流-json-增量範本)
- [5. 新建 Skill 結構與品質檢核清單](#5-新建-skill-結構與品質檢核清單)

---

## 1. 雙層空間、第一層扁平路徑與六大家族契約

- **Layer 1（唯一可寫入之宣告式 SSOT）**：
  - **專案客製層**（`config://agents-workflow/`）：扁平存放 `skills/<id>/SKILL.md`（單層 `references/<file>.md`）、`snippets/<name>.md` 與宣告檔 `contribute.json`。**嚴禁在 `config://agents-workflow/` 下額外套一層 `assets/` 目錄**。
  - **生態系模組層**（`module://<mod>/`）：資產置於 `assets/{skills,standards,templates,snippets}/`，由 `contributes/agents-workflow.json` 宣告。
- **Layer 2（編譯器物化之三層唯讀投影，嚴禁手改）**：執行 `@{task}("agents-workflow.release_cmd")` 後依活躍 `release_targets` 動態輸出至宿主根目錄入口檔受託管區塊（Tier 1）、宿主技能目錄（Tier 2）與 `storage.local://agents-workflow/published/{standards,templates}/`（Tier 3）；實際路徑以 `@{task}("agents-workflow.target_list")` 為準。
- **六大家族與 `kind`/`trigger` 宣告**：
  - 合法 `kind`：`command` / `protocol`（無前綴指令與協議）、`workflow`（`workflow-*` 工作流薄卡入口）、`standard`（`standards-*` 工程／領域規範）、`manual`（`manual-*` 工具手冊）、`how`（`how-to-*` 互動引導）、`specialist` / `meta`（專家與元技能）。
  - 合法 `trigger`：`explicit`（純顯式指令）、`passive`（被動依情境或 `Guide:` 載入）、`hybrid`（顯式與自然意圖雙通）。
  - **`AGENTS_SKILL_ROUTING` 嚴格守門**：僅收錄「取代原生工具」或「一偏差即失效」之極少數強制前置攔截項；一般 `standard`/`manual` 技能透過 `description` 與 Step `Guide:` 按需載入，不塞入全域路由表。

---

## 2. 核心 17 個基礎 Stage 1 插槽地圖 (17-Base-Slot Map)

執行 `@{task}("agents-workflow.list_cmd") slots` 可查得含領域模組擴充在內之完整插槽清單。`agents-workflow` 基座提供以下 **17 個標準插槽**（`AGENTS_SKILL_ROUTING` 與 `WORKFLOW_RESEARCH_SPECIALIZATIONS` 為 **`[表格列]`**，注入片段**必須**為合法 Markdown 表格列）：

| 分類 | Token 名稱 | 宿主位置 | 結構屬性 | 注入用途 |
| :--- | :--- | :--- | :---: | :--- |
| **全域準則** | `PROJECT_ROLE_AND_BOUNDARIES` | `AgentsStandards.md` §0 | 段落區塊 | 專案角色、第一方工作空間與黑盒邊界 |
| **全域準則** | `AGENTS_SKILL_ROUTING` | `AgentsStandards.md` §2 | **`[表格列]` (2 欄)** | 掛載極少數原生工具強制攔截技能列 |
| **全域準則** | `AGENTS_STANDARDS` | `AgentsStandards.md` 尾部 | 段落區塊 | 全專案共通額外工程規範與紀律 |
| **啟動與工具** | `WORKFLOW_CONTEXTINIT` | `context-init/SKILL.md` | 段落區塊 | 熱啟動時追加專案專屬大綱檢查項 |
| **啟動與工具** | `AGENTS_CLI_GUIDE` | `manual-yscb-cli/SKILL.md` | 段落區塊 | 模組專屬 CLI 防呆與權限守門補充 |
| **啟動與工具** | `HOW_TO_YSCB_MODULES` | `how-to-yscb/SKILL.md` | 段落區塊 | 已安裝模組之定位與黃金用法速查卡 |
| **啟動與工具** | `HOW_TO_CONFIG_MODULES` | `how-to-config-yscb/SKILL.md` | 段落區塊 | 已安裝模組之組態健檢項目與手冊連結 |
| **計畫與流轉** | `PLAN_PREFLIGHT_CHECKS` | `plan/SKILL.md` §2 | 段落區塊 | 領域立項與容器決策前檢補充 |
| **計畫與流轉** | `PLAN_SELECTION_HINTS` | `plan/SKILL.md` §3 | 段落區塊 | 領域工作流選型與搭配提示（目錄由 `aw.workflows_catalog` 自動生成） |
| **計畫與流轉** | `WORKFLOW_DISCUSS_GUIDES` | `plan/references/discuss.md` | 段落區塊 | 領域專屬 `aw.discuss` 探針與確認項 |
| **計畫與流轉** | `WORKFLOW_REVISION_GUIDES` | `plan/references/revision.md` | 段落區塊 | 領域專屬 `aw.revision` 快速修訂護欄 |
| **計畫與流轉** | `AUTO_DOMAIN_RULES` | `auto/SKILL.md` §4 | 段落區塊 | 領域連續巡航驗收卡點與熔斷規則 |
| **計畫與流轉** | `RESEARCH_EVIDENCE_GUIDES` | `plan/references/research.md` | 段落區塊 | 領域調研取證檢索與工具指引 |
| **計畫與流轉** | `WORKFLOW_RESEARCH_SPECIALIZATIONS` | `workflow-research/SKILL.md` | **`[表格列]` (3 欄)** | 掛載領域特化調研工作流列（如 `code.research`） |
| **文檔與元技能** | `STANDARDS_DOCS_DOMAIN_GUIDES` | `standards-docs/SKILL.md` | 段落區塊 | 領域專屬知識庫結構或內聯說明規範 |
| **文檔與元技能** | `SKILL_CREATOR_STANDARDS` | `skill-creator/SKILL.md` | 段落區塊 | 專案建技命名、目錄或審查補充規約 |
| **文檔與元技能** | `SKILL_OPTIMIZER_STANDARDS` | `skill-optimizer/SKILL.md` | 段落區塊 | 專案技能體檢與重構補充準則 |

---

## 3. Core 2.0 十大巨集正反寫法對照表

所有引數僅限純字面量（`str` / `int` / `bool`）。下表範例均以 `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()` 保護：

| 巨集（階段） | 正確寫法 (Right) | 常見錯誤 (Wrong) |
| :--- | :--- | :--- |
| **`ignore`** (S1) | `@{literal.begin}()@{ignore.begin}() 內部註記 @{ignore.end}()@{literal.end}()` | 漏寫 `ignore.end()` 或使用已廢棄 1.x HTML 註解語法 |
| **`slot`** (S1) | `@{literal.begin}()@{slot}("AGENTS_STANDARDS")@{literal.end}()`（獨立行） | 拼錯未宣告 Token，或將段落注入 `[表格列]` 插槽 |
| **`include`** (S1) | `@{literal.begin}()@{include}("module://mod/assets/frag.md")@{literal.end}()` | 指向不存在 URI 或造成 A ↔ B 循環引用 |
| **`literal`** (S2) | `@{literal.begin}()@{literal.begin}()@{slot}("X")@{literal.end}()@{literal.end}()` | 寫巨集教學範例卻未包 `literal` 導致編譯誤展開 |
| **`if`** (S2) | `@{literal.begin}()@{if.begin}(has_skill="foo")...@{if.else}()...@{if.end}()@{literal.end}()` | 漏寫 `config="mod:key"` 模組前綴，或對選配技能裸用 `skill` 巨集 |
| **`path`** (S2) | `@{literal.begin}()@{path}("standard://SkillDesignStandards.md")@{literal.end}()` | 對不存在之 `config://mod/file` 呼叫 `path`（觸發 Dead URI 錯誤） |
| **`locale`** (S2) | `@{literal.begin}()@{locale}("agent_tool.run_command")@{literal.end}()` | 使用未在 `locales/definition.json` 宣告之無效鍵名（如 `unknown_tool`） |
| **`skill`** (S2) | `@{literal.begin}()@{skill}("plan")@{literal.end}()` | 對未安裝之選配技能未加 `if(has_skill=...)` 直接呼叫 |
| **`task`** (S2) | `@{literal.begin}()@{task}("agents-workflow.plan_check", detail="usage")@{literal.end}()` | 引用 `sdk_only` 任務或未安裝模組任務未包 `@{literal.begin}()@{if.begin}(module=...)@{literal.end}()` |
| **`aw.workflows_catalog`** (S2) | `@{literal.begin}()@{aw.workflows_catalog}()@{literal.end}()` | 手動硬編碼跨模組工作流列表取代動態目錄巨集 |

---

## 4. 專案三軌與模組工作流 JSON 增量範本

### 4.1 專案層 `config://agents-workflow/contribute.json`（三軌最小增量）

- **軌跡 ①（純插槽注入）**：僅新增 `snippets/p_custom.md` 與 `inserts` 條目：

```json
{
  "inserts": [
    {
      "token": "AGENTS_STANDARDS",
      "mode": "below",
      "uri": "config://agents-workflow/snippets/p_custom.md"
    }
  ]
}
```

- **軌跡 ②（原生工具強制攔截型 Skill）**：僅限「取代原生工具」或「一偏差即失效」場景；建立 `skills/db-guard/SKILL.md` 與單行表格列 `snippets/db_guard_routing.md`（`| **執行資料庫遷移工具前** | db-guard |`），同時宣告 `skills` 與 `inserts`：

```json
{
  "skills": {
    "db-guard": {
      "source": "config://agents-workflow/skills/db-guard",
      "kind": "manual",
      "trigger": "passive"
    }
  },
  "inserts": [
    {
      "token": "AGENTS_SKILL_ROUTING",
      "mode": "below",
      "uri": "config://agents-workflow/snippets/db_guard_routing.md"
    }
  ]
}
```

- **軌跡 ③（六大家族功能特化型 Skill 與選配參考掛載）**：

```json
{
  "skills": {
    "standards-shader-pipeline": {
      "source": "config://agents-workflow/skills/standards-shader-pipeline",
      "kind": "standard",
      "trigger": "passive",
      "references": {
        "pipeline.md": "config://agents-workflow/skills/standards-shader-pipeline/references/pipeline.md"
      }
    }
  }
}
```

### 4.2 模組層 `contributes/agents-workflow.json`（`steps` / `workflows` / `wires`）

模組擴充工作流 DAG 時，於 `contributes/agents-workflow.json` 宣告節點（`steps` / `workflows` 鍵名採小寫 kebab-case 且不可含 `@` 或 `#`；呼叫工作流時支援 `@{literal.begin}()Workflow@{param}@{literal.end}()` 向下廣播至子步階）：

```json
{
  "steps": {
    "mymod.design": {
      "title": "領域設計規格",
      "summary": "產出並驗證領域設計規格檔",
      "param": "optional",
      "param_hint": "topic",
      "standalone": false,
      "refs": { "skills": ["standards-mymod"], "docs": ["skill://standards-mymod/references/design.md"] },
      "outputs": [{ "path": "design_{param}.md", "template": "mymod_design", "description": "設計檔" }],
      "prepare": "agents-workflow.scaffold_outputs",
      "gates": ["agents-workflow.check_outputs"]
    }
  },
  "workflows": {
    "mymod.full": {
      "title": "領域完整交付流",
      "summary": "串接討論與領域設計之標準工作流",
      "param": "optional",
      "param_hint": "topic",
      "chain": ["aw.discuss", "mymod.design"]
    }
  },
  "wires": [
    { "step": "mymod.audit", "after": ["mymod.design"], "scope": ["mymod.full"] }
  ]
}
```

---

## 5. 新建 Skill 結構與品質檢核清單

- [ ] **Frontmatter SSOT**：`name` 與資料夾名一致（小寫英數與 `-`），`description` 非空、無 `<` / `>` 且無未加引號之保留字元（`[`、`*`、`!`、`@`）。
- [ ] **雙軌觸發邊界**：軌跡 A 寫明用途與前置攔截時機（不點名其他技能）；軌跡 B 明確標註 `B-Strict` 或 `B-Assist`。
- [ ] **精簡預算與零孤兒參考檔**：`SKILL.md` 控制在 115 行內；每份 `./references/*.md` 皆於主檔顯式連結且單層深度（> 100 行加 `## 目錄 (Contents)`）。
- [ ] **護欄與收尾完整**：3 步以上附可勾選檢核表，末尾含 `## 常見踩坑指南 (Gotchas)`。
- [ ] **靜態門禁零錯誤**：通過 `@{task}("agents-workflow.compile_cmd")`@{if.begin}(module="dev")（模組開發加跑 `@{task}("dev.check") <mod> --strict`）@{if.end}()確認 0 Error / 0 Warning。
