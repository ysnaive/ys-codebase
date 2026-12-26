# YSCB 2.0 技能雙層架構、巨集編譯與驗收工具標準 (YSCB Skill Design Tool Standards)

@{ignore.begin}()
Maintainer Note: 本規範於編譯期會透過 literal 區間保護所有巨集語法教學範例，確保範例原樣輸出且維護者註解無痕剝除。
@{ignore.end}()

本規範定義 `agents-workflow` 2.0 之雙層物化空間邊界、雙軌路徑引用、雙階段巨集編譯器語法、`locales/definition.json` 方言目錄與三步靜態驗收守門，供模組開發者與專案客製化技能、規範與模板時查閱。

---

## 1. [!] 雙層物化空間邊界與第一層扁平路徑鐵律 (Two-Layer Architecture)

YSCB 工作流嚴格區分「第一層宣告式源碼空間（Layer 1 SSOT）」與「第二層平台物化投影空間（Layer 2 Materialized Target）」：

1. **第一層（唯一可寫入之 SSOT 空間）**：
   - **專案客製化擴充空間（`config://agents-workflow/`）**：
     - 專案自訂技能：`config://agents-workflow/skills/<skill-name>/SKILL.md`（及單層 `references/<file>.md`）
     - 專案自訂注入片段：`config://agents-workflow/snippets/<snippet-name>.md`
     - 專案擴充註冊組態：`config://agents-workflow/contribute.json`
     - **扁平路徑防呆紅線**：在 `config://agents-workflow/` 下**嚴禁額外多套一層 `assets/` 目錄**！
   - **生態系模組內建資產空間（僅模組開發時寫入）**：
     - 位於模組源碼 `assets/{skills,standards,templates,references}/` 與 `contributes/agents-workflow.json`。
2. **第二層（編譯器自動投影之唯讀物化空間，嚴禁手動修改）**：
   - 依活躍 `targets`（如 `antigravity`、`claude`、`opencode`、`codex`），由 `@{task}("agents-workflow.release_cmd")` 自動編譯並投影至目標宿主目錄（如 `.agents/skills/`、`.claude/skills/`、`.opencode/skills/`、根目錄 `AGENTS.md`/`CLAUDE.md` 受託管區塊及 `storage.local/agents-workflow/published/`）。
   - **唯讀紅線**：任何對第二層物化檔案的直接手改，皆會在下次 `@{task}("agents-workflow.release_cmd")` 時被覆蓋抹除。

---

## 2. 雙軌路徑引用與 2.0 雙階段巨集語法 (Dual-Track Paths & 2-Stage Macros)

### 2.1 雙軌路徑引用決策表

| 引用目標範圍 | 強制採用語法 | 技術原因 (Why) |
| :--- | :--- | :--- |
| **① 同技能自身的附屬檔案**<br>*(如 `my-skill/SKILL.md` 引用同資料夾 `references/guide.md`)* | **標準相對路徑**：<br>`[參考手冊](./references/guide.md)` | 整個技能目錄在發布時整體投影至 `<skills_dir>/<skill-name>/`，使用 `./references/...` 零編譯開銷且天然跨宿主相容。 |
| **② 跨技能、中央標準、計畫模板或專案空間路徑**<br>*(如引用其他 Skill、`AgentsStandards.md`、`plans/`)* | **Stage 2 巨集**：<br>`@{literal.begin}()@{path}("...")@{literal.end}()` 或 `@{literal.begin}()@{skill}("...")@{literal.end}()` | 不同宿主之 `skills_dir` 與發佈路徑深度相異；透過巨集於 Stage 2 動態解算跨平台 POSIX 相對路徑與宿主指令前綴，杜絕硬編碼斷連。 |

### 2.2 統一巨集語法與兩階段編譯指令

所有巨集均採 `@{literal.begin}()@{fn}(args...)@{literal.end}()`（單點呼叫）或 `@{literal.begin}()@{fn.begin}(...) ... @{fn.end}()@{literal.end}()`（區間語法），引數僅限純字面量 `str`、`int`、`bool`：

- **Stage 1（靜態組裝與預處理）**：
  - `@{literal.begin}()@{ignore.begin}() ... @{ignore.end}()@{literal.end}()`：維護者內部備註，編譯期整段無痕剝除，零 Token 洩漏。
  - `@{literal.begin}()@{slot}("TOKEN_NAME")@{literal.end}()`：展開具名插槽之 `inserts`（支援 `below`、`above`、`replace`）。
  - `@{literal.begin}()@{include}("module://.../fragment.md")@{literal.end}()`：靜態內嵌複用片段（內建循環依賴防呆）。
- **Stage 2（條件編譯、多宿主並聯與語意解析）**：
  - `@{literal.begin}()@{literal.begin}() ... @{literal.end}()@{literal.end}()`：原樣保護巨集教學文字，支援同種巢狀深度計數。
  - `@{literal.begin}()@{if.begin}(target="claude") ... @{if.elif}(...) ... @{if.else}() ... @{if.end}()@{literal.end}()`：支援 `target`、`module`、`has_skill`、`config="mod:key"`（搭 `value` / `expect`）條件編譯。
  - `@{literal.begin}()@{path}("aw.standard://AgentsStandards.md")@{literal.end}()`：解析任意 VFS URI 或 `skill://<id>/...` 為跨平台 POSIX 相對路徑（同步驗證 `skill://` 子路徑真實存在）。
  - `@{literal.begin}()@{locale}("agent_tool.view_file")@{literal.end}()`：依活躍宿主方言（`antigravity`/`claude`/`opencode`/`codex`）展開對應工具名詞。
  - `@{literal.begin}()@{skill}("discuss")@{literal.end}()`：依活躍宿主與前後綴設定輸出觸發語法（如 `/discuss`、`@discuss`、`$discuss`；傳 `raw=true` 輸出純有效名稱）。
  - `@{literal.begin}()@{task}("agents-workflow.plan_check", detail="usage")@{literal.end}()`：直接讀取並單次編譯快取各已安裝模組之 `tasks.index.json` 與 `AwConfig.cli_prefix`（預設 `"auto"`，依 `yscb.host://` 相對 `project://` 自動推算 `python yscb.py` / `python <rel>/yscb.py`），支援 `detail="cmd|usage|brief|full"` 四檔純文字輸出（不自動包反引號）與編譯期靜態防斷鏈（無效 Task / `sdk_only` / 未安裝模組未包條件編譯守門一律報 Error；`SKILL.md` 主檔克制使用 `cmd`/`usage`/`brief`，`full` 限按需參考檔）。
  - `@{literal.begin}()@{aw.workflows_catalog}()@{literal.end}()`：於 Stage 2 動態彙整所有已註冊模組之 `workflows`（含自動織入 `wires`）與獨立 `steps` 為 Markdown 表格，消除手寫工作流路由表飄移。

### 2.3 已註冊 `locales/definition.json` 方言目錄與常見反模式

所有透過 `@{literal.begin}()@{locale}("...")@{literal.end}()` 調用之鍵值，必須 100% 註冊於 `locales/definition.json`：

@{literal.begin}()
```markdown
# ✅ 已註冊之 7 組標準方言 KEY（agents-workflow/locales/definition.json）
- @{locale}("agent_tool.view_file")         # 讀取或檢視檔案內容之原生工具名稱
- @{locale}("agent_tool.file_read_range")   # 按起訖行號區段定點讀取之原生工具與參數名稱
- @{locale}("agent_tool.file_edit")         # 編輯或覆寫檔案內容之原生工具名稱
- @{locale}("agent_tool.grep_search")       # 執行文字搜尋之原生工具名稱
- @{locale}("agent_tool.run_command")       # 執行終端命令列指令之原生工具名稱
- @{locale}("agent_tool.shell_bg_daemon")   # 非阻塞背景常駐模式啟動工具與參數名稱
- @{locale}("agent_syntax.skill_trigger", name="discuss")  # 宿主技能觸發語法（建議優先用 @{skill}("discuss")）

# ❌ 常見錯誤寫法對照（將導致編譯失敗或跨平台斷連）：
- 錯誤 A（跨技能硬編碼相對路徑）：[plan](../plan/SKILL.md)
- 錯誤 B（教學範例未以 @{literal.begin}() ... @{literal.end}() 保護）：裸寫 @{path}("foo://fake") 導致編譯器誤解析報錯
- 錯誤 C（捏造未註冊之方言 KEY）：@{locale}("agent_tool.unknown_tool")
- 錯誤 D（殘留 1.x 舊版雙底線佔位符或 HTML 註解指令）：2.0 編譯器一律改採 @{fn}(...) 統一巨集語法
```
@{literal.end}()

---

## 3. `contribute.json` 宣告規範與三步靜態驗收守門

1. **`SKILL.md` Frontmatter 單一真理來源 (SSOT) 與表格插槽紀律**：
   - 於 `contribute.json` 的 `skills` 映射註冊技能時宣告 `source`、`kind`（`command`/`protocol`/`workflow`/`standard`/`manual`/`how`/`specialist`/`meta`）與 `trigger`（`explicit`/`passive`/`hybrid`）；技能描述一律以 `SKILL.md` YAML Frontmatter 之 `description` 為**唯一真理來源（SSOT）**，無須於 JSON 重複維護。
   - 向 Markdown 表格插槽（如 `AGENTS_SKILL_ROUTING`）宣告 `inserts` 時，注入內容**必須為合法的單行兩欄 Markdown 表格列**（例如 ``| **觸發條件** | `@{literal.begin}()@{skill}("...")@{literal.end}()` |``），且僅限極少數「取代原生工具／一偏差即失效」之強制攔截項，嚴禁注入標題或獨立段落破壞表格渲染。
2. **強制三步靜態驗收守門 (3-Step Verification Gate — 0 Errors / 0 Warnings)**：
   凡新增或修改第一層技能、標準、模板或 `contribute.json` 後，依序執行以下驗證且必須達 **0 Errors / 0 Warnings**：
   - **步驟 ①（乾編譯與靜態門禁）**：`@{task}("agents-workflow.compile_cmd")` — 攔截未定義巨集、Schema 違規、未註冊 Locale 鍵、YAML Frontmatter 錯誤、無效 `skill://` 子路徑、失效 `@{literal.begin}()@{task}@{literal.end}()` 引用與孤兒 `references/*.md`。**若出現任何 Error 或 Warning，嚴禁放行至下一步，必須原地修復第一層源檔並重驗！**
   - **步驟 ②（模組開發者嚴格合約檢查，模組修改必跑）**：`@{if.begin}(module="dev")@{task}("dev.check") <module> --strict@{if.else}()python yscb.py dev check <module> --strict@{if.end}()` — 同步驗證 `contributes/agents-workflow.json` 之 `steps`/`workflows`/`wires` 拓撲無環性、`kind`/`trigger` 合法性、Hook Task 存在性與乾編譯零警告。
   - **步驟 ③（正式多宿主物化發布）**：上述驗證全綠後執行 `@{task}("agents-workflow.release_cmd")` — 將通過驗證之資產冪等寫入所有活躍宿主目標與 `published/` 空間。
