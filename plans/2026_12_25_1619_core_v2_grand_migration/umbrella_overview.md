# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：core_v2_grand_migration  
> 建立日期：2026-12-25  
> 計畫狀態：In Progress  
> Umbrella 模式：Incremental (增量演進型)  
> 模型：Gemini Neon (High)  
> 模板版本：v1.2  

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：於當前 `core_v2` 分支完成 YS-Codebase 2.0 根目錄原子總遷移（扶正 `core_v2/` 成為專案根目錄唯一主體，引擎工作區統一命名為 `./yscb/`），並於切換完成後以 2.0 自身工具鏈完成內部系統知識庫 `docs/` 轉正、過渡期 `_meta/` 退役與下游 UX 取向文件／守門補齊。
- **分支與發布邊界**：
  - **1.x 封存分支**：自現有 `main` 建立 `legacy/1.x` 作為 1.x 永久封檔分支；`main` 維持不動直至全量就緒。
  - **本傘計畫範疇（純遷移閉環）**：僅涵蓋 `sub_01`～`sub_03`（根目錄切換 → 2.0 內部 `docs/` 轉正與 `_meta/` 退役 → 下游 UX 文件與 `dev check` 手冊守門）；所有操作限定於 `core_v2` 分支，嚴禁提前併入 `main` 或推送遠端。
  - **併入 `main` 前之後續獨立計畫序列（本傘計畫外）**：依序獨立執行 `vscode-support` 2.0 遷移 → `gdrive-support` 2.0 重構 → `.github/workflows/` 2.0 CI 接軌與全量終測 → 替換 `main` 並退役刪除 `core_v2` 分支。`agents-workflow-session-audit` 納入 `plans/roadmap/` 長期儲備。
- **已定案關鍵決策**：
  - **引擎工作區**：統一為 `./yscb/`（`"yscb_root": "./yscb"`）。
  - **1.x `docs/` 與 `_meta/`**：`sub_01` 直接清空 1.x `docs/` 並將 `core_v2/_meta/` 暫移根目錄 `_meta/`；`sub_02` 轉正 2.0 `docs/` 後徹底砍除 `_meta/`（含 `--living-specs`），`yscb.py` 純 stdlib 與 Py3.11 f-string 檢查直接內化進 `dev check`，`bootstrap_cabin.py` 移至 `scripts/`。
  - **專案規則與技能遷移**：`AGENTS.md §4`（單次寫檔 ≤ 150 行、`Honest-but-Buggy`）與改寫後的 2.0 `devcontainer` snippet 併入 `yscb/config/agents-workflow/snippets/`；§5 過渡期紅線退役；1.x `bump-revision` 改寫語意與名稱後保留為 2.0 專案發布技能；`CHANGELOG.md` 以 2.0 全新開篇並保留 1.x 封版概觀。
  - **`plans/` 接軌與歷史保存**：`sub_01` 完成根目錄切換後將本傘計畫原地接軌為 2.0 `plan.md` 主帳本；`plans/archived/` 作為開發歷程 SSOT 完整保留；`plans/roadmap/`（含 `TODO.md`）盤整後有限保留仍成立項目並收錄 `agents-workflow-session-audit`。

---

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_root_cutover` | Full Track | `Completed` | 根目錄 2.0 原子切換（`./yscb/`、`yscb.py`、2.0 `AGENTS.md` + `devcontainer` snippet + 2.0 發布技能、`CHANGELOG.md` 2.0 開篇、盤整 `plans/roadmap/`、清空 1.x `ys_codebase/` 與 `docs/`、上移 `_meta/`，結案原地轉為 2.0 `plan.md` 帳本） |
| **sub_02** | `sub_02_docs_promotion_and_meta_retirement` | Full Track | `Pending` | 2.0 系統知識庫 `docs/` 轉正（升格 `_meta/sub_module_design/` → `kdb 2.0` 託管 `docs/`）、launcher 純 stdlib 與 Py3.11 f-string 守門內化進 `dev check`、`bootstrap_cabin.py` 移至 `scripts/`、徹底砍除 `_meta/` |
| **sub_03** | `sub_03_downstream_ux_docs_and_checker` | Full Track | `Pending` | 下游 UX 取向 `dev check` 隨附手冊守門補齊 + 核心模組下游教學／使用文件補齊 + 正式根目錄 `README.md` |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1（根目錄 2.0 扶正與計畫帳本接軌）**：於 `core_v2` 完成 `sub_01`，根目錄 `./yscb/` 與 6 大核心模組自給自足運行，本傘計畫無縫切換為 2.0 `plan.md` 格式
- [ ] **里程碑 2（2.0 內部知識庫轉正與 `_meta/` 歸零）**：完成 `sub_02`，2.0 `docs/` 通過 `yscb kdb docs check --strict`，launcher/Py3.11 守門內化進 `dev check`，`_meta/` 徹底退役
- [ ] **里程碑 3（下游 UX 教學文件與守門就緒）**：完成 `sub_03`，補齊下游模組手冊守門、隨附教學文檔與根目錄 `README.md`，達後續 `vscode-support` / `gdrive-support` / CI 接軌前提
