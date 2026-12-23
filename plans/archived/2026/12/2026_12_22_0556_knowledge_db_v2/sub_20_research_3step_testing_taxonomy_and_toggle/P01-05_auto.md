# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> 功能名稱：sub_20_research_3step_testing_taxonomy_and_toggle  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：無（開發者於 Layer B Round 4 覆盤後顯式定案全部需求與邊界）  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 |
| :--- | :--- | :--- | :---: |
| **FR-01** | `aw.research` 收斂為 3 步 1:1 對應 `RXX` 三節 | 收斂為 `aw.research-frame`（驗 `§1`）→ `aw.research-analyze`（驗 `§2`，涵蓋廣域盤點／深度剖析／反向反詰心法與 `RESEARCH_DOMAIN_GUIDES`）→ `aw.research-conclude`（驗 `§3` 並停靠 `[WAITING_APPROVAL]`）；移除 `aw.research-scout`、`aw.research-dive`、`aw.research-verify` 軟停靠步階與對應無產物區隔之 `prior_state` hold（`kdb.sync-docs` 仍保留 `prior_state`）。 | P0 |
| **FR-02** | `P02` 五類任務測試策略歸類與測試提示詞精準修正 | ① `standards-testing/SKILL.md` 新增 5 類任務測試策略歸類表（Bug 修正／功能擴充／新建業務／行為等價重構與效能優化／純文檔組態）與 3 步正向補測執行鏈；② `P02_architecture_plan.tmpl.md` 與 `PXX-YY_auto.tmpl.md` §2 新增 1 行必填「測試策略歸類」；③ `P06_test_plan.tmpl.md` 移除「門禁說明」機檢捷徑劇透，明確區分 `FT/ET`（新增或修改測試方法名）與 `RT`（既有回歸）；④ `code_auto_fastpath.md` 將原步驟 3 拆分為「3. 源碼實作」與「4. 補寫新測試與回歸」，並明訂批次 A 僅讀 `PXX-YY_auto.tmpl.md`、批次 B 再讀 `P06_test_plan.tmpl.md`。 | P0 |
| **FR-03** | `AwCodingConfig.testing`（`"on"` / `"off"`）開關與編譯期雙技能裁剪 | ① `AwCodingConfig` 新增 `testing: Literal["on", "off"] = "on"`（同步 `config.schema.json`）；② `standards-testing/SKILL.md` 與 `test-audit/SKILL.md` 全檔包入 `@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)...@{if.end}()`，當 `testing="off"` 時由編譯器 `live_skills` 固定點自動裁剪（0 產物）；③ 全倉所有引用兩技能、測試指引與 `how-to-config-yscb` 處均以 `@{if.begin}` / `@{if.else}` 精確守門（`aw compile` 0 Error / 0 Warning 靜態證明無硬編碼遺漏）；④ `plan_engine._resolve_frontier_guidance` / `capsule` 過濾已裁剪技能不顯示於 `Skills:`。 | P0 |
| **FR-04** | `testing="off"` 執行期門禁行為切換 | ① `run_gate_p06` 當 `ctx.config.testing == "off"` 時豁免 `FT/ET/RT` 與 `§2` 自動化實測行檢查（僅驗 `P06` 結構與 `§3` 人工／UX 二元簽核）；② `run_gate_perf_preflight` 當 `testing == "off"` 時直接 `FAIL` 攔截（無自動化回歸測試架構不得啟動不變性效能優化閉環）；③ `how-to-config-yscb` 探勘模組引導無測試架構時建議設定 `agents-workflow-coding.testing = "off"`。 | P0 |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `testing="off"` 編譯 4 大目標（`antigravity/claude/opencode/codex`） | `standards-testing` 與 `test-audit` 100% 裁剪，`aw compile` 0 Error / 0 Warning，無任何懸空 `@{skill}` 或 `@{path}`。 |
| **EC-02** | `testing="off"` 執行 `code.full` 至 `code.p06` 或啟動 `code.perf-loop` | `code.p06` 不要求 `FT/ET/RT` 與 `§2 Passed`，正常停靠 `WAITING_APPROVAL` 並於勾選 `§3` 後 `PASS`；`code.perf-preflight` 拒絕放行並明確提示須先具備回歸測試架構與 `testing="on"`。 |
| **EC-03** | 單回合完整調研（一次寫妥 `§1~§3`）vs 互動分步調研（先寫 `§1`） | 單回合 1 次 `plan check` 通過 `frame` + `analyze` 停靠 `conclude [WAITING_APPROVAL]`；互動模式僅寫 `§1` 停靠 `analyze`（`NOT_STARTED`/`FAIL` 提示填 `§2`）。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 領域純度與零越界 | `agents-workflow` 維持 100% 領域無關；嚴禁觸碰 1.x 主線或 `.vscode/settings.json`；`dev check --all --strict` 0 fails/0 warns；`verify_repo_meta.py` 0 ResourceWarning。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- 依 `core_v2` 艙內活規格與 `agents-workflow` 編譯期 `live_skills` 固定點機制確認：`@{if.begin}` 空檔裁剪會同步驗證跨技能引用與孤兒參考檔；Core 2.0 `TaskContext` 須以 `ctx.load_config(AwCodingConfig)` 讀取組態且 `dev check --strict` 禁用 `getattr`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

- `agents-workflow` 底座收斂 `aw.research` 為 3 步（`frame -> analyze -> conclude`），並於 `plan_engine` 透過 `_filter_live_skill_hints` 過濾未物化／已裁剪技能；`agents-workflow-coding` 新增 `AwCodingConfig.testing`（`"on"` / `"off"`），以編譯期 `@{if.begin}` 裁剪測試與效能閉環技能，執行期由 `gates.py` 依 `_is_testing_enabled(ctx)` 分流 `P04`/`P06`/`perf-preflight`。
- **測試策略歸類**：`既有業務功能擴充 + 行為等價重構` → 擴充 `agents-workflow/tests/test_plan_engine_and_backlog.py` 與 `agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py`（補齊 3 步 `aw.research` 測試與 `testing="off"` 4 宿主零警告編譯裁剪 + `gate_p06` / `gate_perf_preflight` E2E 測試）。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | `aw.research` 改 3 步（`frame -> analyze -> conclude`） |
| `core_v2/yscb/source/agents-workflow/module_entry.py` | Modify | 改註冊 `check_research_analyze`，移除 `scout`/`dive`/`verify` task |
| `core_v2/yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py` | Modify | 實作 `run_check_research_analyze`（驗 `§2`），移除 `scout`/`dive`/`verify` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/plan_engine.py` | Modify | `aw.research` 3 步檔案對應 + `_resolve_frontier_guidance` 過濾已裁剪技能 |
| `core_v2/yscb/source/agents-workflow/assets/skills/{workflow-research,plan,skill-audit}/**` | Modify | 更新 `aw.research` 3 步說明（保留廣域→深挖→反詰心法） |
| `core_v2/yscb/source/agents-workflow-coding/sdk.py` | Modify | `AwCodingConfig` 新增 `testing: Literal["on", "off"] = "on"` |
| `core_v2/yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | Modify | `run_gate_p06` 與 `run_gate_perf_preflight` 依 `ctx.config.testing` 分流 |
| `core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | Modify | `testing="off"` `@{if.begin}`/`@{if.else}` 守門與 `how-to-config` 更新 |
| `core_v2/yscb/source/agents-workflow-coding/assets/{skills,references,templates}/**` | Modify | 5 類測試歸類表、3 步正向補測、`P02`/`P06`/`PXX-YY_auto` 模板優化、`standards-testing` & `test-audit` 條件裁剪與全處 `@{if.begin}` 守門、`code-audit` 3 步對齊 |
| `core_v2/yscb/source/knowledge-db/contributes/agents-workflow.json` | Modify | `RESEARCH_DOMAIN_GUIDES` 對齊 3 步描述 |
| `core_v2/yscb/source/agents-workflow/tests/**` & `agents-workflow-coding/tests/**` | Modify | 更新 `aw.research` 3 步測試並新增 `testing="off"` 全鏈路 E2E |

### 2.3 架構決策記錄 (Architecture Decision Records)

- `[P02:DR-01]`：`aw.research` 以實體章節（`§1`/`§2`/`§3`）1:1 對應 3 步階，消除無產物區隔之軟停靠。
- `[P02:DR-02]`：`testing="off"` 透過 `compiler.py` `@{if.begin}` + `live_skills` 靜態裁剪 `standards-testing`、`test-audit`、`workflow-code-perf-loop` 及 `code_perf_*.md`，以 4 宿主 0 警告編譯保證無硬編碼遺漏。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(frozen=True, slots=True)
class AwCodingConfig:
    subagents: Literal["off", "manual", "auto"] = "auto"
    testing: Literal["on", "off"] = "on"
```

- `agents-workflow` 任務面：`check_research_frame`、`check_research_analyze`、`check_research_conclude`（移除 `check_research_scout`/`dive`/`verify`）。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- **Bottom-Up 順序**：`agents-workflow` 3 步與 `plan_engine` 過濾 → `agents-workflow-coding` `sdk.py` + `gates.py` + 模板/技能/插槽守門 → `knowledge-db` 插槽文字微調 → 測試更新與孤立 ext4 全量驗證。
- **跨宿主一致性**：以 E2E 實證 4 大宿主（`antigravity/claude/opencode/codex`）於 `testing="off"` 下 0 Error / 0 Warning。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- **文檔衝擊**：屬 `core_v2` 艙內技能與模板資產，同步更新模組內資產與 `verify_repo_meta.py` 確認 0 差異，零觸碰 1.x `docs/`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Implementation Tasks)

- [x] **TASK-01**：`agents-workflow` `aw.research` 3 步收斂與 `plan_engine` 已裁剪技能過濾（FR-01, FR-03）
- [x] **TASK-02**：`agents-workflow-coding` `AwCodingConfig.testing`、`gates.py` 與 `standards-testing`/`test-audit`/`workflow-code-perf-loop` 條件裁剪及全處 `@{if.begin}` 守門（FR-03, FR-04）
- [x] **TASK-03**：5 類任務測試策略歸類表、`P02`/`P06`/`PXX-YY_auto` 模板與 `code_auto_fastpath.md` 優化（FR-02）
- [x] **TASK-04**：更新並補齊 `agents-workflow` 與 `agents-workflow-coding` 測試，於孤立 ext4 跑通 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile` 及模組測試

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | 同步修補 `releaser.py` 退休 `entry_inject` 檔（如 `CLAUDE.md`）不應納入 readonly 保護（否則 `target remove` 寫回軟卸載會被拒） | 已修正並通過 35/35 回歸 |
| TASK-02 | Minor | `testing="off"` 連同裁剪 `workflow-code-perf-loop` 及其 3 份 `plan/references/code_perf_*.md`，通過 4 宿主 0 warning 編譯守門 | 已實作並補齊 E2E |
