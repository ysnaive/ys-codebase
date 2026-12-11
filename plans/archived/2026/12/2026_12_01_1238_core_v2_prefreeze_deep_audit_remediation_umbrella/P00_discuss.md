# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 封版前全量深度審計根因修復主傘計畫  
> 建立日期：2026-12-01  
> 狀態：Confirmed  
> 模型：Gemini 3.1 Pro  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：
  - 「對齊一下當前最新進度 / 和當前 git 庫有一致嗎? / 我剛剛給錯給到 main 了嗎? 現在這份是正確分支了吧」
  - 「直接採用 @yscb-async-deep-audit ，於遠端進行全量計畫修復」
- **核心目標**：
  - 基於完整 `ys-codebase-core_v2` 94 支業務模組（含補回之 `core/packaging/env/` 5 檔）與 [`R01_core_v2_prefreeze_deep_audit_report.md`](./R01_core_v2_prefreeze_deep_audit_report.md)，在不破壞外部公開契約（`core.surface.sdk` 53 符號、`core.surface.sdk.advanced` 38 符號、18 份 Active Living Specs 1:1 對位與 1.x/2.0 雙相容組態）前提下，全自動完成 `OPT/ARCH`、`PERF`、`AUD` 三軌根因架構手術（`S1`～`S6`，清償 `4 P0 + 28 P1 + 確定性 P2/P3`）、Before/After 效能實測、無記憶雙盲子代理複審與雲端受控 CoW 同步。
- **既有組件復用與查重 (Reuse Discovery)**：
  - `core.filesystem.fs`（原子寫檔、無符號連結路徑包含檢查與跨進程 `FileLock`）
  - `core.metadata.config`（`ConfigStore`、`SnapshotVault`、JSON Schema 2020-12 驗證器）
  - `core.execution.runtime` & `core.execution.daemon`（`RuntimeDispatcher`、`WorkspaceDaemon`、`Tier1WorkerPool`）
  - `core_v2/tests/test_gate0.py`、`core_v2/tests/test_unplug.py`、`core_v2/verify_execution_live.py`
- **邊界排除 (Explicitly Excluded)**：
  - 嚴禁修改 1.x 現行主線源碼 `ys_codebase/source/*` 與 `.vscode/settings.json`（100% Clean-Room 隔離）。
  - 嚴禁更動 `repo/.yscb_gdrive.json` 與 `repo/.history/`（維持與桌面端 `yscb gdrive pull` 相容）。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 外層 Mode B 相容保護 × 內層 Mode A 根因收斂**：公開 SDK 匯出符號與 CLI 旗標維持 100% 向後相容；內部重複組件（雙套 JSON Schema 預設萃取、三套 Glob 編譯器、三處手寫原地同步迴圈）統一收斂至單一權威原語。
- **[P00:DR-02] 四大平行正交子計畫拆分**：依架構層級與風險域拆分為 `sub_01`（雲端同步組態與測試守門 `S6`）、`sub_02`（交易回滾與跨倉/Agent 信任邊界 `S1`+`S2`）、`sub_03`（訊號/執行緒/子進程生命週期與跨平台邊界 `S5`）、`sub_04`（CLI 熱轉發、增量快取與單一真理來源收斂 `S3`+`S4`）。
- **[P00:DR-03] 實機零警告與雙盲融斷門檻**：全量 9 大套件須於標準與 `-O` 雙模通過 `sys.unraisablehook` + `PYTHONWARNINGS=error::ResourceWarning` 零警告檢核，並通過無記憶盲審子代理 `0 P0 / 0 P1` 融斷驗收。

## 3. 開放議題與確認紀錄

- [x] 已確認正確 `core_v2` Git 分支基線並授權遠端全自動執行全量計畫修復（`Confirmed`）。
