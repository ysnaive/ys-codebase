# YSCB 2.0 技能與工作流擴充契約 (Extension Guide)

本手冊供 @{skill}("skill-creator") 按需載入，收錄 `kind`/`trigger` 契約、16 個基礎插槽地圖與專案／模組增量 JSON 範本（雙層架構、十大巨集語法與品質檢核標準以 `@{path}("standard://SkillDesignStandards.md")` 與 `@{path}("standard://YscbSkillDesignToolStandards.md")` 為唯一真理）。

## 目錄 (Contents)

- [1. 六大家族與 `kind`/`trigger` 註冊契約](#1-六大家族與-kindtrigger-註冊契約)
- [2. 核心 16 個基礎 Stage 1 插槽地圖 (16-Base-Slot Map)](#2-核心-16-個基礎-stage-1-插槽地圖-16-base-slot-map)
- [3. 專案三軌與模組工作流 JSON 增量範本](#3-專案三軌與模組工作流-json-增量範本)

---

## 1. 六大家族與 `kind`/`trigger` 註冊契約

- **第一層路徑對齊（詳見 `YscbSkillDesignToolStandards.md` §1）**：專案客製層位於 `config://agents-workflow/{skills,snippets}/`（扁平路徑、禁套 `assets/`）；模組內建層位於 `assets/{skills,standards,templates,references}/`（實物路徑依 `@{task}("agents-workflow.target_list")` 動態解算）。
- **六大家族與 `kind`/`trigger` 宣告**：
  - 合法 `kind`：`command` / `protocol`（無前綴指令與協議）、`workflow`（`workflow-*` 工作流薄卡入口）、`standard`（`standards-*` 工程／領域規範）、`manual`（`manual-*` 工具手冊）、`how`（`how-to-*` 互動引導）、`specialist` / `meta`（專家與元技能）。
  - 合法 `trigger`：`explicit`（純顯式指令）、`passive`（被動依情境或 `Guide:` 載入）、`hybrid`（顯式與自然意圖雙通）。
  - **`AGENTS_SKILL_ROUTING` 嚴格守門**：僅收錄「取代原生工具」或「一偏差即失效」之極少數強制前置攔截項；一般 `standard`/`manual` 技能透過 `description` 與 Step `Guide:` 按需載入，不塞入全域路由表。

---

## 2. 核心 16 個基礎 Stage 1 插槽地圖 (16-Base-Slot Map)

執行 `@{task}("agents-workflow.list_cmd") slots` 可查得含領域模組擴充在內之完整插槽清單。`agents-workflow` 基座提供以下 **16 個標準插槽**（`AGENTS_SKILL_ROUTING` 為 **`[表格列]`**，注入片段**必須**為合法 Markdown 表格列）：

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
| **計畫與流轉** | `PLAN_SELECTION_HINTS` | `plan/SKILL.md` §2 | 段落區塊 | 領域工作流選型與單層階段手冊索引（完整動態目錄位於 `plan/references/workflow-catalog.md`） |
| **計畫與流轉** | `WORKFLOW_DISCUSS_GUIDES` | `plan/references/discuss.md` | 段落區塊 | 領域專屬 `aw.discuss` 探針與確認項 |
| **計畫與流轉** | `WORKFLOW_REVISION_GUIDES` | `plan/references/revision.md` | 段落區塊 | 領域專屬 `aw.revision` 快速修訂護欄 |
| **計畫與流轉** | `AUTO_DOMAIN_RULES` | `auto/SKILL.md` §4 | 段落區塊 | 領域連續巡航驗收卡點與熔斷規則 |
| **計畫與流轉** | `RESEARCH_DOMAIN_GUIDES` | `plan/references/research.md` | 段落區塊 | 領域調研工具取證與反向核實補充指引 |
| **文檔與元技能** | `STANDARDS_DOCS_DOMAIN_GUIDES` | `standards-docs/SKILL.md` | 段落區塊 | 領域專屬知識庫結構或內聯說明規範 |
| **文檔與元技能** | `SKILL_CREATOR_STANDARDS` | `skill-creator/SKILL.md` | 段落區塊 | 專案建技命名、目錄或審查補充規約 |
| **文檔與元技能** | `SKILL_AUDIT_STANDARDS` | `skill-audit/SKILL.md` | 段落區塊 | 專案技能審計補充準則 |

---

## 3. 專案三軌與模組工作流 JSON 增量範本

### 3.1 專案層 `config://agents-workflow/contribute.json`（三軌最小增量）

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

- **軌跡 ②（原生工具強制攔截型 Skill）**：僅限「取代原生工具」或「一偏差即失效」場景；建立 `skills/db-guard/SKILL.md` 與單行表格列 `snippets/db_guard_routing.md`（``| **執行資料庫遷移工具前** | `@{literal.begin}()@{skill}("db-guard")@{literal.end}()` |``），同時宣告 `skills` 與 `inserts`：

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

### 3.2 模組層 `contributes/agents-workflow.json`（`steps` / `workflows` / `wires`）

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
      "outputs": [{ "path": "design_{param}.md", "template": "template://mymod_design.tmpl.md", "description": "設計檔" }],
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

> 撰寫完畢後，依 `@{path}("standard://SkillDesignStandards.md")` 與 `@{path}("standard://YscbSkillDesignToolStandards.md")` §3 完成三步靜態驗收與發布。
