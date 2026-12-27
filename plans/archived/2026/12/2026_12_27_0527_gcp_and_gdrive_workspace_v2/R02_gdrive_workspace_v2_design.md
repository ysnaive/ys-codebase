# 專題調研與分析報告：`gdrive-workspace 2.0` 架構設計規格與母倉契約審批

> **調研主題**：`gdrive-workspace 2.0`（極低心智負擔雲端協作工作區、Model B+ 免雙寫大檔分流、單調序號快轉對帳與對稱隔離安全網）  
> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：徹底重構並取代 1.x `gdrive-support`，打造低心智負擔之雲端協作工作區 `module:gdrive-workspace`（CLI 別名 `gdws`），同步解決 1.x 的假衝突 `.conflict.bak` 污染、切分支 Shortcut 斷鏈耗時、`deduplicate` 誤刪與 `--delete` 語意不清四大結構性痛點。
- **調研範疇與約束條件**：
  - 完整收錄並固化新版架構設計規格（`Final Converged Architecture Spec`，8-Round Blind Pro/Con Certified）。
  - 基於 YS-Codebase 2.0 母倉真實源碼（`core`、`dev`、`agents-workflow`、`knowledge-db`）核驗 `SpaceSpec` 註冊、`ScopedVfs` 對 `.git` 與 `.gitignore` 之讀寫邊界、`core.config.set` 跨模組自寫權限及 1.x Roadmap 資產關聯，標定實作前必解之對齊點。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 新版架構設計規格原稿：`gdrive-workspace 2.0`

> **所屬層級**：`Tier 0 雲端協作、異地備份與非版控大檔同步模組`（`module:gdrive-workspace`，CLI 短別名 `gdws`）
> **模組路徑**：`yscb/source/gdrive-workspace/`（原稿標註 `core_v2/yscb/source/gdrive-workspace/`，已依 2.0 晉升現況記於審批對齊項；公開契約 `yscb.gdrive_workspace.sdk` 對應 `sdk.py`，入口 `module_entry.py`）
> **上游依賴（Allowed Dependencies）**：`core`（`core.surface.sdk` / `core.surface.sdk.advanced`：`ScopedVfs`、`SpaceClient`、`ModuleDatabase`、`TaskContext`）、`gcp-support`（`yscb.gcp_support.sdk`：`GCP_ENSURE_TOKEN_REF`、`GcpTransport`、`GcpResumableSessionExpiredError`）；選配生態整合宣告於 `manifest.json` `"optional"`（`agents-workflow`、`knowledge-db`）
> **第三方執行期依賴（`pip_dependencies`）**：無（`{}`，100% Python 3.11+ 標準庫 Tier 0 模組）
> **靜態憲法合規（`dev check 2.0`）**：零豁免通過全部規則（全程使用 `ScopedVfs`、`pathlib.PurePosixPath`、`unicodedata`、`ctx.run_process` 與 `@task(lock="gdws:sync")` 序列化，零 `pathlib.Path`、零 `subprocess`、零 `threading.Lock`）
> **狀態**：`Final Converged Architecture Spec（8-Round Blind Pro/Con Certified — 0 P0 / 0 P1）`

#### 2.1.1 模組定位、領域詞彙與四大極簡設計紅線

- **四大核心使命**：(1) 與雲端 AI Agent（如網頁版 Gemini）及外部夥伴進行檔案資源協作；(2) 提供非本機、非 GitHub 的即時第三方異地備份；(3) 儲存專案必需但不想放進 Git 版控的大型二進位檔案；(4) 與 Git 形成互補，扮演免 commit 微觀版控的人類可讀雲端工作區。
- **鎖定領域專有名詞**：
  - **`本地端`（Local）**：具備版控（或本地檔案系統）與完整可運行 `YS-Codebase 2.0` 環境的協作者。
  - **`遠端`（Remote）**：直接操作 Google Drive 雲端空間、無本地運行與版控環境的協作者（不限於網頁版 Gemini Agent，亦包含遊戲開發中只負責美術圖並透過 Drive Web UI 預覽、拖曳覆蓋檔案的美術人員等）。

| 1.x `gdrive-support` 歷史痛點 | 1.x 根因剖析 | `gdrive-workspace 2.0` 根因重構方案 |
| :--- | :--- | :--- |
| 合法操作頻繁誤判為 `CONFLICT` 並灑滿 `.conflict.bak` | 依賴不可靠計數／時間戳且缺乏多 `本地端` `git pull` 橋接，衝突時污染工作區 | 純 64-hex `SHA-256` 三方對帳 + `_workspace_state.json` `{s, q}` 單調序號快轉橋接；工作區零 `.bak` |
| 切分支耗時 14~21 分鐘且 CoW 易產生斷鏈 Shortcut | 全量複製 0-byte Shortcut 樹撞上 Drive 3 writes/sec 寫入上限且人類拖曳上傳無法覆寫 Shortcut | 雲端 100% 實體檔案 + **無差量不建夾、有差量懶建立、合併後零差量自動蒸發之 Sparse Overlay**（`< 3s`） |
| `deduplicate=True` 靜默刪除雲端同名舊檔造成資料遺失 | 未檢查內容雜湊即對較舊 `fileId` 設 `trashed=true` | 同名同雜湊留最舊、餘移入 `_quarantine/`；同名異雜湊 fail-closed 報衝突停步；同名雙資料夾確定性歸併 |
| `--delete` 語意雞肋（不開則刪檔永遠復活，開了又怕誤刪） | 以 `--delete` 控制「是否收斂刪除」破壞三方狀態一致性 | **刪除永遠雙向收斂更新基準**；未帶 `--delete` 預設移入雙向對稱 `quarantine`，帶 `--delete` 才直接刪除 |

- **四大不可退化極簡紅線與八大架構不變量**：
  - **極簡紅線 ①（工作區零污染、零鎖檔、零雙寫設定）**：`project://` 內永不產生 `.bak`、`.conflict`、`.trash`、`.history`、`_wip/`、`.gdwsignore` 或 `assets.lock.json`；雲端無 `_blobs/`、無 0-byte Shortcut；寫入 `.gitignore` 的大檔案免雙寫額外白名單即自動同步至 `main/`。
  - **極簡紅線 ②（日常 3 指令上限）**：日常操作僅 `gdws sync`、`gdws status`、`gdws watch`（低頻僅 `gdws init`、`gdws clean`）；單檔或部分衝突直接透過 `gdws sync [paths...] --prefer local|remote` 解決，嚴禁新增 `branch`、`resolve`、`pin`、`gc` 子指令。
  - **極簡紅線 ③（零手動分支生命週期）**：有 Git 時唯讀跟隨 `.git/HEAD`，無 Git 時自動固定 `main`；`遠端` 僅讀寫雲端看得到的既有目錄（`main/` 或已建立之 `branches/<slug>/`），嚴禁自行新建分支資料夾。
  - **極簡紅線 ④（唯一對稱式安全網 `quarantine`）**：凡真衝突敗方、非快轉刪除／覆寫、以及無 Git 歷史大檔之快轉覆寫，一律移入雙向 `quarantine`（本地 `storage.local://gdrive-workspace/quarantine/`、雲端 `_quarantine/`）；乾淨 Git 追蹤檔快轉直接覆寫不製造 `quarantine` 噪音；顯式加 `--delete` 時改為直接刪除（本地 `unlink` / 雲端 `trashed=true`）。
  - **八大正確性不變量**：(1) 全路徑與分支名 `NFC` Unicode 正規化；(2) 本地雜湊快取 `local_hash_cache` 與同步基準 `branch_baselines` 絕對分離；(3) `L` 與 `R` 雙邊對稱套用 `is_sync_eligible` 資格遮罩；(4) `pushed` 與 `tombstones` 統一採用 `{s, q}` 單調序號（含 `s: null` 撤銷／刪除墓碑）及 `(main - active_tombstones) ⊕ overlay` 優先序；(5) `_workspace_state.json` 採寫後 `(sha256Checksum, parents, trashed)` 核驗＋最佳努力分頁版本鏈救援，且本地 `pending_pushed_sha` 唯有在寫後核驗通過才清除（唯讀 `--pull` / `--dry-run` 嚴禁刪除或清除任何待刷列）；(6) 換綁 `root_folder_id` 水位柵欄防跨倉誤刪（且唯讀 `gdws status` 保持零寫入零網路）；(7) 全量與局部／單向同步游標及 GC 嚴格隔離；(8) 大檔誤入 Git 版控雙態非阻斷防呆告警。

- **模組目錄與內部 `L0 -> L4` 單向偏序分層拓撲**：

```text
yscb/source/gdrive-workspace/
├── manifest.json                   # Tier 0 模組清單 (dependencies: core, gcp-support; optional: agents-workflow, knowledge-db)
├── configurable/
│   └── config.project.json.tmpl    # 預設組態模板 (6 個最小化組態欄位)
├── contributes/
│   ├── core.json                   # 靜態貢獻 gdrive-workspace/sync 空間基底
│   ├── gcp-support.json            # 貢獻 ["https://www.googleapis.com/auth/drive"]
│   ├── knowledge-db.json           # 貢獻 本地端、遠端、SparseOverlay、Quarantine 4 詞條
│   └── agents-workflow.json        # 貢獻 gdrive-workspace 技能與操作速查卡
├── assets/
│   ├── usage_guide.md
│   ├── config_guide.md
│   └── skills/gdrive-workspace/SKILL.md
├── sdk.py                          # [L0 公開契約層] 強型別不可變 DTO 與 3 支公開 TaskRef
├── module_entry.py                 # [L4 宣告式門面層] GdriveWorkspaceModule (5 支 CLI @task、@on_event、@periodic)
├── gdrive_workspace/
│   ├── config.py                   # [L0] GdriveWorkspaceConfig 與內部硬常數定義
│   ├── classifier.py               # [L1] NFC 正規化、雙邊對稱遮罩 is_sync_eligible、大小寫/Windows 保留名檢核
│   ├── git_probe.py                # [L1] .git 唯讀探測、分批防截斷 git check-ignore 路由與大檔版控雙態檢查
│   ├── drive_client.py             # [L1] Drive v3 REST 封裝 (Shared Drive 全參數、2.5 writes/s 節流、同名歸併)
│   ├── state_store.py              # [L2] state.db SQLite WAL 三表、換綁水位柵欄與 _yscb_watermarks 交易
│   ├── remote_state.py             # [L2] _workspace_state.json {s,q} 單調合併、寫後核驗、最佳努力版本救援與裁剪
│   ├── quarantine.py               # [L2] 本地與雲端對稱式 quarantine 搬移、canTrash 權限降級與逾期清理
│   ├── reconciler.py               # [L3] 崩潰 pending 補刷、五階雙向/單向對帳矩陣、大量推送煞車與自動蒸發
│   └── watcher.py                  # [L3] changes.list 增量輪詢與動態失效 ancestry_cache 全帳號抗噪過濾
└── tests/
```

```mermaid
graph TD
    M["module_entry.py (L4 GdriveWorkspaceModule)"] --> REC["reconciler.py (L3 5-Rule Reconciler & Auto-Evaporate)"]
    M --> WAT["watcher.py (L3 changes.list & Ancestry Filter)"]
    REC --> SS["state_store.py (L2 SQLite WAL & Rebind Fence)"]
    REC --> RS["remote_state.py (L2 Monotonic {s,q} Merge & Post-Verify)"]
    REC --> QUA["quarantine.py (L2 Symmetric Quarantine & Trash Fallback)"]
    REC --> CLS["classifier.py (L1 NFC & Symmetric Eligibility Mask)"]
    REC --> GIT["git_probe.py (L1 Batched Git Probe & Large-File Guard)"]
    REC --> DRV["drive_client.py (L1 Drive v3 & Shared Drive Client)"]
    WAT --> DRV
    WAT --> SS
    RS --> DRV
    QUA --> DRV
    SS --> CFG["config.py + sdk.py (L0 Pure Contracts)"]
    CLS --> CFG
    GIT --> CFG
    DRV --> CFG
```

#### 2.1.2 雲端（含 Shared Drive）與極簡 3 表本地儲存拓撲

- **Google Drive 根目錄結構**：常駐 `main/`（100% 實體檔案無 Shortcut）、按需 `branches/<slug>/`（NFC 分支名替換非 `[A-Za-z0-9._-]` 為 `__` 截斷 48 字元 + `--<sha256[:8]>`）、`_quarantine/<ts>_sync/` 與 `_workspace_state.json`（受 `MAX_JSON_FILE_BYTES = 4 MiB` 保護）。
- **`_workspace_state.json` 統一 `{s, q}` 單調結構**：`pushed` 與 `tombstones` 均採 `{"s": str | null, "q": int}`（`s: null` 表單調撤銷／刪除墓碑，根除多機併發聯集時舊墓碑復活）。
- **真實 Drive v3 無 `If-Match` 併發寫回三段協議**（僅 `本地端` 有待刷項執行，`遠端` 從不讀寫）：
  1. **讀前快照**：查 `root_folder_id` 下未刪除之 `_workspace_state.json`；初次雙機併發產多檔時依 `(createdTime ASC, id ASC)` 選正規檔，合併全檔鍵值後將重複檔移入 `_quarantine/`。
  2. **確定性全序單調合併與寫入**：以 `(q, 1 if s is not None else 0, s or "")` 取較大者，自 `max(remote.next_seq, max_existing_q + 1)` 分配遞增 `assigned_q`，`PATCH uploadType=media`（絕不設 `keepRevisionForever=true`）。
  3. **最佳努力版本鏈加速救援＋父目錄存活斷言＋權威寫後核驗**：`try/except` 呼叫 `revisions.list` 分頁至末頁嘗試救援中間修訂（遇 `403/404` 靜默略過）；靜置 `150 ms` 後 `files.get(fields="id,headRevisionId,sha256Checksum,parents,trashed")` 斷言 `not trashed and root_folder_id in parents` 與 `sha256Checksum == expected_sha`（遭覆蓋則重讀驗鍵並至多重試 3 次）；唯有核驗通過才清除本地 `pending_pushed_sha`（及刪除 `'__DELETED__'` 列）並更新 `seen_seq`。失敗則保留待刷列、不推進游標，拋可重試 `BUSINESS_FAILURE`。
- **防膨脹 GC**：全量雙向無誤收尾時剪枝死分支鍵，並將 `s == null` 墓碑依 `q` 保留最新 `2,000` 筆。
- **Shared Drive 全參數與 `canTrash` 降級**：`gdws init` 存 `drive_id` 至 `_yscb_watermarks`，全請求帶 `supportsAllDrives=true`（`list` 帶 `includeItemsFromAllDrives=true`，Shared Drive 帶 `corpora="drive"` + `driveId`）。`--delete` 刪遠端前查 `capabilities.canTrash`：`False` 自動降級移入 `_quarantine/<ts>_untrashable/`；連移父目錄亦 `403` 則拋 `ACCESS_DENIED`。
- **本地 `state.db` SQLite WAL 三表 Schema + `_yscb_watermarks`**：
  - `local_hash_cache(rel_path PK, local_size, local_mtime_ns, local_space_blake2b, cached_sha256)`
  - `branch_baselines(branch, rel_path PK, baseline_sha256, seen_seq, remote_file_id, remote_is_overlay, pending_pushed_sha)`（本地刪遠端未刷完時保留原 `baseline_sha256` + `pending_pushed_sha='__DELETED__'`，嚴禁於 `--pull`/`--dry-run` 刪列）
  - `upload_sessions(branch, rel_path PK, local_sha256, expected_remote_sha256, remote_file_id, session_uri, created_at_ms)`
  - 水位鍵：`root_folder_id`、`drive_id`、`changes_page_token`、`last_full_sync_ms`、`last_active_branch`。
  - **換綁水位柵欄（唯讀／可寫嚴格分離）**：水位非空且與 `config.root_folder_id` 不符（或空水位卻有 `branch_baselines`）立即 fail-closed 拋 `BUSINESS_FAILURE` 提示 `gdws init <id> --rebind`；新 `git clone` 空水位時 `gdws status` 保持 100% 零網路零 DB 寫入（`watermark_initialized=False`），`gdws sync` 首次非 dry-run 才寫入水位；`gdws init --rebind` 單交易清空 `branch_baselines` / `upload_sessions` 並重置游標（保留 `local_hash_cache`）。

#### 2.1.3 組態契約、Model B+ 雙邊對稱遮罩與大檔版控防呆告警

- **最小組態 `GdriveWorkspaceConfig`（6 欄位）**：`root_folder_id: str = ""`、`branch_mode: Literal["auto", "flat-main"] = "auto"`、`exclude: tuple[str, ...] = ()`、`include: tuple[str, ...] = ()`、`watch_enabled: bool = False`（`config.local.json`）、`git_large_file_warn_mb: int = 50`（`<= 0` 停用）。
- **固定硬常數**：`WATCH_INTERVAL_SEC=60.0`、`WRITE_RATE_LIMIT_RPS=2.5`、`MASS_PUSH_WARN_FILES=500`、`MASS_PUSH_WARN_BYTES=500 MiB`、`MAX_NULL_TOMBSTONES=2000`、`RESUMABLE_THRESHOLD_BYTES=5 MiB`、`GIT_BATCH_MAX_PATHS=500`、`GIT_BATCH_MAX_STDIN_BYTES=128 KiB`、`GIT_MAX_OUTPUT_BYTES=8 MiB`。
- **Model B+ 第一階（雙邊對稱遮罩 `is_sync_eligible`）**：
  1. `HARD_SECURITY_EXCLUDES`（不可豁免）：`.git/**`、`.env`、`.env.*`、`*.pem`、`*.key`、`*.p12`、`*client_secret*.json`、`*credentials*.json`、`.DS_Store`、`Thumbs.db` 及 `yscb` 內部執行期目錄。雙邊硬忽略，雲端誤傳記 `skipped_security_excluded`。
  2. `DEFAULT_BUILD_EXCLUDES + config.exclude`（可由 `config.include` 豁免）：雙邊軟忽略；新增 `exclude` 時僅刪本地陳舊 `B` 列，嚴禁誤刪雲端既有檔。
  3. **大量推送確定性煞車**：先套 `[paths...]` 過濾，若實際上傳 `> 500` 檔或 `> 500 MiB` 且未帶 `--yes` / `--dry-run`，確定性拋 `YscbError(ErrorCode.SECURITY_GATED)` 列出前 5 大資料夾。
- **Model B+ 第二階（唯讀 Git 探測、分批防截斷路由與陰影偵測）**：
  - 無 `.git` 或 `flat-main` 固定 `"main"`；Detached HEAD 僅允 `--pull` 與 `status`（雙向/`--push` 拋 `BUSINESS_FAILURE`）；外部 Worktree `gitdir:` 指向不可讀路徑時 fail-closed 拋 `BUSINESS_FAILURE`。
  - `_run_git_nul_batched`：經 NUL `stdin` 每批 `<= 500` 筆且 `<= 128 KiB`，`max_output_bytes=8 MiB`，嚴查 `timed_out`/`truncated`。
  - `active_branch != "main"` 時以 `git check-ignore -z --stdin` 分流：被忽略之合格大檔 $\to$ `branch_key="main"`（跨分支共享零雙傳），未忽略 $\to$ `active_branch`（Sparse Overlay）。路由遷移僅清舊鍵 baseline；若本地路由 `"main"` 卻同時存在 `branches/<active_slug>/<rel_path>` 報 `ConflictItem(kind="ROUTE_SHADOW")`。
- **大檔誤入 Git 雙態非阻斷告警**：`size_bytes > git_large_file_warn_mb * 1 MiB` 記憶體初篩為空時 `0` 次 Git 呼叫；否則分批 `git check-ignore` + `git ls-files -z --pathspec-from-file=- --pathspec-file-nul`（舊 Git `< 2.25` 退回 `<= 4,096` 字元分批）+ `git check-attr filter`（`filter=lfs` 自動豁免），輸出 `GIT_TRACKED` / `UNTRACKED_UNIGNORED` 非阻斷提示（`exit_code` 維持 `0`）。

#### 2.1.4 純雜湊三方對帳、單向／雙向投影矩陣與跨平台碰撞防禦引擎

- **兩段式雜湊快檢與跨平台預檢**：以 `SpaceFileEntry.(size_bytes, mtime_ns, content_hash)` 命中 `local_hash_cache` 跳過重讀，未命中才經 `ScopedVfs.open_read` 計算 64-hex `SHA-256`。啟動期實測大小寫敏感度，不敏感磁碟按 `(branch_key, rel_path.casefold())` 攔截大小寫碰撞為 `CASE_COLLISION`；Windows 攔截保留裝置名與非法尾字元為 `skipped_illegal_path`；Google 原生 Docs 標記 `skipped_native_docs`；命中根 `.gitignore` 或 `/readonly` 標記 `skipped_protected` 單檔跳過。
- **Step 0 補刷與明確括號 `EffectiveRemote`**：參數互斥（`--pull`+`--push`、`--pull --prefer local`、`--push --prefer remote` 拋 `CONFIG_INVALID`）；`both`/`push` 非 dry-run 先補刷 `pending_pushed_sha`。非 `main` 分支定義 **`EffectiveRemote(branch_key) = (main - active_tombstones[branch_key]) ⊕ branches/<slug>`**（先扣墓碑、後疊實體 Overlay，實體 overlay 永勝出；未刷 `'__DELETED__'` 列於 `--pull`/`--dry-run`/`status` 視為 `effective_B=None` 但嚴禁刪列或清空待刷標記）。
- **五階三方對帳矩陣（以 `B` 表 `effective_B`）**：
  1. `L == R`：對齊 `B` 與 `seen_seq`（無未刷 pending 且皆 `None` 才刪列）；非 `main` 若 overlay 雜湊等於 `main` 自動蒸發冗餘 overlay。
  2. `M != None and seen_seq < M.q and L == M.s and R != L`（多本地端 `git pull`/`clone` 快轉）：若屬非 Git `.gitignore` 共用大檔先備份 `L` 至本地 `quarantine/`，再套用 `R`。
  3. `B == R and L != B`（僅本地異動）：上傳 `L` 原地更新並設 `pending_pushed_sha=L`；`L == None` 則雲端移 `_quarantine/`（或 `--delete` 依 `canTrash` trash／降級），保留 `baseline_sha256` + `pending_pushed_sha='__DELETED__'`。
  4. `B == L and R != B`（僅遠端異動）：`R != None` 經 `download_to_vfs` 核驗落盤；`R == None` 本地移 `quarantine/`（或 `--delete` 刪除）並刪 `B` 列。
  5. 其餘（真雙端衝突，含已見 `M.q` 後刻意回滾或 `main/` 更新與墓碑衝突）：未帶 `--prefer` 跳過記 `conflicts`（`exit_code=1`）；`--prefer local|remote` 將敗方移入對稱 `quarantine` 後覆寫。
- **單向投影嚴格隔離**：`--pull` 跳過 Step 0、規則 1 不刪待刷列亦不蒸發遠端、規則 3 跳過記 `skipped_direction_count`、規則 5 僅允 `--prefer remote`；`--push` 跳過規則 2 與規則 4、規則 5 僅允 `--prefer local`。
- **同名歸併與 Resumable 咬合**：同名雙資料夾按 `(createdTime ASC, id ASC)` 確定性歸併（異雜湊子項報 `REMOTE_DUPLICATE`）；同名檔同雜湊留最舊、餘移 `_quarantine/`（異雜湊報 `REMOTE_DUPLICATE`）。Resumable 續傳前核驗 `L == session.local_sha256` 與遠端未變動，遇 `GcpResumableSessionExpiredError` 清列重開。

#### 2.1.5 公開契約門面 `yscb.gdrive_workspace.sdk`、背景監視、CLI 與驗收門檻

- **公開 DTO 與 3 支 `TaskRef`**：`LargeFileWarning`、`ConflictItem`、`SyncInput`/`SyncOutput`（`exit_code = 1 if conflicts else 0`，`GDWS_SYNC_REF`）、`StatusInput`/`StatusOutput`（`exit_code = 0`，`GDWS_STATUS_REF`）、`CleanInput`/`CleanOutput`（`GDWS_CLEAN_REF`）。
- **CLI 5 子命令（均 `HYBRID` / `interactive_tty=False`）**：
  - `yscb gdws sync [paths...] [--pull|--push] [--prefer local|remote] [--delete] [--dry-run] [--yes]`（`CONDITIONAL / lock="gdws:sync"`；唯有全量 `paths==()` + `both` + 非 dry-run + 狀態核驗通過 + `conflicts==()` 才推進 `changes_page_token` 與執行死分支蒸發／2,000 筆墓碑裁剪）
  - `yscb gdws status [--remote]`（`SAFE / 無鎖 PARALLEL MVCC`，預設零網路零 DB 寫入）
  - `yscb gdws watch [on | off]`（`CONDITIONAL`，委派 `core.config.set` 寫 `config.local.json` 之 `watch_enabled`）
  - `yscb gdws init <folder_id_or_url> [--local] [--rebind]`（`CONDITIONAL / lock="gdws:sync"`）
  - `yscb gdws clean [--days 30] [--delete]`（`CONDITIONAL / lock="gdws:sync"`）
- **背景監視與動態失效 `ancestry_cache`**：`@on_event(SPACE_UPDATED_EVENT, background_only=True)` + `@periodic(interval_sec=60.0, enabled_config_key="watch_enabled")`，遇 `ctx.has_foreground_waiters()` 讓步；`ancestry_cache`（上限 4,096）凡遇 folder 或 `removed=True` 變更事件立即清空防毒化。
- **必測驗收門檻**：`dev check gdrive-workspace --strict` 0 豁免 + `DataclassCodec` 往返 + `-W error::ResourceWarning` 0 警告 + **11 大狀態機回歸劇本（A～K）**：(A) 本地回滾防誤快轉、(B) 多本地端 `git pull` 零假衝突、(C) 無 `If-Match` 雙機併發與 `revisions.get` 403 降級、(D) 分支刪後重建與 `--pull` 待刷刪除列保護、(E) 換綁柵欄與新 clone 離線 status、(F) 雙邊遮罩防 `.env` 倒灌與 `exclude` 誤刪、(G) Model B+ 分批防截斷與大檔雙態告警、(H) `--pull`/`--push` 隔離與局部游標守衛、(I) `ancestry_cache` 跨區拖曳失效與 `canTrash=False` 降級、(J) Resumable 本地改檔與 404/410 過期、(K) NFC 與大小寫碰撞防護。

### 2.2 母倉實體源碼審批核驗（Codebase Audit Findings）

針對 `yscb/source/core/`、`yscb/source/dev/`、`yscb/source/agents-workflow/` 及 `plans/roadmap/` 現況進行核驗，結果如下：

#### 已驗證完全相容項目
- **唯讀探測 `project://.git/HEAD` 合法放行**：核查 `yscb/source/core/core/filesystem/vfs/scoped.py` 確認 `_is_project_control_uri` 僅於 `_check_scheme_write_error`（寫入路徑）攔截 `.git` 與根 `.gitignore`；`_check_scheme_read_error` 允許模組唯讀讀取 `project://.git/HEAD`，同時對 `project://.gitignore` 寫入受控保護（與規格 §4.1 `skipped_protected` 行為完全一致）。
- **`core.config.set` 跨模組自寫合法**：核查 `yscb/source/core/core/surface/bootstrap/system_access.py:207`（`verify_config_write_access`）確認非 core 模組呼叫 `core.config.set` 修改「自身模組」組態（`target_module == caller_mod`）合法放行，`gdws init` 與 `gdws watch on|off` 可安全委派。
- **Core 執行期原語全數齊備**：`TaskContext.run_process(..., input=..., max_output_bytes=...)`、`ctx.has_foreground_waiters()`、`@periodic(..., enabled_config_key=...)`、`@on_event(SPACE_UPDATED_EVENT, background_only=True)`、`ModuleDatabase.read_snapshot()`、`SpaceFileEntry.(size_bytes, mtime_ns, content_hash)`、`ErrorCode.{SECURITY_GATED, CONFIG_INVALID, BUSINESS_FAILURE, ACCESS_DENIED, READONLY_VIOLATION}`、`HOW_TO_YSCB_MODULES` / `HOW_TO_CONFIG_MODULES` 插槽皆存在於母倉。

#### 審批檢出之必須對齊項目（進入實作前須拍板）

| 編號 | 嚴重級別 | 原稿設計點 | 母倉實證衝突與風險 | 建議修訂方案 |
| :--- | :--- | :--- | :--- | :--- |
| **B-01** | **P0（架構邏輯陷阱）** | §1.3 `contributes/core.json` 貢獻 `gdrive-workspace/sync` 空間基底，§3.4/§4.1 經 `SpaceClient` 取 `SpaceFileEntry` 掃描本地檔；同時 Model B+ 要求被 `.gitignore` 忽略之大檔必須自動同步 | 若 `gdrive-workspace/sync` 空間的 `SpaceSpec` 沿用預設 `respect_gitignore=True`（或未明確關閉），`SpaceClient.list_files` 會直接把 `.gitignore` 內的大型二進位檔全數過濾掉，導致 Model B+ 核心賣點完全失效 | 在 `contributes/core.json` 宣告 `gdrive-workspace/sync` 空間時**必須顯式設定不套用 `.gitignore` 過濾**（僅在空間層或模組 `is_sync_eligible` 套用 `HARD_SECURITY_EXCLUDES` 與軟忽略規則），並納入必測回歸驗證 |
| **B-02** | **P1（與 R01 連動）** | §4.2 依賴 `GcpTransport.download_to_vfs` 串流下載大檔至 `project://` | 強依賴 `R01` 審批項 `A-01`（`core` 補齊 `ScopedVfs` 串流寫入原語，避免 `FORBIDDEN_RAW_OPEN` 衝突） | 隨 `R01` `A-01` 決策連動落實，不另開特例 |
| **B-03** | **P1（SDK 呼叫細節）** | §5.2 `gdws watch` / `gdws init` 委派 `core.config.set` | `core.surface.sdk` 目前未匯出 `CORE_CONFIG_SET_REF` 常數；`ConfigSetInput` 位於 `core.surface.bootstrap.system_contracts`（內部模組禁跨匯入） | 確認採 `core.surface.sdk` 補匯出公開 `CORE_CONFIG_SET_REF`（或於 `gdrive-workspace` 宣告等價 typed `TaskRef`）呼叫 `core.config.set` |
| **B-04** | **P2（路徑與存量資產對齊）** | 原稿寫 `core_v2/yscb/source/gdrive-workspace/`；未提及既有 1.x 儲備提案 | ① 實際路徑為 `yscb/source/gdrive-workspace/`。② `plans/roadmap/gdrive_git_bundle_and_patch_workflow.md`（`Deferred`）仍引用 1.x `gdrive-support` / `repo_sync` / `.yscb_gdrive.json` | 實作對齊 `yscb/source/gdrive-workspace/`；既有 Roadmap 提案維持 `Deferred` 或於交付後決定更新／清理 |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：`gdrive-workspace 2.0` 的領域模型（純 SHA-256 三方對帳、`{s, q}` 單調序號快轉、無 `If-Match` 寫後核驗＋本地持久閘門、Sparse Overlay 自動蒸發、Model B+ 雙邊對稱遮罩與 11 大回歸劇本）設計高度成熟，且 `.git/HEAD` 唯讀探測與 `core.config.set` 自寫皆已實證相容 Core 2.0；進入實作前僅須鎖定 **`B-01`（`gdrive-workspace/sync` `SpaceSpec` 關閉 `.gitignore` 過濾防大檔蒸發）** 與 **`B-02`/`B-03`（連動 `core` SDK 原語補齊）**。
- **後續建議**：
  1. 與 `R01`（`gcp-support 2.0`）審批項一併完成拍板後，依依賴拓撲規劃 3 個子計畫依序交付：`sub_01` `core` 最小原語補齊（`ScopedVfs` 串流寫入 / `0o600` 權限 / `TaskContext` TTY I/O / `CORE_CONFIG_SET_REF`）$\to$ `sub_02` `gcp-support 2.0` $\to$ `sub_03` `gdrive-workspace 2.0`。
  2. 維持 `plans/2026_12_26_1335_vscode_support_v2_migration` 暫停，待上述交付完成後再恢復處理 `vscode-support` 最終對接。

- **拍板紀錄（2026-12-27）**：開發者已明確授權先於 `core` 補齊 `B-03`（公開 `core.config.set` `TaskRef`）並連動 `B-02`（`A-01` 串流下載原語）；`gdrive-workspace 2.0` 實作同步落實 `B-01`（`gdrive-workspace/sync` `SpaceSpec` 關閉 `.gitignore` 過濾）與 `B-04`（路徑與 Roadmap 對齊）。

- [x] 確認開發者對 `gdrive-workspace 2.0` 設計規格與審批項（`B-01`～`B-04`）之拍板
