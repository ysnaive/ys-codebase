---
name: dev-mod-aw
description: 修改 yscb/source/agents-workflow/ 前必讀：微內核零領域偏見與零 knowledge-db 硬依賴、雙階段巨集與四宿主並聯、模板門禁耦合、短迴路指紋與防偽重驗紅線。觸發情境：修改、新增或除錯 yscb/source/agents-workflow/ 源碼、資產、巨集、計畫引擎或 contributes 前。
---

# `agents-workflow` 模組開發防呆攔截手冊 (`dev-mod-aw`)

修改 `yscb/source/agents-workflow/` 前先核對下列六大維度紅線；完整設計與規格查閱 `@{path}("kdb.docs://agents-workflow/spec.md")`、`@{path}("kdb.docs://agents-workflow/compiler.md")`、`@{path}("kdb.docs://agents-workflow/plan_engine.md")`、`@{path}("kdb.docs://agents-workflow/reference.md")` 與 `@{path}("kdb.docs://agents-workflow/DESIGN_NOTES.md")`。

## 1. 組態、多宿主與開關矩陣

- **四宿主並聯與方言同步**：任何新工具名詞必同步註冊於 `locales/definition.json` 與全部 4 份 `nouns-{antigravity,claude,opencode,codex}.json`；修改 `compiler._merge_target_values` 必保留一般 ` | `、`table_row` 轉義 ` \| ` 與 `link_destination` 取首目標規則。
- **前後綴與入口開關**：異動技能或 `affix.py` 必維持小寫 kebab-case、防疊字冪等與二對一碰撞報錯；不可假設 `enable_entry_projection=true` 或 `cli_prefix="python yscb.py"`（預設 `"auto"`）。
- **`--auto` 透傳**：新增或修改 `plan new|add|insert|check` 路徑時，必將 `auto` 透傳至 `PlanPrepareRequest`/`PlanGateRequest` 並保留 `_filter_live_skill_hints` 過濾裁剪技能。

## 2. 資產共演化、巨集轉義與耦合守門

- **巨集範例必包 `literal`**：在任何 `assets/` Markdown 示範未展開巨集時，必以 @{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}() 包覆，否則 Stage 2 誤解析報錯。
- **`AGENTS_SKILL_ROUTING` GFM 表格列紀律**：注入片段每筆 `InsertSpec` 必為純粹單行兩欄 `| ... |` 表格列、零空行與獨立標題，確保 `_join_slot_parts` 以單 `\n` 緊密接合。
- **兩階段 Frontmatter 與 Liveness 不動點**：嚴禁在 Stage 2 展開前對 `SKILL.md` 做嚴格 YAML 校驗（會破壞檔首/標頭內 `@{literal.begin}()@{if.begin}(...)@{literal.end}()` 條件編譯），亦不可早於 `live_skills` 不動點（`_MAX_LIVENESS_PASSES=4`）展開 `references/*.md`（並須避免孤兒參考 `WARN`）。
- **模板與鉤子正則耦合**：異動 `assets/templates/*.tmpl.md` H2 編號、核對表或欄位格式（尤其 `RXX_research_report`、`batch_blueprint`、`batch_summary`、`deferred_issues` `DI-XX`、`revision_log` `### [REV-NN]`、`discuss`、`handoff`）時，必同步核對 `builtins_plan_hooks.py` 與 `markdown_verifier.py`；公開行為異動同步更新 `spec.md`、`reference.md` 與打包 `README.md`。

## 3. 隔離邊界與選配依賴紅線

- **零領域偏見與零 `knowledge-db` 硬依賴**：`agents-workflow` 在未裝 `knowledge-db` 之工作區必 0 錯誤編譯通過；`assets/` 內凡提及 `kdb.docs://` 或 `standards-docs` **必以條件編譯守門**，例：@{literal.begin}()@{if.begin}(module="knowledge-db")...@{if.end}()@{literal.end}() 或 @{literal.begin}()@{if.begin}(has_skill="standards-docs")...@{if.end}()@{literal.end}()。
- **選配 `dev` 鏡像隔離**：`dev_validator.py` 嚴禁頂層匯入 `yscb.dev.*`，必維持本地鏡像 DTO（`DevCheckFinding`/`DevCheckValidatorInput`/`DevCheckValidatorOutput`）與 `DonorCompileOverlay`。
- **禁用宿主路徑／環境逃逸**：源碼嚴禁匯入 `pathlib.Path`、`os.path`、`posixpath`、`ntpath` 或直讀 `os.environ`（由 `dev check` 攔截）；一律經 `ctx.vfs` 與 `SemanticUri` 操作。

## 4. 鎖、三層快取、事件與落盤安全

- **短迴路指紋與 `readonly` 隧道**：修改 `releaser.py` 必保留 2 秒 racily-clean 視窗（`_RACILY_CLEAN_WINDOW_NS`）與 `entry_inject` SHA-256 補算；所有對保護區之寫刪必經 `write_*_through_readonly` / `delete_through_readonly`。
- **受管技能 `.gitignore` 精準隔離與軟剝離**：`_sync_dynamic_spaces` 僅列單顆受管技能子目錄 `/{skills_dir}/{eff_name}/`（**嚴禁**忽略整個 `skills_dir`）；停用目標或卸載必採 `entry_inject` 軟剝離保留區塊外手寫內容。
- **三層快取失效同步**：`ModuleVfsCache`、`RegionCacheState`、`CompileBundleCache`（含 `_validation_cache.py`）必於 `CONFIG_CHANGED_EVENT`、`WORKSPACE_RELOADED_EVENT` 與 `MODULE_REMOVING_EVENT` 同步清空；發布與目標異動持 `agents-workflow:release` 序列化鎖。

## 5. 靜默契約與安全不變量

- **統一 `aw.*` 語意協定**：一律使用 `aw.standard://`、`aw.template://`、`aw.plans://`、`aw.archived://`、`aw.roadmap://`（嚴禁退回舊版無 `aw.` 前綴或已廢棄之工作流協定名）；建構 URI 注意 `SemanticUri(scheme, rel_path)` 兩參數 vs `SemanticUri.parse(...)`。
- **`ANTI_TAMPER` 與 `plan override` 不變量**：`plan override`（`[GATED]`）僅供 `--skip`（`[-]`）與 `--truncate`，**嚴禁新增 `--pass` 強寫 `[x]`**（下次 `plan check` 會觸發 `ANTI_TAMPER` 震盪）；修改 `normalize_single_frontier` 必保留 `is_consumed_on_resume_step` 對已閱後即焚 `aw.handoff` 之免疫保護。
- **`plan archive` / `current` / `queue` 契約**：`archive`（`[CONDITIONAL]`）拒收子計畫且強制母子全 `CLOSED` + 終局重驗；`plan current` 恆回 `EXIT 0`；`queue` 嚴守零足跡（`list` 不建檔、取空即刪 `QUEUE.md`）。

## 6. 建置、測試與發布先後紀律

- **先 `@build` 熱部署再 `aw compile/release`**：`aw compile`/`release` 讀取已安裝之 `module://agents-workflow/` 而非源碼目錄！改完源碼或 `assets/` 必依序執行 `@{task}("dev.check") agents-workflow --strict` → `@{task}("dev.test") agents-workflow -j 2`（`virtiofs` 減競態）→ `@{task}("dev.build") agents-workflow` → `@{task}("core.install") agents-workflow@build --force`，**最後**才跑 `@{task}("agents-workflow.compile_cmd")` 與 `@{task}("agents-workflow.release_cmd")`（詳見 @{skill}("manual-yscb-dev")）。
- **跨模組契約同步切換**：異動 `sdk.py` DTO、`aw.*` Scheme 或擴充點時，須與 `agents-workflow-coding`、`knowledge-db` 同步打包切換 `@build`。

## 常見踩坑指南 (Gotchas)

- **在 `assets/` 忘記包 `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()` 或 `@{literal.begin}()@{if.begin}(module="knowledge-db")@{literal.end}()`**：會導致無 `knowledge-db` 沙盒編譯測試失敗或把教學範例誤當活巨集展開。
- **改完 `yscb/source/agents-workflow/assets/` 直接跑 `aw release` 卻不見變化**：因為未先跑 `dev build` + `install agents-workflow@build --force`，發布器讀到的仍是舊安裝包。
- **在 `plan_ledger.py` 或 `plan_engine.py` 破壞已消費 `aw.handoff` 免疫或新增 `--pass`**：會直接引爆 `ANTI_TAMPER` 退回迴圈。
