# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：Core 2.0 Wave-2 基座升級（`core_v2_wave2_addendum` 與下游契約收口）
> 建立日期：2026-12-20
> 計畫狀態：Completed
> Umbrella 模式：Pre-planned (預先規劃型)
> 模型：Unknown
> 模板版本：v1.2

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：在展開 Wave-2/Wave-3 下游模組（`agents-workflow` 三模組家族、`ast 2.0`、`knowledge-db 2.0`）實作前，將 `core_v2/core_v2_wave2_addendum.md` 定義之三大微內核契約增補（`REV-01`、`REV-02`、`REV-03`）與跨下游規格實證發現之 P0/P1 基座缺口，以正交子計畫安全、可回歸地落地至 `core_v2/source/core/`，並同步維持 1:1 活規格與 Gate 0 零退化。
- **架構邊界**：
  - 本體變更嚴格限定於 `core_v2/source/core/`、`core_v2/sub_module_design/` 與 `core_v2/verify_repo_meta.py`；**1.x 主線 (`ys_codebase/source/**`、`docs/**`、`yscb.py`、`AGENTS.md`、`.agents/**`) 零觸碰**。
  - 主 SDK 門面 (`core.surface.sdk`) 僅依 `REV-02` 由 53 擴容至 57 符號（與 `sdk.advanced` 38 符號維持零交集）；零非必要 CLI 旗標增生。
  - 各子計畫皆須獨立通過 `verify_repo_meta.py` 與 `dev test core` 對應範圍守門。
- **前置調研報告**：詳見 [R01_core_v2_wave2_upgrade_assessment.md](./R01_core_v2_wave2_upgrade_assessment.md)（`Concluded`，已拍板 D1 全納、D2=`2A`、D3 同倉放寬、D4=方案 I + `core.tasks.list` `SDK_ONLY`）。

---

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_dag_primitive_and_sdk_expansion` | Full Track | `Completed` | `REV-02`：新增 `core.foundation.dag`、`sdk` 53→57 匯出、Gate 0 白名單與 `aggregator`/`solver`/`registry` 三處拓樸收斂 + 活規格同步 |
| **sub_02** | `sub_02_vfs_storage_local_and_downstream_boundaries` | Full Track | `Completed` | `REV-01` `storage.local://` 跨模組唯讀 + 已拍板缺口（同倉唯讀放寬方案 I、`core.config` 脫敏跨模組讀、`config_binding` 支援 `SemanticUri`、`ReadonlyPolicy` 保留 `+x`、`core.tasks.list` `SDK_ONLY`、`2A` 錯誤碼校準） |
| **sub_03** | `sub_03_shared_alias_cli_routing` | Full Track | `Completed` | `REV-03`：共用模組別名 Prefix-Trie 虛擬聚合路由、`_SharedCliCommandNode` 碰撞區分、惰性截斷與 `HelpRenderer` 雙模渲染 + 活規格同步 |
| **sub_04** | `sub_04_governance_meta_and_downstream_spec_sync` | Fast Track | `Completed` | 登記 6 份新增下游規格（5 份 `aw_*.md` + `ast_scenarios.md`）至 `verify_repo_meta.py`、校準 `addendum`/`ast.md`/`aw_*.md` 簽名落差並執行全套核心回歸守門 |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 0（調研評估）**：完成 `R01` 跨源碼與下游規格四軸線盲審評估，識別所有硬阻斷與 P0/P1 缺口。
- [x] **里程碑 1（`sub_01`）**：`core.foundation.dag`、SDK 57 符號與內核 3 處拓樸收斂落地且 Gate 0 全綠。
- [x] **里程碑 2（`sub_02`）**：`storage.local://` 跨模組唯讀與經裁決之 P0/P1 邊界能力落地且 VFS/控制面測試全綠。
- [x] **里程碑 3（`sub_03`）**：共用模組別名 Prefix-Trie 路由與 `HelpRenderer` 聚合頁落地且 CLI E2E 全綠。
- [x] **里程碑 4（`sub_04` & 結案）**：`verify_repo_meta.py` 與全套核心/跨平台回歸通過，完成傘計畫結案。
