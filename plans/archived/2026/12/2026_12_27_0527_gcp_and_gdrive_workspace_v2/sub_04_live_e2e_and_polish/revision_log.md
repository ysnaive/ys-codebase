# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件受開發者顯式授權啟動 `code.iterate` 高頻短循環源碼開發流程：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行（`<= 100 LOC`）修訂上限。
- **強制底線**：全程維持「零臆測（Zero Speculation）」、「零敷衍修補（Zero Shallow Patches）」、第一方架構邊界隔離與實機回歸測試紀律；高頻迭代結束後直通 `code.p06`（全量 `REV-XX` 追溯測試與開發者簽核）及 `code.p07`（雙層文檔對齊結案）。
- **授權範圍與目標**：針對 `gcp-support 2.0` 與 `gdrive-workspace 2.0` 進行實機 Google OAuth / Google Drive 端到端驗證、雲端 `repo/` 分層拓撲與參數化 `default_branch` 重構、遠端 Gemini／協作者操作規範 `README.md` 與預建 `_quarantine/` 補齊，以及過程中排查之細節修正。

---

## 1. 短循環迭代紀錄 (Short-Cycle Iterations)

### [REV-01] gcp_json_thaw
- **異動檔案**：`yscb/source/gcp-support/sdk.py`、`yscb/source/gcp-support/tests/test_transport_and_cli.py`
- **變更摘要**：修正 `GcpTransport`（`request_json`、`_build_multipart_payload`、`_upload_resumable`）在透過 `DataclassCodec` 收到凍結 `MappingProxyType` 載荷時 `json.dumps` 拋出 `TypeError` 之問題，補齊遞迴解凍編碼 `_thaw_json` / `_encode_json_compact` 與 3 路徑（JSON PATCH / multipart / resumable）迴歸單元測試。
- **驗證結果**：`dev check gcp-support --strict` PASS（10 files, 0 fails/warns）；`dev test gcp-support --all-scopes` PASS（10/10, 0 ResourceWarning）；`dev build` + `install gcp-support@build --force` 熱部署成功；實機透過 `gcp-support.rest_call` 執行 Google Drive v3 `PATCH` 清理 3 筆 1.x 遺留項目全數 HTTP 200。
- [x] 完成變更與回歸驗證

### [REV-02] gdrive_repo_topology_and_remote_guides
- **異動檔案**：`yscb/source/gdrive-workspace/gdrive_workspace/{config,classifier,git_probe,state_store,remote_state,reconciler,remote_guide}.py`、`yscb/source/gdrive-workspace/module_entry.py`、`yscb/source/gdrive-workspace/tests/{test_classifier_git_and_state,test_remote_state_and_reconciler,test_watcher_and_cli}.py`
- **變更摘要**：
  1. `GdriveWorkspaceConfig` 新增選配參數 `repo_dir: str = "repo"` 與 `default_branch: str = "main"`（含 fail-closed 保留名與路徑安全校驗）；所有基底分支邏輯改以 `cfg.default_branch` 參數化取代硬編碼 `"main"`。
  2. 雲端拓撲恢復 `<root>/<repo_dir>/` 分層隔離並取消 `branches/` 中間層，基底分支（`<default_branch_dir>/`）與非基底分支（`<slug>/`）平鋪於 `<repo_dir>/` 下；`<root>/` 外層保留為永不同步之純雲端自由區且 `AncestryNoiseFilter` 監控根精準收斂至 `repo_folder_id`。
  3. 新增 `remote_guide.py`，於 `gdws init` 預建 `<repo_dir>/`、`<repo_dir>/<default_branch_dir>/` 與 `<repo_dir>/_quarantine/`，並冪等維護 `<root>/README.md`（保留使用者自訂內容與受託管區塊）與 `<repo_dir>/README.md`（面向網頁版 Gemini 與協作者之防轉 Google Docs／`_quarantine/`／`_workspace_state.json` 守則）。
- **實機驗證結果**：`python yscb.py dev check gdrive-workspace --strict` PASS（18 files, 0 fails/warns）；`python yscb.py dev test gdrive-workspace --all-scopes` PASS（15/15, 0 failed, 0 skipped, 0 ResourceWarning）；已執行 `dev build gdrive-workspace` 與 `install gdrive-workspace@build --force` 熱部署。

### [REV-03] pure_repo_root_trash_and_state
- **異動檔案**：`yscb/source/gdrive-workspace/gdrive_workspace/{config,remote_guide,reconciler}.py`、`yscb/source/gdrive-workspace/module_entry.py`、`yscb/source/gdrive-workspace/tests/{test_classifier_git_and_state,test_remote_state_and_reconciler,test_watcher_and_cli}.py`、`yscb/config/gdrive-workspace/config.project.json`
- **變更摘要**：
  1. 依選項 A 淨化 `<root>/<repo_dir>/` 為 100% 純分支資料夾容器（僅含 `<default_branch_dir>/` 與非基底 `<slug>/`）；雲端安全回收區改名為 `.trash/` 並與 `.yscb_workspace_state.json` 一併提升至 `<root>/` 層級（自動置頂且可供自由區與同步倉共用）。
  2. 將遠端 Gemini 與外部協作者操作守則整併進唯一 `<root>/README.md` 受託管區塊（不再於 `<repo_dir>/` 產生第二份 `README.md`）。
  3. 本倉 `yscb/config/gdrive-workspace/config.project.json` 設定 `default_branch="core_v2"` 與 `exclude=["plans/archived/**", ".agents/**", ".vscode/**"]`。
- **實機驗證結果**：`python yscb.py dev check gdrive-workspace --strict` PASS（18 files, 0 fails/warns）；`python yscb.py dev test gdrive-workspace --all-scopes` PASS（15/15, 0 ResourceWarning）；`dev build` + `install gdrive-workspace@build --force` 熱部署成功；實機 `gdws init 1MeDEInAzn11JobNbfA_6uQ2OPpRTGAhF` 建立 `<root>/.trash/`、`repo/core_v2/` 與統一 `<root>/README.md`；`gdws status` 與 `gdws sync --dry-run` 均精準收斂為 `pending_push=104`（0 衝突）。

### [REV-04] zero_default_gdws_sync_space_remove_alias_and_live_e2e
- **異動檔案**：`yscb/source/gdrive-workspace/contributes/{core,knowledge-db}.json`、`yscb/source/gdrive-workspace/gdrive_workspace/{config,quarantine,reconciler,remote_guide,state_store}.py`、`yscb/source/gdrive-workspace/{module_entry,sdk}.py`、`yscb/source/gdrive-workspace/{README.md,assets/usage_guide.md,assets/config_guide.md,assets/skills/gdrive-workspace/SKILL.md}`、`yscb/source/gdrive-workspace/tests/{_fake_drive,test_watcher_and_cli}.py`、`yscb/config/core/contribute.json`
- **變更摘要**：
  1. **零預設顯式 Opt-in 空間模型（`/gdws_sync`）**：`contributes/core.json` 改宣告零入口聯集錨點 `gdrive-workspace/gdws_sync`（`entries: []`、`watch: true`，由 Core 自動合成 `/gdws_sync`），移除 `scan_local_workspace` 舊 `project://` 靜默回退，開箱 0 檔 Fail-Safe；專案與相依模組透過 `config://core/contribute.json` 顯式宣告 `gdws_sync` 納入同步。
  2. **跨空間 VFS 解析與對稱保護**：新增 `resolve_workspace_uri`（以 `yscb.host://`/`project://` 解析正確 `SemanticUri`）取代硬編碼 `project://`；Pull 端透過 `_is_path_in_sync_space`（`SpaceClient.match_spaces` + O(1) 本地快路徑）攔截越界遠端檔；新增 `_quarantine_local_with_protection` 使未授權寫入之 `module.source://` 等空間於遠端改刪拉回時優雅歸類 `skipped_protected`；細化 `HARD_SECURITY_EXCLUDES` 中 `.yscb/` 條目，不阻擋 `.yscb/source/` 與 `.yscb/config/`。
  3. **移除 `gdws` CLI 別名與修復事件監聽**：移除 `GdriveWorkspaceModule.aliases = ("gdws",)` 並統一 CLI／錯誤提示／隨包文檔／遠端 `README.md` 為 `yscb gdrive-workspace`；修復 `_map_sync_space_updated` 誤讀 `p.space_id` 改讀 `SpaceUpdatedEventPayload.spaces` 比對 `/gdws_sync` 與 `*/gdws_sync`。
  4. **本母倉顯式 Opt-in**：於 `yscb/config/core/contribute.json` 宣告 `project/gdws_sync`（`entries: ["project://"]`、`compose: ["project/module_source"]`，排除 `.agents`/`.vscode`/`plans/archived`/`node_modules` 與防禦性 `yscb/{.venv,.modules,.cache,.build,.snapshots,.temp,config.local,storage.local,release}`），策略 A 不開 `extra_writable_schemes` 維持 `module.source://` 單向推流保護。
- **實機驗證結果**：
  - `python yscb.py dev check gdrive-workspace --strict` PASS（18 files, 0 fails/warns）；`python yscb.py dev test gdrive-workspace --all-scopes -j 2` PASS（16/16, 0 ResourceWarning）；`dev build` + `install gdrive-workspace@build --force` + `aw release` 成功。
  - 實機確認 `yscb gdws status` 已回報 `Unknown command 'gdws'`；`yscb gdrive-workspace init` 更新雲端 `<root>/README.md`；`sync --dry-run` 與 Mass-Push Brake 精準攔截 `611 files / 10.9 MiB`；`sync --confirm-large` 首輪完整推送 **611 / 611** 檔零錯完成並落盤 `<root>/.yscb_workspace_state.json`。
  - 實機完整 6 階段 E2E 閉環（暫時探針 `docs/_e2e_probe_tmp.md`）：① 遠端 HTTP 200 改檔 → `sync --pull`（`pulled=1` 內容一致）→ ② 雙向改檔衝突偵測（`exit_code=1`、`CONTENT_CONFLICT`、零 `.bak`）→ ③ `--prefer local` 裁決（`pushed=1 quarantined=1` 敗方進 `.trash/`）→ ④ 本地刪除同步隔離（`quarantined=1`）→ ⑤ `clean --days 0`（`remote_removed=2` 清空 `.trash/`）→ ⑥ `watch on/off` 與最終 `status` 歸零（`pending_push=0, pending_pull=0, local_quarantine=0`）。

### [REV-05] perf_loop_deferred_audit_fixes (DA-01 / DA-02 / DA-04)
- **異動檔案**：`yscb/source/gdrive-workspace/{sdk,module_entry}.py`、`yscb/source/gdrive-workspace/gdrive_workspace/{config,quarantine,state_store}.py`、`yscb/source/gdrive-workspace/{README.md,assets/usage_guide.md,assets/skills/gdrive-workspace/SKILL.md}`、`yscb/source/gdrive-workspace/tests/{test_classifier_git_and_state,test_watcher_and_cli}.py`
- **變更摘要**：
  1. **`DA-01`（`GIT_BATCH_MAX_PATHS = 2000`）**：調高 `git check-ignore` 單批路徑上限由 500 至 2000（維持 128 KiB stdin 上限不變，611 檔收斂為單次 `git` 子行程省 ~17ms），並將單測改為對齊常數斷言。
  2. **`DA-02`（CLI／SDK 雙任務分離）**：新增 `@task(cli=None, name="gdrive-workspace.sync")` 接收 `sdk.SyncInput` 正式對齊 `GDWS_SYNC_REF`；原 CLI 入口更名 `gdrive-workspace.sync_cli`（維持 `cli="sync"` 與 `--pull`/`--push`/`--confirm-large`），並同步更新 `assets/usage_guide.md` 與 `assets/skills/gdrive-workspace/SKILL.md` 之 `@{task}` 巨集參考。
  3. **`DA-04`（`CleanInput` 改提供 `--dry-run`）**：移除空轉參數 `CleanInput.delete`，改提供 `CleanInput(days=30, dry_run=False)` 與 `CleanOutput.dry_run`，於 `clean_local_quarantine`、`clean_expired_upload_sessions` 與 `clean()` 實作零副作用預覽並更新 `README.md` 與隨包技能手冊。
- **實機驗證結果**：`python yscb.py dev check gdrive-workspace --strict` PASS（19 files, 0 fails/warns）；`python yscb.py dev test gdrive-workspace --all-scopes -j 2` PASS（**26/26**, 0 ResourceWarning）；`dev build` + `install gdrive-workspace@build --force` + `aw release` 通過；實機 `yscb gdrive-workspace clean -h` 與 `clean --days 0 --dry-run` 驗證 `--dry-run` 正常回報 `[DRY-RUN]`。

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收
