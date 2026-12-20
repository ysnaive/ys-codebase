# `agents-workflow` (`aw 2.0`) — 文件打包、統一巨集編譯與多宿主投影架構規格書

> **所屬模組**：`module:agents-workflow` (`aw 2.0`, Tier 0 純標準庫代碼微內核模組［無自身 `pip_dependencies`，安裝期硬依賴 `ast >= 2.0.0.0` L0 唯讀解析］，短別名 `aw`)
> **核心依賴**：`core >= 2.0.0.0`（復用 `LocaleCatalog`、`ConfigStore` 2x2 組態矩陣、`ContributesAggregator`、`uri_schemes` 與跨模組唯讀之 `storage.local://`）、`ast >= 2.0.0.0`（貢獻特化方言 `aw-markdown` 並調用 L0 唯讀無狀態 `ast.query_regions`；原位位元組替換由 `aw` 內部私有 `_byte_patch.apply_byte_edits` 執行）
> **關聯領域與下游**：`agents-workflow-coding`（軟體研發規範、模板、附屬 `references/scripts` 與 `subagents` 組態擁有者）、`knowledge-db`（語意檢索技能與動態空間表巨集貢獻者）、`dev`、`gdrive-support` 及專案層 `config://agents-workflow/`
> **狀態**：`v2.3 定案版 — 單一 @{fn}(...) 與 *.begin / *.<clause> / *.end 原語 + 零特例 MacroSpec 全 @task 委派 + 強制 <module>:<key> 組態條件與空檔自動移除 + 原生 standard:// 與 template:// 唯讀單例`

## 1. 核心機制、統一巨集編譯與三層物化架構 (Core Mechanism, Macro Compilation & 3-Tier Projection)

### 1.1 第一性原理定位與四大微內核解耦公理

在多模型、多 IDE 宿主與團隊配額異質並存的現代研發環境中（例如同一工作區左側開啟 Gemini / Antigravity 進行架構設計與調研、右側開啟 Claude Code 或 OpenCode / Codex 執行實作與除錯；或同團隊成員分別持有高額度與基礎額度方案），AI 協作文件（`Skills`、`Standards`、`Templates` 與根目錄入口憲法檔）的核心設計建立在四條微內核解耦公理之上：

1. **辭庫與組態零重造輪子（100% 委派 `Core 2.0` `LocaleCatalog` 與 `2x2 ConfigStore`）**：`aw` 不維護私有字典引擎或專屬旗標系統。宿主工具名詞與技能觸發符全權透過 `Core 2.0` `locales` 擴充點（`locales/definition.json`、`locales/zh.json`、`locales/nouns-{target}.json`，含 `agent_tool.*` 與 `agent_syntax.skill_trigger`）交由 `ctx.locale.translate()` 解算；條件編譯則直接查詢已安裝模組定義了 `Config` Schema 之 `2x2` 生效組態（`config.project.json` 團隊基準 + `config.local/<module>/config.local.json` 個人本機覆寫），並直接復用 `yscb config set <module> <key> <val> [--local]` 與 `CONFIG_CHANGED_EVENT` 觸發重物化。
2. **VFS 跨模組唯讀直通與原生 `standard://`、`template://` 掛載**：配合 `Core 2.0` `ScopedVfs` 方案 1 對齊（`_MODULE_READ_ISOLATED_SCHEMES` 僅保留 `{"config.local"}` 保護 `0o600` 機密；`storage.local://` 與 `storage://`、`cache://` 一致採「自家讀寫、跨模組唯讀」），`agents-workflow` 直接於 `contributes/core.json` 貢獻五條原生 `uri_schemes`（`standard://` $\to$ `storage.local://@/published/standards`、`template://` $\to$ `storage.local://@/published/templates`，以及綁定 `AwConfig.paths` 之 `workflow.{plans,archived,roadmap}://`）。下游模組 Python `@task` 直接以 `ctx.vfs.read_text("template://...")` 唯讀直通，CLI `yscb uri resolve` 與編譯器 `@{path}` 100% 共用同一套 `UriMountTable`，零代理讀檔 `@task`、零私有虛擬 URI 特例。
3. **AST 唯讀區段感知與內部無損原位替換（貢獻特化方言 `aw-markdown` + `aw` 內部 `_byte_patch`）**：`aw` 向 `ast 2.0` 貢獻 `extensions=()` 的獨立結構方言 `aw-markdown`（復用 `tree_sitter_markdown` 區塊＋行內雙層 Grammar 與 `aw_markdown.regions.scm` / `aw_markdown.inline.regions.scm`，完全不干擾工作區全域 `.md` 的 L1 索引）。編譯期批次呼叫 L0 唯讀無狀態 `ast.query_regions(language="aw-markdown")` 取得每個巨集呼叫點所在的精確語法區段（`frontmatter`、`table_row`、`link_destination`、`fenced_code_block`、`code_span`、`html_comment`、`prose`），求值後經由 `agents-workflow` 內部私有 0-I/O 替換器（`agents_workflow._byte_patch.ByteEdit` / `apply_byte_edits`，嚴格拒絕區間重疊與同偏移點多筆零寬度插入，不跨模組污染 `ast` 唯讀門面）無損組裝落盤。
4. **內核零內建巨集特例與靜態／動態正交職責切分**：全系統收斂為單一語法原語 `@{fn}(args...)` 與 `@{fn.begin}(args...) ... [@{fn.<clause>}(args...)] ... @{fn.end}()`（內核僅強制配對 `.begin` 與 `.end`，中間子句結構合法性 100% 下發下游 `@task` 自主檢驗，零內核子句 DSL）。多模組靜態文本匯聚一律走 `slot`（`tokens` + 純靜態 `inserts`），執行期動態計算產出文本一律註冊為 `MacroSpec`（綁定 `@task`）；連官方 8 顆基礎巨集亦 100% 經由 `agents-workflow/contributes/agents-workflow.json` 自我註冊，且條件控制全數留於 Markdown 內（搭配「編譯後為空自動移除物化檔」通用規則，JSON 註冊層零條件守門語法）。

```mermaid
flowchart LR
    A["多模組 Contributes 資產 (skills / standards / templates / tokens / inserts / macros)"] --> B["Stage 1 靜態結構組裝 (ignore / slot / include)"]
    B --> C["ast.query_regions (language=aw-markdown 區段標註)"]
    C --> D["Stage 2 宿主與組態解算 (if / literal / path / locale / skill / 外部巨集)"]
    D --> E["aw 內部 apply_byte_edits + 空檔自動剔除 + Frontmatter name 同步"]
    E --> F1["Tier 1 各宿主入口憲法 (AGENTS.md / CLAUDE.md 託管區塊)"]
    E --> F2["Tier 2 各宿主技能樹 (.agents/skills/ 與 .claude/skills/)"]
    E --> F3["Tier 3 原生 standard:// 與 template:// 唯讀單例庫"]
```

### 1.2 全系統單一巨集語法原語（`@{fn}(args...)` 與 `.begin` / `.end`）

- **強制帶括號呼叫與通用中間子句契約（`*.begin` / `*.<clause>` / `*.end`）**：單點呼叫型巨集（`kind="call"`）一律寫為 `@{name}(arg1, key=val)`；區間型巨集（`kind="span"`）以基礎名稱 `name` 註冊（禁止任何 `call` 巨集以已註冊 `span` 名稱加 `.` 為前綴，且 `.begin` / `.end` 全域保留）。**內核掃描器僅強制配對開頭 `@{name.begin}(args...)` 與結尾 `@{name.end}()`**：凡於同一堆疊深度（且 `parse_inner=True`）出現之任意中間標記 `@{name.<clause>}(args...)`（如 `@{if.elif}(...)`、`@{if.else}()`），掃描器僅解析其純字面量參數並按順序切分為 `branches` 分段，**子句名稱、順序、出現次數與參數語意之合法性 100% 委派予下游註冊之 `@task` 自行驗證**（零內核子句約束 DSL；而 `parse_inner=False` 如 `literal` / `ignore` 僅配對自身 `.begin / .end`，內部文字完全豁免掃描）。無參數呼叫亦強制保留空括號 `()`。
- **純型別字面量參數（零表達式求值）**：括號內僅接受雙引號字串 `"..."`、整數 `int` 與布林值 `true / false`（大小寫相容 Python `True / False` 與 JSON `true / false`），支援位置與 `key=val` 具名參數。呼叫下游 `@task` 前，編譯器即依 `MacroSpec.params` 完成靜態型別與必填檢查。
- **所見即所得（零外圍字元暗中吞吐）與雙軌路徑慣例**：
  - 編譯器永遠**只替換 `@{...}(...)` 巨集本身**，絕不暗中吞噬外圍反引號或連結括號；HTML 註解 `<!-- ... -->` 標記為 `html_comment` 不觸發求值。
  - **雙軌路徑慣例**：① **同技能內部伴隨檔**（`SKILL.md` 指向自家或跨模組掛入該技能之 `references/`、`scripts/`、`assets/`）遵循 `agentskills.io` 常態規範，直接書寫相對於 `SKILL.md` 之單層相對路徑（如 `[診斷矩陣](./references/diagnostic-matrix.md)`）；② **跨邊界外部資產**（引用單例 `standard://`、`template://`、`project://`、`module://`、`yscb.host://` 等外部路徑）一律採用 `@{path}(uri)` 預設之 `base="project://"` 輸出基於專案根目錄之相對路徑（如 `` `@{path}("standard://CodeQualityStandards.md")` ``），讓 Agent 調用 `Read` / `view_file` 或執行 CLI 時零 `../` 層級心算失誤。
- **獨佔整行換行吞噬規則（Standalone-Line Swallowing）**：當任何區間標記（`.begin`、中間子句 `.<clause>` 或 `.end`）或求值為空字串 `""` 之單點巨集**獨佔整行**（同行僅含前導／尾隨空白）時，連同該行空白與行尾 `\n` 一併無痕剝除；嵌於同行時僅剝除標記本身（支援行內 `@{literal.begin}()@{skill}("auto")@{literal.end}()`）。
- **同種巢狀深度計數、由外而內短路與「空檔自動移除」**：
  - 支援同種區間巢狀深度計數（如雙層 `literal`），未閉合或錯位直接報出開頭行號。
  - `parse_inner=True` 之區間巨集（如 `if`）採**由外而內（Outer-First）分段求值**：外層 `@task` 接收各分支尚未求值之原始 `raw_body` 並僅回傳勝出分支文本進入下一輪內層掃描，未命中之 `.begin` / `.elif` / `.else` 死分支自動整段丟棄短路（Short-Circuit）。
  - **編譯後為空自動移除規則（Empty-After-Compilation Auto-Prune）**：任何待物化文件經 Stage 1 + Stage 2 展開後若 `content.strip() == ""`，自動跳過不落盤並透過 `release_manifest.json` 差集移除舊檔；若技能主入口 `SKILL.md` 編譯後為空（例如整份 `blind-subagent/SKILL.md` 由 `if` 包覆且條件不成立），則整顆技能目錄自動不物化，且後續檔案中之 `has_skill` 同步判定為 `False`（因此編譯器於 Stage 2 優先求值各技能主入口 `SKILL.md` 以確立活躍技能集）。

### 1.3 雙階段批次編譯管線、強制 `<module>:<key>` 組態條件與 8 顆官方自貢獻巨集

編譯器在每一輪掃描中將同種巨集的所有呼叫點聚合為**單次批次 `MacroEvalRequest -> MacroEvalResult` IPC 呼叫**：

1. **Stage 1 — 跨模組靜態結構組裝階段（與宿主無關，閉包展開上限 8 輪防環路）**：處理維護者備註抹除（`ignore`）、純靜態多方插槽匯聚（`slot`）與模組化靜態片段內聯（`include`）。
2. **Stage 2 — 宿主方言、`<module>:<key>` 強型別組態條件與路徑解算階段**：
   - **零特例完整組態尋址（強制 `<module>:<dotted.key>`）**：`@{if.begin}(config=..., value=..., expect=...)` 中的 `config` 參數**一律強制書寫完整模組前綴 `"<module>:<dotted.key>"`，任何模組（含 `agents-workflow` 自身與 `agents-workflow-coding`）皆無省略特例**（缺少 `:` 於編譯期直接報錯）。
   - **嚴格對齊已安裝模組 `Config` Schema（無 Schema 即無設定）**：系統不存在無型別萬用組態字典；當 `<module>` 已安裝時，編譯期直接對照其 `config.schema.json` 靜態攔截未知點號鍵、不在 `Literal` 範圍內之列舉值以及 `secret_field` 機密欄位引用，執行期讀取 `2x2` 合併生效值並做嚴格型別＋值相等比對（`type(actual) is type(value) and actual == value`，`value` 預設為 `True`）；若 `<module>` 未安裝則條件安全判定為 `False`。
   - **多宿主共用檔並聯與寬鬆聯集規則**：當 `len(active_targets) >= 2` 共用同一輸出檔（如 `AGENTS.md`）時：
     - 單點行內巨集（如 `locale`、`skill`）解算出相異非空值時，按 `active_targets` 保序去重：一般區段以 **` | `** 並聯，GFM `table_row` 區段自動轉義為 **` \| `** 防破表，`link_destination` 區段取首位主 Target 之單一合法路徑防死連。
     - 區間條件巨集 `if`（含 `if.elif` / `if.else`）在共用檔上採**寬鬆聯集首分支命中（`"X" in active_targets`）**：按分支順序取第一個條件成立之段落保留，絕不對多行段落套用 ` | ` 拼接。

| 巨集名稱 | 類型 / 階段 | 內部掃描 (`parse_inner`) | 參數簽章 | 核心職責與編譯行為（100% 由 `agents-workflow` 自我貢獻註冊） |
| :--- | :---: | :---: | :--- | :--- |
| **`ignore`** | `span` / `stage1` | `False` | `()` | 雙向抹除原始碼內供維護者閱讀之備註區段，固定回傳 `""`。 |
| **`slot`** | `call` / `stage1` | - | `(token: str)` | 匯聚所有指向 `token` 之靜態 `inserts`（按 `above -> replace -> below` 及模組依賴拓撲序＋`config://` 殿後串接）；未知 `token` 報錯，無注入回傳 `""`。 |
| **`include`** | `call` / `stage1` | - | `(uri: str)` | 靜態內聯模組或專案組態內之 Markdown 片段（含環路偵測），滿足「分段維護、單檔零跳轉完整載入」需求。 |
| **`literal`** | `span` / `stage2` | `False` | `()` | Stage 2 原樣保護殼：剝除外層開關並原封不動回傳內部文本，供規範與教學手冊安全展示未展開之 `@{...}(...)` 語法。 |
| **`if`** | `span` / `stage2` | `True` | `.begin` / `.elif`: `(target="", module="", has_skill="", config="", value=True, expect=True)`；`.else`: `()` | 條件編譯（支援 `if.begin` / `if.elif` / `if.else` / `if.end`，子句順序與參數由 `macro_if` `@task` 驗證）：`config` 強制 `"<module>:<dotted.key>"`；只回傳首個命中分支並短路其餘死分支。 |
| **`path`** | `call` / `stage2` | - | `(uri: str, base: str = "project://")` | 將 `standard://`、`template://`、`skill://` 或任意 VFS URI 解算為相對於 `project://`（預設）、`"."`（當前輸出檔目錄）或指定錨點 URI 之 POSIX 相對路徑。 |
| **`locale`** | `call` / `stage2` | - | `(key: str, **kwargs)` | 依活躍 Target 之 `(target.dialect, aw_config.language)` 回退鏈查詢 `Core 2.0` `ctx.locale.translate()`。 |
| **`skill`** | `call` / `stage2` | - | `(id: str, raw: bool = False)` | 驗明技能有效且非空物化，套用前後綴正規化得 `eff_name`；`raw=False` 代入宿主 `agent_syntax.skill_trigger`（`/name`、`@name`、`$name`），`raw=True` 輸出純 ID。 |

### 1.4 技能四要素跨模組組裝、YAML `name:` 自動同步與五步前後綴正規化

1. **四要素跨模組無侵入掛載（對齊 `agentskills.io` 標準）**：
   - **`SKILL.md`（主入口，Layer 1 純 YAML 自動同步）**：作者於 Layer 1 `SKILL.md` 頂部直接撰寫 100% 合法純 YAML `name: <skill-id>` 與 `description: ...`（`SkillSpec` 不重複宣告 `description`，避免雙處維護與未加引號 `@` 觸發 YAML 語法錯誤）。編譯器核對 `frontmatter.name == skill_id` 後，於物化時**自動將 Frontmatter 之 `name:` 改寫為生效名稱 `eff_name`**。
   - **`references/*.md`（強制 1-Level Deep 單層檔名）**：匯聚 `source/references/*.md` 與外部模組透過 `SkillSpec.references` 掛載之檔案（下游專案 `config://` 掛載同名鍵時自然單檔覆寫），**全數經雙階段巨集編譯落盤**；擴充模組同時透過 `inserts` 向宿主 `SKILL.md` 插槽補上 `./references/<file>.md` 路由指引（由 `compile` 期孤兒 `reference` 檢查守門）。
   - **`scripts/*` 與 `assets/*`（原樣位元組拷貝）**：匯聚 `source/{scripts,assets}/*` 與跨模組 `SkillSpec.{scripts,assets}` 掛載檔，**採原始位元組 1:1 拷貝（零巨集編譯，保護 Python `@dataclass` 與 Shell `$VAR`）**，`scripts/*` 保留可執行權限位元。
2. **`skill_prefix` 與 `skill_postfix` 五步冪等正規化管線**：
   對所有 `apply_affix=True` 之非空物化技能依序執行：① kebab-case 字元校驗 $\to$ ② 自動補單一連字號（`"yscb"` $\to$ `"yscb-"`、`"v2"` $\to$ `"-v2"`）$\to$ ③ 防疊字冪等拼接（`yscb-cli-guide` 遇 `prefix="yscb"` 不重複疊字）$\to$ ④ 全系統生效名 `eff_name` 二對一碰撞守門（Collision Gate）$\to$ ⑤ 目錄名、Frontmatter `name:`、`@{skill}`、`@{path}` 與 `release_manifest.json` 舊名孤兒目錄自動清理同步。

### 1.5 三層多宿主無漂移物化拓撲與單一帳本生命週期

| 物化層級 | 實體落盤位置 / 原生 URI | 宿主耦合度 | 設計理由與讀寫保護契約 |
| :--- | :--- | :---: | :--- |
| **Tier 1：各宿主入口憲法檔**<br>(`TargetSpec.entries`) | `project://AGENTS.md`<br>`project://CLAUDE.md`<br>`project://.github/copilot-instructions.md` | 依活躍 Target 物化（共用路徑自動並聯） | `mode="inject"` 僅覆寫 `<!-- === YSCB_AGENTS BEGIN/END === -->` 託管區塊；**跨宿主共通專案規範一律經由 `config://agents-workflow/` 插槽編譯注入所有入口檔託管區**（根除雙開漂移），區塊外手寫區僅供單一宿主專屬微調。移除 Target 時執行軟剝離（Soft-Unmerge）保留手寫文字。 |
| **Tier 2：各宿主原生技能樹**<br>(`TargetSpec.skills_dir`) | `project://.agents/skills/{eff_name}/`<br>`project://.claude/skills/{eff_name}/`<br>`project://.opencode/skills/{eff_name}/` | 依活躍 Target 獨立編譯物化 | 各宿主自動掃描自家 `skills/` 目錄註冊 `/`、`@`、`$` 選單；分宿主獨立編譯讓 `@{if.begin}(target="claude")` 可在 `.claude/skills/` 合法注入 `context: fork` / `allowed-tools` 等專屬 Frontmatter 而不污染其他宿主目錄。 |
| **Tier 3：工作區唯一單例庫**<br>(`standard://` & `template://`) | `storage.local://agents-workflow/published/standards/*.md`<br>`storage.local://agents-workflow/published/templates/*.tmpl.md` | **全工作區唯一單例**（跨模組 VFS 唯讀直通） | 免 Git 追蹤、清快取持久不遺失、避開 `.yscb` 保留名，連同 Tier 2 納入 `agents-workflow/readonly` 上鎖 `0o444`（並於 `AgentsStandards` 明定 `published/` 為受管唯讀規範與模板庫，豁免於私有運行黑盒禁讀令之外）；下游模組透過原生 `standard://` 與 `template://` 唯讀直通。 |

- **單一帳本與事件驅動生命週期**：廢除全域 CLI 前置 `ensure_jit_release()` 與 `cache://.../resolved_contents/` 死快取；全工作區僅維護單一 `storage.local://agents-workflow/release_manifest.json`，於模組安裝／移除、`CONFIG_CHANGED_EVENT`、`WORKSPACE_RELOADED_EVENT` 或顯式執行 `yscb aw release` 時透過 `ScopedVfs` 擁有者穿隧原語（`write_text_through_readonly`、`write_bytes_through_readonly`、`delete_through_readonly`，POSIX 鎖定自動保留 `scripts/*` 既有 `+x` 位元）執行 Tier 2 / Tier 3 差量物化、空檔／孤兒清除與唯讀保護更新（`Module.on_init(self, env: ModuleEnv)` 僅執行輕量狀態初始化、不發起跨模組 `ctx.call()`）。

## 2. 多端協作與使用者／作者視角 (Multi-Role Perspectives: Multi-IDE User, Skill Author & Customizer)

### 2.1 多環境雙開與團隊配額分流開發者視角

1. **同一 VS Code 左開 Gemini（設計調研）+ 右開 Claude（實作除錯）**：
   - 個人開發者執行 `yscb aw target add claude`（預設寫入免追蹤之 `config.local/agents-workflow/config.local.json` 並差量物化），不影響團隊版控的 `config.project.json`。
   - 左側讀取 `AGENTS.md` + `.agents/skills/`，右側讀取 `CLAUDE.md` + `.claude/skills/`；兩端外部引用皆指向同一份 `published/{standards,templates}/` 唯讀單例，專案共通規範透過 `config://` 插槽一次編譯雙邊同步。
2. **同團隊高低配額或轉換期本機切換（由領域包 `agents-workflow-coding` 提供組態，零 Git 髒 Diff）**：
   - 軟體研發能力包 `agents-workflow-coding` 於自身 `Config` Schema 宣告 `subagents: Literal["off", "manual", "auto"] = "auto"`。
   - 團隊轉換初期可於 `config/agents-workflow-coding/config.project.json` 設為 `"manual"`；高額度成員執行 `yscb config set agents-workflow-coding subagents auto --local` 開啟自動盲審門禁，低額度成員執行 `yscb config set agents-workflow-coding subagents off --local` 即可自動切回純單視窗模式並因全文編譯為空而自動卸除 `blind-subagent` 技能目錄。

### 2.2 技能與規範作者視角（Layer 1 Source Authoring 範例）

````markdown
---
name: code-audit
description: 執行跨模組架構與業務程式碼靜態審計，產出分級處方報告。
@{if.begin}(target="claude")
context: fork
allowed-tools: Read, Grep, Glob, Bash
@{if.end}()
@{if.begin}(target="opencode")
disable-model-invocation: true
@{if.end}()
---
# 程式碼靜態審計技能 (`@{skill}("code-audit")`)

@{ignore.begin}()
維護者備註：本段於 Stage 1 直接抹除，不會出現在任何發布後的 SKILL.md 中。
@{ignore.end}()

## 1. 啟動前準備與雙軌路徑調用

1. 請優先使用宿主檢索工具 `@{locale}("agent_tool.grep_search")` 與讀檔工具 `@{locale}("agent_tool.view_file")` 定位目標模組，詳閱外部單例規範 `@{path}("standard://CodeQualityStandards.md")` 與隨包附帶之 [五維度診斷矩陣](./references/diagnostic-matrix.md)。
2. 執行隨包確定性複雜度掃描腳本（直接執行、勿將腳本源碼讀入對話 Context）：

```bash
python @{path}("skill://code-audit/scripts/scan_metrics.py") --format json
```

@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
3. **跨模組無偏見盲審**：請遵循 `@{path}("standard://BlindSubagentStandards.md")` 派發唯讀 Reviewer Subagent 執行獨立交叉審查。
@{if.elif}(config="agents-workflow-coding:subagents", value="manual")
3. **主視窗單機自檢與按需盲審**：請於當前視窗依診斷矩陣完成靜態自檢；高危處方可由開發者手動呼叫 `@{skill}("blind-subagent")`。
@{if.else}()
3. **主視窗單機靜態自檢**：請於當前視窗依診斷矩陣逐項完成契約與邊界自檢（當前組態全面停用子代理）。
@{if.end}()

@{slot}("CODE_AUDIT_EXTRA_RULES")

## 2. 巨集語法撰寫備忘（原樣輸出示範）

於擴充手冊引用其他技能時，請一律撰寫 @{literal.begin}()`@{skill}("skill-id")`@{literal.end}() 而非硬編碼斜線。
````

### 2.3 打包、編譯與多宿主管理 CLI 門面契約速查表

| CLI 指令 | 安全分級 | 核心行為與輸出／帳本互動契約 |
| :--- | :---: | :--- |
| `yscb aw compile [--target {id}] [--json]` | `SAFE` | **純記憶體乾跑檢驗**（零磁碟寫入）：執行 `Contributes` 聚合、`<module>:<key>` 組態 Schema 校驗、前後綴碰撞守門、雙階段巨集求值與孤兒 `reference` 檢查（整合進 `yscb dev check`）。 |
| `yscb aw release [--force] [--dry-run]` | `SAFE` | 解鎖既有唯讀產物、計算三層編譯結果（剔除編譯後為空之檔案與技能）與 `release_manifest.json` SHA-256 差集、增量寫入變更檔、軟剝離停用入口檔並清除孤兒目錄，重新上鎖 `0o444`。 |
| `yscb aw target [list\|add\|remove\|set] [--project]` | `SAFE` | 管理活躍宿主清單並立即執行差量 `release`（正式取代原 1.x `aw init`）；預設寫入本機免追蹤之 `config.local.json`，加 `--project` 才寫入團隊共享 `config.project.json`。 |
| `yscb aw list [skills\|standards\|templates\|slots\|macros\|targets]` | `SAFE` | 可視化檢視聚合後之生效名稱（含前後綴映射與空檔剔除狀態）、`SKILL.md` Frontmatter 描述、四要素掛載明細、插槽匯聚順序與 `ProvenanceGraph` 來源。 |
| `yscb config set <module> <key> <val> [--local]` | `CONDITIONAL` | 直接復用 `Core 2.0` 原生組態指令修改團隊或個人本機組態（如 `agents-workflow-coding subagents off --local`），自動觸發 `CONFIG_CHANGED_EVENT` 重物化。 |

## 3. 註冊者與擴充開發者視角 (Registrar & Macro Extender Perspective — `Contributes 2.0` Schema & Batch `@task` SDK)

### 3.1 Python 強型別擴充點契約、組態契約與批次巨集 `@task` 協定

```python
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Annotated, Literal, Optional, Union

from core.surface.sdk import (
    ContribField,
    ExtensionPointSpec,
    MergeStrategy,
    SemanticUri,
)
from core.surface.sdk.advanced import TaskId

MacroLiteral = Union[str, int, bool]
EnclosingRegion = Literal[
    "prose",
    "frontmatter",
    "table_row",
    "link_destination",
    "fenced_code_block",
    "code_span",
]


@dataclass(frozen=True, slots=True)
class AwPathsConfig:
    """工作區計畫與文檔空間映射組態。"""

    plans: SemanticUri = SemanticUri.parse("project://plans")
    archived: SemanticUri = SemanticUri.parse("project://plans/archived")
    roadmap: SemanticUri = SemanticUri.parse("project://plans/roadmap")
    docs: SemanticUri = SemanticUri.parse("project://docs")


@dataclass(frozen=True, slots=True)
class AwConfig:
    """agents-workflow 2.0 微內核組態契約（零業務領域特例，支援 config.local.json 本機覆寫）。"""

    release_targets: tuple[str, ...] = ("antigravity",)
    language: str = "zh"
    skill_prefix: str = ""
    skill_postfix: str = ""
    enable_entry_projection: bool = True
    paths: AwPathsConfig = field(default_factory=AwPathsConfig)


@dataclass(frozen=True, slots=True)
class AssetSpec:
    """單例工程規範 (standard://) 或計畫模板 (template://, 統一落盤為 {stem}.tmpl.md) 宣告。"""

    source: SemanticUri
    description: str = ""


@dataclass(frozen=True, slots=True)
class SkillSpec:
    """四要素技能宣告：描述唯一取自 SKILL.md Frontmatter，支援跨模組增量掛載與單檔覆寫。"""

    source: Optional[SemanticUri] = None
    apply_affix: bool = True
    references: Annotated[
        Mapping[str, SemanticUri],
        ContribField(merge=MergeStrategy.MERGE),
    ] = field(default_factory=dict)
    scripts: Annotated[
        Mapping[str, SemanticUri],
        ContribField(merge=MergeStrategy.MERGE),
    ] = field(default_factory=dict)
    assets: Annotated[
        Mapping[str, SemanticUri],
        ContribField(merge=MergeStrategy.MERGE),
    ] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TokenSpec:
    """Stage 1 命名插槽錨點宣告。"""

    description: str = ""


@dataclass(frozen=True, slots=True)
class InsertSpec:
    """Stage 1 純靜態多方插槽注入項（uri 與 const 二擇一，按模組依賴拓撲序 + config:// 殿後匯聚）。"""

    token: str
    mode: Literal["above", "replace", "below"] = "below"
    uri: Optional[SemanticUri] = None
    const: Optional[str] = None


@dataclass(frozen=True, slots=True)
class MacroParamSpec:
    """巨集字面量參數靜態型別契約（scalar 代表接受 str | int | bool 任一純量字面量）。"""

    name: str
    type: Literal["str", "int", "bool", "scalar"] = "str"
    required: bool = True
    default: Optional[MacroLiteral] = None


@dataclass(frozen=True, slots=True)
class MacroSpec:
    """統一編譯器巨集擴充契約（官方 8 顆基礎巨集與下游動態計算巨集皆採用同一結構註冊）。"""

    task: TaskId
    kind: Literal["call", "span"] = "call"
    stage: Literal["stage1", "stage2"] = "stage2"
    parse_inner: bool = True
    params: Annotated[
        tuple[MacroParamSpec, ...],
        ContribField(merge=MergeStrategy.REPLACE),
    ] = ()
    allow_kwargs: bool = False
    description: str = ""


@dataclass(frozen=True, slots=True)
class EntryProjectionSpec:
    """宿主根目錄入口憲法檔投影規則（inject 託管區塊單向更新 + 停用軟剝離，或 copy 整檔輸出）。"""

    target: SemanticUri
    source: str = "standard://AgentsStandards.md"
    mode: Literal["inject", "copy"] = "inject"
    marker: str = "YSCB_AGENTS"


@dataclass(frozen=True, slots=True)
class TargetSpec:
    """AI IDE / CLI 宿主環境投影規格。"""

    description: str = ""
    dialect: str = ""
    skills_dir: Optional[SemanticUri] = None
    entries: Annotated[
        tuple[EntryProjectionSpec, ...],
        ContribField(merge=MergeStrategy.REPLACE),
    ] = ()


@dataclass(frozen=True, slots=True)
class MacroSpanBranch:
    """區間型巨集之單一分段（首段 clause='begin'，後續為中間子句如 'elif' / 'else'，合法性由下游 @task 檢驗）。"""

    clause: str
    line: int
    args: tuple[MacroLiteral, ...] = ()
    kwargs: Mapping[str, MacroLiteral] = field(default_factory=dict)
    raw_body: str = ""


@dataclass(frozen=True, slots=True)
class MacroCallItem:
    """單一巨集調用點求值上下文（call 巨集讀 args/kwargs；span 巨集讀有序分段 branches）。"""

    call_id: str
    source_uri: SemanticUri
    output_uri: Optional[SemanticUri]
    line: int
    enclosing_region: EnclosingRegion
    active_targets: tuple[str, ...]
    args: tuple[MacroLiteral, ...] = ()
    kwargs: Mapping[str, MacroLiteral] = field(default_factory=dict)
    branches: tuple[MacroSpanBranch, ...] = ()


@dataclass(frozen=True, slots=True)
class MacroDiagnostic:
    """巨集求值或中間子句結構錯誤／警告診斷（line 可精準指向違規中間子句行號）。"""

    call_id: str
    message: str
    line: Optional[int] = None
    fix_hint: str = ""
    severity: Literal["ERROR", "WARN"] = "ERROR"


@dataclass(frozen=True, slots=True)
class MacroEvalRequest:
    """按 (stage, pass_index, macro_name) 批次聚合之巨集求值請求。"""

    macro_name: str
    stage: Literal["stage1", "stage2"]
    items: tuple[MacroCallItem, ...]


@dataclass(frozen=True, slots=True)
class MacroEvalResult:
    """巨集 @task 批次求值回傳：values 放跨宿主共通值，per_target_values 放分宿主差異值交由內核區段並聯。"""

    values: Mapping[str, str] = field(default_factory=dict)
    per_target_values: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    diagnostics: tuple[MacroDiagnostic, ...] = ()


AW_PACKAGING_EXTENSION_POINTS: tuple[ExtensionPointSpec[object], ...] = (
    ExtensionPointSpec(
        name="skills",
        payload_type=dict[str, SkillSpec],
        description="4-element Agent Skills and cross-module mounted references/scripts/assets.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="standards",
        payload_type=dict[str, AssetSpec],
        description="Workspace singleton engineering standards materialized to standard://.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="templates",
        payload_type=dict[str, AssetSpec],
        description="Workspace singleton *.tmpl.md workflow templates materialized to template://.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="tokens",
        payload_type=dict[str, TokenSpec],
        description="Named Stage-1 static slot anchors.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="inserts",
        payload_type=tuple[InsertSpec, ...],
        description="Static Stage-1 slot injections (uri or const) ordered by module dependency topology.",
        merge_strategy=MergeStrategy.EXTEND,
    ),
    ExtensionPointSpec(
        name="macros",
        payload_type=dict[str, MacroSpec],
        description="Self-contributed and domain-extended @{fn}(...) compiler macros.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="targets",
        payload_type=dict[str, TargetSpec],
        description="Multi-IDE/CLI host entry and skill projection targets.",
        merge_strategy=MergeStrategy.MERGE,
    ),
)
```

### 3.2 與 `Core 2.0`（`uri_schemes`、`locales`、`ScopedVfs`）及 `ast 2.0` 的跨模組協同契約

1. **對 `core` 貢獻原生單例 URI 與方言辭庫（`agents-workflow/contributes/core.json`）**：
   - `uri_schemes` 同時註冊兩組單例 `target_uri` 與三組動態組態綁定 `config_binding`（遵循 `ContributesAggregator` `<donor_module>.` 前綴與 `target_uri` / `config_binding` 互斥鐵律，並支援 `SemanticUri` 組態值）：
     - `"standard"`：`{"target_uri": "storage.local://@/published/standards", "description": "Compiled read-only workflow standards singleton."}`
     - `"template"`：`{"target_uri": "storage.local://@/published/templates", "description": "Compiled read-only workflow templates singleton."}`
     - `"workflow.plans"`：`{"config_binding": "agents-workflow.paths.plans", "description": "Active workflow plans directory."}`
     - `"workflow.archived"`：`{"config_binding": "agents-workflow.paths.archived", "description": "Archived workflow plans directory."}`
     - `"workflow.roadmap"`：`{"config_binding": "agents-workflow.paths.roadmap", "description": "Workflow roadmap and TODO backlog directory."}`
     在 `Core 2.0` `ScopedVfs` 同倉唯讀放寬策略（僅 `config.local://` 跨模組讀取隔離、`storage.local://` 允許同倉跨模組唯讀）下，外部模組可直接透過 `ctx.vfs` 唯讀存取 `standard://` 與 `template://`。
   - `locales` 註冊 `definition.json`、`zh.json` 與各宿主 `nouns-*.json`（含 `agent_tool.*` 與 `agent_syntax.skill_trigger`）。
2. **對 `ast` 貢獻無干擾特化方言（`agents-workflow/contributes/ast.json`）**：
   - 於 `languages["aw-markdown"]` 以 `extensions: []`（不綁定副檔名、不進入 L1 全倉掃描）、`is_code_domain: false` 註冊，掛載區塊層 `grammar: "tree_sitter_markdown"` + `region_query_files: ["module://agents-workflow/assets/queries/aw_markdown.regions.scm"]`，以及行內層 `inline: {"grammar": "tree_sitter_markdown:inline_language", "region_query_files": ["module://agents-workflow/assets/queries/aw_markdown.inline.regions.scm"]}`（獨立擷取行內 `code_span` 與 `link_destination`）。

### 3.3 四種註冊角色實戰範例

#### 角色 A：`aw` 內建 8 顆基礎巨集、預設宿主 Targets 與核心資產自我註冊（`agents-workflow/contributes/agents-workflow.json` 節錄）

```json
{
  "standards": {
    "AgentsStandards": {
      "source": "module://agents-workflow/assets/standards/AgentsStandards.md",
      "description": "Agent 專案核心紀律與條件式技能路由總綱"
    },
    "BlindSubagentStandards": {
      "source": "module://agents-workflow/assets/standards/BlindSubagentStandards.md",
      "description": "盲眼子代理認知隔離、去錨定轉譯與反向查驗規範"
    },
    "YscbSkillDesignToolStandards": {
      "source": "module://agents-workflow/assets/standards/YscbSkillDesignToolStandards.md",
      "description": "aw 2.0 雙層技能架構與 @{fn}(...) 編譯器標準"
    }
  },
  "skills": {
    "development-sop": {
      "source": "module://agents-workflow/assets/skills/development-sop"
    },
    "how-to-yscb": {
      "source": "module://agents-workflow/assets/skills/how-to-yscb",
      "apply_affix": false
    }
  },
  "templates": {
    "discuss": {
      "source": "module://agents-workflow/assets/templates/discuss.tmpl.md",
      "description": "需求對齊與議題決策討論模板"
    },
    "handoff": {
      "source": "module://agents-workflow/assets/templates/handoff.tmpl.md",
      "description": "跨視窗中斷現場凍結交接模板"
    }
  },
  "tokens": {
    "PROJECT_ROLE_AND_BOUNDARIES": {
      "description": "專案角色定位與主客體空間邊界注入錨點（位於 AgentsStandards.md 頂部）"
    },
    "AGENTS_SKILL_ROUTING": {
      "description": "條件式技能分流導航表格列擴充錨點（位於 AgentsStandards.md 路由表內）"
    },
    "WORKFLOW_SOP_STANDARDS": {
      "description": "領域流程階段手冊與擴充規範注入錨點（位於 development-sop/SKILL.md）"
    },
    "HOW_TO_YSCB_MODULES": {
      "description": "已安裝模組功能速查段落匯聚錨點（位於 how-to-yscb/SKILL.md）"
    }
  },
  "macros": {
    "ignore": {
      "task": "agents-workflow.macro_ignore",
      "kind": "span",
      "stage": "stage1",
      "parse_inner": false,
      "description": "Stage 1 維護者內部備註抹除區間"
    },
    "slot": {
      "task": "agents-workflow.macro_slot",
      "kind": "call",
      "stage": "stage1",
      "params": [{ "name": "token", "type": "str", "required": true }],
      "description": "Stage 1 命名插槽靜態匯聚展開"
    },
    "include": {
      "task": "agents-workflow.macro_include",
      "kind": "call",
      "stage": "stage1",
      "params": [{ "name": "uri", "type": "str", "required": true }],
      "description": "Stage 1 模組化靜態片段單次內聯"
    },
    "literal": {
      "task": "agents-workflow.macro_literal",
      "kind": "span",
      "stage": "stage2",
      "parse_inner": false,
      "description": "Stage 2 巨集語法教學原樣保護區間"
    },
    "if": {
      "task": "agents-workflow.macro_if",
      "kind": "span",
      "stage": "stage2",
      "parse_inner": true,
      "params": [
        { "name": "target", "type": "str", "required": false, "default": "" },
        { "name": "module", "type": "str", "required": false, "default": "" },
        { "name": "has_skill", "type": "str", "required": false, "default": "" },
        { "name": "config", "type": "str", "required": false, "default": "" },
        { "name": "value", "type": "scalar", "required": false, "default": true },
        { "name": "expect", "type": "bool", "required": false, "default": true }
      ],
      "description": "Stage 2 宣告式條件編譯（config 強制 '<module>:<dotted.key>' 格式）與死分支短路過濾"
    },
    "path": {
      "task": "agents-workflow.macro_path",
      "kind": "call",
      "stage": "stage2",
      "params": [
        { "name": "uri", "type": "str", "required": true },
        { "name": "base", "type": "str", "required": false, "default": "project://" }
      ],
      "description": "Stage 2 邏輯資產與 VFS 相對路徑解算"
    },
    "locale": {
      "task": "agents-workflow.macro_locale",
      "kind": "call",
      "stage": "stage2",
      "params": [{ "name": "key", "type": "str", "required": true }],
      "allow_kwargs": true,
      "description": "Stage 2 Core 2.0 LocaleCatalog 方言詞條解算"
    },
    "skill": {
      "task": "agents-workflow.macro_skill",
      "kind": "call",
      "stage": "stage2",
      "params": [
        { "name": "id", "type": "str", "required": true },
        { "name": "raw", "type": "bool", "required": false, "default": false }
      ],
      "description": "Stage 2 技能前後綴正規化與宿主觸發符解算"
    }
  },
  "targets": {
    "antigravity": {
      "description": "Google Antigravity IDE / Gemini CLI 投影目標（共用 .agents/skills 與 AGENTS.md；下游亦可自訂擴充獨立 gemini TargetSpec）",
      "dialect": "nouns-antigravity",
      "skills_dir": "project://.agents/skills",
      "entries": [{ "target": "project://AGENTS.md", "source": "standard://AgentsStandards.md", "mode": "inject" }]
    },
    "claude": {
      "description": "Anthropic Claude Code 投影目標",
      "dialect": "nouns-claude",
      "skills_dir": "project://.claude/skills",
      "entries": [{ "target": "project://CLAUDE.md", "source": "standard://AgentsStandards.md", "mode": "inject" }]
    },
    "opencode": {
      "description": "OpenCode CLI / TUI 投影目標（使用 @skill 觸發）",
      "dialect": "nouns-opencode",
      "skills_dir": "project://.opencode/skills",
      "entries": [{ "target": "project://AGENTS.md", "source": "standard://AgentsStandards.md", "mode": "inject" }]
    },
    "codex": {
      "description": "OpenAI Codex CLI / IDE 投影目標（使用 $skill 觸發）",
      "dialect": "nouns-codex",
      "skills_dir": "project://.agents/skills",
      "entries": [{ "target": "project://AGENTS.md", "source": "standard://AgentsStandards.md", "mode": "inject" }]
    }
  }
}
```

#### 角色 B：領域能力包跨模組向既有技能掛載四要素與路由插槽（`agents-workflow-coding/contributes/agents-workflow.json`）

`agents-workflow-coding` 自身定義 `AwCodingConfig(subagents: Literal["off", "manual", "auto"] = "auto")`，並向 `development-sop` 掛載 `references/` 與 `scripts/`、同時於 `WORKFLOW_SOP_STANDARDS` 插槽注入 `./references/...` 相對路徑指引：

```json
{
  "standards": {
    "CodeQualityStandards": {
      "source": "module://agents-workflow-coding/assets/standards/CodeQualityStandards.md",
      "description": "業務程式碼品質、五維度診斷指標與無損重構規範"
    }
  },
  "skills": {
    "development-sop": {
      "references": {
        "phase_01_requirements.md": "module://agents-workflow-coding/assets/refs/phase_01_requirements.md",
        "phase_06_test.md": "module://agents-workflow-coding/assets/refs/phase_06_test.md",
        "fast_track_plan.md": "module://agents-workflow-coding/assets/refs/fast_track_plan.md"
      },
      "scripts": {
        "verify_req_traceability.py": "module://agents-workflow-coding/assets/scripts/verify_req_traceability.py"
      }
    },
    "auto": {
      "source": "module://agents-workflow-coding/assets/skills/auto"
    },
    "blind-subagent": {
      "source": "module://agents-workflow-coding/assets/skills/blind-subagent"
    }
  },
  "templates": {
    "P01_requirements_spec": {
      "source": "module://agents-workflow-coding/assets/templates/P01_requirements_spec.tmpl.md",
      "description": "Phase 1 需求規格書模板"
    },
    "fast_track_plan": {
      "source": "module://agents-workflow-coding/assets/templates/fast_track_plan.tmpl.md",
      "description": "敏捷三步工作流單檔計畫模板"
    }
  },
  "inserts": [
    {
      "token": "WORKFLOW_SOP_STANDARDS",
      "mode": "below",
      "uri": "module://agents-workflow-coding/assets/snippets/coding_sop_routes.md"
    }
  ]
}
```

#### 角色 C：橫切工具模組以 `MacroSpec` 取代舊版動態計算插槽（`knowledge-db`）

1. **`knowledge-db/contributes/agents-workflow.json`**：將 v1 唯一殘留的 `KNOWLEDGE_DB_SPACE`（舊 `code.func://` 動態表）收斂為標準無參 `MacroSpec` `@{kdb.spaces_table}()`，並向 `AGENTS_SKILL_ROUTING` 與 `HOW_TO_YSCB_MODULES` 貢獻純靜態插槽：

```json
{
  "skills": {
    "knowledge-db-search": {
      "source": "module://knowledge-db/assets/skills/knowledge-db-search"
    }
  },
  "inserts": [
    {
      "token": "AGENTS_SKILL_ROUTING",
      "mode": "below",
      "const": "| **代碼檢索 / 單檔結構大綱 (`ast outline`) / 呼叫圖譜影響面評估** | `@{skill}(\"knowledge-db-search\")` |"
    },
    {
      "token": "HOW_TO_YSCB_MODULES",
      "mode": "below",
      "uri": "module://knowledge-db/assets/usage_guide.md"
    }
  ],
  "macros": {
    "kdb.spaces_table": {
      "task": "knowledge-db.macro_spaces_table",
      "kind": "call",
      "stage": "stage2",
      "description": "動態渲染當前工作區已註冊之知識庫檢索空間與權重總表"
    }
  }
}
```

2. **動態計算巨集批次 `@task` 實作範例（`knowledge-db`）**：

```python
from core.surface.sdk import Module, TaskContext, task


class KnowledgeDbAwBridge(Module):
    id = "knowledge-db"
    description = "Knowledge-DB dynamic space table macro provider."

    @task(name="macro_spaces_table", summary="Render registered knowledge spaces markdown table.")
    def macro_spaces_table(self, ctx: TaskContext, req: MacroEvalRequest) -> MacroEvalResult:
        table_md = self._build_registered_spaces_markdown(ctx)
        return MacroEvalResult(values={item.call_id: table_md for item in req.items})
```

#### 角色 D：專案層 `config://agents-workflow/contribute.json` 零源碼侵入客製化與單篇 `reference` 覆寫

下游專案注入跨宿主同步的專案角色定位、新增專案自有技能，並可針對既有技能單檔覆寫特定 `reference` 而無須整包複製技能目錄：

```json
{
  "skills": {
    "bump-revision": {
      "source": "config://agents-workflow/skills/bump-revision"
    },
    "development-sop": {
      "references": {
        "phase_06_test.md": "config://agents-workflow/refs/custom_phase_06_test.md"
      }
    }
  },
  "inserts": [
    {
      "token": "PROJECT_ROLE_AND_BOUNDARIES",
      "mode": "replace",
      "uri": "config://agents-workflow/snippets/project_role.md"
    }
  ]
}
```

### 3.4 編譯期九大靜態防呆門禁（`yscb aw compile` & `yscb dev check`）

1. **巨集名稱、堆疊配對與下游子句委派守門**：內核攔截未知巨集名（附 `difflib` 提示）、未帶 `()` 括號、`call` 與 `span.<clause>` 命名空間碰撞，以及無頭中間子句或未閉合／交錯之 `.begin / .end`；中間子句（如 `if.elif` / `if.else`）之名稱、順序與參數結構則全權交由該巨集 `@task` 驗證並回報精準子句行號。
2. **字面量參數靜態型別守門**：於觸發任何 `@task` IPC 前，完整驗畢位置／具名參數數量、必填項與 `str | int | bool | scalar` 型別契約。
3. **強制 `<module>:<dotted.key>` 組態前綴與真實 Schema 守門**：`if` 巨集中凡使用 `config` 參數，缺少 `<module>:` 前綴立即報錯（零省略特例）；當 `<module>` 已安裝時，強制對照其 `config.schema.json` 攔截未知點號鍵、非法 `Literal` 列舉值與 `secret_field` 機密欄位引用。
4. **五步前後綴與碰撞守門**：攔截非法 kebab-case 前後綴，並對所有非空物化技能正規化後之 `eff_name` 執行全域唯一性碰撞檢查。
5. **技能四要素、Frontmatter 純 YAML 與孤兒 `reference` 守門**：驗證所有 `SkillSpec` 具備有效 `source` 且 `SKILL.md` 頂部為合法純 YAML（`name == skill_id` 且具非空 `description`），強制 `references` 鍵名為不含 `/` 之單層檔名，並對未被 `SKILL.md` 路由引用之孤兒 `references/*.md` 發出 `WARN`。
6. **插槽錨點存在性與多 `replace` 衝突守門**：驗證 `InsertSpec` 嚴格滿足 `uri / const` 二擇一、目標 `token` 已註冊，且同一 `token` 未出現兩筆以上 `mode="replace"` 無聲互蓋。
7. **邏輯資產與死連結守門**：所有未落入 `if` 短路死分支之 `@{path}(...)` 與 `@{skill}(...)` 引用，必須指向當前已安裝且非空物化之真實資產。
8. **共用檔 `link_destination` 安全與表格防破表守門**：自動為 `table_row` 內的多宿主行內並聯值加上 `\|` 轉義、對共用檔 `if(target=...)` 執行寬鬆聯集，並確保 `link_destination` 內產出合法單一路徑。
9. **宿主詞條佔位符完整性守門**：由 `Core 2.0` `validate_locale_bundle` 自動驗證所有 `locales/nouns-*.json` 對 `definition.json`（含 `agent_syntax.skill_trigger` 之 `{name}`）零缺漏。