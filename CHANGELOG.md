# 專案變更歷史 (Changelog)

本檔記錄 **YS-Codebase 2.0** 主線之高階演進與里程碑發布摘要。完整 1.x 歷史變更日誌封存於 `legacy/1.x` 分支。

---

## [2.0.0.0] — 2026-12-28 — YS-Codebase 2.0 正式架構首發

> 完整演進歷程、跨版本量化實證（`v0` → `v1` → `v2` → `v2-en`）與首發交付盤點請參閱：[YS-Codebase 2.0.0.0 演進歷程與量化實證報告](./reports/2026-12-28_v2.0.0.0_launch.md)。

YS-Codebase 2.0 完成自 1.x 全面重構與倉庫根目錄切換，以純標準庫微內核 `yscb.py` 與 9 大第一方模組正式於 `https://dl.ysnaive.com/yscb` 首發上架。

### 首次上架模組清單
- **核心與研發工作流（`2.0.0.0`）**：`core`、`dev`、`ast`、`knowledge-db`、`agents-workflow`、`agents-workflow-coding`、`vscode-support` 與根目錄啟動器 `yscb.py`（`2.0.0.0`）。
- **雲端憑證與協作同步（`1.0.0.0` GA）**：`gcp-support`、`gdrive-workspace`（承襲 1.x `gdrive-support` 實戰經驗並於 2.0 拆分為獨立 OAuth/Transport 與雙向同步模組）。

### 核心架構與平台亮點
- **微內核與三層隔離（`core 2.0` + `yscb.py`）**：
  - 內化 `filesystem.space`（14 組標準語意 URI 協議與 `ScopedVfs`）與 `execution.daemon`（常駐熱派發、跨進程排他鎖與四級安全閘門 `[SAFE]`/`[CONDITIONAL]`/`[GATED]`/`[CRITICAL]`）。
  - 預設發布源與啟動器自更新端點切換至 `https://dl.ysnaive.com/yscb` 與 `https://dl.ysnaive.com/yscb/yscb.py`，支援離線鏡像與確定性 SHA-256 自癒。
- **開發者工具鏈與雙軌交付（`dev 2.0`）**：
  - 47 條靜態合規規則（含啟動器 `workspace-launcher` 稽核與下游隨包手冊守門）、隔離沙盒測試執行器（含宿主持續環境變數消毒）、無副作用 `dev build [--release]` 與 `[GATED]` 升版帳本指令 `dev bump`／`dev index-patch`。
- **結構化靜態分析與知識庫治理（`ast 2.0` + `knowledge-db 2.0`）**：
  - Tree-sitter 多語言語法樹驅動之跨空間 `grep`／`find`／`outline`／`slice`／`refs`／`impact`，以及零重型向量依賴的 `D1`–`D4` 文檔靜態檢查與雙向領域詞典。
- **無狀態工作流編譯與多端整合（`agents-workflow`、`agents-workflow-coding`、`vscode-support`）**：
  - 雙層無狀態編譯器、單一前沿 `Plan × Step × Workflow` 帳本引擎、子計畫批次調度與審計工具，以及 VS Code 側欄監控儀表板與錯誤提示膠囊。
- **全自動雲端發布基礎設施（Cloudflare + GCS + GitHub Actions WIF）**：
  - 單一整合發布流水線（`.github/workflows/release-pipeline.yml` + `scripts/ci_release_pipeline.py`）：支援無新版本跳過、`index-only patch` 自動同步、雲端優先＋本輪待發覆蓋依賴裝載、單模組通過即發布與依賴拓撲阻斷保護，並透過 OIDC/WIF 逐檔發布至 `gs://dl.ysnaive.com/yscb/`。

---

## 封版 1.x 系列概觀 (`legacy/1.x` Archive Summary)

- **YS-Codebase 1.x（`2026-10` ～ `2026-12`，終版分支 `legacy/1.x`）**：
  - 建立純 Python 標準庫微內核 `yscb.py` / `core` 與 `file-space`、`server`、`ast`、`knowledge-db`、`agents-workflow`、`dev`、`vscode-support`、`gdrive-support` 模組生態與 SOP 0~7 研發工作流。
  - 完成 2.0 架構重構前置驗證並封存完整 1.x 歷史與源碼於 `legacy/1.x` 分支。
