---
doc_type: "design_notes"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/agents_workflow/compiler.py"
  - "yscb/source/agents-workflow/agents_workflow/builtins_macros.py"
  - "yscb/source/agents-workflow/agents_workflow/releaser.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_engine.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_ledger.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_groups.py"
  - "yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py"
related_docs:
  - "./README.md"
  - "./compiler.md"
  - "./plan_engine.md"
  - "./coding_pack.md"
last_updated: "2026-12-25"
---

# `agents-workflow` 設計備忘與防坑不變量 (`DESIGN_NOTES`)

本文件集中記錄 `agents-workflow` 與 `agents-workflow-coding` 中不可打破之架構不變量、反直覺工程取捨與高風險邊界。修改相關程式碼或擴充契約前必先查閱。

---

## DN-01：嚴格雙層分離、受管技能子目錄 `.gitignore` 與軟剝離不變量

> [!CAUTION]
> **嚴禁將整個宿主 `skills_dir`（如 `/.agents/skills/`）整目錄寫入動態 `agents-workflow/gitignore`，亦嚴禁手動編輯 Tier 1 託管區塊、Tier 2 技能目錄或 Tier 3 `published/` 單例。**

- **設計動機**：專案開發者常於 `.agents/skills/` 或 `.claude/skills/` 內並存非 YSCB 託管之專案自訂技能。若整目錄忽略 `skills_dir`，將導致團隊自訂技能靜默漏出 Git 版控。因此 `releaser._sync_dynamic_spaces` 僅對每個受管技能輸出精準子目錄條目 `/{skills_dir}/{eff_name}/` 寫入動態 `gitignore` 與 `readonly` 空間。
- **短迴路防競態（Racily-Clean Guard）**：`releaser._try_short_circuit_release` 比對 `source_fingerprint`、來源檔與產物檔之 `size`/`mtime_ns` 實作快速無編譯略過；凡檔案 `mtime_ns` 距 `written_at_ns` 不足 2 秒（`_RACILY_CLEAN_WINDOW_NS`）或屬 `entry_inject` 宿主入口檔，皆強制重算 SHA-256 防止同秒覆寫漏偵測。
- **停用目標軟剝離（Soft-Unmerge）**：`entry_inject` 僅覆寫 `<!-- === YSCB_AGENTS BEGIN/END === -->` 區間，保留團隊手寫文字；停用 Target 或自卸載時僅剝離託管區塊，唯獨整檔內容歸零時才刪除入口檔。

---

## DN-02：`agents-workflow-session-audit` 模組邊界（2.0 明確不納入）

> [!CAUTION]
> **嚴禁在 `agents-workflow` 微內核或 `agents-workflow-coding` 能力包內直接耦合對話軌跡遙測、FlightLog 解析或技能 A/B 評測邏輯。**

- **設計動機**：`agents-workflow` 定位為純標準庫、零外部遙測依賴之編譯發布與 Plan DAG 微內核；`agents-workflow-coding` 定位為純 SDK 靜態門禁能力包。摩擦審計與技能迭代評測（原構想之 `agents-workflow-session-audit`）依賴特定宿主軌跡格式與外部實驗框架，已在 2.0 明確延期至長期路線圖，未來若落地須以獨立選配模組透過 `Contributes 2.0` 掛載，不得回滲破壞微內核純淨度。

---

## DN-03：防偽重驗退回 vs. `plan override [GATED]` 與 `plan archive [CONDITIONAL]` 分級取捨

> [!CAUTION]
> **`plan override` 刻意只提供 `--skip`（標記 `[-]`）與 `--truncate`（截尾），嚴禁新增 `--pass` 強制打勾 `[x]` 選項；修改 `plan_ledger.normalize_single_frontier` 時不可重置已消費之 `on_resume` 步階。**

- **為何禁 `--pass`**：`plan check` 每次執行前皆對前沿之前所有 `[x]` 步階執行防偽重驗（Anti-Tamper Re-verification）；若允許人工強行寫入 `[x]`，下次 `plan check` 立即因門禁重驗失敗觸發 `ANTI_TAMPER` 退回，造成狀態震盪。以 `[-]` 明確表達人類豁免並由防偽循環跳過，確保 `[x]` 100% 等價於門禁實證通過。
- **已消費 `on_resume` 免疫保護**：如 `aw.handoff` 經 `plan resume` 閱後即焚後實體 `handoff.md` 已刪除且 `files=()`；`is_consumed_on_resume_step` 與 `run_check_handoff` 確保該已消費歷史步階在上游退回或防偽重驗時不會被誤判缺檔或降回 `[ ]`。
- **為何 `plan archive` 降級為 `CONDITIONAL`**：`plan archive` 並非破壞性刪除，而是受嚴格前置條件守護之可逆封存——`_verify_plan_ready_for_archive` 強制驗證頂層計畫與全部 `sub_XX` 皆處於 `CLOSED`（通過 `aw.close`）且全體 `[x]` 步階通過終局防偽重驗後，才透過 `write_bytes_through_readonly` 搬移至 `workflow.archived://`（複製失敗時原子回滾已寫目標），故歸入 `CONDITIONAL` 而非 `GATED`。

---

## DN-04：`AGENTS_SKILL_ROUTING` 表格列拼接紀律與多宿主管線轉義

> [!CAUTION]
> **向 `AGENTS_SKILL_ROUTING` 注入片段時，每個 `InsertSpec` 須為純粹完整的 GFM 表格列（以 `|` 起頭、無多餘空行），否則會破壞入口憲法檔的 Markdown 表格結構。**

- **單換行表格拼接特判**：`builtins_macros._join_slot_parts` 一般以 `\n\n` 分隔多模組插槽片段以維持段落間距，但當相鄰兩段皆為純表格列（`_is_table_row_block`：所有非空行皆以 `|` 起頭）時，自動改以單個 `\n` 緊密相接，使來自 `agents-workflow-coding`、`knowledge-db` 與專案組態的多方路由列自然融合成單一連續 GFM 表格。
- **多宿主 `table_row` 並聯轉義**：當共用實體檔（如 `antigravity` + `codex` 共用 `AGENTS.md`）觸發 `@{locale}` / `@{skill}` 異值並聯時，`compiler._merge_target_values` 於一般段落以 ` | ` 拼接，但於 AST 標註之 `table_row` 區段自動轉義為 ` \| `，防止多目標並聯把表格切裂出多餘欄位；於 `link_destination` 區段則僅取首位目標路徑防止產生無效 URL。

---

## DN-05：純 SDK 跨模組隔離與選配 `dev` 驗證器零硬依賴鏡像

> [!CAUTION]
> **`agents-workflow-coding` 嚴禁 `import agents_workflow.*` 內部實作套件；`agents-workflow/agents_workflow/dev_validator.py` 亦嚴禁頂層 `import yscb.dev.*` 導致未裝 `dev` 的下游工作區啟動崩潰。**

- **`AW_VERIFY_MARKDOWN_REF` 服務邊界**：`agents-workflow-coding` 的 11 支門禁僅匯入公開零 I/O 門面 `yscb.agents_workflow.sdk`（`PlanGateRequest`、`PlanGateResult`、`AW_VERIFY_MARKDOWN_REF`、`extract_active_requirement_ids`），透過 `ctx.call(AW_VERIFY_MARKDOWN_REF, ...)` 委由基座執行 AST Markdown CST 檢核，完全滿足 `Dev 2.0` 之 `CROSS_MODULE_SOURCE_IMPORT` 靜態隔離規則。
- **選配 `dev` 鏡像 DTO**：`agents-workflow/manifest.json` 僅將 `dev` 置於 `optional`；`dev_validator.py` 本地定義結構相容之 `DevCheckFinding` / `DevCheckValidatorInput` / `DevCheckValidatorOutput`，透過 `DonorCompileOverlay` 在記憶體覆寫待檢模組的 `contributes/agents-workflow.json` 與 `tasks.index.json` 執行完整乾跑編譯，不污染已安裝環境。

---

## DN-06：`P{XX}-{YY}_auto.md` 防裂腦衝突與 `testing="off"` 紅線

> [!CAUTION]
> **同一階段（`P01`–`P05`）嚴禁同時存在獨立分檔與涵蓋該階段之 `P{XX}-{YY}_auto.md`；關閉 `agents-workflow-coding:testing`（`"off"`）可豁免自動化測試檢核，但絕不豁免 `P06` §3 開發者簽核，且硬阻斷 `code.perf-loop`。**

- **防裂腦裁決**：`gates._resolve_phase_carrier` 掃描計畫目錄時強制要求區間滿足 `01 <= XX < YY <= 05` 且單一階段僅能命中唯一載體；任一重疊或非法反轉區間（如 `P04-02_auto.md`）皆回傳 `FAIL`（`CONFLICT` / `INVALID_CARRIER`），避免規格與任務分散於兩處造成漂移。
- **`testing="off"` 精準降級邊界**：專案無自動化測試框架時設 `testing="off"`，`gate_p04` 略過 `P01 <-> P06` 需求追溯、`gate_p06` 略過 `FT/ET/RT` 編號與 `§2` 實測日誌，但仍強制 `§3` 開發者 `[測試通過]` 或 `[跳過/免測]` 簽核；而 `code.perf-loop` 依賴自動化回歸守住「外部行為不變」底線，故 `run_gate_perf_preflight` 在 `testing="off"` 下直接回傳 `FAIL`（`TESTING_DISABLED`）拒絕啟動。

---

## DN-07：兩階段 `SKILL.md` Frontmatter 檢核與 Liveness 不動點收斂

> [!CAUTION]
> **切勿在 Stage 2 條件展開前對 `SKILL.md` 執行嚴格 YAML 解析，也不可先編譯 `references/*.md` 或 Tier 1/3 再判定技能存活集合。**

- **兩階段 Frontmatter 解析**：作者允許於 `SKILL.md` 頂部 `---` 區塊內以獨佔整行之 `@{if.begin}(target=...)` 注入宿主專屬鍵（如 Claude 的 `context: fork`）。因此在 Pre-Stage 2 僅檢核 `---` 定界存在（若檔首即為 `@{` 條件包覆整檔則放行）；待 Stage 2 展開完畢且結果非空後，再以純標準庫 `frontmatter.parse_frontmatter` 嚴格拒收重複鍵、未展開 `@` 殘留與 `name != skill_id`，最後無損將 `name:` 改寫為生效名稱 `eff_name`。
- **Liveness 單調不動點（上限 4 輪）**：當技能主入口 `SKILL.md` 編譯後內容為空（如 `testing="off"` 裁剪 `standards-testing`），整顆技能自動不落盤，並回頭影響其他技能中的 `@{if.begin}(has_skill="...")` 與 `@{skill}` 檢核。`compiler._compile_all_tiers` 先對全部 `SKILL.md` 跑不動點收斂（`_MAX_LIVENESS_PASSES = 4`）穩定 `live_skills` 後，才編譯 `references/*.md`、Tier 3 與 Tier 1，根除順序依賴導致的假陽性。
