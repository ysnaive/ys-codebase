---
doc_type: "coding.adr"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/agents_workflow/compiler.py"
  - "yscb/source/agents-workflow/agents_workflow/builtins_macros.py"
  - "yscb/source/agents-workflow/agents_workflow/releaser.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_engine.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_ledger.py"
  - "yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py"
  - "yscb/source/agents-workflow-coding/agents_workflow_coding/doc_checkers.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./coding_pack_spec.md"
  - "./compiler.md"
  - "./plan_engine.md"
  - "./coding_pack.md"
  - "./reference.md"
last_updated: "2026-12-30"
---

# `agents-workflow` 設計備忘與防坑不變量 (`DESIGN_NOTES`)

本文件集中記錄 `agents-workflow` 與 `agents-workflow-coding` 中不可打破之架構不變量、反直覺工程取捨與高風險邊界。修改相關程式碼或擴充契約前必先查閱。

---

## DN-01：嚴格雙層分離、受管技能子目錄 `.gitignore` 與軟剝離不變量

> [!CAUTION]
> **嚴禁將整個宿主 `skills_dir`（如 `/.agents/skills/`）整目錄寫入動態 `agents-workflow/gitignore`，亦嚴禁手動編輯 Tier 1 託管區塊、Tier 2 技能目錄或 Tier 3 `published/` 單例。**

- **設計動機**：專案開發者常於 `.agents/skills/` 或 `.claude/skills/` 內並存非 YSCB 託管之自訂技能；若整目錄忽略將導致團隊自訂技能靜默漏出 Git 版控。因此 `_sync_dynamic_spaces` 僅對每顆受管技能輸出精準子目錄 `/{skills_dir}/{eff_name}/`。
- **短迴路防競態（Racily-Clean Guard）**：`_try_short_circuit_release` 比對 `source_fingerprint` 與檔案 `size`/`mtime_ns`；凡距 `written_at_ns` 不足 2 秒（`_RACILY_CLEAN_WINDOW_NS`）或屬 `entry_inject` 宿主入口檔，皆強制重算 SHA-256 防止同秒覆寫漏偵測。
- **停用目標軟剝離**：`entry_inject` 僅覆寫 `<!-- === YSCB_AGENTS BEGIN/END === -->` 區間，停用目標或自我卸載時僅剝離託管區塊，唯獨整檔內容歸零時才刪檔。

---

## DN-02：`agents-workflow-session-audit` 模組邊界（2.0 明確不納入）

> [!CAUTION]
> **嚴禁在 `agents-workflow` 微內核或 `agents-workflow-coding` 能力包內直接耦合對話軌跡遙測、FlightLog 解析或技能 A/B 評測邏輯。**

- **設計動機**：`agents-workflow` 定位為純標準庫、零外部遙測依賴之編譯發布與 Plan DAG 微內核；`agents-workflow-coding` 定位為純 SDK 靜態門禁能力包。摩擦審計與評測依賴特定宿主軌跡格式，已明確歸入長期路線圖儲備，未來須以獨立選配模組透過 `Contributes 2.0` 掛載。

---

## DN-03：防偽重驗退回 vs. `plan override [GATED]` 與 `plan archive [CONDITIONAL]` 分級

> [!CAUTION]
> **`plan override` 刻意只提供 `--skip`（`[-]`）與 `--truncate`（截尾），嚴禁新增 `--pass` 強制打勾 `[x]`；修改 `normalize_single_frontier` 時不可重置已消費之 `on_resume` 步階。**

- **為何禁 `--pass`**：`plan check` 每次執行前皆重驗前沿前全體 `[x]` 步階；若允許強寫 `[x]`，下次檢核立即因重驗失敗觸發 `ANTI_TAMPER` 退回造成狀態震盪。以 `[-]` 表達人類豁免並由防偽循環跳過，確保 `[x]` 100% 等價於門禁實證通過。
- **已消費 `on_resume` 免疫保護**：`aw.handoff` 閱後即焚後實體檔已刪且 `files=()`；`is_consumed_on_resume_step` 與 `run_check_handoff` 確保已消費歷史步階不受上游退回誤傷。
- **為何 `plan archive` 歸 `CONDITIONAL`**：`_verify_plan_ready_for_archive` 強制確認母子計畫全數 `CLOSED` 且通過終局防偽重驗後才透過 `readonly` 隧道搬移並附原子回滾，屬可逆受控封存而非破壞性刪除。

---

## DN-04：`AGENTS_SKILL_ROUTING` 表格列拼接紀律與多宿主並聯轉義

> [!CAUTION]
> **向 `AGENTS_SKILL_ROUTING` 注入片段時，每筆 `InsertSpec` 須為純粹完整的 GFM 表格列（以 `|` 起頭、無多餘空行），否則會破壞入口憲法檔表格渲染。**

- **單換行表格拼接特判**：`builtins_macros` 遇相鄰兩段非空行皆以 `|` 起頭時自動改以單換行 `\n` 拼接，使多模組路由列無縫融合成單一 GFM 表格。
- **多宿主 `table_row` 並聯轉義**：共用實體檔觸發異值並聯時，`_merge_target_values` 於 `table_row` 區段轉義為 ` \| ` 防裂欄，於 `link_destination` 僅取首位宿主路徑防死鏈。

---

## DN-05：純 SDK 跨模組隔離與選配 `dev` 驗證器鏡像 DTO

> [!CAUTION]
> **`agents-workflow-coding` 嚴禁 `import agents_workflow.*` 或 `knowledge_db.*` 內部套件；`agents-workflow/agents_workflow/dev_validator.py` 亦嚴禁頂層匯入 `yscb.dev.*`。**

- **純 SDK 服務邊界**：`agents-workflow-coding` 僅匯入 `yscb.agents_workflow.sdk` 與 `yscb.knowledge_db.sdk`，經 `ctx.call(AW_VERIFY_MARKDOWN_REF, ...)` 委由基座執行 AST Markdown 檢核，完全滿足 `Dev 2.0` 靜態隔離規則。
- **選配 `dev` 鏡像 DTO**：`_cli_dtos.py` 本地定義結構相容之 `DevCheckFinding` / `DevCheckValidatorInput` / `DevCheckValidatorOutput`，由 `dev_validator.py` 搭配 `DonorCompileOverlay` 於記憶體乾編譯待檢模組，確保未裝 `dev` 之工作區零崩潰。

---

## DN-06：`P{XX}-{YY}_auto.md` 防裂腦與 `testing="off"` 降級紅線

> [!CAUTION]
> **同一階段（`P01`–`P05`）嚴禁並存獨立分檔與覆蓋該階段之 `P{XX}-{YY}_auto.md`；設 `testing="off"` 絕不豁免 `P06` §3 開發者簽核，且硬阻斷 `code.perf-loop`。**

- **防裂腦裁決**：`_resolve_phase_carrier` 強制 `01 <= XX < YY <= 05` 且單階段僅能命中唯一載體，否則回報 `CONFLICT` 或 `INVALID_CARRIER`。
- **`testing="off"` 邊界**：豁免自動化測試編號與 `§2` 實測日誌，但保留 `§3` 人類驗收簽核與 `kdb.sync-docs`／`check_coding_docs`；`run_gate_perf_preflight` 因缺乏回歸防護網直接回 `FAIL [TESTING_DISABLED]`。

---

## DN-07：兩階段 `SKILL.md` Frontmatter 檢核與 Liveness 不動點收斂

> [!CAUTION]
> **切勿在 Stage 2 展開前對 `SKILL.md` 執行嚴格 YAML 解析，亦不可先編譯 `references/*.md` 或 Tier 1/3 再判定存活技能集合。**

- **兩階段解析與嚴格 YAML 1.2 守門**：Pre-Stage-2 允許檔首或 Frontmatter 內含 `@{if}` 條件編譯（如宿主專屬鍵或全檔裁剪）；Stage 2 展開後非空才由 `parse_frontmatter` 嚴格拒收重複鍵、未加引號之 `: `／尾端 `:`／前導 `@`，並由 `compiler` 驗證 `name == skill_id`、`description` 非空且 `<= 1024` 字元、禁用 `<`/`>`，再經 `rewrite_frontmatter_name` 同步生效名。對 `trigger == "explicit"` 技能，僅於共享該 `skills_dir` 之全體目標皆宣告 `supports_disable_model_invocation=True` 時才注入 `disable-model-invocation: true`，共享目錄混含不支援目標（如 `antigravity` + `codex` 共用 `.agents/skills`）時必保守省略。
- **Liveness 不動點**：`_compile_all_tiers` 先對全體 `SKILL.md` 迭代收斂 `live_skills`（上限 `_MAX_LIVENESS_PASSES = 4`），使空輸出裁剪回傳至 `has_skill` / `@{skill}` 檢查後再展開其餘資產，根除順序假陽性。

---

## DN-08：基座零 `knowledge-db` 依賴 vs. 能力包強制 `knowledge-db` 與 `check_coding_docs` 隔離

> [!CAUTION]
> **`agents-workflow` 資產凡提及 `kdb.docs://` 或 `standards-docs` 必包覆 `@{if.begin}(module="knowledge-db")` 或 `has_skill` 條件守門；`agents-workflow-coding.check_coding_docs` 必設 `lock=None` 且不匯入 `posixpath`。**

- **雙層解耦邊界**：`agents-workflow` 作為領域無關微內核，在未安裝 `knowledge-db` 之精簡工作區必須 0 錯誤編譯通過，故所有知識庫與文檔治理資產（`kdb.docs://`、`standards-docs`、`kdb.sync-docs`）皆歸 `knowledge-db` 擁有，基座僅以條件編譯選配銜接；而 `agents-workflow-coding` 以軟體雙層文檔對齊為核心交付標準，故顯式宣告必選依賴 `knowledge-db >= 2.0.0.0` 並貢獻 7 類 `coding.*` 與 `check_coding_docs`。
- **檢測器無鎖與純字串路徑**：`check_coding_docs` 會在 `kdb docs check` 持鎖期間被同步喚起，宣告 `lock=None` 避免自鎖死結；使用純字串 `_norm_posix_segments` 取代 `posixpath` 匯入以嚴守 `Dev 2.0` 隔離紀律。
