# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_10_wave_c_aw_dev_perf_and_benchmarks  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Performance  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據 `sub_07` 調研報告（`R01_v1_v2_performance_pitfall_audit.md`）Wave C 規劃，落地 `agents-workflow`、`agents-workflow-coding` 與 `dev` 效能優化（`AW-P1-1..2`、`AW-P2-2`、`DEV-P1-1`、`DEV-P2-4`），並完成全棧 6 模組重建熱部署、Pre-UX 冷眼盲審、實際 2,709 檔大倉效能冒煙實測與 `sub_08~sub_10` 統一 `P06` Windows 原生驗收守門。
- **核心目標**：
  1. **`agents-workflow` 優化**：`releaser.py` 恢復來源檔 `(mtime_ns, size)` 指紋短路（未變更時跳過重編、`_sync_dynamic_spaces` 與覆寫 `release_manifest.json`，`--force` 強制重編）；`plan_engine.py` / `markdown_verifier.py` / `ast_adapter.py` 於單次 `plan check` 內依內容 SHA-256 快取 Markdown 區間並批次化 `ast.query_regions`，避免 `P01-05_auto.md` 重複解析 5×；`plan search` 預設不線性掃描海量封存檔或提供快速預篩。
  2. **`dev` 優化**：`sandbox_provisioner.py` 針對 `cache://dev/sandboxes/` 改採非原子批量複製（消除每檔雙 `fsync` 風暴），恢復零拷貝 `.venv` 投影（POSIX Symlink / Windows Junction + 安全回退取代每個 Worker 重跑 `venv.EnvBuilder(symlinks=False)`），並並行化 Worker 沙盒準備；`checker.py` 剪枝忽略目錄並快取 `packages_distributions()`。
  3. **統一收口驗證**：全棧 6 模組 `dev check --all --strict`、`verify_repo_meta.py`、重建與熱部署 `@build`、`aw release --force`、Pre-UX 盲審與 `/workspace/_ab_yslib_v2` 實機大倉 `ast sync` + `kdb index` + `kdb docs check` 基準驗證，停駐於 `sub_10 P06` 等待開發者 Windows 終測簽核。
- **既有組件復用與查重 (Reuse Discovery)**：原地優化 `agents-workflow`、`agents-workflow-coding`、`dev`，0 新模組、0 公開契約破壞。
- **邊界排除 (Explicitly Excluded)**：不修改 1.x 主線與 `.vscode/settings.json`；不擅自執行 `git push` 或 `plan archive`。
- **架構影響範圍**：`core_v2/yscb/source/{agents-workflow,agents-workflow-coding,dev}/**`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `dev` 沙盒加速僅作用於受控暫存目錄 `cache://dev/sandboxes/`，生產空間與受保護檔案維持既有原子寫入契約；零拷貝 `.venv` 投影遇不支援環境（如無權限或 FUSE 限制）安全回退既有建置模式。
- **[P00:DR-02]** 本子計畫為 Wave A~C 批次連續推進之最終 `P06` 守門點，通過全量自動化驗證與 Pre-UX 盲審後停步等待開發者 Windows 實機簽核。

---

## 3. 開放議題與確認紀錄

- 開發者已核准連續 `/auto /goal` 推進至 `sub_10 P06`。
