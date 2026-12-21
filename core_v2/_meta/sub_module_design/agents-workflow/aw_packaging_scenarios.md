# `agents-workflow` (`aw 2.0`) — 文件打包、巨集編譯與多宿主投影下游情境模擬規格書 (`P01`～`P08`)

> **配套基礎架構規格**：`aw_packaging_mechanism.md`（v2.4 定案版：單一 `@{fn}(...)` 與 `*.begin / *.<clause> / *.end` 原語 + 零特例 `MacroSpec` 自貢獻 + 強制 `<module>:<dotted.key>` 組態條件與空檔自動移除 + 四要素跨模組掛載 + `Core 2.0` `ScopedVfs` 方案 1 原生 `standard://` 與 `template://` 唯讀單例）
> **實證基準**：100% 對齊 `YS-Codebase` v1 全倉跨模組資產組裝模式，以及 2026 主流開源 Agent Skills 生態典範（`agentskills.io` 四要素規範、`obra/superpowers`、`mattpocock/skills`、`anthropics/skills` 黑箱腳本與多宿主專屬 Frontmatter）
> **呈現慣例**：每個情境依序展示 **① Layer 1 原始碼與組態／註冊輸入**、**② 調用 CLI 指令與終端回饋**、**③ 物化後之真實磁碟拓撲與編譯展開產物對比**

## 0. 八大下游實戰模擬情境涵蓋機制總覽矩陣

| 情境編號與主題 | 對標來源（v1 資產拆解 + 2026 熱門技能生態） | 重點檢驗之 `aw 2.0` 核心機制 |
| :--- | :--- | :--- |
| **`P01`：同 VS Code 左開 Gemini + 右開 Claude 雙開協作與軟剝離** | 開發者社群最主流雙開組合（左端架構調研、右端實作除錯）+ 本機 `config.local.json` | `target add claude` 本機啟用免污 Git、`AGENTS.md`（`view_file`）與 `CLAUDE.md`（`Read`）方言分流、`config://` 插槽雙檔零漂移同步、共用 `standard://` 根相對路徑單例、`target remove` 軟剝離保留手寫文字 |
| **`P02`：共用 `AGENTS.md` 多宿主並聯（`/`、`@`、`$`）、表格防破表與寬鬆聯集** | v1 `AGENTS_SKILL_ROUTING` 多模組表格插槽 + Antigravity / OpenCode / Codex CLI 混用 | 共用入口檔行內巨集去重並聯（`/auto \| @auto \| $auto`）、`table_row` 區段自動轉義 `\|` 防 GFM 破表、`if(target=...)` 共用檔寬鬆聯集、`link_destination` 維持首位合法路徑 |
| **`P03`：四要素技能跨模組掛載、雙軌路徑與 VFS `template://` 唯讀直通** | `workflow-sop` 基座解耦 `agents-workflow-coding` + `anthropics/skills` 確定性腳本不進 Context 模式 | `SkillSpec.{references,scripts,assets}` 跨模組 `MERGE` 與專案單檔覆寫、同技能 `./references/...` 相對路徑＋孤兒檢查 vs. 外部 `base="project://"`、`scripts/*` 原樣拷貝保住 `@dataclass`、跨模組 `ctx.vfs.read_text("template://...")` 唯讀直通 |
| **`P04`：熱門社群技能移植 — 宿主專屬 Frontmatter 與選配技能短路** | `obra/superpowers` / `mattpocock/skills` 多宿主移植：Claude `context: fork`、OpenCode `disable-model-invocation` | 單一 `SKILL.md` 頂部寫合法純 YAML `name:`，以獨佔整行 `@{if.begin}(target=...)` 於各宿主目錄產出專屬 Frontmatter 且零空行殘留；`@{if.begin}(has_skill=...)` 由外而內短路未安裝選配技能 |
| **`P05`：同團隊高低配額／轉換期 `agents-workflow-coding:subagents` 與空檔自動移除** | 研發 SOP 子代理啟用控制與基座通用 `/blind-subagent` 正交分層 + 轉換期本機覆寫 | `agents-workflow-coding:subagents` 專管研發 SOP 子代理啟用（基座 `/blind-subagent` 常駐不卸除）、`yscb config set ... --local` 免污 Git、條件包覆之子代理委派專冊／選配技能編譯為空時自動移除 |
| **`P06`：跨 7 模組靜態匯聚手冊與 `MacroSpec` 取代舊版 `computed` 插槽** | v1 `how-to-yscb` 七模組匯聚 + `knowledge-db` 動態空間表（淘汰 `code.func://` 假插槽） | Stage 1 純靜態 `inserts`（`EXTEND` 按模組拓撲序串接）與 Stage 2 自訂無參巨集 `@{kdb.spaces_table}()`（綁定批次 `@task`）正交分工閉包 |
| **`P07`：下游專案命名空間隔離（`skill_prefix` / `postfix` 五步正規化與改名清理）** | 下游專案避免撞名開發者個人全域技能庫（如全域 `/research`、`/todo`、`/grill-me`） | 五步正規化（補 `-`、`yscb-cli-guide` 防疊字冪等、`apply_affix: false` 豁免）、純 YAML `name: research` 自動改寫為 `name: yscb-research`、二對一碰撞守門、`release_manifest.json` 舊目錄自動清除 |
| **`P08`：單次載入片段內聯與元手冊語法教學保護（`include` + `ignore` + 巢狀 `literal`）** | v1 `BlindSubagentStandards`、`YscbSkillDesignToolStandards` + 單檔零跳轉護欄技能 | `@{include}` 一行取代舊版專用插槽達成單檔完整載入、獨佔整行 `@{ignore}` 無痕吞行抹除備註、單層與雙層巢狀 `@{literal}` 精準輸出未展開巨集教學原碼 |

## 1. 情境 `P01`：同 VS Code 左開 Gemini（設計調研）+ 右開 Claude（實作除錯）雙開協作與軟剝離

**模擬背景**：團隊版控預設使用 `antigravity`。開發者 Alice 在本機同一 VS Code 工作區左側開 Gemini / Antigravity 負責架構設計與調研、右側開 Claude Code 負責寫碼除錯，並在 `CLAUDE.md` 託管區塊外手寫了一段個人終端機輸出偏好；事後測試移除 `claude` Target 時驗證手寫區不會被誤刪。

### ① Layer 1 原始碼與組態輸入

1. **團隊共享 `config/agents-workflow/config.project.json`（Git 追蹤）與專案角色插槽 `config/agents-workflow/snippets/project_role.md`**：
   ```json
   {
     "release_targets": ["antigravity"],
     "language": "zh"
   }
   ```
   ```markdown
   ### 專案邊界與唯讀單例區規範
   - `ys_codebase/storage.local/agents-workflow/published/` 為受管唯讀工作流規範與模板庫（按技能指引唯讀查閱，禁止手動修改）；其餘運行目錄視為黑盒。
   - 修改公開契約前必讀 `@{path}("standard://CodeQualityStandards.md")`，讀檔優先使用 `@{locale}("agent_tool.view_file")`，跑測呼叫 `@{locale}("agent_tool.run_command")`。
   ```

### ② 調用 CLI 指令與終端回饋

```bash
# Alice 於本機啟用 claude 雙開（預設寫入免追蹤之 config.local/agents-workflow/config.local.json）
yscb aw target add claude
# stdout ->
# [Local Config] release_targets = ["antigravity", "claude"] (overrides project: ["antigravity"])
# [Release] Tier 1: updated AGENTS.md, created CLAUDE.md (mode=inject, marker=YSCB_AGENTS)
# [Release] Tier 2: materialized 18 skills -> .agents/skills/, 18 skills -> .claude/skills/ (synced per-skill-dir gitignore)
# [Release] Tier 3: singleton up-to-date at standard:// & template:// (locked 0o444)
```

### ③ 物化後之真實磁碟拓撲與編譯展開對比

1. **三層物化磁碟樹（宿主 `yscb_root` 為 `ys_codebase/`）**：
   ```text
   project_root/
   ├── AGENTS.md                                      # Gemini / Antigravity 入口（含託管區塊）
   ├── CLAUDE.md                                      # Claude Code 優先讀取入口（含託管區塊 + 區塊外 Alice 手寫偏好）
   ├── .agents/skills/auto/SKILL.md                   # Gemini 技能樹（工具名編譯為 view_file / execute_bash）
   ├── .claude/skills/auto/SKILL.md                   # Claude 技能樹（工具名編譯為 Read / Bash）
   └── ys_codebase/
       ├── config.local/agents-workflow/config.local.json   # {"release_targets": ["antigravity", "claude"]}（免 Git 追蹤）
       └── storage.local/agents-workflow/
           ├── release_manifest.json                         # 單一 SHA-256 物化帳本
           └── published/                                    # 【原生 standard:// 與 template:// 唯讀單例 0o444】
               ├── standards/CodeQualityStandards.md
               └── templates/P01_requirements_spec.tmpl.md
   ```
2. **`AGENTS.md` vs. `CLAUDE.md` 同步注入且方言自動分流（外部規範採 `project://` 根相對路徑直通）**：
   - `AGENTS.md` 託管區塊展開結果：
     ```markdown
     <!-- === YSCB_AGENTS BEGIN === -->
     ### 專案邊界與唯讀單例區規範
     - `ys_codebase/storage.local/agents-workflow/published/` 為受管唯讀工作流規範與模板庫（按技能指引唯讀查閱，禁止手動修改）；其餘運行目錄視為黑盒。
     - 修改公開契約前必讀 `ys_codebase/storage.local/agents-workflow/published/standards/CodeQualityStandards.md`，讀檔優先使用 `view_file`，跑測呼叫 `execute_bash`。
     <!-- === YSCB_AGENTS END === -->
     ```
   - `CLAUDE.md`（Alice 在託管區塊下方手寫了個人偏好）：
     ```markdown
     <!-- === YSCB_AGENTS BEGIN === -->
     ### 專案邊界與唯讀單例區規範
     - `ys_codebase/storage.local/agents-workflow/published/` 為受管唯讀工作流規範與模板庫（按技能指引唯讀查閱，禁止手動修改）；其餘運行目錄視為黑盒。
     - 修改公開契約前必讀 `ys_codebase/storage.local/agents-workflow/published/standards/CodeQualityStandards.md`，讀檔優先使用 `Read`，跑測呼叫 `Bash`。
     <!-- === YSCB_AGENTS END === -->

     ## Alice Local Claude Notes
     - 跑 pytest 時一律加上 `-q --tb=short`。
     ```
3. **執行 `yscb aw target remove claude` 後之軟剝離（Soft-Unmerge）結果**：
   - `.claude/skills/` 受管目錄全數清除；因 `CLAUDE.md` 託管區塊外仍有 `## Alice Local Claude Notes`，系統僅拔除 `<!-- === YSCB_AGENTS BEGIN/END === -->` 區塊，完整保留 Alice 的手寫段落。

## 2. 情境 `P02`：共用 `AGENTS.md` 多宿主並聯（`/`、`@`、`$`）、表格防破表與寬鬆聯集

**模擬背景**：開發者同時啟用 `antigravity`（觸發符 `/name`）、`opencode`（觸發符 `@name`）與 `codex`（觸發符 `$name`），三者入口檔皆指向同一個 `project://AGENTS.md`。檢驗行內並聯、GFM 表格列 `\|` 自動轉義與共用檔 `if(target=...)` 寬鬆聯集行為。

### ① Layer 1 原始碼與插槽輸入

```markdown
日常規格推進請輸入 `@{skill}("auto")`，並以 `@{locale}("agent_tool.view_file")` 查閱源碼。

@{if.begin}(target="opencode")
- **OpenCode 模式提醒**：可按 `Tab` 在唯讀規劃（Plan）與實作（Build）代理間切換。
@{if.end}()

| 任務情境 | 推薦觸發技能 |
| :--- | :--- |
@{slot}("AGENTS_SKILL_ROUTING")
```

- 其中 `knowledge-db` 於 `inserts` 注入 `{"token": "AGENTS_SKILL_ROUTING", "mode": "below", "const": "| **代碼檢索與呼叫圖譜影響面評估** | \`@{skill}(\"knowledge-db-search\")\` |"}`。

### ② 調用 CLI 指令與物化後之 `AGENTS.md` 展開結果

```bash
yscb aw target set antigravity opencode codex
```

```markdown
日常規格推進請輸入 `/auto | @auto | $auto`，並以 `view_file | read` 查閱源碼。

- **OpenCode 模式提醒**：可按 `Tab` 在唯讀規劃（Plan）與實作（Build）代理間切換。

| 任務情境 | 推薦觸發技能 |
| :--- | :--- |
| **代碼檢索與呼叫圖譜影響面評估** | `/knowledge-db-search \| @knowledge-db-search \| $knowledge-db-search` |
```

- **關鍵防呆驗證**：① 行內 `locale` 自動保序去重為 `view_file | read`；② `if(target="opencode")` 因 `"opencode" in ("antigravity", "opencode", "codex")` 依**寬鬆聯集**完整保留段落，絕不誤拼前導 ` | `；③ GFM `table_row` 區段自動輸出 ` \| ` 確保兩欄表格結構毫髮無傷；④ `antigravity` 與 `codex` 共用 `project://.agents/skills/` 時，依統一 `(output_uri -> active_targets)` 分組規則套用相同並聯策略，零相互覆蓋碰撞。

## 3. 情境 `P03`：四要素技能跨模組掛載、雙軌路徑與 VFS `template://` 唯讀直通

**模擬背景**：`aw` 基座僅定義零領域偏見之 `workflow-sop` 技能（含通用 `references/discuss.md`）；安裝 `agents-workflow-coding` 後，無侵入向 `workflow-sop` 掛載 `references/code_p06_test.md`（走巨集編譯）、`scripts/verify_req_traceability.py`（含 Python `@dataclass` 裝飾器，走原樣拷貝）與 `assets/trace_report.schema.json`，同時於 `WORKFLOW_PLAN_TYPES` 插槽注入 `./references/code_p06_test.md` 單層相對路由指針，並在 Python 門禁 `@task` 直接以 `ctx.vfs.read_text("template://...")` 唯讀讀取編譯後模板。

### ① Layer 1 跨模組註冊與附屬檔案輸入

1. **`agents-workflow-coding/contributes/agents-workflow.json`**：
   ```json
   {
     "skills": {
       "workflow-sop": {
         "references": {
           "code_p06_test.md": "module://agents-workflow-coding/assets/refs/code_p06_test.md"
         },
         "scripts": {
           "verify_req_traceability.py": "module://agents-workflow-coding/assets/scripts/verify_req_traceability.py"
         },
         "assets": {
           "trace_report.schema.json": "module://agents-workflow-coding/assets/schemas/trace_report.schema.json"
         }
       }
     },
     "inserts": [
       {
         "token": "WORKFLOW_PLAN_TYPES",
         "mode": "below",
         "uri": "module://agents-workflow-coding/assets/snippets/coding_plan_types.md"
       }
     ]
   }
   ```
2. **雙軌路徑寫法對照（`coding_plan_types.md` 同技能單層相對路徑 vs. `code_p06_test.md` 外部根相對路徑）**：
   ```markdown
   | **`code.full`** | 複合研發流 | 涉及公開 API 新增／修改、跨模新依賴或多類別結構設計（測試守門詳見 [P06 測試與驗收契約](./references/code_p06_test.md)） | `agents-workflow-coding` |
   ```
   ```markdown
   # Phase 06 測試與驗收契約
   1. 讀取權威模板 `@{path}("template://P06_test_plan.tmpl.md")` 並遵循 `@{skill}("testing-sop")`。
   2. 直接執行隨包腳本 `python @{path}("skill://workflow-sop/scripts/verify_req_traceability.py")`（勿將腳本源碼讀入 Context）。
   ```

### ② 物化後之四要素目錄與跨模組 VFS 唯讀直通驗證

```text
.claude/skills/workflow-sop/
├── SKILL.md                              # 含 [P06 測試與驗收契約](./references/code_p06_test.md) 路由（0 孤兒警告）
├── references/
│   ├── discuss.md                        # 來自 aw 基座本身，經雙階段巨集編譯
│   └── code_p06_test.md                  # 來自 agents-workflow-coding 掛載（下游 config:// 可同名單檔覆寫）
├── scripts/
│   └── verify_req_traceability.py        # 原始位元組 1:1 拷貝（@dataclass 零誤觸，保留 0o555 執行權限）
└── assets/
    └── trace_report.schema.json          # 原始位元組 1:1 拷貝（0o444）
```

- **Agent 與 Python `@task` 雙端直通**：
  - `code_p06_test.md` 內的外部模板路徑展開為 `` `ys_codebase/storage.local/agents-workflow/published/templates/P06_test_plan.tmpl.md` ``，Agent 丟給 `Read` 工具零 `../` 層級心算錯誤。
  - `agents-workflow-coding` 的 Python 門禁 `@task` 直接呼叫 `ctx.vfs.read_text("template://P06_test_plan.tmpl.md")` 即可透過 `Core 2.0` `ScopedVfs` 方案 1 唯讀取得已編譯模板（若嘗試 `write_text` 則遭 `ScopedVfs` `ACCESS_DENIED` 與 `0o444` 雙重攔截）。

## 4. 情境 `P04`：熱門社群技能移植 — 宿主專屬 YAML Frontmatter 與選配技能短路

**模擬背景**：移植類似 `obra/superpowers` / `mattpocock/skills` 的重型深度詰問技能 `deep-grill`，要求：① Layer 1 `SKILL.md` 維持 100% 合法純 YAML；② 在 Claude Code 注入 `context: fork` 與 `allowed-tools`；③ 在 OpenCode 注入 `disable-model-invocation: true`；④ 在 Antigravity 保持純淨 Frontmatter 且無空行殘留；⑤ 未安裝 `gdrive-support` 時自動短路跳過雲端比對步驟。

### ① Layer 1 `deep-grill/SKILL.md` 原始碼

```markdown
---
name: deep-grill
description: 對架構提案進行高強度反方詰問與邊界壓力測試。僅於開發者顯式呼叫時啟動。
@{if.begin}(target="claude")
context: fork
allowed-tools: Read, Grep, Glob
@{if.end}()
@{if.begin}(target="opencode")
disable-model-invocation: true
@{if.end}()
---
# 架構提案深度詰問 (`@{skill}("deep-grill")`)

1. 使用 `@{locale}("agent_tool.view_file")` 讀取提案文件並逐條挑戰隱含假設。
@{if.begin}(has_skill="gdrive-local-ops")
2. 若需核對雲端歷史分支差異，請搭配 `@{skill}("gdrive-local-ops")` 檢閱遠端快照。
@{if.end}()
3. 產出高風險盲點清單並停步等待架構師回應。
```

### ② 三大宿主目錄各自物化之 `SKILL.md` 真實對比（未安裝 `gdrive-support` 時）

1. **`.agents/skills/deep-grill/SKILL.md`（Antigravity 版 — 純淨 Frontmatter，步驟 2 短路無痕剝除）**：
   ```markdown
   ---
   name: deep-grill
   description: 對架構提案進行高強度反方詰問與邊界壓力測試。僅於開發者顯式呼叫時啟動。
   ---
   # 架構提案深度詰問 (`/deep-grill`)

   1. 使用 `view_file` 讀取提案文件並逐條挑戰隱含假設。
   3. 產出高風險盲點清單並停步等待架構師回應。
   ```
2. **`.claude/skills/deep-grill/SKILL.md`（Claude Code 版 — 注入 `context: fork` 與 `allowed-tools`）**：
   ```markdown
   ---
   name: deep-grill
   description: 對架構提案進行高強度反方詰問與邊界壓力測試。僅於開發者顯式呼叫時啟動。
   context: fork
   allowed-tools: Read, Grep, Glob
   ---
   # 架構提案深度詰問 (`/deep-grill`)

   1. 使用 `Read` 讀取提案文件並逐條挑戰隱含假設。
   3. 產出高風險盲點清單並停步等待架構師回應。
   ```
3. **`.opencode/skills/deep-grill/SKILL.md`（OpenCode 版 — 注入 `disable-model-invocation: true` 與 `@deep-grill`）**：
   ```markdown
   ---
   name: deep-grill
   description: 對架構提案進行高強度反方詰問與邊界壓力測試。僅於開發者顯式呼叫時啟動。
   disable-model-invocation: true
   ---
   # 架構提案深度詰問 (`@deep-grill`)

   1. 使用 `read` 讀取提案文件並逐條挑戰隱含假設。
   3. 產出高風險盲點清單並停步等待架構師回應。
   ```

## 5. 情境 `P05`：同團隊高低配額／轉換期 `agents-workflow-coding:subagents` 正交分層與空檔自動移除

**模擬背景**：基座 `agents-workflow` 無條件常駐提供通用手動工具技能 `/blind-subagent`；研發團隊處於導入轉換期，`agents-workflow-coding` 模組之團隊組態 `config/agents-workflow-coding/config.project.json` 設定 `"subagents": "manual"` 控制研發 SOP 內的子代理派發行為。同一個 Git Repo 內有三位不同配額成員：
- **預設成員（Pro 中等額度）**：沿用團隊 `manual`（日常研發 SOP 預設主視窗自檢，提示高風險點可手動呼叫 `/blind-subagent`）。
- **成員 Max（高額度架構師）**：本機覆寫 `agents-workflow-coding:subagents = auto`（SOP 自動要求跨模組盲審與實作委派）。
- **成員 Lite（額度見底實習生）**：本機覆寫 `agents-workflow-coding:subagents = off`（研發 SOP 100% 編譯為單視窗自檢，且專供子代理平行調度的附屬專冊 `code-optimizer/references/exploration-and-delegation.md` 因全文編譯為空自動移除落盤，同時基座通用 `/blind-subagent` 仍保持常駐不誤刪！）。

### ① Layer 1 條件參考檔與 `AUTO_DOMAIN_RULES` 注入片段寫法（強制完整 `<module>:<key>` 前綴）

1. **`code-optimizer/references/exploration-and-delegation.md`（全文以 `if` 包覆，`subagents == "off"` 時編譯結果為空字串自動剔除）**：
   ```markdown
   @{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)
   # 多模組盲眼子代理平行探索與委派專冊

   請嚴格遵循 `@{path}("standard://BlindSubagentStandards.md")` 按模組分批（每輪上限 3~4 個）派發唯讀探索子代理。
   @{if.end}()
   ```
2. **注入 `auto/SKILL.md` `AUTO_DOMAIN_RULES` 插槽之 `Pre-UX` 審查步驟**：
   ```markdown
   @{if.begin}(config="agents-workflow-coding:subagents", value="auto")
   - **Pre-UX 審查**：全新功能或跨模組正交變更時，遵循 `@{path}("standard://BlindSubagentStandards.md")` 派發唯讀 Reviewer Subagent 執行冷眼盲審。
   @{if.elif}(config="agents-workflow-coding:subagents", value="manual")
   - **Pre-UX 審查**：於當前主視窗依 `@{path}("standard://CodeQualityStandards.md")` 執行單機靜態自檢；高危邏輯存疑時可由開發者顯式輸入 `@{skill}("blind-subagent")` 啟動反方查驗。
   @{if.else}()
   - **Pre-UX 審查**：於當前主視窗依 `@{path}("standard://CodeQualityStandards.md")` 逐項執行單機靜態契約自檢（SOP 停用自動子代理委派）。
   @{if.end}()
   ```

### ② 成員 Lite 本機切換 CLI 與三位成員物化結果對比（零 Git 髒 Diff）

```bash
yscb config set agents-workflow-coding subagents off --local
# stdout ->
# Updated agents-workflow-coding.subagents.
# [Auto-Release] Pruned empty-compiled file: .claude/skills/code-optimizer/references/exploration-and-delegation.md
# [Auto-Release] Recompiled .claude/skills/{auto,code-optimizer,test-optimizer,workflow-sop}/ (per-skill-dir gitignore unchanged; git status: clean)
```

| 檢驗項目 | 成員 Max（本機 `auto`） | 預設成員（團隊 `manual`） | 成員 Lite（本機 `off`） |
| :--- | :--- | :--- | :--- |
| **基座 `.claude/skills/blind-subagent/`** | 常駐物化（通用工具） | 常駐物化（通用工具） | **常駐物化**（手動召喚工具不受 Coding SOP 開關影響） |
| **`code-optimizer/references/exploration-and-delegation.md`** | 正常物化 | 正常物化 | **編譯結果為空自動移除檔案**（且 `code-optimizer/SKILL.md` 內對應引用同步短路無死連） |
| **`auto/SKILL.md` Pre-UX 步驟** | 編譯為**自動派發唯讀 Reviewer Subagent** | 編譯為**主視窗單機靜態自檢** + 保留手動 `/blind-subagent` 提示 | 命中 `@{if.else}()` 分支，編譯為**純主視窗單機靜態自檢** |
| **共享 Git `plans/` 帳本相容性** | `changelog.md` 100% 相同 | `changelog.md` 100% 相同 | `changelog.md` 100% 相同（三人可隨時互相 `git pull` 接手同一計畫） |

## 6. 情境 `P06`：跨 7 模組靜態匯聚手冊與 `MacroSpec` 取代舊版 `computed` 插槽

**模擬背景**：① `how-to-yscb/SKILL.md` 透過純靜態 `@{slot}("HOW_TO_YSCB_MODULES")` 按模組依賴拓撲序匯聚所有已安裝模組的功能速查卡；② `knowledge-db` 將 v1 唯一殘留的 `KNOWLEDGE_DB_SPACE`（舊 `code.func://` 假插槽）收斂為標準 Stage 2 無參巨集 `@{kdb.spaces_table}()`，於 `registered-spaces.md` 原地輸出工作區已註冊之知識庫空間表。

### ① Layer 1 `registered-spaces.md` 與 `how-to-yscb/SKILL.md` 原碼

```markdown
# 已註冊之知識庫空間清單與過濾指南

日常查詢無須指定 `--space`；需精確鎖定領域時請對照下表已生效空間：

@{kdb.spaces_table}()
```

```markdown
---
name: how-to-yscb
description: 盤點當前工作區已安裝之 YSCB 模組功能與隨包手冊。
---
# 已安裝模組功能速查總覽 (`@{skill}("how-to-yscb")`)

@{slot}("HOW_TO_YSCB_MODULES")
```

### ② 編譯展開結果

- `how-to-yscb/SKILL.md` 於 Stage 1 按 `core -> dev -> ast -> knowledge-db -> ...` 拓撲序靜態拼合各模組 `usage_guide.md`，再於 Stage 2 將各卡內的 `@{path}("yscb.host://yscb.py")` 與 `@{skill}(...)` 一次解算到位。
- `knowledge-db-search/references/registered-spaces.md` 於 Stage 2 批次調用 `knowledge-db.macro_spaces_table` `@task`，直接填入最新空間權重 Markdown 表格，徹底告別 v1 假插槽與 `code.func://` 反射字串。

## 7. 情境 `P07`：下游專案命名空間隔離（`skill_prefix` / `postfix` 五步正規化、Frontmatter 自動同步與孤兒清理）

**模擬背景**：下游專案為避免與開發者個人全域技能（`~/.claude/skills/research`、`/todo`）撞名，在 `config/agents-workflow/config.project.json` 設定 `"skill_prefix": "yscb"`，後續再測試追加 `"skill_postfix": "v2"`。

### ① 五步正規化、Frontmatter 自動改寫與碰撞守門實測矩陣

| 原始技能註冊 ID（與 Layer 1 純 YAML `name:`） | `apply_affix` | 設定 `prefix="yscb"` 後之目錄名與輸出 YAML `name:` | 再追加 `postfix="-v2"` 後之目錄名與輸出 YAML `name:` | 正規化與防呆驗證點 |
| :--- | :---: | :--- | :--- | :--- |
| `research` | `True` | `yscb-research` | `yscb-research-v2` | 自動補單一連字號 `-`，Layer 1 `name: research` 自動改寫對齊目錄名 |
| `yscb-cli-guide` | `True` | **`yscb-cli-guide`**（零疊字） | `yscb-cli-guide-v2` | **防疊字冪等拼接**：已具 `yscb-` 前綴不變成 `yscb-yscb-cli-guide` |
| `how-to-yscb` | `False` | **`how-to-yscb`** | **`how-to-yscb`** | `apply_affix: false` 豁免前後綴 |
| 專案誤增 `yscb-research` | `True` | **編譯期 `EXIT 1` 碰撞攔截** | **編譯期 `EXIT 1` 碰撞攔截** | `Post-Affix Collision Gate` 抓出 `research` 與 `yscb-research` 二對一撞名並印出雙方 `ProvenanceGraph` |

### ② 調用 CLI 切換前後綴與孤兒目錄自動清除

```bash
yscb config set agents-workflow skill_prefix yscb
# -> 物化 .claude/skills/yscb-research/SKILL.md (Frontmatter 自動輸出 name: yscb-research)，清除舊 .claude/skills/research/

yscb config set agents-workflow skill_postfix v2
# -> 物化 .claude/skills/yscb-research-v2/SKILL.md，release_manifest.json 差集自動清除舊 .claude/skills/yscb-research/
```

## 8. 情境 `P08`：單次載入片段內聯與元手冊語法教學保護（`include` + `ignore` + 巢狀 `literal`）

**模擬背景**：① `BlindSubagentStandards.md` 第一行直接以 `@{include}` 靜態內聯 `SubagentStandards.md`（一行淘汰 v1 特地註冊的 `SUBAGENT_BASE_STANDARDS` 專用插槽，達成單檔零跳轉完整載入）；② `YscbSkillDesignToolStandards.md` 以獨佔整行 `@{ignore}` 抹除維護者備註，並以單層與雙層巢狀 `@{literal}` 原樣展示未展開的巨集教學範例。

### ① Layer 1 `YscbSkillDesignToolStandards.md` 原始碼

````markdown
# YSCB 技能編譯語法規範

@{ignore.begin}()
TODO(maintainer): 下版補充 AST 表格轉義內部基準數據，勿發布給 Agent 消耗 Token。
@{ignore.end}()

@{include}("module://agents-workflow/assets/standards/partials/git_guardrails_core.md")

## 語法撰寫教學

1. 引用技能觸發符時，請寫 @{literal.begin}()`@{skill}("auto")`@{literal.end}()，切勿硬寫 `/auto`。
2. 若您正在撰寫教學文件、需要原樣展示保護殼本身，請使用雙層巢狀包裹：

@{literal.begin}()
```markdown
請用 @{literal.begin}()@{skill}("auto")@{literal.end}() 保護教學範例不被展開。
```
@{literal.end}()
````

### ② 編譯展開後落盤於 `standard://YscbSkillDesignToolStandards.md` 之真實結果

````markdown
# YSCB 技能編譯語法規範

### Git 安全護欄核心條款
- 嚴禁對 `main` 執行 `git push --force`，違者直接阻斷。

## 語法撰寫教學

1. 引用技能觸發符時，請寫 `@{skill}("auto")`，切勿硬寫 `/auto`。
2. 若您正在撰寫教學文件、需要原樣展示保護殼本身，請使用雙層巢狀包裹：

```markdown
請用 @{literal.begin}()@{skill}("auto")@{literal.end}() 保護教學範例不被展開。
```
````

- **關鍵細節驗證**：① 獨佔整行之 `@{ignore.begin}() ... @{ignore.end}()` 抹除後連同換行無痕吞噬，標題下方零多餘空行；② `@{include}` 於 Stage 1 無縫內聯子片段；③ 雙層巢狀 `@{literal}` 憑深度計數精確剝除最外層開關，內層 `@{literal.begin}()@{skill}("auto")@{literal.end}()` 一個字元不差地原樣保留。