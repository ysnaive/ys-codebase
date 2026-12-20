# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 艙內自舉整備（真實母倉鏡像佈局與原生 2.0 CLI 閉環）  
> 建立日期：2026-12-20  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：Core 2.0 基座已進入穩定落地期，將展開 `ast 2.0` → `agents-workflow 2.0`（三模組）→ `knowledge-db 2.0` 的 Dogfooding 模組落地與最終主幹總遷移。為使 2.0 開發流程正規化上提，需先完成 `core_v2/` 艙內自舉整備：將 2.0 過渡期非常規檔案歸納至 `core_v2/_meta/`，並以 `./yscb` 作為 `yscb_root` 建立真實母倉鏡像（對齊大多數下游命名習慣，採 `yscb` 而非 `ys_codebase`），讓後續所有 2.0 模組開發改走原生 `python core_v2/yscb.py dev ...` 工具鏈閉環。
- **核心目標**：
  1. 歸納 2.0 非常規過渡檔案至 `core_v2/_meta/`（`ROADMAP.md`、`core_v2_wave2_addendum.md`、`R01_execution_orthogonal_research.md`、`handoff.md`、`sub_module_design/`、`verify_repo_meta.py`），使 `core_v2/` 頂層維持純淨的真實宿主專案鏡像。
  2. 將 `core_v2/source/` 遷移至 `core_v2/yscb/source/`，並建立標準 2.0 宿主組態 `core_v2/yscb.config.json`（`"yscb_root": "./yscb"`）與最小自引用組態 `core_v2/yscb/config/`。
  3. 修正 `core` 測試輔助（`_paths.py`、`_boot.py`）原本寫死 `CORE_SRC_ROOT.parents[1]`（假設 `core_v2/source/core` 兩層深度）的歷史遺留，改為向上解析定位 `yscb.py`，讓 `core` 測試於真實 `./yscb/source/core` 與 `dev test` 沙盒 `.yscb/.modules/core` 下零 hack 通過。
  4. 提供純標準庫、冪等、跨平台之 `core_v2/_meta/bootstrap_cabin.py` 自舉腳本與精簡操作指引 `core_v2/_meta/README.md`，使新環境或清除 `.modules/` 後可一鍵熱裝 `core` + `dev` 至 `core_v2/yscb/.modules/`，徹底淘汰臨時 scratch runner。
  5. 同步更新 `core_v2/_meta/verify_repo_meta.py`、`core_v2/_meta/ROADMAP.md`、根目錄 `ys_codebase/config/core/contribute.json` 與 `.gitignore`，確保 1.x `git` / `kdb` / `gdrive` 完整隔離 `core_v2/yscb/` 運行期產物。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 100% 復用 `core_v2/yscb.py`、`core 2.0`（含 `configurable/config.project.json.tmpl`）、`dev 2.0`（`dev create/check/build/test`）與 `verify_repo_meta.py`。
  - 僅新增薄層 `core_v2/_meta/bootstrap_cabin.py` 解決「`.modules/` 受 `.gitignore` 忽略且 `yscb/release/` 尚無 2.0 正式釋出包」的冷自舉雞生蛋問題，不重造任何打包、安裝或測試引擎。
- **邊界排除 (Explicitly Excluded)**：
  - **零觸碰 1.x 主幹業務代碼與受託管區**：嚴禁修改 `ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`、`AGENTS.md`、`.agents/**` 與 `.vscode/settings.json`（僅允許更新專案組態 `ys_codebase/config/core/contribute.json`、`.gitignore` 與 `plans/roadmap/TODO.md`）。
  - **不變更 `core_v2/yscb.py` 全域預設常數**：`DEFAULT_YSCB_ROOT_REL` 維持 `".yscb"`（僅修正 `_is_installed_core_healthy` 之 `@build` triple 比對缺陷，不改預設目錄名）；本倉鏡像 `core_v2/yscb.config.json` 顯式宣告 `"yscb_root": "./yscb"`。
  - **不在 `core_v2/` 建立第二套 AI 工作流帳本**：不建立 `core_v2/plans/` 或 `core_v2/.agents/`，計畫與檢索維持根目錄 1.x 單一真理直到 `ast` + `aw` + `kdb` 完成後總遷移。
  - **不包含下游業務模組實作**：`ast 2.0`、`agents-workflow 2.0`、`knowledge-db 2.0`、`vscode-support`、`gdrive-support`（已拍板放總遷移後）均屬後續獨立計畫。
- **架構影響範圍**：
  - 目錄搬移：`core_v2/source/` → `core_v2/yscb/source/`；`core_v2/{ROADMAP.md,core_v2_wave2_addendum.md,R01_execution_orthogonal_research.md,handoff.md,sub_module_design/,verify_repo_meta.py}` → `core_v2/_meta/`。
  - 測試路徑解耦：`core_v2/yscb/source/core/tests/{_paths.py,_boot.py}`。
  - 艙內組態與工具：`core_v2/yscb.config.json`、`core_v2/yscb/config/core/{config.project.json,contribute.json}`、`core_v2/_meta/{bootstrap_cabin.py,README.md,verify_repo_meta.py,ROADMAP.md}`。
  - 根目錄排除對齊：`ys_codebase/config/core/contribute.json`、`.gitignore`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 真實母倉鏡像與過渡檔歸納 (`core_v2/yscb/` + `core_v2/_meta/`)**：確認採子目錄型鏡像（`"yscb_root": "./yscb"`，對齊下游習慣改名 `yscb` 而非 `ys_codebase`），並將 6 項 2.0 過渡期非常規檔案集中收納於 `core_v2/_meta/`，讓 `core_v2/` 頂層與真實 2.0 宿主專案 1:1 對齊。
- **[P00:DR-02] 保留 `yscb.py` 預設常數不變 (`DEFAULT_YSCB_ROOT_REL = ".yscb"`)**：僅於本倉鏡像 `core_v2/yscb.config.json` 顯式指定 `"yscb_root": "./yscb"`，不更動 `core_v2/yscb.py` 預設值與任何 `Core 2.0` 公開 API / SDK（維持 57 / 38 零交集鎖定）。
- **[P00:DR-03] 修正 `core` 測試啟動器路徑解析**：將 `core/tests/{_paths.py,_boot.py}` 由寫死 `CORE_SRC_ROOT.parents[1]` 改為安全向上尋址 `yscb.py`（優先定位含 `yscb.py` 之祖先目錄，回退 `parents[2]`），根除舊 scratch runner 需將 `yscb.py` 複製一份進 `yscb_root` 才能跑測的隱性 hack。
- **[P00:DR-04] 冪等無噪音自舉 (`bootstrap_cabin.py`)**：自舉腳本先優雅停機既有艙內 Daemon（防 Windows 鎖檔）、自 `yscb/source/{core,dev}` 乾淨建置並熱裝至 `yscb/.modules/{core,dev}`（含產出真實 `tasks.index.json`）；常規重跑時若 `yscb.config.json` 版本未變則不改寫 `installed_at` 時間戳，杜絕無謂 `git status` 噪音。
- **[P00:DR-05] 1.x 根目錄隔離與總遷移路線定錨**：於根目錄 `ys_codebase/config/core/contribute.json` 與 `.gitignore` 精確排除 `core_v2/yscb/{.build,.cache,.mirror,.modules,.snapshots,.temp,.venv,config.local,storage.local}/` 與 `core_v2/yscb.config.local.json`；後續主線定錨為 `艙內自舉整備 → ast 2.0 → aw 2.0（三模組）→ kdb 2.0 → 乾淨總遷移 → vscode-support / gdrive-support`。
- **[P00:DR-06] 實機 Dogfooding 偏差授權擴充（三項內核小修）**：經開發者於實機阻斷討論後顯式授權一併納入本計畫修復：① `core/filesystem/storage/database.py` 唯讀池改採 `?mode=rw` + `PRAGMA query_only = ON`（OS 拒絕寫入時回退 `?mode=ro`）根治 `virtiofs` SQLite WAL `SIGBUS`；② `core_v2/yscb.py` `_is_installed_core_healthy()` 對齊 `matrix.py:2278` 允許 `exp_sv.is_build` 匹配同 `triple` 磁碟版號；③ 清算 `[TODO-39]`，全面移除殘留死碼 `@task(..., equivalence_fn=...)` 與 `compute_normalized_equivalence`（含 `sdk.md` / `runtime.md` / `ROADMAP.md` 同步與 `TODO.md` 銷帳）。

---

## 3. 開放議題與確認紀錄

- 所有五維度反詰掃描（復用、預設副作用、Daemon/Windows 拆卸冪等、跨切面不變量與顯式排除）均已收斂為 `[P00:DR-01]` ~ `[P00:DR-05]`；待開發者確認本 P00 規格與 Full Track 分流後即可推進（亦可直接 `/auto` 連續完成實作與測試）。
