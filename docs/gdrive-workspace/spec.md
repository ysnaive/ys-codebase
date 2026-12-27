---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb/source/gdrive-workspace/sdk.py"
  - "yscb/source/gdrive-workspace/module_entry.py"
  - "yscb/source/gdrive-workspace/gdrive_workspace"
related_docs:
  - "./README.md"
  - "../gcp-support/spec.md"
last_updated: "2026-12-27"
---

# `gdrive-workspace 2.0` 下游介面與行為規格

本文件定義 `module:gdrive-workspace` 之組態契約、5 支 CLI 子命令、五階對帳矩陣、背景監視與公開 SDK。

## 1. 最小組態契約 `GdriveWorkspaceConfig`

| 組態欄位 | 型別 | 預設值 | 層級 | 用途 |
| :--- | :--- | :--- | :--- | :--- |
| `root_folder_id` | `str` | `""` | `config.project.json`（`--local` 寫本機層） | 綁定之 Google Drive 根資料夾 ID |
| `branch_mode` | `Literal["auto", "flat-main"]` | `"auto"` | `config.project.json` | 唯讀跟隨 `.git/HEAD` 或強制映射 `main/` |
| `exclude` / `include` | `tuple[str, ...]` | `()` | `config.project.json` | 雙邊軟忽略與豁免 glob（不可豁免硬安全規則） |
| `watch_enabled` | `bool` | `False` | `config.local.json` | 本機背景自動同步開關 |
| `git_large_file_warn_mb` | `int` | `50` | `config.project.json` | 大檔未受 `.gitignore` 保護之雙態非阻斷告警門檻（`<= 0` 停用） |

## 2. CLI 5 子命令（別名 `gdws`，均為 `HYBRID` / `interactive_tty=False`）

| CLI 指令 | `TaskId` | 安全分級 / 鎖 | 行為摘要 |
| :--- | :--- | :--- | :--- |
| `yscb gdws sync [paths...] [--pull\|--push] [--prefer local\|remote] [--delete] [--dry-run] [--confirm-large]` | `gdrive-workspace.sync` | `CONDITIONAL` / `gdws:sync` | 五階純雜湊對帳；`>500` 檔或 `>500 MiB` 未帶 `--confirm-large` 拋 `SECURITY_GATED`；僅全量無衝突雙向同步推進 `changes_page_token` 與執行死分支／墓碑 GC |
| `yscb gdws status [--remote]` | `gdrive-workspace.status` | `SAFE` / 無鎖 MVCC | 100% 唯讀 `read_snapshot()`（零 DB 寫入、預設離線零網路） |
| `yscb gdws watch [on\|off]` | `gdrive-workspace.watch` | `CONDITIONAL` | 檢視或透過 `CORE_CONFIG_SET_REF` 切換 `config.local.json` 之 `watch_enabled` |
| `yscb gdws init <folder_id_or_url> [--local] [--rebind]` | `gdrive-workspace.init` | `CONDITIONAL` / `gdws:sync` | 驗證根夾與 `driveId`、確保 `main/` 存在並寫入組態；換綁須加 `--rebind` 清空舊基準 |
| `yscb gdws clean [--days 30] [--delete]` | `gdrive-workspace.clean` | `CONDITIONAL` / `gdws:sync` | 清理逾期本地／雲端隔離區與超過 7 天之過期 `upload_sessions` |

## 3. 公開 SDK 與五階對帳語意（`yscb.gdrive_workspace.sdk`）

- **公開 `TaskRef`**：`GDWS_SYNC_REF`（`SyncInput -> SyncOutput`，`exit_code=1` 當且僅當 `conflicts` 非空）、`GDWS_STATUS_REF`（`StatusInput -> StatusOutput`，`exit_code=0`）、`GDWS_CLEAN_REF`（`CleanInput -> CleanOutput`）。
- **五階三方規則**：① `L == R`（對齊基準並蒸發等於 `main/` 之冗餘 overlay）→ ② `M != None and seen_seq < M.q and L == M.s and R != L`（多本地端 `git pull` 安全快轉）→ ③ `B == R and L != B`（僅本地異動）→ ④ `B == L and R != B`（僅遠端異動）→ ⑤ 其餘（真衝突，未傳 `--prefer` 跳過報 `CONTENT_CONFLICT`）。
- **單向隔離與背景監視**：`--pull` 跳過 Step 0 補刷且絕不改動遠端或刪除待刷刪除列；`--push` 絕不改動本地；背景 `@periodic(60s)` 搭配 `AncestryNoiseFilter`，遇任一 folder 或 `removed=True` 事件立即清空快取防毒化。
