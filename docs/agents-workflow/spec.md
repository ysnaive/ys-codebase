---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/module_entry.py"
  - "yscb/source/agents-workflow/agents_workflow/packaging_cli.py"
  - "yscb/source/agents-workflow/agents_workflow/compiler.py"
  - "yscb/source/agents-workflow/agents_workflow/releaser.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_engine.py"
  - "yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py"
  - "yscb/source/agents-workflow/agents_workflow/backlog.py"
  - "yscb/source/agents-workflow/agents_workflow/vscode_dtos.py"
  - "yscb/source/agents-workflow/agents_workflow/vscode_providers.py"
  - "yscb/source/agents-workflow/contributes/vscode-support.json"
related_docs:
  - "./README.md"
  - "./compiler.md"
  - "./plan_engine.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# `agents-workflow` 下游使用端行為規格書 (`spec`)

本文件為 `agents-workflow`（`aw`）微內核之**外部可觀測行為唯一真理（SSOT）**，定義下游專案與模組在編譯發布、巨集求值、計畫狀態機與儲備排程上的預期契約，以及可據以判定缺陷（Bug）的明確邊界。精確旗標與 DTO 簽名請查 [reference.md](./reference.md)。

## 1. 編譯乾跑、三層發布與多宿主投影契約

- **純乾跑零副作用（`aw compile`）**：`aw compile [--target <id>]` 於記憶體執行完整雙階段編譯與靜態檢核，**絕不改寫磁碟**；任一 `ERROR` 皆回傳 `EXIT 1`，僅有 `WARN` 或全綠時回傳 `EXIT 0`。
- **差量物化與短迴路（`aw release`）**：`aw release [--dry-run] [--force]` 依活躍 `release_targets` 投影三層產物：
  1. **Tier 1（宿主入口）**：於 `enable_entry_projection=true` 時將規範注入對應入口檔（如 `AGENTS.md`、`CLAUDE.md`）之 `<!-- === YSCB_AGENTS BEGIN/END === -->` 受託管區塊；區塊外手寫內容必須原樣保留。停用目標或自我卸載時僅**軟剝離**託管區塊，唯獨整檔內容歸零時才刪除入口檔。
  2. **Tier 2（宿主技能目錄）**：每顆存活技能投影為 `<skills_dir>/<eff_name>/`；非受管自訂技能必須完全保留不受干擾。
  3. **Tier 3（工作區單例）**：所有規範與模板物化至 `aw.standard://` 與 `aw.template://`。模板來源支援多語系子目錄（`templates/{lang}/<name>.tmpl.md` 或 `templates/en/<name>.tmpl.md`）與既有平鋪路徑（`templates/<name>.tmpl.md`），編譯時依有效 BCP-47 語系鏈依序探測 `<parent>/<tag>/<name>` → `<parent>/en/<name>` → 平鋪路徑，輸出單例檔名維持 `aw.template://<name>`。
- **專案語系繼承與互動語言注入**：`agents-workflow.language` 預設為 `"auto"`，自動繼承 `core.locale` 並展開標準 BCP-47 回退鏈（如 `zh-TW` → `("zh-TW", "zh", "en")`、恆以 `"en"` 保底）；顯式指定 `language` 時置首展開。`AgentsStandards.md` 透過 `@{lang}("directive")` 與 `@{lang}()` 自動於宿主入口檔宣告專案互動與產物語言規範；`core.locale` 或語系模板檔異動必即時使編譯快取與短迴路失效。
- **動態空間保護**：發布完成後，受管技能子目錄（**絕非**整個 `skills_dir`）、`entry_copy` 與 Tier 3／已封存計畫自動納入動態 `agents-workflow/readonly` 與 `agents-workflow/gitignore`；組態變更或工作區重載事件觸發自動差量重發布。
- **目標切換（`aw target`）**：`target add|remove|set` 預設寫入個人層 `config.local.json`，帶 `--project` 改寫團隊層 `config.project.json`，並立即執行差量物化；傳入未註冊目標 ID 必須報錯拒收。
- **前後綴正規化與碰撞**：設定 `skill_prefix` / `skill_postfix` 時僅套用於 `apply_affix=true` 之技能，自動正規化為單連字號並防疊字；非小寫 kebab-case 或任兩顆技能展開為相同生效名時，必須於編譯期硬阻斷報錯。

## 2. 巨集編譯與錯誤／警告契約

- **純字面量語法與 HTML 註解豁免**：所有巨集採 `@{fn}(args...)` 或 `@{fn.begin}(...) ... @{fn.end}()`，僅接受 `str` / `int` / `bool` 純字面量；未註冊巨集、參數型別不符、未閉合區間或殘留未知引數一律報 `ERROR`。位於 `<!-- ... -->` HTML 註解或 `@{literal}` 內之巨集必原樣保留不展開。
- **所見即所得與獨佔行剝除**：巨集展開不得吞噬外圍反引號或 Markdown 括號；若區間控制標籤或求值為空字串之巨集獨佔整行，整行含換行符必須無痕剝除。
- **條件編譯與靜態連結守門**：
  - `@{if}` 的 `config` 參數必須為 `"<module>:<dotted.key>"` 並通過 `core.config` Schema 與型別校驗；鍵名不存在或型別不符報 `ERROR`，目標模組未安裝則安全判 `false`（不報錯），未命中分支內之巨集短路不求值。
  - `@{path}` 驗證 `skill://<id>/<subpath>` 目標真實存在；`@{locale}` 驗證鍵名存在；`@{lang}` 依有效 BCP-47 語系鏈輸出主標籤（`mode="tag"`）、英文代理互動語言指令（`mode="directive"`）或完整回退鏈（`mode="chain"`），未知模式報 `ERROR`；`@{skill}` 驗證目標技能存活；`@{task}` 讀取目標模組 `tasks.index.json` 驗證 Task 存在且非 `sdk_only`（未裝模組未包 `@{if}` 守門必報 `ERROR`）。
  - `@{num}(group="", style="")` 於 Stage 1 靜態展開與 Stage 2 `@{if}` 剪枝收斂後、且於 `@{literal}` 還原前按最終存活文件順序計算（各宿主輸出獨立計數、絕不斷號、不展開 `@{literal}` 與 HTML 註解內呼叫）；未指定 `group` 且位於非 fenced code block 之 Markdown 標題行（`#{1,6} `）時自動以該檔使用 `@{num}()` 之最淺標題為深度 1 維護階層編號（`1.`、`1.1`、`1.2`、`2.`、`2.1`），指定 `group` 時維護獨立計數器；支援 `arabic`、`alpha`、`ALPHA`、`roman`、`ROMAN`、`greek`、`GREEK`、`circled` 共 8 種樣式，未知樣式報 `ERROR`（不提供文內交叉引用）。
  - 技能 `SKILL.md` 展開後若全空，整顆技能不落盤且不觸發 Frontmatter 錯誤；非空 `SKILL.md` 必須通過嚴格 YAML 1.2 子集 Frontmatter 校驗（`name == skill_id`、無重複鍵、拒收未加引號之 `: `／尾端 `:`／前導 `@` 與未閉合引號、非空 `description` 且長度 `<= 1024` 字元並禁用 `<`/`>`），物化時 `name:` 自動同步改寫為生效名；對 `trigger == "explicit"` 技能，當共享該 `skills_dir` 之全體活躍目標皆宣告 `supports_disable_model_invocation=true`（如 `antigravity`、`claude`）時自動冪等注入 `disable-model-invocation: true`（共享目錄若混含不支援目標則保守省略）。
  - `references/*.md` 強制單層檔名，未於所屬 `SKILL.md` 出現引用時發出 `WARN`（不阻斷編譯）。
- **多宿主共用輸出並聯**：多個活躍目標共用同一實體檔（如 `antigravity` + `codex` 共用 `AGENTS.md`）且巨集產出異值時，一般內文以 ` | ` 並聯、表格列轉義為 ` \| ` 防破表、連結目標取首位宿主防死鏈。

## 3. Axiom-0 計畫帳本、焦點與四態狀態機契約

- **Axiom-0 識別準則**：工作區僅將同時具備目錄與 `plan.md` 之節點視為計畫；子計畫限 2 層（`sub_{NN}_{slug}/plan.md`），禁止於子計畫下再建立子計畫或加入 `aw.sub-plan`。
- **步階實例語法**：正規格式為 `<step_id>[@<param>][#<key>]`。`step_id` 與 `workflow_id` 須為小寫 `<ns>.<name>` 且命名空間互斥；使用者於 CLI 手動傳入 `#key` 必須直接拒收（`#key` 專供 `prepare` 鉤子自動配號）。
- **單一前沿與四態判定**：
  - 由上往下首個非 `[x]` / `[-]` 步階必為唯一前沿 `[/]`，其後未豁免步階為 `[ ]`。
  - 計畫四態：前沿存在且宣告 `on_resume` $\to$ `PAUSED`；其餘前沿存在 $\to$ `ACTIVE`；無前沿且末步為 `[x] aw.close` $\to$ `CLOSED`；無前沿但未以 `aw.close` 封口 $\to$ `IDLE`。
- **顯式本機焦點與選用並行計畫規則（Opt-In Parallel Focus）**：`plan current` 恆回 `EXIT 0`（未綁定時輸出 `none`）。預設為單一活躍工作階段模型，可自由以 `plan set-active` 切換 `active_plan`（含進出 `sub_XX` 子計畫），不受停駐中的 `PAUSED`/`IDLE` 計畫牽制（`aw.sub-plan` 於前沿 JIT 建置空 `IDLE` 子帳本時不自動切換焦點）。**僅當**開發者顯式宣告並行工作階段或要求不移動焦點之支線計畫時，須以 `--no-active` 建立、嚴禁呼叫 `plan set-active`，並於每條 `plan` 指令顯式帶入 `-p <plan_rel>`（`-p` **不改寫**本機快取）；未設定焦點且未傳選擇器時直接報錯提示而非猜測目錄。
- **`plan status` 摘要與 `Recent closed`**：列示全體未封存頂層與子計畫狀態框；當開放中（非 `CLOSED`）計畫為 0 筆但存在未封存 `CLOSED` 計畫時，額外顯示最近結案之 `Recent closed` 指標。

## 4. 門禁裁決、防偽重驗、覆寫與封存契約

| `plan check`（別名 `verify`）裁決 | 退出碼 | 可觀測外部行為 |
| :--- | :---: | :--- |
| **`PASS`** | `0` | 步階轉 `[x]`、寫入 `§2 Changelog`、派發 `aw.step_passed`，貪婪續檢下一關；若步階含 `on_resume` 則停駐 `PAUSED`（`EXIT 0`）；全體達 `CLOSED` 時派發 `aw.plan_completed`。 |
| **`IN_PROGRESS`** | `0` | 平穩停駐當前前沿；若門禁附帶 `status_label`（如 `WAITING_APPROVAL`、`WAITING_SUB_PLAN`），徽章顯示該語意標籤。 |
| **`NOT_STARTED`** | `0` 或 `1` | 本次呼叫已推進 $\ge 1$ 步時顯示 `[ADVANCE]` 與下一關指引並回 `EXIT 0`；一步未進則回 `EXIT 1`。 |
| **`FAIL`** | `1` | 保留先前已增量通過之 `[x]`，停於違規步階輸出結構化 `Fix:` 提示。 |

- **前置防偽重驗（`ANTI_TAMPER`）**：每次 `plan check` 先重驗前沿前全體 `[x]` 步階（跳過 `[-]` 與已消費之 `on_resume` 步階）；任一歷史步階重驗非 `PASS` 時，強制退回該步為唯一前沿 `[/]`、後續重置 `[ ]`、寫入 `ANTI_TAMPER` 審計列並回 `EXIT 1`。
- **`plan override`（`[GATED]`）**：僅提供互斥二元 `--skip`（標記 `[-]`，可搭 `--step <instance_id>`）與 `--truncate`（截除前沿與尾巴），並強制必填 `-m "<理由>"`；**絕不提供**強制打勾 `[x]` 的選項。
- **`plan archive`（`[CONDITIONAL]`）**：僅接受頂層計畫選擇器（傳子計畫報錯）；必須確認母計畫與全體 `sub_XX` 均為 `CLOSED` 且通過終局防偽重驗，按年月分層複製至 `aw.archived://<YYYY>/<MM>/<plan_rel>`（優先解析 `<plan_rel>` 的 `YYYY_MM_` 前綴，非日期前綴退回歸檔當下 UTC 年月；複製階段略過 `handoff.md` 並驗證目標 `plan.md` 落盤後才刪除來源目錄，若複製或刪除來源失敗則以 `BaseException` 原子回滾 `dst` 與來源 `plan.md` 並保留來源 `handoff.md`）並按需清空失效本機焦點。
- **`plan search <query>`（`[SAFE]`）**：跨活躍與封存計畫不分大小寫檢索，支援 `--include-archived` / `--no-include-archived`（預設 `true`）、`--dr` 僅篩選決策列、`--plan` 路徑子字串篩選與 `--limit`（預設 `50`）。

## 5. `--auto`、內建工作流與儲備排程契約

- **`--auto` 透傳**：`plan new|add|insert|check` 傳入 `--auto` 時，向鉤子傳遞 `auto=true`；凡步階宣告 `auto_refs` / `auto_outputs`，輸出指引自動切換為精實合併模式並過濾已被條件編譯裁剪之技能。
- **內建 11 步階與 2 工作流**：
  - `aw.discuss[@topic]`：驗證 `discuss_{param}.md` 模板與勾選項（未勾選停駐 `WAITING_APPROVAL`）。
  - `aw.revision[@topic]`：於 `revision_log.md` 追加 `### [REV-NN]`，驗證非空欄位與勾選項。
  - `aw.handoff`：驗證 `handoff.md` 後停駐 `PAUSED`；執行 `plan resume` 印出全文並物理刪除快照（閱後即焚）；非 `PAUSED` 狀態呼叫 `plan resume` 則回傳確定性恢復膠囊。
  - `aw.todo@TODO-XX`：驗證 `aw.roadmap://TODO.md` 對應項目已勾選 `[x]`。
  - `aw.sub-plan@slug`：前沿抵達時 JIT 建立 `sub_{NN}_{slug}/plan.md`；停駐 `WAITING_SUB_PLAN` 至子計畫 `CLOSED`；經 `plan new --parent <top>` 建子計畫時自動同步父帳本。
  - `aw.close`：驗證前置 $\ge 1$ 筆非 close 步階完結且無殘留 `handoff.md`；重開計畫後再次結案自動配號 `#02` 等。
  - `aw.research[@topic]`：3 步（`frame` $\to$ `analyze` $\to$ `conclude`）共寫單一 `R{NN}_{topic}.md`，§3 未勾選停駐 `WAITING_APPROVAL`。
  - `aw.batch`：雙錨點（`aw.batch-plan` $\to$ 動態 `plan insert aw.sub-plan@<slug>` $\to$ `aw.batch-review`），驗證 `batch_blueprint.md`、非空 `deferred_issues.md` 之全部 `DI-XX` 處置與 `batch_summary.md` §4 簽核。
- **儲備排程（`roadmap` / `todo` / `queue`）**：`roadmap promote` 實體搬移提案為 `roadmap.md`（拒收保留檔名 `TODO.md`/`QUEUE.md`）；`todo add` 單調配號 `TODO-XX`，`todo promote` 拒收已勾選 `[x]` 項；`queue` 嚴守零足跡原則（`list` 不建檔，取空時自動刪除 `QUEUE.md`）。

## 6. 選配 VS Code 整合契約 (`contributes/vscode-support.json`)

- **零硬依賴無頭隔離**：`manifest.json` 僅宣告 `"optional"` 依賴 `vscode-support >= 2.0.0.0`；私有 `agents_workflow/vscode_dtos.py` 透過 `try/except ImportError` 於無頭環境回退等價冷凍 dataclass（`sdk.py` 嚴禁匯入 `vscode-support`）。
- **`Workflow & Plans` 唯讀儀表板視圖（`agents-workflow.vscode_plans_view`）**：無鎖 `SAFE` provider，採 `render_mode="dashboard"` 並啟用 `include_git_changes=True`（自動排除 `aw.plans://` 避免重複列出計畫檔），自動裁剪 `YYYY_MM_DD_HHMM_` 日期前綴並格式化為 `#XX Title Case`；包含四段：① 置頂 `Active Plan` 卡片（`↑ Parent` 麵包屑、無色圓點單行標題、`step` 與 `done / total` 進度，點擊整張卡片直接開啟 `plan.md` Preview，下方扁平列出非 `plan.md` 之活躍計畫文件並以細灰分隔線分隔）；② 預設收合之 `Changed Files`（左鍵開 Git Diff）；③ `Other Open Plans`（預設摺疊，絕不含 `aw.archived://`，無活躍計畫時自動展開）；④ `Backlog & Queue`（`Roadmap` 開 Preview，`QUEUE.md`/`TODO.md` 開原始碼編輯器支援跳行）。目錄與儲備節點掛載原生右鍵 `item_actions`（開啟 `plan.md`、切換焦點、歸檔已結案頂層計畫、Promote Roadmap/TODO、Remove Queue Item）；計畫與儲備異動完成時自動刷新離線快照 `cache://agents-workflow/vscode_plans_view.json`。
- **`YSCB Active Plan Gates` 純唯讀診斷（`agents-workflow.vscode_plan_diagnostics`）**：無鎖 `SAFE` provider，僅針對當前聚焦之 Active Plan 單一前沿步階執行唯讀門禁檢核（嚴禁呼叫 `prepare`、改寫 `plan.md` 或推進步階），`aw.todo` 問題自動導向 `aw.roadmap://TODO.md`；無聚焦計畫或計畫處於 `IDLE`/`CLOSED` 時 `O(1)` 回傳空清單。
