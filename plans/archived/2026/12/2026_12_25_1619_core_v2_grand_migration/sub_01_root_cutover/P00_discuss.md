# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_01_root_cutover  
> 建立日期：2026-12-25  
> 所屬主計畫：2026_12_25_1619_core_v2_grand_migration  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於當前 `core_v2` 分支完成 YS-Codebase 2.0 根目錄原子總遷移（1.x 已由本機 `legacy/1.x` 分支封存、`main` 維持不動），扶正 `core_v2/` 成為專案根目錄唯一主體，引擎目錄統一採 `./yscb/`，並於切換後原地將本遷移傘計畫接軌為 2.0 `plan.md` 格式。
- **核心目標**：
  1. **目錄與啟動器扶正**：將 `core_v2/yscb/`、`core_v2/yscb.py`、`core_v2/yscb.config.json`、`core_v2/_meta/` 上移至倉庫根目錄，徹底清空 1.x `ys_codebase/`、1.x `docs/`、1.x `.agents/` 與過渡容器 `core_v2/`。
  2. **規則、技能與組態遷移**：
     - 遷移根目錄 `AGENTS.md §4`（單次寫檔 ≤ 150 行、`Honest-but-Buggy` 基準）與改寫版 2.0 `devcontainer` 防呆指引至 `yscb/config/agents-workflow/snippets/`，退役 `§5` 雙軌過渡紅線。
     - 將 1.x `bump-revision` 專案技能改寫語意與名稱（對應 2.0 `dev bump` / `dev release` / `install --force` 與 `[GATED]` 授權機制）後移入 2.0 `yscb/config/agents-workflow/`。
     - 更新 `yscb/config/agents-workflow/snippets/{project_role.md,testing_guide.md}` 與 `_meta/{verify_repo_meta.py,bootstrap_cabin.py}` 去除 `core_v2/` 路徑前綴。
     - 以 `python3 yscb.py gitignore sync` 與 `aw compile && aw release --force` 於根目錄生成乾淨的 2.0 `.gitignore`、`.agents/` 與 `AGENTS.md`（並補齊 `yscb/release/**/*.zip` 等防誤提交規則）。
  3. **歷程與資產收斂**：
     - `CHANGELOG.md` 以 2.0 全新開篇，底部僅保留封版 1.x 概觀。
     - `plans/archived/` 作為開發歷程 SSOT 完整保留；盤整 `plans/roadmap/TODO.md` 與 `plans/roadmap/*.md`，移除已在 2.0 落地／失效條目，保留有效項目並新增 `agents-workflow-session-audit` 路線圖條目。
  4. **計畫帳本格式接軌**：根目錄切換並驗證通過後，將 `plans/2026_12_25_1619_core_v2_grand_migration/` 原地轉為 2.0 `plan.md` 主帳本（納入 `sub_01` 完成紀錄與待推進之 `sub_02` / `sub_03`），使根目錄 2.0 `python3 yscb.py aw plan status` 與 `aw plan check` 一次通過。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 100% 復用既有 2.0 六大核心模組（`core`、`dev`、`ast`、`knowledge-db`、`agents-workflow`、`agents-workflow-coding`）與 `yscb/config/*/config.project.json`（均已無 `core_v2/` 硬編碼）。
  - 復用 `yscb.py gitignore sync`、`aw compile`/`aw release`、`bootstrap_cabin.py` 與 `verify_repo_meta.py`，零新增底層基礎設施。
- **邊界排除 (Explicitly Excluded)**：
  - 不改寫 2.0 內部 `docs/`、不內化 launcher/Py3.11 守門進 `dev check`、不提前移除 `_meta/`（均歸屬 `sub_02`）。
  - 不補齊下游 UX 隨附手冊守門與完整根目錄 `README.md` 重寫（歸屬 `sub_03`；`sub_01` 僅維持不動或做最小過渡提示）。
  - 不移植 `vscode-support` / `gdrive-support`、不改寫 `.github/workflows/` CI、不修改 `.vscode/settings.json`、不合併 `main`、不 `git push`。
- **架構影響範圍**：倉庫根目錄拓撲、`./yscb/`、`_meta/`、`.gitignore`、`AGENTS.md`、`.agents/`、`CHANGELOG.md`、`plans/roadmap/` 與本遷移傘計畫帳本格式；2.0 模組業務源碼零語意變更。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 1.x 封存與分支邊界**：已自 `main`（`b9ba470`）建立本機封檔分支 `legacy/1.x`；本子計畫所有異動嚴格鎖定於 `core_v2` 分支，不觸及 `main` 與遠端。
- **[P00:DR-02] 引擎目錄與 1.x 退場**：根目錄統一採 `./yscb/`（`"yscb_root": "./yscb"`）；`sub_01` 徹底移除 `ys_codebase/`、1.x `docs/` 與 1.x `.agents/`，無須保留雙軌相容層。
- **[P00:DR-03] 拆卸與切換順序（生命週期冪等性）**：切換目錄前必先停止 1.x / 2.0 背景 Daemon（避免殘留 PID/socket/SQLite WAL 指向已刪除 `core_v2/`），先清空舊 `.agents/` 再執行根目錄 2.0 `aw compile && aw release --force`，確保零 1.x 殘留技能混入。
- **[P00:DR-04] 隱性副作用防呆（`.gitignore` 與 `docs/` 缺席）**：
  - `core_v2/.gitignore` 尚未包含 `/yscb/release/**/*.zip` 與 `/yscb/release/yscb.py{,.sha256}` 排除規則；切換時須同步確保本地打包 `.zip` 不被 Git 追蹤。
  - 1.x `docs/` 移除後，確認 `kdb`（僅掛載 `project/module_source`）與 `aw`（`paths.docs: project://docs`）於 `docs/` 暫缺狀態下皆能乾淨通過所有檢核。
- **[P00:DR-05] `plans/` 保留與原地接軌**：`plans/archived/` 完整保留；`plans/roadmap/TODO.md` 僅保留仍成立之 `TODO-01`/`19`/`20`/`32`（核銷已於 2.0 解決之 `TODO-02`/`21`/`26`/`27`/`28`/`40`），`plans/roadmap/*.md` 移除已落地之 `ast_compile_pipeline_and_kdb_doc_governance.md` 與 `declarative_track_schema_and_domain_packs.md` 並新增 `agents_workflow_session_audit.md`；切換完畢原地轉為 2.0 `plan.md`。

---

## 3. 開放議題與確認紀錄

- **[OPEN-01 已確認 → `[P00:DR-06]`]** 2.0 專案發布技能定名為 **`release-modules`**（`/release-modules`），改寫為 2.0 `dev bump` → `dev release` → `install --force` 與 `aw release` 流程。
- **[OPEN-02 已確認 → `[P00:DR-07]`]** `sub_01` 於根目錄 `README.md` 頂部加上簡短 2.0 遷移過渡橫幅（指明 2.0 入口 `./yscb/` 與完整重寫將於 `sub_03` 完成）。
- **[OPEN-03 已確認 → `[P00:DR-08]`]** 同意 `[P00:DR-05]` 盤整清單：`TODO.md` 保留 `01/19/20/32` 核銷其餘 6 項；`plans/roadmap/` 退役 2 份已落地藍圖並新增 `agents_workflow_session_audit.md`。
