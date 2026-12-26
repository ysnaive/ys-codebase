---
name: skill-creator
description: 引導於第一層組態空間或模組建立特化 Skill、插槽注入片段或工作流節點（steps/workflows/wires）並完成編譯驗證發布。僅於顯式輸入 @{skill}("skill-creator") 或明確要求建立新 Skill 與擴充工作流規範時觸發。
---

# 技能建置與宣告式工作流擴充指南 (Skill Creator)

本技能遵循 `@{path}("aw.standard://SkillDesignStandards.md")` 與 `@{path}("aw.standard://YscbSkillDesignToolStandards.md")`，引導開發者於專案第一層組態空間（`config://agents-workflow/`）或生態系模組（`contributes/agents-workflow.json`）建立新 Skill、插槽片段或工作流節點。

---

## 適用情境與排除邊界

- **適用**：從零新建專案專屬作業流、原生工具攔截守門技能、階段插槽注入片段，或為模組擴充 `steps` / `workflows` / `wires`。
- **排除**：審查既有 Skill 請改用 @{skill}("skill-audit")；健檢或初始化基礎組態請改用 @{skill}("how-to-config-yscb")；日常業務任務立項請走 @{skill}("plan")。

---

## 執行步驟（四步建置與擴充檢核表）

```markdown
skill-creator 四步建置與擴充檢核表：
- [ ] 步驟 1：需求訪談與三軌擴充智能分流（軌跡 ① 純插槽注入 / 軌跡 ② 原生工具攔截型 Skill / 軌跡 ③ 六大家族功能特化 Skill）
- [ ] 步驟 2：執行 CLI 探勘可用插槽/巨集/目標並精讀 extension-guide.md，呈遞「擴充藍圖確認卡」並 End Turn
- [ ] 步驟 3：於第一層扁平路徑或模組源碼生成合規資產（kind/trigger 宣告、雙軌 description 與 2.0 巨集語法）
- [ ] 步驟 4：最小增量更新 contribute.json，執行編譯驗證守門與發布並呈遞完成卡
```

### 步驟 1：三軌擴充智能分流與六大家族分類 (`3-Track Triage & 6-Family Taxonomy`)

| 擴充軌跡 | 判定條件與特徵 | 第一層產出資產 (`config://agents-workflow/`) | 註冊方式 |
| :--- | :--- | :--- | :--- |
| **軌跡 ①：純插槽注入** | 僅需於既有階段或技能補充局部規則（≤ 15 行），無獨立流程 | `snippets/<name>.md`（0 路由表膨脹） | `inserts` 注入目標插槽 |
| **軌跡 ②：原生工具攔截型 Skill** | **僅限**「取代原生工具」或「一偏差即失效」之極少數強制前置攔截 | `skills/<name>/SKILL.md` + `snippets/<name>_routing.md` | `skills`（`kind`/`trigger`）+ `AGENTS_SKILL_ROUTING` 表格列 |
| **軌跡 ③：六大家族特化 Skill** | 依定位歸入指令協議（`command`/`protocol`）、工作流薄卡（`workflow`: `workflow-*`）、規範（`standard`: `standards-*`）、工具手冊（`manual`: `manual-*`）、互動引導（`how`: `how-to-*`）或專家元技能（`specialist`/`meta`）；可選配模組 `steps`/`workflows`/`wires` | `skills/<name>/SKILL.md`（+ 單層 `references/`） | `skills`（標明 `kind` 與 `trigger`: `explicit`/`passive`/`hybrid`）；**不入** `AGENTS_SKILL_ROUTING` |

> [!TIP]
> **過度建技與路由表膨脹防呆**：若僅需在既有工作流補充幾條提醒，主動建議改採**軌跡 ①（純插槽注入）**；一般領域規範與工具手冊一律走**軌跡 ③**（依 `description` 或步階 `Guide:` 載入），**嚴禁**將非原生工具攔截技能硬塞入 `AGENTS_SKILL_ROUTING`。

### 步驟 2：探勘可用擴充點與「擴充藍圖確認卡」守門

1. **執行 `[SAFE]` 探勘指令**（透過 `@{locale}("agent_tool.run_command")`）：
   - `@{task}("agents-workflow.list_cmd") slots`、`@{task}("agents-workflow.list_cmd") macros`、`@{task}("agents-workflow.target_list")`、`@{task}("agents-workflow.workflow_list")`
2. **[!] 強制按需載入**：讀取 [extension-guide.md](./references/extension-guide.md)，核對 15 個基礎插槽地圖（留意 `AGENTS_SKILL_ROUTING` 表格列插槽）、`kind`/`trigger` 分類與 JSON 增量範本（十大巨集正反寫法見 `@{path}("aw.standard://YscbSkillDesignToolStandards.md")` §2）。
3. **呈遞藍圖確認卡並立即 End Turn**（待開發者確認後方可寫檔與發布）：

```markdown
### 專案擴充藍圖確認卡
- **選定軌跡、家族與歸屬層**：[軌跡 ①/②/③；`kind` / `trigger`；專案 config:// 或模組 contributes/]
- **預計產出檔案**：[第一層扁平路徑清單]
- **預計掛載插槽 / 工作流**：[目標 Slot 名稱與結構類型（段落 vs. 表格列）/ 無]
- **組態註冊變更**：將於 `contribute.json` 最小增量更新 `[skills / inserts / steps / workflows / wires]`
- **待確認**：是否同意依此藍圖生成資產，並於驗證通過後執行 `@{task}("agents-workflow.release_cmd")` 同步？
```

### 步驟 3：生成合規第一層資產

- **第一層扁平路徑鐵律**：專案自訂資產置於 `config://agents-workflow/skills/<name>/SKILL.md` 與 `snippets/<name>.md`（**嚴禁**多套一層 `assets/`）；單層附屬手冊置於 `./references/<topic>.md`（> 100 行加 `## 目錄 (Contents)`）。
- **雙軌 `description` 與精簡預算**：軌跡 A（被動環境觸發）採正向邊界「用途＋觸發情境」；軌跡 B（顯式指令）分 `B-Strict`（純顯式觸發，嚴禁主動觸發）與 `B-Assist`（顯式指令或明確委託）；`SKILL.md` 主體依 `SkillDesignStandards.md` 保持精簡（建議 ≤ 120 行、硬上限 500 行），末尾附 `## 常見踩坑指南 (Gotchas)`（若正文已含不重複）。
- **跨宿主可攜語法**：同技能參考檔用 `./references/<file>.md`；跨空間路徑、工具名與技能觸發使用 `@{literal.begin}()@{path}(...)@{literal.end}()`、`@{literal.begin}()@{locale}(...)@{literal.end}()`、`@{literal.begin}()@{skill}(...)@{literal.end}()`；凡教學巨集範例一律以 `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()` 保護。

### 步驟 4：增量註冊與驗證發布守門

1. 依 [extension-guide.md](./references/extension-guide.md) §3 以最小增量更新 `config://agents-workflow/contribute.json`（或模組 `contributes/agents-workflow.json`）。
2. 執行靜態驗證：`@{task}("agents-workflow.compile_cmd")`@{if.begin}(module="dev")（模組開發加跑 `@{task}("dev.check") <mod> --strict`）@{if.end}()，確認 **0 Error / 0 Warning（含 0 孤兒參考檔）**；任一失敗立即回修，嚴禁強行發布。
3. 驗證全綠後執行 `@{task}("agents-workflow.release_cmd")` 物化同步，呈遞極簡完成卡。

@{slot}("SKILL_CREATOR_STANDARDS")

---

## 常見踩坑指南 (Gotchas)

- **嚴禁直接手動修改二層物化目錄**：各宿主投影之入口檔受託管區塊與技能目錄於下次 `@{task}("agents-workflow.release_cmd")` 會被覆寫，所有客製化一律寫入第一層並經編譯發布。
- **嚴禁濫用 `AGENTS_SKILL_ROUTING` 或注入非表格段落**：此插槽為唯一 Markdown 表格列插槽且僅限「取代原生工具／一偏差即失效」之強制攔截項，注入片段必須嚴格符合兩欄 `| ... |` 表格列格式。
- **嚴禁在教學範例中裸寫未保護的巨集語法**：任何示範用 `@{literal.begin}()@{...}(...)@{literal.end}()` 若未包覆於 `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()`，編譯器會將其當作真實巨集展開並報錯。
