---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/gdrive-workspace"
related_docs:
  - "./spec.md"
  - "../gcp-support/README.md"
  - "../core/README.md"
last_updated: "2026-12-30"
---

# `gdrive-workspace 2.0` 模組總覽

`gdrive-workspace` 是 YS-Codebase 2.0 的 Tier 0 純標準庫（`pip_dependencies: {}`）Google Drive 協作工作區、異地備份與 Model B+ 非版控大檔同步模組，建置於 `core` 與 `gcp-support` 之上（無縮寫 CLI 別名，一律使用 `yscb gdrive-workspace`）。

## 1. 領域角色與分層架構（`L0 -> L4` 單向偏序）

- **`本地端`**：具備版控（或本地檔案系統）與可運行 YS-Codebase 2.0 之協作者。
- **`遠端`**：直接操作 Google Drive 雲端介面（無本地運行／版控環境）之協作者（含網頁版 Gemini 與外部美術人員）。

```mermaid
flowchart TD
    M["module_entry.py (L4 GdriveWorkspaceModule)"] --> REC["reconciler.py (L3 5-Rule Reconciler & Auto-Evaporate)"]
    M --> STP["status_projector.py (L3 Read-Only MVCC Status Projector)"]
    M --> WAT["watcher.py (L3 changes.list & AncestryNoiseFilter)"]
    M --> RG["remote_guide.py (L2 Remote Scaffold & Root README)"]
    REC --> SCN["scanner.py (L3 Local/Remote Scanner & Top-Level Dedup)"]
    STP --> SCN
    STP --> REC
    REC --> SS["state_store.py (L2 3-Table SQLite WAL & Rebind Fence)"]
    SCN --> SS
    REC --> RS["remote_state.py (L2 Monotonic {s,q} Merge & SHA Cache)"]
    REC --> QUA["quarantine.py (L2 Symmetric Quarantine & canTrash Fallback)"]
    SCN --> QUA
    SCN --> CLS["classifier.py (L1 NFC & Case-Insensitive Hard Security Mask)"]
    REC --> CLS
    REC --> GIT["git_probe.py (L1 Batched Git Probe & Large-File Guard)"]
    SCN --> DRV["drive_client.py (L1 Drive v3 Batch & Shared Drive Client)"]
    REC --> DRV
    REC --> PROF["_prof.py (L0 Zero-Overhead Profiler Scope)"]
    WAT --> DRV
    RG --> DRV
    RS --> DRV
    QUA --> DRV
    SS --> CFG["config.py + sdk.py (L0 Pure Contracts)"]
    CLS --> CFG
    GIT --> CFG
    DRV --> CFG
```

## 2. 核心架構不變量

1. **零預設顯式 Opt-in 空間（`/gdws_sync`）與對稱保護**：`contributes/core.json` 僅宣告零入口聯集錨點 `gdrive-workspace/gdws_sync`（開箱同步 0 檔，Fail-Safe）；專案或相依模組於 `config://core/contribute.json` 顯式宣告 `gdws_sync` 納入同步空間。雙端經 `CompiledEligibilityClassifier`（硬安全規則 `HARD_SECURITY_EXCLUDES` 採大小寫不敏感比對，阻絕 `.ENV`、`SERVER.PEM`、`.GIT/config` 等變體繞過）與 `SpaceClient.match_spaces` 執行對稱邊界遮罩；Core VFS 唯讀空間（如未授權寫入之 `module.source://`）拉回修改或刪除時安全歸類為 `skipped_protected`。
2. **純分支雲端拓撲與對稱安全隔離區**：雲端採 `<root>/<repo_dir>/<default_branch>/`（基底分支）與 `<root>/<repo_dir>/<slug>/`（非基底平鋪 Sparse Overlay）隔離，空巢狀子目錄與空 overlay 根夾會由底向上安全蒸發；頂層重複資料夾（`repo/`、基底分支、分支 overlay）於可寫同步自動合併去重、於唯讀掃描採無遺失記憶體合併並標報衝突；`<root>/` 根層存放共享 `.trash/` 安全隔離區、`.yscb_workspace_state.json` 與統一 `<root>/README.md`（外層自建資料夾永不同步）。本地工作區零 `.bak`/`.conflict`/`.trash`，衝突敗方與刪除舊版統一移入本地 `storage.local://gdrive-workspace/quarantine/` 或雲端 `<root>/.trash/`（`--delete` 且 `canTrash=False` 降級移入 `.trash/<ts>_untrashable/`）。
3. **無 `If-Match` 單調 `{s, q}` 寫後核驗＋本地持久閘門**：`.yscb_workspace_state.json` 以 `(q, s is not None, s)` 全序合併、`PATCH` 後檢驗 `(not trashed, root in parents, sha256)` 並搭配分頁 `revisions.list` 救援（若同序號競爭合併導致本機異動被蓋掉，自動以更新後序號重試而非誤判成功）；唯有核驗通過才清除 `branch_baselines.pending_pushed_sha`（`--pull` / `--dry-run` / `status` 嚴禁清除待刷標記）。
4. **三軸分離 L3 架構與雙本機唯讀友善快取**：L3 依職責拆分為 `scanner.py`（本地／遠端批次掃描與拓撲快取）、`reconciler.py`（五階三方對帳與蒸發）與 `status_projector.py`（純唯讀 MVCC 狀態投射）；`DriveClient.list_children_batch` 搭配 `storage.local://@/cache/remote_folders.cache`（三鍵 `(root, repo, base)` 校驗之目錄拓撲快取）與 `storage.local://@/cache/remote_state.cache`（`(file_id, sha256)` 原始狀態檔快取），加速穩態全掃與單路徑剪枝掃描；唯讀路徑嚴禁寫入快取。
5. **明確括號 `EffectiveRemote` 與換綁柵欄**：非預設分支採 `(base - active_tombstones) ⊕ <slug>`（實體 overlay 永勝出）；換綁 `root_folder_id` 未帶 `--rebind` 一律 Fail-Closed 攔截；新 clone 空水位時離線 `status` 保持零網路零 DB 寫入。
6. **選配無頭 VS Code 儀表板整合（`vscode_providers.py`）**：透過 `optional` 依賴 `vscode-support >= 2.0.0.0` 與私有 `vscode_dtos.py` 回退維持無頭隔離；提供純唯讀零網路之 `Google Drive Workspace` 定高儀表板、條件狀態列與純衝突 Problems 診斷（大檔僅做 KPI 統計不發告警），並於同步後寫入離線快照支援休眠顯示。

詳盡 CLI、組態、五階對帳與公開 SDK 契約見 [spec.md](./spec.md)。
