# 需求釐清與邊界討論 (Discussion & Decisions)

> 功能名稱：sub_05_aw_coding_module_and_e2e  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

在 `agents-workflow` (`aw 2.0`) 通用微內核與 18 顆基座技能全數落地後，建立獨立 Tier 0 軟體研發能力包 `agents-workflow-coding`（`AwCodingConfig`、9 支純 SDK 門禁 `@task`、1 份品質規範、8 份研發模板、3 顆軟體品質技能、8 份跨模組掛載參考檔、10 個研發插槽與 11 處基座注入），並完成五模組全量靜態檢查與自動化 E2E 驗證，最後交付開發者於 Windows 原生環境執行最終實機總驗收。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `agents-workflow-coding` 僅依賴 `core` 與 `agents-workflow`（零 `ast` 直接依賴、零 `agents_workflow.*` 內部匯入），全面透過 `yscb.agents_workflow.sdk` 與 `AW_VERIFY_MARKDOWN_REF` 協作。
- **[P00:DR-02]** `gate_p01..p05` 支援獨立分檔與一般化 `P{XX}-{YY}_auto.md` 區段合併防裂腦；`gate_p05` `BACKPROP` 採顯式 `已回寫` 欄位檢核；`gate_p06` 檢核 `§2` 實測、`unchecked_by_section`（`§1/§2` `FAIL` vs `§3` `IN_PROGRESS`）與 `§3` 已勾選行二元簽核；`gate_p07` 採雙層文檔對齊（不檢查根目錄 `CHANGELOG.md`）。
- **[P00:DR-03]** `AwCodingConfig.subagents` (`off`/`manual`/`auto`) 精準控制軟體研發 SOP 與 `exploration-and-delegation.md` 空檔自動剔除，且絕不影響基座常駐 `blind-subagent`。

## 3. 開放議題與確認紀錄

- [x] 已依母傘 `2026_12_21_0950_agents_workflow_v2` 與 `aw_coding.md` 鎖定全量規格，無未決開放議題；實機總驗收留待 `P06` 呈交開發者於 Windows 原生環境執行。
