# 當前進度與暫停交接現場 (Handoff Context)

> 暫停時間：2026-12-22 10:14  
> 所屬計畫：2026_12_22_0556_knowledge_db_v2/sub_06_full_stack_ab_regression_benchmark  
> 當前所在階段：REV-01 全棧雙模沙盒佈建與預熱準備 (狀態: In Progress / Blocked on `ast` 2.0 `linker.py` O(E×S) bottleneck)  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 現場已完成事項
- [x] 開立 `sub_06_full_stack_ab_regression_benchmark`（Revision 模式，`revision_log.md` + `changelog.md`）並將母傘 `umbrella_overview.md` 標記為 `In Progress`。
- [x] 完成可重複建置腳本 `/home/developer/.gemini/antigravity/brain/75ad51b7-96a8-4547-8087-c49fcde01706/scratch/build_sub06_fullstack_sandboxes.py`（已修補 v2 ONNX 路徑為 `yscb/storage.local/knowledge-db/models`）。
- [x] 完成 `/workspace/_ab_yslib_v1`（Control：v1 5 模組全棧 `core`+`server`+`ast`+`knowledge-db`+`agents-workflow`）於 `yslib.net @ 7a7e6611` 佈建（68 產物、乾淨基線 commit）、全量 AST+BM25 建置完成（`38,476` 符號 / `2,709` 檔 / `172` 份 `docs`）；ONNX 向量背景 Worker（PID `3317065`）持續嵌入中（暫停時已達 `23,552/38,476` = `61.2%`）。
- [x] 完成 `/workspace/_ab_yslib_v2`（Treatment：v2 5 模組全棧 `core`+`ast`+`agents-workflow`+`agents-workflow-coding`+`knowledge-db`）於 `yslib.net @ 7a7e6611` 佈建（75 產物 / 25 Skills / 0 Warnings、4 個 `.venv`、`BAAI/bge-small-zh-v1.5` 本地權重驗證 `ready`、對等 6 空間與 `doc_types: ["hub", "spec"]`）。

---

## 2. 現場未完成 / 進行中待辦
- [ ] **上游阻塞修復（待開發者指示後續作業）**：修復 `core_v2/yscb/source/ast/ast_engine/linker.py` 兩處大型 C# 倉庫 $O(E \times S)$ / $O(I \times F)$ 連結器瓶頸後，重建安裝 `ast@build` 並同步覆蓋 `/workspace/_ab_yslib_v2/yscb/.modules/ast/`。
- [ ] **清除 `_ab_yslib_v2` 基線 git 殘留追蹤**：初次建置腳本曾誤將舊路徑 `yscb/.storage.local/knowledge-db/models/` 納入基線 commit（已物理移至 gitignored 的 `yscb/storage.local/knowledge-db/models/`）；續跑前執行 `git -C /workspace/_ab_yslib_v2 rm -r --cached yscb/.storage.local && git -C /workspace/_ab_yslib_v2 commit --amend --no-edit` 確保 `git status` 100% 乾淨。
- [ ] **完成雙邊預熱收尾**：確認 `_ab_yslib_v1` 向量達 `100%` 並關閉 v1 `server`（`yscb.py server stop`）；於 `_ab_yslib_v2` 執行 `yscb.py --cold ast sync && yscb.py --cold kdb index && yscb.py --cold kdb status && yscb.py --cold kdb docs check`，驗證雙邊搜尋冒煙通過並更新 `revision_log.md` `REV-01`。
- [ ] **後續階段（REV-01 完成後）**：執行 Layer A（`SYS-1` 15 題黃金檢索品質/延遲對標 + `SYS-2` 鏈式同步/Echo 抑制/172 份文檔治理壓測），並產出 Layer B 三題真實歸檔脫敏題本與 100 分尺。

---

## 3. 踩坑與注意事項 (Gotchas & Blockers)
- [WARN] **`ast` 2.0 `linker.py` 大倉效能爆炸（本輪核心阻塞）**：2,709 檔 / 38,476 符號的 `yslib.net` 觸發 `v2 ast sync` 單核 90% CPU 卡逾 5 分鐘且零 DB 寫入，已確認兩處全表線性掃描（均已停掉 worker 無殘留行程）：
  1. `core_v2/yscb/source/ast/ast_engine/linker.py:722-725`（Pass 4 Tier 4）：所有未命中之點分隔呼叫（BCL / 外部呼叫數十萬條）逐條遍歷 `idx.sym_by_id.values()`（38,476 符號）做 `.endswith()`。
  2. `core_v2/yscb/source/ast/ast_engine/linker.py:282, 310-316`（Pass 2 `_resolve_module_file`）：每條外部 `using System.*` 重複 `sorted(idx.file_set)` 並掃描 2,709 檔 × 全副檔名。
- [WARN] **v1 `server` 120s 靜默超時坑**：v1 `knowledge-db index` 在 `server` 熱派發下跑 38k 向量會被 120s worker stall 回收；需靠背景 `knowledge-db-worker` 或暫停 `server` 完成 100% 嵌入，預熱完畢務必 `server stop` 避免鎖殘留。
- [WARN] **Core 2.0 `storage.local://` 路徑無前導點**：映射為 `yscb/storage.local/`（非 v1 之 `.storage.local/`）。
- [WARN] **零觸碰紅線**：嚴禁修改 `.vscode/settings.json` 及 1.x 主線；母倉目前僅有 `umbrella_overview.md` 與 `sub_06/` 未提交變更。

---

## 4. 上下文交接 (Compressed Task Context)
- **已與開發者拍板之 `sub_06` 實驗定案**：
  1. **單一基線**：`yslib.net @ 7a7e6611`（2026-12-09，172/172 份真實 Frontmatter 文檔，三題 0 檔案重疊、免重置同沙盒連跑）。
  2. **Layer A（自動腳本壓測）**：`SYS-1`（15 題黃金查詢 Recall@5 / MRR / 延遲 / 字元精簡度）+ `SYS-2`（`PollingDirectoryWatcher` + `core->ast->kdb` 事件摺疊、Echo 抑制、Stage 2 前景降級 BM25、172 份真實文檔 `kdb docs check`）。
  3. **Layer B（真實歸檔計畫無偏誤歷史重演・延續輕量低耗模型）**：
     - **`FS-1`（調研・單回合・0 改碼）**：`2026_12_09_1757_input_system`（`a006e99d` 等，`Input`/`Viewport`/`UITK`，`code.research` 止於 `R01` 裁決卡）。
     - **`FS-2`（功能・固定兩回合至 P07）**：`2026_12_09_1315_perf_monitor_hierarchy_and_window_stats`（`bbccf7fc`，26 檔含 3 份 `docs/`，Turn 1 `/auto` 至 `P06` 停靠 → Turn 2 固定單句簽核詞穿過 `kdb.sync_docs → P07`）。
     - **`FS-3`（效能重構・單回合直通 P07）**：`2026_12_09_1150_text_shape_and_skia_perf`（`3924e0b9`，24 檔含 2 份 `docs/`，`/auto` 單發預授權直通結案）。
- **關鍵檔案與行號座標**：
  - 效能阻塞點：`core_v2/yscb/source/ast/ast_engine/linker.py`（`_WorkspaceIndex` L74-L115、`_resolve_module_file` L282 & L310-L316、`_resolve_single_edge` Tier 4 L722-L725）。
  - 沙盒建置腳本：`/home/developer/.gemini/antigravity/brain/75ad51b7-96a8-4547-8087-c49fcde01706/scratch/build_sub06_fullstack_sandboxes.py`。
  - 計畫檔案：`plans/2026_12_22_0556_knowledge_db_v2/sub_06_full_stack_ab_regression_benchmark/{revision_log.md,changelog.md}`。

---

## 5. 下一次接手時的第 1 步 (Immediate Next Action)
- 待開發者完成上游 `ast` 2.0 `linker.py` 效能修復（重建安裝 `ast@build`）後，第一動先將新版 `core_v2/yscb/.modules/ast` 同步覆蓋至 `/workspace/_ab_yslib_v2/yscb/.modules/ast`，修正 `_ab_yslib_v2` 基線 git（`git rm -r --cached yscb/.storage.local && git commit --amend --no-edit`），接著執行 `cd /workspace/_ab_yslib_v2 && python3 -O -B yscb.py --cold ast sync && python3 -O -B yscb.py --cold kdb index && python3 -O -B yscb.py --cold kdb docs check`，並確認 `_ab_yslib_v1` 向量已達 100% 且執行 `yscb.py server stop` 後回填 `REV-01`。
