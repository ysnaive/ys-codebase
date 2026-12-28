# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：完成 `agents-workflow` 專案雙層語系與編譯期自動編號引擎升級：① `AwConfig.language` 預設改為 `"auto"`（自動繼承 `core.locale` 並展開標準 BCP-47 回退鏈恆以 `"en"` 結尾），同步更新本倉 `core.locale` 為 `["zh-TW", "en"]` 與 `aw.language` 為 `"auto"`；② 實作 `templates/{lang}/<name>.tmpl.md` 多語系探測（依 BCP-47 鏈 → `en/` → 平鋪路徑相容）並確保 `markdown_verifier` 與 `builtins_plan_hooks` 完整支援雙語模板；③ 新增 `@{lang}(mode="tag|directive|chain")` 巨集並接入 `AgentsStandards.md` 自動注入互動與產物語言規範；④ 新增 `@{num}(group="", style="")` 類 LaTeX 編譯期自動編號巨集（於 Stage 1 與 Stage 2 `@{if}` 剪枝收斂後、`@{literal}` 還原前按各目標獨立計數，支援自動標題階層與 8 種樣式）；⑤ 同步更新三層快取、磁碟驗證快取與短迴路指紋。
- **關鍵設計取捨**：將 `@{lang}` 實作為獨立 Stage 2 巨集以保持 `locales/definition.json` 四宿主名詞方言純淨且支援任意 BCP-47 語系；將 `@{num}` 延後至 `_run_stage_batch` Stage 2 主迴圈收斂後、`literal_stash` 還原前單次遍歷，避免重複 AST 查詢與重複解析診斷；補強 `_dispatch_macro_batch` 使已安裝 donor 模組新增尚未部署之巨集 `@task` 時能正常乾跑。
- **驗證成果摘要**：`agents-workflow` 預設軌道全量測試 51/51 通過（0 failures, 0 errors, 0 skipped），`kdb docs check docs/agents-workflow --strict` 8 篇託管文檔 0 errors / 0 warns；依母計畫 `aw.batch` 預授權豁免中繼 UX 停靠並移交 `@gatekeeper` 執行 `@build` 熱部署與全倉編譯發布驗收。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/sdk.py` | Modify | `AwConfig.language` 預設改為 `"auto"` |
| `yscb/source/agents-workflow/agents_workflow/i18n.py` | New | BCP-47 展開、有效語系鏈解算、互動語言指令格式化與多語模板候選 URI 探測 |
| `yscb/source/agents-workflow/agents_workflow/autonum.py` | New | `@{num}()` 8 種樣式格式化、CommonMark fenced-block 感知標題階層與單檔後置編號 |
| `yscb/source/agents-workflow/agents_workflow/builtins_macros.py` | Modify | `BuiltinMacroContext.locale_chain`、`eval_macro_locale`/`skill` 採用有效鏈，新增 `eval_macro_lang` 與 `eval_macro_num` |
| `yscb/source/agents-workflow/agents_workflow/compiler.py` | Modify | 語系鏈與 `core` 組態指紋接線、模板多語探測、Stage 2 後置 `@{num}` 遍歷、`macro_lang` 派發與已安裝 donor 新巨集乾跑修復 |
| `yscb/source/agents-workflow/agents_workflow/releaser.py` | Modify | `_collect_source_uris` 與 `_compute_meta_fingerprint` 納入有效語系鏈與全體模板候選探測 URI |
| `yscb/source/agents-workflow/agents_workflow/_validation_cache.py` | Modify | `compute_validation_env_fp` 依有效語系鏈指紋化語系檔與鏈順序 |
| `yscb/source/agents-workflow/agents_workflow/packaging_cli.py` | Modify | `build_standalone_macro_context` 注入有效語系鏈 |
| `yscb/source/agents-workflow/agents_workflow/markdown_verifier.py` | Modify | 補充英文佔位符與英文 verdict 標籤白名單（`[PASSED]`、`[SKIPPED/WAIVED]` 等） |
| `yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py` | Modify | `run_prepare_revision` 優先讀取已發布模板並適配英文欄位；`_NO_DEFERRED_ONLY_RE` 支援英文措辭 |
| `yscb/source/agents-workflow/module_entry.py` | Modify | 註冊 `@task` `macro_lang` 與 `macro_num` |
| `yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 宣告 `lang` 與 `num` 內建巨集規格 |
| `yscb/source/agents-workflow/assets/standards/AgentsStandards.md` | Modify | 接入 `@{lang}("directive")` 與 `@{lang}()` 自動宣告互動與產物語言規範 |
| `yscb/source/agents-workflow/README.md` | Modify | 同步 `language` 預設值 `"auto"` 與 `@{lang}`/`@{num}` 能力摘要 |
| `yscb/config/core/config.project.json` | Modify | `locale` 更新為 `["zh-TW", "en"]` |
| `yscb/config/agents-workflow/config.project.json` | Modify | `language` 更新為 `"auto"` |
| `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` | Modify | 新增 BCP-47/模板/`@{lang}`/`@{num}` 與英文模板驗證測試並對齊 BCP-47 展開斷言 |
| `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py` | Modify | 新增雙語模板與快取失效契約測試、`@{num}` 剪枝與多目標隔離測試 |
| `docs/agents-workflow/compiler.md` | Modify | 同步 12 顆巨集、後置 `@{num}` 管線與 `i18n.py` 語系／模板探測與快取指紋設計 |
| `docs/agents-workflow/spec.md` | Modify | 同步 `language="auto"`、多語模板探測、`@{lang}` 與 `@{num}` 外部行為契約 |
| `docs/agents-workflow/reference.md` | Modify | 同步 `language="auto"` 組態預設值與 12 顆內建巨集查表 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/agents-workflow/{compiler,spec,reference}.md` | 已更新 | 已實讀受影響文檔，同步 `source_paths`、`last_updated`、語系繼承、多語模板與 12 巨集契約，並通過 `kdb docs check --strict` |
| **中觀 (`DESIGN_NOTES.md`)** | 免更 | 免更 | 已確認本次屬正向標準功能擴充，無反直覺相容妥協需新增歷史備忘 |
| **微觀 (Docstrings)** | `sdk.py`、`i18n.py`、`autonum.py`、`builtins_macros.py`、`compiler.py`、`releaser.py`、`_validation_cache.py` | 已更新 | 全部新增公開 API 皆具精確型別與 Docstring，零工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(agents-workflow): add BCP-47 locale inheritance, multi-lang templates, @{lang}, and post-pruning @{num}
```
