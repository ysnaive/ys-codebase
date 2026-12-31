---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/agents_workflow/compiler.py"
  - "yscb/source/agents-workflow/agents_workflow/compiler_state.py"
  - "yscb/source/agents-workflow/agents_workflow/compiler_stages.py"
  - "yscb/source/agents-workflow/agents_workflow/macro_parser.py"
  - "yscb/source/agents-workflow/agents_workflow/builtins_macros.py"
  - "yscb/source/agents-workflow/agents_workflow/i18n.py"
  - "yscb/source/agents-workflow/agents_workflow/autonum.py"
  - "yscb/source/agents-workflow/agents_workflow/releaser.py"
  - "yscb/source/agents-workflow/agents_workflow/packaging_cli.py"
  - "yscb/source/agents-workflow/agents_workflow/frontmatter.py"
  - "yscb/source/agents-workflow/agents_workflow/affix.py"
  - "yscb/source/agents-workflow/agents_workflow/ast_adapter.py"
  - "yscb/source/agents-workflow/agents_workflow/_vfs_cache.py"
  - "yscb/source/agents-workflow/agents_workflow/_validation_cache.py"
  - "yscb/source/agents-workflow/agents_workflow/dev_validator.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./plan_engine.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# 雙階段巨集編譯器與三層物化內部設計 (`compiler`)

本文件聚焦 `agents-workflow` 打包與發布子系統之**內部演算法、快取範圍、不動點收斂與安全落盤機制**；外部行為契約與巨集／插槽／目標查表請參閱 [spec.md](./spec.md) 與 [reference.md](./reference.md)。

## 1. 編譯管線與資料流拓撲

`compile_workspace_bundle` 以純記憶體無狀態管線將 Layer 1 宣告式資產編譯為 `CompiledWorkspaceBundle`（內含 `CompiledFileArtifact` 清單、診斷與指紋快照）：

```mermaid
flowchart TD
    Load["匯聚打包註冊狀態\n(_load_packaging_state + 選配 DonorCompileOverlay)"]
    Affix["五步前後綴正規化與碰撞守門\n(resolve_effective_skill_names)"]
    S1["Stage 1 靜態結構組裝 (上限 _MAX_STAGE_PASSES=8 輪)\nignore / slot / include"]
    AST["AST 2.0 Markdown 區段分類\nquery_regions 分批 (<=128) + EnclosingRegion 優先序晶格"]
    Live["Stage 2 SKILL.md Liveness 不動點 (上限 _MAX_LIVENESS_PASSES=4 輪)\n條件編譯 -> 空檔剪枝 -> 兩階段 Frontmatter 驗證與 name: 同步"]
    Rest["Stage 2 伴隨檔與單例／入口展開\nreferences/*.md (孤兒檢查) + scripts/assets 原樣拷貝 + Tier 3 + Tier 1"]
    Mat["三層差量物化 (materialize_workspace_bundle)\n短迴路指紋 -> 軟剝離/刪除 -> 動態空間同步 -> readonly 隧道寫入"]

    Load --> Affix --> S1 --> AST --> Live --> Rest --> Mat
```

## 2. 語法掃描、批次派發與三層執行期快取

- **批次群組求值（`macro_parser.py`）**：解析器掃描單點呼叫與區間呼叫並驗證純字面量引數型別，再依 `(stage, pass_index, macro_name)` 批次打包為 `MacroEvalRequest`，透過統一 `@task` 介面派發（12 顆內建巨集與第三方巨集走完全相同協定）；其中 `@{num}` 於 Stage 2 主迴圈（含 `@{if}` 剪枝與 `@{literal}` 哨兵化）收斂後、還原 `literal_stash` 前由 `apply_autonum_pass` 按各輸出文件最終存活順序獨立計數，確保零斷號且不誤觸 `@{literal}` 與 HTML 註解。
- **語系回退與多語系模板探測（`i18n.py`）**：`resolve_effective_locale_chain` 於 `AwConfig.language == "auto"`（或空值）時即時讀取 `core.locale` 並經 `expand_bcp47_chain` 展開標準 BCP-47 父鏈（去重且恆以 `"en"` 結尾），同時將 `"core"` 組態快照寫入 `config_fingerprints`；模板資產編譯透過 `template_candidate_uris` 依序探測 `<parent>/<tag>/<name>` → `<parent>/en/<name>` → 原始平鋪路徑，並於 `_collect_source_uris`、`_compute_meta_fingerprint` 與 `compute_validation_env_fp` 納入全部候選路徑與有效語系鏈以確保三層快取與短迴路即時失效。
- **AST 區段優先序分類（`compiler.py` / `ast_adapter.py`）**：呼叫 `ast` L0 內建 `markdown` 語法樹批次查詢區段，按 `_REGION_PRIORITY` 決定每個巨集調用點之 `EnclosingRegion`（`frontmatter`、`fenced_code_block`、`code_span`、`link_destination`、`table_row`、`prose`），同時跳過 HTML 註解區間內的巨集。
- **三軸編譯模組分工**：編譯子系統依三個正交軸拆分：`compiler_state.py`（`CompiledFileArtifact` / `DonorCompileOverlay` / `_LoadedPackagingState`、依 `provenance` 剝離已安裝舊資產之 `_merge_donor_overlay` 與目錄分組）、`compiler_stages.py`（Stage 1/2 批次巨集引擎、兩階段 Frontmatter 校驗與多層產物渲染）、`compiler.py`（併發安全 `CompileBundleCache` 與 `compile_workspace_bundle` 編排入口）。
- **三層執行期快取範圍（`module_entry.py`）**：單次 `compile` / `release` / `validate_module_contributes` 皆透過 `_compile_cache_scope` 開啟三層無鎖併發安全快取（遵守 `FORBIDDEN_THREADING_LOCK`，採 C-atomic `BoundedFifoMap` 與不可變快照原子替換），並於 `CONFIG_CHANGED_EVENT` / `WORKSPACE_RELOADED_EVENT` / `MODULE_REMOVING_EVENT` 時統一清空：
  1. `begin_module_vfs_cache_scope`（`_vfs_cache.py`）：快取不可變 `module://` VFS 讀取，上限 512 筆；`vfs_read_json_cached` 命中快取時同步回寫 `CompileDependencyRecorder.module_text_reads` 並檢核非空 `root_key`。
  2. `begin_region_cache_scope`（`ast_adapter.py`）：按 `(sha256, kinds)` 快取 AST Markdown 區段查詢結果，上限 512 筆。
  3. `begin_compile_cache_scope`（`compiler.py` / `_validation_cache.py`）：`CompileBundleCache` 快取完整編譯結果、基底狀態備忘（`_BaseStateMemo`）與磁碟驗證快取；`_validation_cache.py` 以條目寫入時間 `written_at_ns` 計 racy-clean（2 秒內強制雜湊）並對非 `module://` 檔案同步提供內容雜湊保護。

## 3. 多目標並聯、Liveness 不動點與兩階段 Frontmatter

- **共用輸出路徑分組並聯**：`_group_skills_dirs` 與 `_group_entry_projections` 按實體 `output_uri` 分組活躍宿主。當 `MacroEvalResult.per_target_values` 出現異值時，`_merge_target_values` 依 `active_targets` 順序去重：一般區段以 ` | ` 並聯，`table_row` 轉義為 ` \| ` 防表格裂欄，`link_destination` 僅取首位目標路徑；`@{if}` 區間則採寬鬆聯集首分支命中。
- **表格插槽緊密拼接（`builtins_macros.py`）**：`eval_macro_slot` 按 `above -> replace -> below` 匯聚分段，若相鄰兩段全數非空行皆以 `|` 起頭，自動改以單換行 `\n` 而非 `\n\n` 接合，維持連續 GFM 表格結構。
- **Liveness 不動點收斂（`_compile_all_tiers`）**：先針對全部 `SKILL.md` 執行 Pre-Stage-2 定界檢查（`has_frontmatter_delimiters`）與 Stage 2 展開，將展開後全空之技能剔除出 `live_skills`，反覆迭代（上限 `_MAX_LIVENESS_PASSES = 4`）直到 `live_skills` 集合穩定，再對存活技能進行嚴格 `parse_frontmatter` 校驗（`_parse_scalar` 拒絕未加引號之 `: ` 或尾端 `:` 以保障多宿主嚴格 YAML 1.1/1.2 相容性；`compiler` 另以 `_MAX_SKILL_DESCRIPTION_CHARS = 1024` 攔截過長或含 `<`/`>` 之 `description`）與 `rewrite_frontmatter_name` 無損改寫；凡 `trigger == "explicit"` 且該 `skills_dir` 群組全體目標皆宣告 `supports_disable_model_invocation=True` 者，經 `upsert_frontmatter_bool` 冪等注入 `disable-model-invocation: true`（多宿主共享目錄若含不支援目標則保守省略），最後才展開 `references/*.md`（附孤兒參考偵測）、`scripts/`（設可執行位元）、`assets/`、Tier 3 與 Tier 1。
- **五步前後綴正規化（`affix.py`）**：`resolve_effective_skill_names` 依序執行 kebab-case 驗證（`normalize_affix_token`）、單連字號正規化、防疊字拼接（`apply_skill_affix`）、二對一反向碰撞檢查，確保跨宿主名稱唯一且冪等。

## 4. 三層差量物化、短迴路與 `dev check` 記憶體覆寫

- **短迴路跳過編譯（`releaser._try_short_circuit_release`）**：非 `--force` / `--dry-run` 時，比對 `storage.local://agents-workflow/release_manifest.json` 之 `source_fingerprint`（含組態、已安裝模組、`SkillSpec.trigger`、`TargetSpec.supports_disable_model_invocation`、有效語系鏈與來源 URI 清單）與檔案 `size`/`mtime_ns`；針對距 `written_at_ns` 不足 2 秒（`_RACILY_CLEAN_WINDOW_NS`）的檔案與 `entry_inject` 宿主入口檔強制補算 SHA-256 確認區塊完整，全無異動即零編譯返回。
- **差量寫入與 `readonly` 隧道**：`materialize_workspace_bundle` 持 `agents-workflow:release` 鎖序列化執行：對下架產物做 `entry_inject` 軟剝離或 `delete_through_readonly` + `_prune_empty_parent_dirs` 時，若臨時擴張 `agents-workflow/readonly` 以覆蓋父目錄，必包覆 `try...finally` 確保異常後立即復原動態空間避免殘留鎖死；接著透過 `_sync_dynamic_spaces` 更新動態 `agents-workflow/readonly` 與 `agents-workflow/gitignore`（僅列單一受管技能子目錄與 `entry_copy`），最後透過 `write_text_through_readonly` / `write_bytes_through_readonly` 寫入異動檔並更新 manifest。自我卸載事件則呼叫 `cleanup_on_self_uninstall`。
- **`dev check` 外部驗證整合（`dev_validator.py` / `_cli_dtos.py`）**：為避免對選配模組 `dev` 產生硬匯入依賴，於 `_cli_dtos.py` 定義鏡像 DTO `DevCheckFinding`/`DevCheckValidatorInput`/`DevCheckValidatorOutput`，透過 `core.compile_contracts` 取得待檢模組未安裝源碼之 `tasks.index.json`，並以 `DonorCompileOverlay` 在記憶體依 `provenance` 剝除舊資產後套用該模組 `contributes/agents-workflow.json` 執行完整乾編譯與工作流 DAG 無環檢查。
