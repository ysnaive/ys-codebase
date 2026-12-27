# 中斷現場凍結交接快照 (Handoff Snapshot)

> **凍結時間**：2026-12-27 16:26  
> **當前前沿步階**：`code.iterate-dev`（已於 `sub_04_live_e2e_and_polish` 掛載 `code.iterate`：`code.iterate-dev -> code.p06 -> kdb.sync-docs -> code.p07`）  
> **狀態帳本**：[plan.md](./plan.md)  

> **閱後即焚交接機制**：本檔專供跨對話交接暫存高密度上下文；新對話執行 `python yscb.py aw plan resume` 讀取後系統將自動焚毀清除本檔並推進至後續步階，請勿將長期規格僅留存於此處。

---

## 1. 當前進度與已完成事實 (Current Progress)

- **已落檔與通過步階**：
  - `sub_01_core_sdk_primitives`、`sub_02_gcp_support_v2`、`sub_03_gdrive_workspace_v2` 均已 `CLOSED (9/9)` 並提交於 `core_v2`（基線 commit `6076a4f7`）。
  - `sub_04_live_e2e_and_polish` 已過站 `aw.revision@gcp_json_thaw#01`，並已於同計畫追加 `code.iterate` 工作流（`revision_log.md` 已無痛整合 `[REV-01]`~`[REV-03]`，`§2` 維持 `- [ ]`）。
  - **`[REV-01]` (`gcp-support`)**：修復 `yscb/source/gcp-support/sdk.py` 中 `GcpTransport` 對 `DataclassCodec` 凍結 `MappingProxyType` 載荷呼叫 `json.dumps` 拋出 `TypeError` 之缺陷（`_thaw_json` / `_encode_json_compact`），補齊 3 路徑單測（`dev test gcp-support --all-scopes` 10/10 PASS），已熱部署 `gcp-support@build`。
  - **`[REV-02]` & `[REV-03]` (`gdrive-workspace`)**：
    - `GdriveWorkspaceConfig` 新增 Project-level 選配欄位 `repo_dir: str = "repo"` 與 `default_branch: str = "main"`，移除硬編碼 `"main"`。
    - 雲端拓撲改回選項 A：`<root>/<repo_dir>/` 為 100% 純分支資料夾容器（平鋪 `<default_branch_dir>/` 與非基底 `<slug>/`，無 `branches/` 中間層）；雲端安全回收區改名 `.trash/` 並與 `.yscb_workspace_state.json` 一併置於 `<root>/` 層級；`yscb/source/gdrive-workspace/gdrive_workspace/remote_guide.py` 於 `gdws init` 預建 `.trash/`、`<repo_dir>/<default_branch_dir>/` 並冪等維護唯一 `<root>/README.md`（保留使用者自訂文字 + 完整遠端 Gemini／協作者操作守則）。
    - `dev check gdrive-workspace --strict` PASS（18 files, 0 fails/warns）；`dev test gdrive-workspace --all-scopes` **15/15 PASS**（0 ResourceWarning）；已熱部署 `gdrive-workspace@build`。
  - **實機 Google OAuth & Drive 驗證**：
    - 本機 `yscb/config.local/gcp-support/` 已完成真實 Google OAuth 2.0 Loopback PKCE 授權（`project_id=personal-tools-513418`，`yscb gcp auth status` = `READY`，具 `https://www.googleapis.com/auth/drive` scope）。
    - 已透過純 `gcp-support.rest_call` 清理雲端資料夾 `1MeDEInAzn11JobNbfA_6uQ2OPpRTGAhF`（`ys-codebase`）之 3 筆 1.x 遺留項目（`.agents`、`repo`、`README.md` 均安全 `PATCH trashed=true`）。
    - 已設定 `yscb/config/gdrive-workspace/config.project.json`：`root_folder_id="1MeDEInAzn11JobNbfA_6uQ2OPpRTGAhF"`、`default_branch="core_v2"`、`repo_dir="repo"`、`exclude=["plans/archived/**", ".agents/**", ".vscode/**"]`。
    - 實機 `gdws init`、`gdws status`（2-stage cache 熱返 <1s）、`gdws sync --dry-run`、Mass-Push Brake（`>500` 檔攔截）皆實測通過；排除後目前精準收斂為 **`pending_push=104`**（~0.77 MiB，0 衝突）。
  - **待辦記帳**：已新增 `TODO-48` 至 `plans/roadmap/TODO.md`（統一 `aw.revision` 與 `code.iterate-dev` 之 `revision_log.md` 模板衝突）。
- **已解決之關鍵邊界**：
  - 確認 `default_branch` 屬 Project-level 組態；未來由 `core_v2` 遷移回 `main` 之零重傳步驟為：① Drive 將 `repo/core_v2` 改名為 `repo/main`；② `config.project.json` 改 `default_branch="main"`；③ 執行 `yscb gdws init <folder_id> --rebind` 後 `gdws sync`。
  - 確認本母倉 `yscb_root="yscb"` 使 `project://` 空間預設排除 `yscb/source/`（`module.source://`）與 `yscb/config/`（`config://`），開發者正評估母倉是否維持現狀或納入考量。

---

## 2. 未完事項與關鍵上下文 (Pending Items & Key Context)

- **未完成／進行中細項**：
  1. 開發者尚未裁定母倉 `yscb/source/` 與 `yscb/config/` 是否維持僅同步 `project://`（104 檔），以及是否立刻執行首輪真實整倉 `python yscb.py gdws sync`。
  2. 尚未執行實機端到端閉環驗證：首輪推送 104 檔至 `repo/core_v2/` 並寫入 `<root>/.yscb_workspace_state.json` → 遠端修改拉回（`gdws sync --pull` / 雙向）→ 衝突與 `.trash/` 隔離 → `gdws clean` → `gdws watch on|off`。
  3. 迭代結束（開發者授權勾選 `revision_log.md` `§2`）後須走完整收官鏈：`code.p06`（全量 `REV-01..NN` 追溯測試表）→ `kdb.sync-docs` + `code.p07`（同步更新 `docs/gdrive-workspace/{README,spec}.md`、`yscb/source/gdrive-workspace/README.md`、`assets/skills/gdrive-workspace/SKILL.md` 與 `aw release` 重新投影）→ `aw.close` → 切回母計畫 `2026_12_27_0527_gcp_and_gdrive_workspace_v2` 更新 `batch_summary.md` 與 `aw.batch-review`。
- **踩坑與阻塞警示 (Gotchas & Blockers)**：
  - **絕對保持 PAUSED**：`plans/2026_12_26_1335_vscode_support_v2_migration` 必須維持 `PAUSED`，待整個 `gdrive` 計畫收尾後才依開發者指示恢復。
  - **機密與本機檔隔離**：嚴禁印出或提交 `yscb/config.local/gcp-support/` 內任何憑證，亦嚴禁提交 `.vscode/settings.json`（含本機 Windows `.venv` 路徑）。
  - **唯讀 `manifest.json` 限制**：`dev manifest set` 目前無 `--onboarding` 旗標，嚴禁手改 `manifest.json`；`gcp-support` / `gdrive-workspace` 之預設 `onboarding` 文案暫維持現狀或另議擴充 `dev`。
  - **測試沙盒 `.git` 隔離**：`test_remote_state_and_reconciler.py` 共用沙盒目錄，凡寫入 `.git/HEAD` 之測試須確保 `_clear_project_files` 清除 `.git`。
- **壓縮脈絡與關鍵座標**：
  - **雲端已建立實體 IDs**（根目錄 `ys-codebase` = `1MeDEInAzn11JobNbfA_6uQ2OPpRTGAhF`）：
    - `repo/` = `1q5EsSy9OFUE0EwgQ7W9RR2_hv15i3Mlz`（100% 純分支容器）
    - `repo/core_v2/` = `1Yj1vZz7PptsqHctuCvbvQA54u9zT4Dfv`
    - `.trash/` = `1ifcZDbQH9mjwUASLBnXWbo5zc4_xTMHd`
    - `<root>/README.md` 已寫入整合版受託管規範區塊。
  - **待於 `code.p07` 同步更新之規格與隨包文檔（尚未修改，仍記錄舊 `main/` + `branches/` + `_quarantine/` + `_workspace_state.json`）**：
    - `docs/gdrive-workspace/README.md`、`docs/gdrive-workspace/spec.md`
    - `yscb/source/gdrive-workspace/README.md`、`yscb/source/gdrive-workspace/assets/skills/gdrive-workspace/SKILL.md`
    - `yscb/source/gdrive-workspace/contributes/knowledge-db.json`（檢查 `SparseOverlay` / `Quarantine` 詞條敘述）
  - **核心異動源碼座標**：
    - `yscb/source/gcp-support/sdk.py`（`_thaw_json` / `_encode_json_compact`）
    - `yscb/source/gdrive-workspace/gdrive_workspace/config.py`（`repo_dir`、`default_branch`、`.trash`、`.yscb_workspace_state.json`）
    - `yscb/source/gdrive-workspace/gdrive_workspace/remote_guide.py`（`ensure_remote_repo_scaffold`、`merge_root_readme`）
    - `yscb/source/gdrive-workspace/gdrive_workspace/reconciler.py`（純分支掃描、`root_id` 狀態與回收區、參數化 `base_branch`）

---

## 3. 接手下一步明確指令 (Immediate Next Actions)

- **第 1 步重啟行動**：執行 `python yscb.py aw plan resume` 消費本檔恢復至 `code.iterate-dev` 後，先向開發者確認兩題（① 是否直接執行 `python yscb.py gdws sync` 推送目前 104 檔至 `repo/core_v2/` 並展開雙向改檔／衝突／`.trash/`／`gdws clean` 實機 E2E；② 母倉 `yscb/source/` 與 `yscb/config/` 是否維持僅同步 `project://`），確認後即執行實機同步或依指示進入下一輪 `[REV-04]`／勾選 `revision_log.md` `§2` 推進 `code.p06` → `kdb.sync-docs` → `code.p07`。
