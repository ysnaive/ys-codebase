---
doc_type: "topic"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/agents_workflow/compiler.py"
  - "yscb/source/agents-workflow/agents_workflow/macro_parser.py"
  - "yscb/source/agents-workflow/agents_workflow/builtins_macros.py"
  - "yscb/source/agents-workflow/agents_workflow/releaser.py"
  - "yscb/source/agents-workflow/agents_workflow/packaging_cli.py"
  - "yscb/source/agents-workflow/agents_workflow/frontmatter.py"
  - "yscb/source/agents-workflow/agents_workflow/affix.py"
  - "yscb/source/agents-workflow/agents_workflow/ast_adapter.py"
  - "yscb/source/agents-workflow/agents_workflow/_byte_patch.py"
  - "yscb/source/agents-workflow/agents_workflow/_vfs_cache.py"
  - "yscb/source/agents-workflow/agents_workflow/dev_validator.py"
  - "yscb/source/agents-workflow/contributes/agents-workflow.json"
related_docs:
  - "./README.md"
  - "./plan_engine.md"
  - "./coding_pack.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-25"
---

# 雙階段無狀態巨集編譯器與多宿主三層發布 (`compiler`)

`agents-workflow` 採用「Layer 1 原始資產編著 $\to$ 雙階段無狀態巨集編譯 $\to$ Layer 2 三層唯讀物化投影」管線，使同一份跨模組技能、工程規範與模板可零漂移同步投影至多種 AI IDE／CLI 宿主環境。

## 1. 雙層分離模型與雙階段編譯管線

- **Layer 1（編著與組態層，可寫 SSOT）**：各模組於 `module://<id>/assets/` 宣告資產並在 `contributes/agents-workflow.json` 註冊，專案層透過 `config://agents-workflow/` 注入客製插槽或覆寫單檔，並以 `Core 2.0` 2x2 組態矩陣（`config.project.json` + `config.local.json`）控制活躍宿主與條件編譯開關。
- **Layer 2（編譯物化層，唯讀產物）**：經 `compile_workspace_bundle` 純記憶體編譯並由 `materialize_workspace_bundle` 差量落盤至三層目標，嚴禁手動編輯。

```mermaid
flowchart TD
    L1["Layer 1 資產匯聚\n(skills / standards / templates / tokens / inserts / macros / targets)"]
    Affix["五步前後綴正規化與碰撞守門 (affix.py)"]
    S1["Stage 1 靜態結構組裝 (上限 8 輪)\nignore / slot / include"]
    AST["AST 2.0 內建 language=markdown\n分批 query_regions (<=128) + HTML 註解辨識"]
    Live["Stage 2 SKILL.md Liveness 不動點 (上限 4 輪)\n條件編譯 + 空檔自動裁剪 + 兩階段 Frontmatter 校驗與 name: 同步"]
    Rest["Stage 2 伴隨檔與 Tier 3 / Tier 1 展開\nreferences/*.md (含孤兒檢查) + scripts/assets 原樣拷貝 + standard:// + template:// + entries"]
    T1["Tier 1 宿主入口憲法\n(AGENTS.md / CLAUDE.md 託管區塊)"]
    T2["Tier 2 宿主技能樹\n(.agents/skills / .claude/skills / .opencode/skills)"]
    T3["Tier 3 工作區單例庫\n(standard:// 與 template://)"]

    L1 --> Affix --> S1 --> AST --> Live --> Rest
    Rest --> T1
    Rest --> T2
    Rest --> T3
```

### 語法原語與掃描規則（`macro_parser.py`）

- **單一原語**：單點呼叫為 `@{name}(args...)`，區間呼叫為 `@{name.begin}(args...) ... [@{name.<clause>}(args...)] ... @{name.end}()`。僅接受純型別字面量（`str`、`int`、`bool`），支援位置參數與具名參數，執行前依 `MacroSpec.params` 完成靜態型別檢查。
- **所見即所得與獨佔行吞噬**：編譯器僅替換巨集本體，絕不暗中吞噬外圍反引號或連結括號；位於 HTML 註解（`<!-- ... -->`）內之巨集不求值。當區間標記或求值為空字串之巨集獨佔整行時，連同行首尾空白與換行符一併剝除。
- **效能快取**：單次編譯或發布透過 `begin_module_vfs_cache_scope`（快取不可變 `module://` 讀取，上限 512 筆）與 `begin_region_cache_scope`（按 `(sha256, kinds)` 快取 AST Markdown 區段，上限 512 筆）避免重複 I/O 與解析。

## 2. 10 顆官方自貢獻巨集（`builtins_macros.py`）

所有內建巨集皆透過 `agents-workflow/contributes/agents-workflow.json` 的 `macros` 擴充點自我註冊，與第三方自訂巨集共用同一套批次 `MacroEvalRequest -> MacroEvalResult` 協定：

| 巨集名稱 | 類型 / 階段 | `parse_inner` | 參數簽章 | 核心職責與編譯行為 |
| :--- | :---: | :---: | :--- | :--- |
| **`ignore`** | `span` / `stage1` | `false` | `()` | 抹除維護者內部備註區段，固定回傳空字串 `""`。 |
| **`slot`** | `call` / `stage1` | - | `(token: str)` | 依 `above -> replace -> below` 匯聚靜態 `inserts`（專案層 `replace` 覆寫全體，模組層多筆 `replace` 報錯）；相鄰 GFM 表格列區塊自動改以單換行 `\n` 拼接。 |
| **`include`** | `call` / `stage1` | - | `(uri: str)` | 內聯 `module://` 或 `config://` Markdown 片段並記錄於 `included_uris` 供發布指紋追蹤。 |
| **`literal`** | `span` / `stage2` | `false` | `()` | 剝除外層開關並原樣保留內部文字，供文件教學安全展示未展開巨集語法。 |
| **`if`** | `span` / `stage2` | `true` | `.begin`/`.elif`: `(target="", module="", has_skill="", config="", value=true, expect=true)`；`.else`: `()` | 條件編譯與死分支短路；`config` 強制完整 `"<module>:<dotted.key>"` 格式並對照 `core.config.inspect` Schema 校驗鍵名、列舉值與嚴格型別相等（未安裝模組安全判 `false`）。 |
| **`path`** | `call` / `stage2` | - | `(uri: str, base="project://")` | 將 `standard://`、`template://`、`skill://` 或任意 VFS URI 解算為相對 POSIX 路徑（`skill://` 支援前後綴解析並驗證子路徑存在）。 |
| **`locale`** | `call` / `stage2` | - | `(key: str, **kwargs)` | 驗證詞條鍵存在後，依宿主 `dialect` 與 `AwConfig.language` 透過 `Core 2.0` `LocaleCatalog` 解算宿主工具名詞。 |
| **`skill`** | `call` / `stage2` | - | `(id: str, raw=false)` | 驗證技能存活並套用生效名稱 `eff_name`；`raw=false` 套用宿主 `agent_syntax.skill_trigger`（`/name`、`@name`、`$name`），`raw=true` 輸出純名稱。 |
| **`task`** | `call` / `stage2` | - | `(id: str, detail="cmd", alias=true)` | 讀取目標模組 `tasks.index.json` 執行靜態連結驗證，依 `AwConfig.cli_prefix`（預設 `auto`，透過 `yscb.host://` 相對 `project://` 自動計算）輸出 4 種粒度：`cmd`、`usage`、`brief`、`full`。 |
| **`aw.workflows_catalog`** | `call` / `stage2` | - | `()` | 動態彙整所有已註冊 `workflows` 與 `standalone=true` `steps` 輸出 Markdown 路由總表。 |

## 3. 16 個基座靜態插槽 (`tokens`)

`agents-workflow` 透過 `tokens` 擴充點定義 16 個領域無關之命名插槽，供下游能力包（如 `agents-workflow-coding`、`knowledge-db`）與專案組態透過 `inserts` 注入靜態內容：

| 插槽分組 | Token 名稱 | 用途定位 |
| :--- | :--- | :--- |
| **全域憲法與環境導航** | `PROJECT_ROLE_AND_BOUNDARIES` | 專案角色定位與第一方／外部空間邊界 |
| | `AGENTS_SKILL_ROUTING` | 入口憲法檔之條件式技能分流表格列（須嚴守 GFM 表格列紀律，見 [DESIGN_NOTES.md](./DESIGN_NOTES.md) `DN-04`） |
| | `AGENTS_STANDARDS` | 專案特化工程規範補充 |
| | `WORKFLOW_CONTEXTINIT` | 專案專屬 `/context-init` 熱啟動步驟 |
| | `AGENTS_CLI_GUIDE` | 已安裝模組專屬 CLI 權限與注意事項補充 |
| | `HOW_TO_YSCB_MODULES` | 已安裝模組功能速查卡 |
| | `HOW_TO_CONFIG_MODULES` | 已安裝模組組態診斷與體檢項 |
| **計畫與協作工作流骨架** | `PLAN_PREFLIGHT_CHECKS` | 立項（`plan new`/`add`）前之領域預檢條文 |
| | `PLAN_SELECTION_HINTS` | 領域工作流選型與參考手冊配對提示 |
| | `WORKFLOW_DISCUSS_GUIDES` | `aw.discuss` 領域討論反詰探針 |
| | `WORKFLOW_REVISION_GUIDES` | `aw.revision` 領域快速迭代紅線與升級熔斷門檻 |
| | `AUTO_DOMAIN_RULES` | `/auto` 領域連續巡航規則與快路徑指引 |
| | `RESEARCH_DOMAIN_GUIDES` | 注入 `aw.research` 之領域取證與反向核實工具指引 |
| **文檔與元技能擴充** | `STANDARDS_DOCS_DOMAIN_GUIDES` | 領域知識庫文檔結構與靜態檢核補充 |
| | `SKILL_CREATOR_STANDARDS` | `/skill-creator` 建置標準擴充 |
| | `SKILL_AUDIT_STANDARDS` | `/skill-audit` 審計標準擴充 |

## 4. 四大內建宿主目標與多宿主並聯規則

`agents-workflow` 內建 4 個標準投影目標（專案層可透過 `targets` 擴充點自訂額外目標），並依 `(output_uri -> active_targets)` 統一分組編譯：

| Target ID | 方言檔 (`dialect`) | 技能目錄 (`skills_dir`) | 入口投影 (`entries`) | 觸發語法 (`agent_syntax.skill_trigger`) |
| :--- | :--- | :--- | :--- | :---: |
| **`antigravity`** | `nouns-antigravity` | `project://.agents/skills` | `project://AGENTS.md` (`inject`) | `/{name}` |
| **`claude`** | `nouns-claude` | `project://.claude/skills` | `project://CLAUDE.md` (`inject`) | `/{name}` |
| **`opencode`** | `nouns-opencode` | `project://.opencode/skills` | `project://AGENTS.md` (`inject`) | `@{name}` |
| **`codex`** | `nouns-codex` | `project://.agents/skills` | `project://AGENTS.md` (`inject`) | `${name}` |

- **共用輸出路徑自動並聯**：當多個活躍宿主共享同一實體輸出路徑（例如 `antigravity` 與 `codex` 共用 `AGENTS.md` 與 `.agents/skills/`，或 Tier 3 單例庫綁定全部活躍宿主）且單點巨集產出異值時，按 `active_targets` 順序去重並聯：一般內文以 ` | ` 串接；AST `table_row` 區段自動轉義為 ` \| ` 防破表；`link_destination` 區段取首位宿主路徑防死鏈；`@{if}` 區間則採寬鬆聯集首分支命中（`target in active_targets`）。
- **技能四要素與五步前後綴正規化**：
  - `SKILL.md` 採兩階段純標準庫 YAML Frontmatter 檢核（Pre-Stage 2 檢查 `---` 定界；Post-Stage 2 嚴格拒收重複鍵、檢查 `name == skill_id` 與非空 `description`，並無損將 `name:` 改寫為生效名 `eff_name`）；空輸出技能自動裁剪並由 `has_skill` 不動點迴圈同步收斂。
  - `references/*.md` 強制單層檔名並經雙階段巨集編譯，若未於所屬 `SKILL.md` 出現引用則輸出孤兒 `WARN`；`scripts/*`（統一設可執行權限）與 `assets/*` 採原始位元組 1:1 拷貝零巨集展開。
  - `affix.resolve_effective_skill_names` 對 `apply_affix=true` 技能執行五步冪等正規化（kebab-case 校驗 $\to$ 單連字號補齊 $\to$ 防疊字拼接 $\to$ 二對一碰撞守門 $\to$ 輸出目錄與 Frontmatter 同步）。

## 5. `aw compile`、`aw release` 與 `dev check` 驗證閉環

- **`python yscb.py aw compile [--target <id>]`**（`SAFE`）：純記憶體執行完整雙階段編譯、巨集型別與 Schema 驗證、前後綴碰撞守門、Post-Stage-2 Frontmatter 檢查與孤兒參考警告，零磁碟副作用；當 `dev` 模組已安裝時，`agents-workflow.validate_module_contributes` 透過 `DonorCompileOverlay` 在記憶體套用待檢模組源碼之 `contributes/agents-workflow.json` 與 `tasks.index.json` 整合進 `yscb dev check`。
- **`python yscb.py aw release [--force] [--dry-run]`**（`SAFE`，持 `agents-workflow:release` 鎖）：
  1. **快速短迴路**：非 `--force` / `--dry-run` 時，`_try_short_circuit_release` 比對 `storage.local://agents-workflow/release_manifest.json` 內的 `source_fingerprint`、來源與產物之 `size`/`mtime_ns`（針對 2 秒內 racily-clean 視窗與 `entry_inject` 補算 SHA-256），完全未異動時直接免編譯返還。
  2. **差量物化與動態空間同步**：對已下架產物執行 `entry_inject` 軟剝離（保留區塊外手寫內容，僅全空時刪檔）或透過 `delete_through_readonly` 清除並裁剪空父目錄；透過 `ctx.spaces.set_dynamic` 同步 `agents-workflow/readonly`（含 `published/**`、`workflow.archived://**`、受管技能子目錄與 `entry_copy`）與 `agents-workflow/gitignore`（僅受管單一技能子目錄與 `entry_copy`）；最後以 `write_text_through_readonly` / `write_bytes_through_readonly` 寫入變更檔並落盤新帳本。
  3. **事件驅動同步**：監聽 `CONFIG_CHANGED_EVENT` 與 `WORKSPACE_RELOADED_EVENT` 清空 `ModuleVfsCache` 並自動差量重發布；監聽 `MODULE_REMOVING_EVENT` 於 `agents-workflow` 自身卸載時執行 Tier 1 軟剝離與 Tier 2/3 清理。
