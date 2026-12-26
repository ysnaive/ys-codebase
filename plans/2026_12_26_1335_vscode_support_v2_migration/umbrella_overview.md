# 傘計畫總覽：`vscode-support 2.0` 遷移重構與專案適配

> **傘計畫容器**：`plans/2026_12_26_1335_vscode_support_v2_migration/`  
> **建立日期**：2026-12-26  
> **基準分支**：`core_v2`（已 fast-forward 合併 `perf/sub04-v2-full-audit` 至 `f457b7d1`）

## 1. 目標與子計畫切分

本傘計畫將 `vscode-support` 升級重構為 Core 2.0 路線 A 本地擴充與靜態工作區投影雙半部架構，並分階段推進：

| 子計畫 | 範疇 | 工作流 | 狀態 |
| :--- | :--- | :--- | :--- |
| **`sub_01_vscode_support_v2_core`** | `CORE-ADD-01` (`DaemonStatusSnapshot` 遙測補齊) + `CORE-ADD-02` (`core.config.inspect` 雙層溯源) + `yscb/source/vscode-support/` 完整本體（Python 投影器 + TS 路線 A 本地擴充 3 內建視圖 / Config GUI / `ViewProtocol v1` 底座）+ 測試與文檔 | `code.full` | 進行中 |
| **`sub_02+`（後續動態追加）** | 下游核心模組（如 `agents-workflow`、`knowledge-db`、`ast`、`dev`）首批實戰 `contributes/vscode-support.json` 視圖接入，與本倉專案組態／開發手冊適配 | 待定 | 規劃中 |

## 2. 已拍板範疇決策

- **僅依 2.0 新規格接管**：不實作 1.x `_yscb_managed` 遷移相容墊片，嚴格對齊 2.0 六個託管頂層鍵契約。
- **現況對齊**：模組落於 `yscb/source/vscode-support/`，對齊現行 `aw.*` / `kdb.docs://` URI、`dev check` 46 條規則（含下游 UX 三檔）與 7 類 `coding.*` 知識庫治理規範。
