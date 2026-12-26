---
name: dev-mod-kdb
description: 修改 yscb/source/knowledge-db/ 前必讀：涵蓋純標準庫隔離、選配 agents-workflow 降級、配置與模式開關、D1-D4 探針快取與 checkers 防死鎖、雙水位指紋分離、隱藏契約耦合及構建測試編排。觸發情境：編輯 yscb/source/knowledge-db/ 源碼、contributes、assets 技能或測試前。
---

# `knowledge-db` 模組開發攔截清單與架構紅線 (`dev-mod-kdb`)

修改 `yscb/source/knowledge-db/` 前必讀本頁與系統知識庫設計真理（總覽：`@{path}("kdb.docs://knowledge-db/README.md")`、規格：`@{path}("kdb.docs://knowledge-db/spec.md")`、設計：`@{path}("kdb.docs://knowledge-db/governance.md")`、查表：`@{path}("kdb.docs://knowledge-db/reference.md")`、防坑 ADR：`@{path}("kdb.docs://knowledge-db/DESIGN_NOTES.md")`）。完整本地開發閉環遵循 @{skill}("manual-yscb-dev")。

## 1. 組態、模式與派發開關 (`config.py`, `sdk.py`, `module_entry.py`)

- **`paths.docs` 與自訂／空 `docs_root`**：`kdb.docs://` 綁定 `KnowledgeDBConfig.paths`（預設 `project://docs`）；`docs_root` 僅在 `scheme == "project"` 時取 `rel_path.strip("/")`（否則為 `""`），且必同時透傳至 `DocCheckHookRequest.docs_root` 與 `_compute_docs_check_policy_hash`。
- **`--strict` 雙升級契約**：`docs check --strict` 必同時將 `D4_STALE_MEMBER_REF` 與所有下游 `CUSTOM_RULE` 之 `WARN` 升級為 `ERROR`；`gate_sync_docs` 則固定以 `strict=False` 執行（`ERROR` 阻斷 `FAIL`；`0 ERROR` 但有 `WARN` 時仍 `PASS` 並於 `summary` 透傳前 5 筆預覽與 `issues` 附 `severity="WARN"`）。
- **`max_rendered_issues` 與摺疊開關**：預設 `25` 筆 + `4,500` 字元預算僅作用於呈現層（亦為 `_docs_check_cache` 鍵之一），嚴禁提早跳出檢核迴圈；`docs list` 僅在未指定 `path_prefixes` 且未附 `--full` 時逾 30 篇自動按目錄摺疊，且必置頂 `has_header_error=True` 列；指定 `--status` 時必略過 `unmanaged_docs`。
- **`DispatchMode` 與鎖分級**：`clean` 為 `COLD_ONLY` + `CONDITIONAL` + `PREEMPT`（`kdb:db`）；`bg_sync` / `bg_sync_exec` 為 `DAEMON_ONLY`；`status` / `means` / `lexicon_list` 為零鎖 `PARALLEL`。

## 2. 隱性耦合與雙層協同演化

- **憲法級 `contributes/*.json` 約束（`TestKdbConstitutionalAudit`）**：`contributes/knowledge-db.json` 必保持 `spaces: ["/docs"]`、`doc_types: []`、無 `space_weights`、基底 `lexicon` 不含 `ScopedVfs`；`contributes/agents-workflow.json` 的 `inserts` 嚴禁硬編碼 `yscb kdb `、`@{literal.begin}()@{task}("knowledge-db.search")@{literal.end}()` 或 `@{literal.begin}()@{skill}("knowledge-db")@{literal.end}()`。
- **巨集與參考檔連動**：`assets/*_guide.md` 與 `assets/skills/**` 之 `@{literal.begin}()@{task}(...)@{literal.end}()` 須用精確底線任務 ID（如 `knowledge-db.lexicon_add`、`knowledge-db.lexicon_set`）；`kdb.sync-docs` 的 `refs.docs` 綁定 `skill://manual-kdb/references/doc-governance-guide.md`，搬移須同步更新。
- **計畫檔掃描耦合**：`gate_sync_docs` 依 `_PLAN_DOC_CANDIDATES` 與 `_PLAN_AUTO_MD_RE`（`^P\d{2}-\d{2}_auto\.md$`）掃描 `req.plan_dir` 推導受波及 `source_paths`；若上游變更計畫檔命名須同步評估。
- **雙層文檔同步**：異動 CLI、組態、擴充點或 SDK 時，必同步對齊 `docs/knowledge-db/{spec,reference,governance,DESIGN_NOTES}.md` 與隨包 `yscb/source/knowledge-db/{README.md,assets/*_guide.md}`。

## 3. 純標準庫隔離與選配依賴邊界

- **Tier 0 純標準庫紅線**：`manifest.json` 必維持 `pip_dependencies: {}` 且無 `venv_group`；嚴禁重新引入 BM25 / ONNX / 向量或複寫 `symbols` 表（Schema v4 僅存 `file_spaces`、`managed_docs`、`unmanaged_docs`）。
- **禁用符號守門**：`knowledge_db/**/*.py`、`module_entry.py`、`sdk.py` 嚴禁出現 `SPACE_UPDATED_EVENT`、`pickle`、`os.environ`、`pathlib.Path`、`threading.Lock`、`# type: ignore`；僅可依賴 `core.surface.sdk` 與 `yscb.ast.sdk`。
- **選配 `agents-workflow` 隔離**：所有 `yscb.agents_workflow.sdk` 匯入一律收斂於 `knowledge_db/entry_dtos.py` 的 `try/except ImportError` Fallback DTO（受 `test_optional_agents_workflow_fallback_loadable` 驗證），嚴禁他處裸匯入。
- **`standards-docs` 領域無關純度**：本模組持有 `kdb.docs://`、`/docs`、`standards-docs` 與 `STANDARDS_DOCS_DOMAIN_GUIDES` 插槽，嚴禁內嵌 `coding.*` 分類；`assets/skills/` 提及選配模組必以條件編譯守門包覆：`@{literal.begin}()@{if.begin}(module="agents-workflow-coding")...@{if.end}()@{literal.end}()`、`@{literal.begin}()@{if.begin}(module="agents-workflow")...@{if.else}()...@{if.end}()@{literal.end}()`。

## 4. 鎖、探針快取、事件序與平台限制

- **`checkers` `lock=None` 防死鎖**：`docs_check` 與 `gate_sync_docs` 均持 `kdb:db` 鎖派發下游 `checkers`；任何 checker `@task` 必宣告 `lock=None` 且嚴禁回呼持 `kdb:db` 鎖任務，僅讀取 `DocCheckHookRequest`。
- **探針快取與 `checkers` 隔離**：`_docs_check_cache`（4 筆 FIFO `DocsCheckCacheEntry`）僅快取純 `D1`–`D4` 報告與 VFS/AST 探針（含 2s `_RACY_CLEAN_WINDOW_NS` 雜湊與 `ast_relink_mode == "noop"`）；`_run_enabled_checkers_and_merge` 必於快取判定**之後**執行，`watermark_stamped` 於合併後決定。
- **雙水位指紋分離**：`WM_CONFIG_HASH`（`compute_config_hash`）**僅含 `effective_spaces`**（控管 SQLite 重建）；`WM_LAST_DOCS_CHECK_SIG`（`_compute_docs_check_policy_hash`）含 `spaces + docs_root + doc_types + enabled checkers` 及非純 `plans` 空間 `(space_gen, merkle_root)`（控管 `gate_sync_docs` 快通，僅當 `/plans` 無 `managed_docs` 時排除）。
- **單向事件與掃描去重**：`bg_sync`（`lock=None`）僅訂閱 `AST_INDEX_UPDATED_EVENT` 折疊過濾後派發 `bg_sync_exec`（`lock="kdb:db"`, `scan_spaces=False, sync_ast=False`）；`sync_docs_workspace` 僅對精確命中 `ast_scanned_spaces` 者略過 `ctx.spaces.scan`；`clean_space` 須以 `NOT EXISTS` 做多空間引用計數回收並清空 `_docs_check_cache`。

## 5. 靜默 API 與安全契約不變量

- **`means` 零退出碼**：`MeansOutput` 僅繼承 `HumanRenderable`（嚴禁 `ExitCodeProvider`），查無術語恆回傳 `0` 保全 `&&` 管線；僅 0 參數拋出 `CODEC_VALIDATION_FAILED`。
- **`checkers` Fail-Closed**：啟用中 checker 缺 `task`、拋錯或非 `ok` 一律合成 `CUSTOM_RULE` `ERROR`（`rule_id="checker_error:<id>"`），絕不靜默放行。
- **詞典與 `D4` 邊界**：`validate_lexicon_term_allowed` 拒寫空白與 `DN-XX`/`DR-XX`；`lexicon_remove` 保護唯讀基底詞條；`deprecated`/`archived` 僅檢 `D1`；`D4` 過濾 `_FILENAME_EXTS`、`#L10-L20` 與目錄重複同名型別，64 種子 `AST_TRAVERSE_EDGES_REF` 遇 `truncated` 退化單種子。
- **套件契約檔紀律**：`manifest.json` 受 `readonly` 鎖保護（嚴禁手改 `version`）；嚴禁將 `tasks.index.json`、`config.schema.json`、`contributes/_schema.json` 寫入源碼目錄（觸發 `STALE_CONTRACT_ARTIFACT`）。

## 6. 構建、測試與發布編排順序

1. **驗證閉環**：`@{task}("dev.check") knowledge-db --strict` → `@{task}("dev.test") knowledge-db`（Linux `virtiofs` 環境附加 `-j 2` 防 WAL 競態；`dev test` 內建沙盒同步，免先跑 `dev build`）。
2. **技能與貢獻編譯順序**：凡異動 `assets/skills/`、`assets/*_guide.md` 或 `contributes/agents-workflow.json`，必先 `@{task}("dev.build") knowledge-db && @{task}("core.install") knowledge-db@build --force`，再執行 `@{task}("agents-workflow.compile_cmd")`（0 Errors / 0 Warnings）與 `@{task}("agents-workflow.release_cmd")`。
3. **跨模組契約原子切換**：異動 `sdk.py`、`kdb.docs://`、`DocCheckHookRequest`/`Result` 或 `STANDARDS_DOCS_DOMAIN_GUIDES` 時，須連同下游 `agents-workflow-coding` / `agents-workflow` 同步打包安裝 `@build`。

## 常見踩坑指南 (Gotchas)

- **將 `doc_types` 或 `checkers` 混入 `WM_CONFIG_HASH`**：會導致切換規則時無故觸發整座 `index.db` 全量重解析；規則與 `docs_root` 僅屬於 `WM_LAST_DOCS_CHECK_SIG`。
- **將 `kdb.sync-docs` 簡化為單段直通**：`docs check` 0 ERROR 不代表自然語言正文未過時，首次 `pending` 必停靠 `NOT_STARTED` 要求實讀候選文檔。
- **在 `dev-mod-kdb` 或技能文檔裸寫巨集範例**：凡說明用途之 `@{literal.begin}()@{fn}(...)@{literal.end}()` 未包覆 `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()` 將導致 `aw compile` 失敗。
