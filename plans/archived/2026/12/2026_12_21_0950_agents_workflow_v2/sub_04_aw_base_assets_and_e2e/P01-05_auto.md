# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_04_aw_base_assets_and_e2e  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 5 份中央工程規範 | 落地 `AgentsStandards.md`、`SubagentStandards.md`、`BlindSubagentStandards.md`（採 `@{include}`）、`SkillDesignStandards.md`、`YscbSkillDesignToolStandards.md`（採 `@{literal}`/`@{ignore}`）並註冊於 `contributes/agents-workflow.json` | P0 | [P00:DR-01] |
| **FR-02** | 7 份第零公理通用模板 | 落地 `changelog`、`discuss`、`RXX_research_report`（5 章節對齊 `aw.r01~r05`）、`handoff`、`revision_log`、`roadmap`、`todo` 共 7 份 `*.tmpl.md`，頂部僅留不可變元資料與 `> 狀態帳本：[changelog.md](./changelog.md)` | P0 | [P00:DR-01] |
| **FR-03** | 18 顆去領域化通用技能與參考檔 | 落地 `workflow-sop`、`new-plan`、`auto`、`discuss`、`research`、`pause`、`continue`、`roadmap`、`todo`、`queue`、`blind-subagent`、`documentation`、`context-init`、`yscb-cli-guide`、`how-to-yscb`、`how-to-config-yscb`、`skill-creator`、`skill-optimizer` 及所有配套 `references/*.md` | P0 | [P00:DR-01], [P00:DR-03] |
| **FR-04** | 17 通用插槽與調研節點 ID 對齊 | 於 `contributes/agents-workflow.json` 宣告全量 17 個通用 `tokens`，並將 `aw.research` 中 3 顆節點 ID 校準為 `aw.r02_evidence`、`aw.r03_analyze`、`aw.r04_challenge` | P0 | [P00:DR-02] |
| **FR-05** | 多宿主全量編譯與基座 Plan E2E 驗證 | 新增 `tests/test_base_assets_e2e.py` 驗證 4 宿主全量編譯 0 錯 0 孤兒警告、前後綴改寫、Tier 3 `standard://`/`template://` 讀取與使用真實編譯模板之 `aw.discuss`/`aw.research` 實機門禁閉環 | P0 | [P00:DR-01], [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `YscbSkillDesignToolStandards.md` 與 `skill-creator` 介紹 `@{fn}(...)` 語法 | 必須以 `@{literal.begin}()...@{literal.end}()` 包覆，避免編譯器誤展開教學範例 |
| **EC-02** | `antigravity` + `claude` + `opencode` + `codex` 四宿主同時啟用 | `.agents/skills/` 與 `AGENTS.md` 自動並聯合併，GFM 表格轉義 `\|`，`CLAUDE.md` 與 `.opencode/skills/` 獨立產出 |
| **EC-03** | 所有資產殘留 1.x 巨集或 `CHANGELOG.md` 強制同步條文 | 透過自動化 E2E 斷言保證全量編譯產物零 1.x 巨集語法與零孤兒 `reference` 警告 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 編譯純淨度與靜態合規 | `dev check --all --strict` 0 fail / 0 warn，`compile` 0 error / 0 warn |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `YscbSkillDesignToolStandards.md` 與教學參考檔中之 `@{fn}(...)` 範例須包覆於 `@{literal.begin}()...@{literal.end}()` 且於 Stage 2 多輪不動點受哨兵保護，避免第二輪重掃誤報語法錯誤。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
assets/{standards,templates,skills} + contributes/agents-workflow.json
  -> compiler.py (Stage 1 slot/include + Stage 2 literal sentinel & multi-host merge)
  -> releaser.py (Tier 1 AGENTS/CLAUDE + Tier 2 18 skills + Tier 3 5 standards & 7 templates)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/assets/standards/*.md` | New/Modify | 5 份中央規範 |
| `core_v2/yscb/source/agents-workflow/assets/templates/*.tmpl.md` | New | 7 份第零公理模板 |
| `core_v2/yscb/source/agents-workflow/assets/skills/**` | New | 18 顆通用技能主體與 8 份參考檔 |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 註冊 5 規範、7 模板、18 技能、17 插槽並校準 `aw.r02..04` |
| `core_v2/yscb/source/agents-workflow/tests/test_base_assets_e2e.py` | New | 4 宿主全量編譯、物化與真實模板 Plan E2E 測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `DonorCompileOverlay` 於 `dev check` 期間自動將 `module://<donor_mod>/...` 重映射至 `module.source://<donor_mod>/...`，確保未安裝模組可在建置前通過全量乾跑編譯驗證。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

沿用 `sub_01`～`sub_03` 已定案之公開 `sdk.py` 與 CLI 契約，無破壞性簽名異動；`aw.research` 節點 ID 正式鎖定為 `aw.r01_frame`、`aw.r02_evidence`、`aw.r03_analyze`、`aw.r04_challenge`、`aw.r05_conclude`。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 與 EC-01 ~ EC-03 全數覆蓋。
- [x] **依賴純淨**：100% 符合 NFR-01。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | `compiler.py` / `builtins_macros.py` / `registry.py` | Modify | 維持完整 Docstring 與嚴格型別標註 |

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：落地 5 份中央規範與 7 份 `*.tmpl.md` 通用模板
- [x] **TASK-02**：落地 18 顆去領域化通用技能與配套 `references/*.md`
- [x] **TASK-03**：更新 `contributes/agents-workflow.json`（全量註冊 + 17 插槽 + `aw.r02..04` ID 對齊），撰寫 `tests/test_base_assets_e2e.py` 並通過全套驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | 實測 18 技能全量編譯時發現兩處根因改善：(1) Stage 2 多輪不動點會重掃上一輪 `@{literal}` 剝除後之原文，已於 `compiler.py` 加入不透明區間哨兵保護並補上 `DonorCompileOverlay` 源碼 URI 重映射；(2) Tier 1 唯讀 Worker 啟動時急切開 `state.db` 易於 `virtiofs` 競爭，已將 `core` `SpaceRegistry._make_refreshable_ro_bundle_getter` 改為惰性首次檢查載入 | 已就地根治並通過 `dev check --all --strict` 與 19/19 全綠測試 |
