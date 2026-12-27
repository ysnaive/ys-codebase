# 連續推進綜合規格與實作紀錄：`sub_03_gdrive_workspace_v2` (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游討論**：[R02_gdrive_workspace_v2_design.md](../R02_gdrive_workspace_v2_design.md)、[batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | 雲端拓撲與 `_workspace_state.json` `{s,q}` 寫後核驗 | `main/` + 按需 `branches/<slug>/` + `_quarantine/` + `_workspace_state.json`；統一 `{s,q}`（含 `s: null` 單調撤銷）；三段式讀前合併→PATCH→寫後 `(not trashed, root in parents, sha256)` 核驗＋最佳努力 `revisions.list` 救援＋本地 `pending_pushed_sha` 持久閘門；全量同步自動剪枝死分支並保留最新 `2,000` 筆 null 墓碑 | R02 | P0 |
| **FR-02** | 3 表 SQLite WAL、Shared Drive 與換綁水位柵欄 | `local_hash_cache` / `branch_baselines` / `upload_sessions` + `_yscb_watermarks`；換綁未帶 `--rebind` Fail-Closed；新 clone 空水位 `gdws status` 零網路零 DB 寫入；Shared Drive 全參數 (`supportsAllDrives`/`driveId`/`corpora`) 與 `canTrash=False` 降級移 `_quarantine/` | R02 | P0 |
| **FR-03** | Model B+ 雙邊對稱遮罩、分批 Git 路由與大檔版控告警 | `contributes/core.json` 關閉 `.gitignore` 過濾（`B-01`）；雙邊對稱 `is_sync_eligible`；分批防截斷 `git check-ignore -z --stdin` 將被忽略合格大檔路由至 `main/`（`ROUTE_SHADOW` 偵測）；大檔版控雙態非阻斷告警（`GIT_TRACKED`/`UNTRACKED_UNIGNORED`，`filter=lfs` 豁免，無超標時 0 次 Git 呼叫）；大量推送煞車（`>500` 檔或 `>500 MiB` 拋 `SECURITY_GATED`） | R02, B-01 | P0 |
| **FR-04** | 五階三方/單向對帳、同名歸併與 Resumable 咬合 | 明確優先序 `EffectiveRemote = (main - active_tombstones) ⊕ overlay`；五階對帳 + `--pull`/`--push` 嚴格隔離（`--pull` 永不刪待刷刪除列）；同名雙夾確定性歸併、同名異雜湊報 `REMOTE_DUPLICATE`；Resumable 續傳前核對 `L` 與遠端並處理 `GcpResumableSessionExpiredError`；跨平台 NFC 與大小寫碰撞 `CASE_COLLISION` | R02, B-02 | P0 |
| **FR-05** | 5 支 CLI、公開 SDK 與動態失效 `ancestry_cache` 監視 | `gdws sync\|status\|watch\|init\|clean`（`init`/`watch` 走 `CORE_CONFIG_SET_REF`）；`sdk.py` 公開 DTO 與 3 `TaskRef`；`@on_event(SPACE_UPDATED_EVENT)` + `@periodic(60s, enabled_config_key="watch_enabled")` + folder/`removed` 觸發 `ancestry_cache` 清空 | R02, B-03 | P0 |
| **EC-01** | 11 大狀態機回歸劇本（A～K）全綠 | 完整驗證 R02 §6 定義之劇本 A～K（回滾防快轉、`git pull` 快轉、無 If-Match 併發+403 降級、分支刪後重建+`--pull` 保護、換綁柵欄+離線 status、雙邊遮罩防 `.env`/exclude 誤刪、分批路由+大檔告警、單向隔離+局部游標、`ancestry_cache` 失效+`canTrash=False`、Resumable 改檔/410、NFC+大小寫碰撞） | R02 | P0 |
| **NFR-01** | 零豁免合規與生態投影 | Tier 0 純標準庫；`dev check gdrive-workspace --strict` 0 豁免通過；`-W error::ResourceWarning` 0 警告；`kdb docs check --strict` 與 `aw release` 全綠 | R02 | P0 |

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：嚴守 `L0 -> L4` 單向偏序：`sdk.py` + `config.py`（L0）← `classifier.py` + `git_probe.py` + `drive_client.py`（L1）← `state_store.py` + `remote_state.py` + `quarantine.py`（L2）← `reconciler.py` + `watcher.py`（L3）← `module_entry.py`（L4）。
- **測試策略歸類**：新建業務／子系統 → 新建 3 份子系統歸戶測試檔：`tests/test_classifier_git_and_state.py`（劇本 E, F, G, K）、`tests/test_remote_state_and_reconciler.py`（劇本 A, B, C, D, H, J）、`tests/test_watcher_and_cli.py`（劇本 I、CLI `init/status/watch/clean` 與 Codec 契約）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/gdrive-workspace/{manifest.json,configurable/,contributes/,assets/,README.md}` | New/Modify | 模組清單、空間基底（無 `!gitignore`）、Drive Scope、詞條、技能與速查卡 |
| `yscb/source/gdrive-workspace/sdk.py` | New | L0 公開 DTO 與 `GDWS_SYNC_REF` / `GDWS_STATUS_REF` / `GDWS_CLEAN_REF` |
| `yscb/source/gdrive-workspace/gdrive_workspace/{config,classifier,git_probe,drive_client}.py` | New | L0~L1 組態、NFC/遮罩/碰撞檢核、分批 Git 探測與 Drive v3 客戶端 |
| `yscb/source/gdrive-workspace/gdrive_workspace/{state_store,remote_state,quarantine}.py` | New | L2 3 表 SQLite WAL、`{s,q}` 寫後核驗合併與雙向對稱隔離區 |
| `yscb/source/gdrive-workspace/gdrive_workspace/{reconciler,watcher}.py` | New | L3 五階對帳引擎與動態失效 `ancestry_cache` 增量輪詢 |
| `yscb/source/gdrive-workspace/module_entry.py` | Modify | L4 `GdriveWorkspaceModule`（5 支 CLI `@task`、`@on_event`、`@periodic`） |
| `yscb/source/gdrive-workspace/tests/test_*.py` | New | 完整驗證劇本 A～K 之 3 份子系統測試檔 |

- **ADR-01**：`contributes/core.json` 宣告 `gdrive-workspace/sync` 空間時明確不組合 `!gitignore`，使 Core `SpaceScanner` 保留 `.gitignore` 大檔於 `SpaceFileEntry`，再由 `classifier.is_sync_eligible` 與 `git_probe` 執行 Model B+ 雙邊遮罩與跨分支路由。

---

## 3. 介面與例外契約規格 (P03)

```python
# yscb.gdrive_workspace.sdk (sdk.py)
@dataclass(frozen=True, slots=True)
class LargeFileWarning:
    rel_path: str; size_bytes: int; git_state: Literal["GIT_TRACKED", "UNTRACKED_UNIGNORED"]; remediation: str
@dataclass(frozen=True, slots=True)
class ConflictItem:
    branch_key: str; rel_path: str
    kind: Literal["CONTENT_CONFLICT", "REMOTE_DUPLICATE", "CASE_COLLISION", "ROUTE_SHADOW"]
    local_sha256: Optional[str]; remote_sha256: Optional[str]; remediation: str
@dataclass(frozen=True, slots=True)
class SyncInput:
    paths: tuple[str, ...] = (); direction: Literal["both", "pull", "push"] = "both"
    prefer: Optional[Literal["local", "remote"]] = None
    delete: bool = False; dry_run: bool = False; yes: bool = False
@dataclass(frozen=True, slots=True)
class SyncOutput(HumanRenderable, ExitCodeProvider): ...
@dataclass(frozen=True, slots=True)
class StatusInput:
    remote: bool = False
@dataclass(frozen=True, slots=True)
class StatusOutput(HumanRenderable, ExitCodeProvider): ...
@dataclass(frozen=True, slots=True)
class CleanInput:
    days: int = 30; delete: bool = False
@dataclass(frozen=True, slots=True)
class CleanOutput(HumanRenderable): ...
GDWS_SYNC_REF: TaskRef[SyncInput, SyncOutput]
GDWS_STATUS_REF: TaskRef[StatusInput, StatusOutput]
GDWS_CLEAN_REF: TaskRef[CleanInput, CleanOutput]
```

- **錯誤與例外契約**：未綁定 `root_folder_id` 拋 `CONFIG_INVALID`；換綁未帶 `--rebind` / Detached HEAD 寫入 / 外部 Worktree 拋 `BUSINESS_FAILURE`；大量推送未帶 `--yes` 拋 `SECURITY_GATED`；唯讀遠端權限拋 `ACCESS_DENIED`。
- **Bottom-Up 實作順序**：`sdk.py` + `config.py` → `classifier.py` + `git_probe.py` + `drive_client.py` → `state_store.py` + `remote_state.py` + `quarantine.py` → `reconciler.py` + `watcher.py` → `module_entry.py` → 11 大劇本測試 → `README.md` + `docs/gdrive-workspace/`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若本地在非 `main` 分支刪除了繼承自 `main/` 的檔案，狀態檔尚未刷完即斷線，隨後使用者先跑 `--pull` 會不會把檔案誤從 `main/` 拉回復活？解法：`branch_baselines` 保留原 `baseline_sha256` 與 `pending_pushed_sha='__DELETED__'`，`EffectiveRemote` 將本地待刷刪除列併入 `active_tombstones`，且 `--pull`/`--dry-run`/`status` 嚴禁刪除或清空該列。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/gdrive-workspace/{README,spec}.md` | New | 模組總覽、不變量、Model B+、五階對帳與 CLI/SDK 規格 |
| **微觀 (Docstrings)** | `yscb/source/gdrive-workspace/**/*.py`, `README.md` | New/Modify | 公開契約 Docstrings 與用戶手冊 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：配置 `manifest.json`、`configurable/`、`contributes/`、`assets/`（含技能與無 `!gitignore` 空間基底）
- [x] **TASK-02**：實作 L0~L1（`sdk.py`、`config.py`、`classifier.py`、`git_probe.py`、`drive_client.py`）
- [x] **TASK-03**：實作 L2~L4（`state_store.py`、`remote_state.py`、`quarantine.py`、`reconciler.py`、`watcher.py`、`module_entry.py`）
- [x] **TASK-04**：撰寫 3 份測試檔覆蓋劇本 A～K 並通過 `dev check gdrive-workspace --strict` 與 `dev test gdrive-workspace --all-scopes`
- [x] **TASK-DOC**：更新 `yscb/source/gdrive-workspace/README.md` 與 `docs/gdrive-workspace/{README,spec}.md`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | Core 2.0 CLI 保留全域旗標 `--yes`，因此 `gdws sync` 的 CLI 放行大量上傳旗標定名為 `--confirm-large`（內部仍映射至 `SyncInput.yes`）；同步於 `README.md`、`SKILL.md`、`usage_guide.md` 與錯誤訊息對齊 | 已對齊並通過 `dev check gdrive-workspace --strict` |
