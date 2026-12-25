# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件依主計畫 `2026_12_25_1619_core_v2_grand_migration` 之 `sub_02_docs_promotion_and_meta_retirement` 授權啟動 `code.iterate` 流程：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行修訂上限。
- **強制底線**：全程維持零非註解 Python 邏輯異動（`ast.dump` 剝除 Docstring 後與 `HEAD` 零差異）、不觸碰下游使用者文檔（根目錄 `README.md`、`yscb/source/*/README.md`、`assets/usage_guide.md`）與 `.vscode/settings.json`，並留存 `_meta/verify_repo_meta.py` 供 `sub_03` 內化收尾。
- **授權範圍與目標**：將 `_meta/` 過渡設計規格去陳轉正為 25 篇 `knowledge-db` 納管系統知識庫文檔（`docs/`）並播種核心詞典；對六大模組及 `yscb.py` 執行純註解／Docstring 契約審計；移置 `bootstrap_cabin.py` 至 `scripts/`、退休已轉正之 `_meta/` 設計稿並同步 `AGENTS.md` 投影。

---

## 1. 短循環迭代紀錄 (Short-Cycle Iterations)

### [REV-01] 全域總覽、跨領域架構與 6 模組系統知識庫轉正（`docs/` 25 篇 + `kdb lexicon` 20 筆）
- **異動檔案**：`docs/README.md`、`docs/_project/{OVERVIEW,ARCHITECTURE}.md`、`docs/core/{README,foundation,filesystem,metadata,packaging,execution,surface,DESIGN_NOTES}.md`、`docs/dev/{README,toolchain,DESIGN_NOTES}.md`、`docs/ast/{README,engine,DESIGN_NOTES}.md`、`docs/knowledge-db/{README,governance,DESIGN_NOTES}.md`、`docs/agents-workflow/{README,compiler,plan_engine,coding_pack,DESIGN_NOTES}.md`、`yscb/storage/knowledge-db/lexicon.json`
- **變更摘要**：全面依真實源碼去陳轉正建立 25 篇具標準 YAML Frontmatter（`doc_type`、`status: "active"`、`source_paths`、`related_docs`、`last_updated: "2026-12-25"`）之託管知識庫文檔；剔除已退役 1.x `server`/`file-space`、移除之 BM25/ONNX/RRF 敘述與過時 `core_v2/` 路徑，校正 42 條 `dev check` 規則、14 組 Scheme B 標準掛載、57/44 SDK 匯出、純標準庫 Tier 0 `knowledge-db`、`CONDITIONAL` 清庫等級、`gated_allow_rules` 與 `agents-workflow` 2.0 真實契約；透過 `kdb lexicon add` 播種 9 筆專案詞條（與 11 筆模組貢獻詞條合併為 20 筆，零 `DN-XX`/`DR-XX`）。
- **實機驗證結果**：`python3 -O -B yscb.py kdb docs check --strict --cold` 輸出 `gen=266, 已檢核託管文檔=25, 未託管略過=115, errors=0, warns=0`；`python3 -O -B yscb.py kdb lexicon list --cold` 共 20 筆且零違規編號。

### [REV-02] 全倉生產源碼公開介面 Docstring 與註解審計（零邏輯變更）
- **異動檔案**：`yscb.py`、`yscb/source/core/core/foundation/__init__.py`、`yscb/source/core/core/filesystem/vfs/mount.py`、`yscb/source/core/core/metadata/config/__init__.py`、`yscb/source/core/core/metadata/contributes/aggregator.py`、`yscb/source/core/core/execution/runtime/services.py`、`yscb/source/core/core/surface/bootstrap/system_contracts.py`、`yscb/source/core/core/surface/sdk/client.py`、`yscb/source/dev/{sdk.py,dev/ast_rules.py,dev/checker.py,dev/sandbox_provisioner.py,dev/tester.py}`、`yscb/source/ast/{sdk.py,module_entry.py,ast_engine/engine.py,ast_engine/store.py,tests/test_l1_store_and_linker.py}`、`yscb/source/knowledge-db/{module_entry.py,knowledge_db/governance/frontmatter.py,knowledge_db/governance/checker.py,knowledge_db/store/repository.py}`、`yscb/source/agents-workflow/{sdk.py,agents_workflow/_vfs_cache.py,agents_workflow/builtins_macros.py,agents_workflow/builtins_plan_hooks.py,agents_workflow/compiler.py}`
- **變更摘要**：修正過時規則計數、掛載數量、表數、巨集／門禁數、Tier 0 定位與陳舊 `Gate 0`／`EC-04` 工單註解，補齊公開介面契約 Docstring；嚴格維持零邏輯 AST 變更。
- **實機驗證結果**：剝除全部 Docstring 之機械 `ast.dump` 比對 28/28 檔（含 `scripts/bootstrap_cabin.py`）`diffs=0`；`python3 -O -B yscb.py dev check --all --strict --cold` 6/6 模組全過（`fails=0, warns=0`）；`python3 -O -B -W error::ResourceWarning _meta/verify_repo_meta.py --launcher` 通過。

### [REV-03] `bootstrap_cabin.py` 移置 `scripts/`、退休過渡 `_meta/` 設計稿與同步 `AGENTS.md`
- **異動檔案**：新增 `scripts/bootstrap_cabin.py`（自 `_meta/bootstrap_cabin.py` 移置並僅修正路徑 Docstring）；刪除 `_meta/sub_module_design/`、`_meta/R01_execution_orthogonal_research.md`、`_meta/README.md`、`_meta/ROADMAP.md`、`_meta/core_v2_wave2_addendum.md`、`_meta/handoff.md`（保留 `_meta/verify_repo_meta.py` 供 `sub_03` 內化）；更新 `yscb/config/agents-workflow/snippets/project_role.md` 並重新編譯發布至 `AGENTS.md`。
- **變更摘要**：完成開發艙過渡設計稿退休與 Day-0 自舉腳本歸位，將 `project_role.md` 系統知識庫邊界收斂為正式 `docs/` 並透過 `aw compile` / `aw release --force` 同步宿主入口檔。
- **實機驗證結果**：`python3 -O -B scripts/bootstrap_cabin.py` 退出碼 0（`already seeded`）；`python3 -O -B yscb.py aw compile --cold` `warnings=0`；`python3 -O -B yscb.py aw release --force --cold` `written=91, warnings=0`；`_meta/` 僅餘 `verify_repo_meta.py`。

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

> **停靠守門**：高頻迭代進行中請保持下方核取方框為未勾選 `- [ ]`，可持續於 `§1` 遞增追加 `### [REV-XX]` 紀錄；待開發者明確確認高頻迭代結束後再勾選 `- [x]`，並執行 `python yscb.py aw plan check` 推進至 `code.p06` 進行全量 `REV-XX` 追溯驗收。

- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收
