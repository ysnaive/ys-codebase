# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件依主計畫 `2026_12_25_1619_core_v2_grand_migration` 之 `sub_03_downstream_ux_docs_and_checker` 授權啟動 `code.iterate` 流程：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行修訂上限。
- **強制底線**：全程遵循 `dev` 零模組硬編碼原則（DN-02）、`Honest-but-Buggy` 基準與單次寫檔 ≤ 150 行上限；嚴禁觸碰既有未提交之 `.vscode/settings.json`，並於移除 `_meta/` 前確保啟動器與 Python 3.11 守門 100% 內化至 `dev check` 與 `core/tests`。
- **授權範圍與目標**：補齊 `dev check` 下游文檔守門與工作區啟動器靜態審計（42 → 46 條規則）；將 `_meta/verify_repo_meta.py --launcher` 完整遷移至 `yscb/source/core/tests/test_launcher_audit.py`；補齊／重寫根目錄與 6 大模組下游 `README.md` 並修正 `ast`/`knowledge-db` 過時 `[GATED]` 標註；徹底刪除 `_meta/`、熱部署 `@build` 模組並同步 `aw release`。

---

## 1. 短循環迭代紀錄 (Short-Cycle Iterations)

### [REV-01] 擴充 `dev check` 46 條守門規則、工作區啟動器靜態審計與 `docs/dev/` 同步
- **異動檔案**：`yscb/source/dev/dev/ast_rules.py`、`yscb/source/dev/dev/checker.py`、`yscb/source/dev/dev/scaffold.py`、`yscb/source/dev/dev/testing/fixtures.py`、`yscb/source/dev/tests/test_checker.py`、`yscb/source/dev/tests/test_scaffold.py`、`yscb/source/dev/tests/test_builder.py`、`yscb/source/dev/tests/test_release.py`、`yscb/source/dev/tests/test_progress.py`、`docs/dev/README.md`、`docs/dev/toolchain.md`、`docs/dev/DESIGN_NOTES.md`
- **變更摘要**：於 `KNOWN_RULE_IDS` 新增 `PY311_FSTRING_BACKSLASH`、`MODULE_README_MISSING`、`DOCS_INTERNAL_TAG_POLLUTION`、`LAUNCHER_STATIC_VIOLATION` 共 4 條規則（總計 46 條）；擴充 `DOCS_PATH_POLLUTION` 攔截 `ys_codebase/source/` 與 `_meta/sub_module_design/`；以純 `ScopedVfs` 實作 `check_workspace_launcher()` 於 `dev check --all` 輸出 `workspace-launcher` 報告（零模組 ID 硬編碼）；讓 `dev create` 與測試夾具自動生成有效 `README.md`；補齊正負向單元測試並同步 `docs/dev/`（新增 `DN-08`）。
- **實機驗證結果**：`python3 -O -B yscb.py dev check dev --strict --cold` 通過（`files=29, contract=ok, fails=0, warns=0`）；`python3 -O -B yscb.py kdb docs check docs/dev --strict --cold` 通過（`已檢核託管文檔=3, errors=0, warns=0`）。

### [REV-02] 遷移啟動器執行期元稽核至 `core` 測試並建立 `core/README.md`
- **異動檔案**：`yscb/source/core/tests/test_launcher_audit.py`、`yscb/source/core/README.md`
- **變更摘要**：將 `_meta/verify_repo_meta.py --launcher` 全套稽核（純標準庫匯入、無可變全域／類屬性與頂層匯入紀律、零未使用私有符號、執行期 `get_type_hints`/`self.<attr>`/呼叫參數個數檢查、`yscb.py` 與 `scripts/bootstrap_cabin.py` Python 3.11 f-string 相容檢查及負向違規斷言）遷移為 `TestLauncherAudit`（6 支測試）；撰寫下游導向 `yscb/source/core/README.md`（涵蓋 CLI 速查、2×2 組態、四級權限與可編譯之 `core.surface.sdk` 最小模組範例）。
- **實機驗證結果**：`python3 -O -B yscb.py dev check core --strict --cold` 通過（`files=132, contract=ok, fails=0, warns=0`）；`yscb/source/core/README.md` 最小範例實機編譯執行通過。

### [REV-03] 補齊／重寫 5 大生態模組下游 `README.md` 並校正 `ast`/`kdb` 清庫權限標註
- **異動檔案**：`yscb/source/dev/README.md`、`yscb/source/ast/README.md`、`yscb/source/ast/contributes/agents-workflow.json`、`yscb/source/knowledge-db/README.md`、`yscb/source/knowledge-db/contributes/agents-workflow.json`、`yscb/source/agents-workflow/README.md`、`yscb/source/agents-workflow-coding/README.md`
- **變更摘要**：新增 `dev`、`agents-workflow`、`agents-workflow-coding` 下游 `README.md`，全面重寫陳舊之 `ast/README.md`（13 指令、12 `TaskRef`、真實 BFS 走訪）與 `knowledge-db/README.md`（純標準庫 Tier 0，徹底移除已淘汰 BM25/ONNX/RRF/`kdb search`/`kdb model`）；將 `ast` 與 `knowledge-db` 之 `contributes/agents-workflow.json` 內 `clean` 標註由 `[GATED]` 修正為真實 `[CONDITIONAL]`（`COLD_ONLY`）。
- **實機驗證結果**：5 模組下游 `README.md` 零違規內部標籤或舊版路徑污染；`dev check {dev,ast,knowledge-db,agents-workflow,agents-workflow-coding} --strict --cold` 5/5 通過（`fails=0, warns=0`）。

### [REV-04] 根目錄 `README.md` 2.0 全面重寫、徹底刪除 `_meta/` 並完成 `@build` 熱部署與 `aw release` 同步
- **異動檔案**：`README.md`、刪除 `_meta/verify_repo_meta.py` 與整個 `_meta/` 目錄、同步投影 `.agents/skills/manual-yscb-cli/SKILL.md` 等物化檔案
- **變更摘要**：移除根目錄 `README.md` 過渡遷移警示與全部 1.x 內容，重寫為 YS-Codebase 2.0 正式入口手冊（Python 3.11+、6 核心模組、2.0 架構圖、`./yscb/` 拓撲、5 分鐘上手與 `scripts/bootstrap_cabin.py`、4 宿主目標、6 模組 CLI 與四級權限守門）；徹底移除 `_meta/`；對 `dev`/`ast`/`knowledge-db` 執行 `dev build` 與 `install @build --force` 熱部署，再跑 `aw compile` 與 `aw release --force` 使 `.agents/skills/manual-yscb-cli/SKILL.md` §5 同步為 `[CONDITIONAL]`。
- **實機驗證結果**：`test ! -d _meta` 通過；`python3 -O -B yscb.py dev check --all --strict --cold` 7/7 通過（含 `workspace-launcher`，`fails=0, warns=0`）；`python3 -O -B yscb.py kdb docs check --strict --cold` 通過（`gen=292, 已檢核託管文檔=25, 未託管略過=122, errors=0, warns=0`）；`python3 -O -B yscb.py aw compile --cold` `warnings=0`。

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

> **停靠守門**：高頻迭代進行中請保持下方核取方框為未勾選 `- [ ]`，可持續於 `§1` 遞增追加 `### [REV-XX]` 紀錄；待開發者明確確認高頻迭代結束後再勾選 `- [x]`，並執行 `python yscb.py aw plan check` 推進至 `code.p06` 進行全量 `REV-XX` 追溯驗收。

- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收
