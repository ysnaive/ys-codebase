---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/gdrive-workspace"
related_docs:
  - "./spec.md"
  - "../gcp-support/README.md"
  - "../core/README.md"
last_updated: "2026-12-27"
---

# `gdrive-workspace 2.0` 模組總覽

`gdrive-workspace`（CLI 別名 `gdws`）是 YS-Codebase 2.0 的 Tier 0 純標準庫（`pip_dependencies: {}`）Google Drive 協作工作區、異地備份與 Model B+ 非版控大檔同步模組，建置於 `core` 與 `gcp-support` 之上。

## 1. 領域角色與分層架構（`L0 -> L4` 單向偏序）

- **`本地端`**：具備版控（或本地檔案系統）與可運行 YS-Codebase 2.0 之協作者。
- **`遠端`**：直接操作 Google Drive 雲端介面（無本地運行／版控環境）之協作者（含網頁版 Gemini 與外部美術人員）。

```mermaid
flowchart TD
    M["module_entry.py (L4 GdriveWorkspaceModule)"] --> REC["reconciler.py (L3 5-Rule Reconciler & Auto-Evaporate)"]
    M --> WAT["watcher.py (L3 changes.list & AncestryNoiseFilter)"]
    REC --> SS["state_store.py (L2 3-Table SQLite WAL & Rebind Fence)"]
    REC --> RS["remote_state.py (L2 Monotonic {s,q} Merge & Post-Verify)"]
    REC --> QUA["quarantine.py (L2 Symmetric Quarantine & canTrash Fallback)"]
    REC --> CLS["classifier.py (L1 NFC & Symmetric Eligibility Mask)"]
    REC --> GIT["git_probe.py (L1 Batched Git Probe & Large-File Guard)"]
    REC --> DRV["drive_client.py (L1 Drive v3 & Shared Drive Client)"]
    WAT --> DRV
    RS --> DRV
    QUA --> DRV
    SS --> CFG["config.py + sdk.py (L0 Pure Contracts)"]
    CLS --> CFG
    GIT --> CFG
    DRV --> CFG
```

## 2. 核心架構不變量

1. **工作區零污染與對稱隔離安全網**：`project://` 永不產生 `.bak` / `.conflict` / `.trash` / `.gdwsignore`；衝突敗方、非快轉刪除與無 Git 歷史大檔快轉舊版統一移入本地 `storage.local://gdrive-workspace/quarantine/` 或雲端 `_quarantine/`（`--delete` 且 `canTrash=False` 自動降級移入 `_quarantine/<ts>_untrashable/`）。
2. **Model B+ 免雙寫大檔分流**：`contributes/core.json` 宣告 `gdrive-workspace/sync` 時不組合 `!gitignore`，由雙邊對稱遮罩 `is_sync_eligible` 與分批防截斷 `git check-ignore` 自動將被忽略之合格大檔路由至共享 `main/`，程式碼走 Sparse Overlay。
3. **無 `If-Match` 單調 `{s, q}` 寫後核驗＋本地持久閘門**：`_workspace_state.json` 以 `(q, s is not None, s)` 全序合併、`PATCH` 後檢驗 `(not trashed, root in parents, sha256)` 並搭配最佳努力分頁 `revisions.list` 救援；唯有核驗通過才清除 `branch_baselines.pending_pushed_sha`（`--pull` / `--dry-run` / `status` 嚴禁刪除待刷刪除列）。
4. **明確括號 `EffectiveRemote` 與換綁柵欄**：非 `main` 分支採 `(main - active_tombstones) ⊕ branches/<slug>`（實體 overlay 永勝出）；換綁 `root_folder_id` 未帶 `--rebind` 一律 Fail-Closed 攔截；新 clone 空水位時 `gdws status` 保持零網路零 DB 寫入。

詳盡 CLI、組態、五階對帳與公開 SDK 契約見 [spec.md](./spec.md)。
