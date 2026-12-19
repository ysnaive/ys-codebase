# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Dev 2.0 宣告式變更集、唯讀版控與發布管線、Core R1-b / `yscb://` 邊界修正與 `dev.md` 升格 Active Living Spec (`sub_06_dev_release_and_active_spec`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Confirmed  
> 模型：Gemini Neon (High)  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：先完成 `dev 2.0` 版控與封裝格式（取代 `dev bump-*` 為宣告式 `.changes/` 變更集、以唯讀鎖防誤觸 `manifest.json` 與 `module.release://`、不假設下游發布管線改以事件解耦），補齊規格並以真實 `core_v2/yscb.py` 入口驗證完整運行環境、3+1 日誌與效能剖析落檔。
- **核心目標**：
  1. 修正 Core 2.0 兩處過度限制與邊界：放行非保留 `yscb://<subdir>`（保留控制面與跨模組禁區）、移除 Core 內建 `module.release://`（15 → 14 協議）並落地 **R1-b**（授權 `AccessPolicy.extra_writable_schemes` 模組於 `<mod>/readonly` 鎖定對應 Scheme）。
  2. 落地 `dev 2.0` 完整版控與發布管線：`dev/contributes/core.json`（宣告 `module.release:// -> yscb://release` 與 `dev/readonly`）、`dev change {add,list,clear}`、`dev manifest {show,set,dep,pip}`、`dev release-check`、`dev release`（含選配 `retention`、`--sync-launcher`、`DEV_MODULE_RELEASED_EVENT`）與 `dev index-patch`，並擴充 `yscb.dev.sdk`。
  3. 將 `core_v2/sub_module_design/dev/dev.md` 升格為正式 Active Living Spec，並以真實 `core_v2/yscb.py` CLI 驗證完整 2.0 運行環境與 `.cache/logs/` 3+1 JSONL 日誌／`--profile` 效能樹落檔。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用 Core 2.0 內建 `ReadonlyPolicy`、`ScopedVfs.write_*_through_readonly()` 與 `yscb file-lock {status,sync,lock,unlock}`（`dev` 不重造解鎖逃生門）。
  - 復用 `dev/builder.py` 確定性 Zip 與三契約編譯管線、`dev/checker.py` + `config://dev` `check.rule_overrides`（`core` 微內核豁免純走組態）與 Core `ins_parse_remote_index` `index.json` 契約。
- **邊界排除 (Explicitly Excluded)**：
  - **永久退役**：`dev bump-{major,minor,patch,revision}`、`dev release-git`（不入 `dev 2.0`）。
  - **延後至其他模組／階段**：`git_tree_sha` / Clean Worktree / `release-rebuild`（歸未來 `git-support` 或事件訂閱插件）、`TODO-01` `constraints.txt`（延至 Wave 3 Tier 1 模組）、母倉遠端 GCS/R2 維運遷移、1.x 主線（`ys_codebase/source/**`、`docs/**`、`AGENTS.md`、`.agents/**`）零異動。
- **架構影響範圍**：`core_v2/source/core/core/{filesystem,metadata,execution/runtime}/`、`core_v2/source/dev/`、`core_v2/sub_module_design/{filesystem/vfs,dev/dev}.md`、`core_v2/source/{core,dev}/tests/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 變更集取代手動升版**：移除手動 `dev bump-*`；一律經 `dev change add <mod> --{major|minor|patch|revision} --summary "..." [--urgency ...]` 寫入 `module.source://<mod>/.changes/<ts>_<rand6>.json`（Schema 含 `bump / urgency / summary / created_at`，打包 `@build.zip` 與正式 `.zip` 皆排除），發布時確定性單次折疊。
- **[P00:DR-02] 唯讀鎖與 `module.release://` 移交 `dev`（R1-b + `yscb://` 細化）**：Core 移除內建 `module.release://`（15 → 14 協議）並放行非保留 `yscb://<subdir>`（維持攔截裸 `yscb://` 根、`.git`、`.modules/.build/.mirror/.snapshots/.temp/.venv`、`config/.config.local`、他模組隔離區與宿主控制檔）；Core 落地 R1-b 允許 `AccessPolicy.extra_writable_schemes` 授權模組於 `<mod>/readonly` 鎖定對應 Scheme；由 `dev/contributes/core.json` 宣告 `module.release://`（預設 `yscb://release`）與 `dev/readonly`（鎖 `module.release://` 與 `module.source://*/manifest.json`），`dev` 以原生宣告端穿隧改寫，日常改 `manifest.json` 走 `dev manifest {show,set,dep,pip}`（禁改 `version`），緊急解鎖復用 Core `yscb file-lock`。
- **[P00:DR-03] 零下游管線假設與事件解耦**：`dev release` 只寫入 `module.release://<mod>/`（排除 `tests/` 與 `.changes/`、≤ 20 MiB、寫 SHA-256 與 `index.json`）並發射公開於 `yscb.dev.sdk` 之強型別 `DEV_MODULE_RELEASED_EVENT`；退役 `dev release-git`，`git_tree_sha` / `release-rebuild` 交由未來 `git-support` 訂閱該事件。
- **[P00:DR-04] 預設全保留 + 可選二維滑動視窗**：`dev release` 預設 `keep_all`（絕不主動刪除歷史 `.zip`）；`config://dev` 提供選配 `release.retention`（`max_revisions_per_triplet` / `max_triplets`，預設皆 `None`）；另提供 `--sync-launcher` 選配同步 `yscb.py` 至 `module.release://yscb.py`。
- **[P00:DR-05] 預檢快檢原則與 `core` 零特例豁免**：`dev release-check` 與 `dev release` 預設僅跑靜態快檢（`dev check` + 合法 `.changes/` + 折疊版號不可重複且嚴格單調大於歷史最高含 `pruned`），測試改由 `--with-tests`（或 `--all-scopes`）顯式觸發；`core` 本體微內核規則例外純走 `config://dev` `check.rule_overrides`。
- **[P00:DR-06] `dev.md` 升格與實機 `yscb.py` Dogfooding 驗收**：升格 `core_v2/sub_module_design/dev/dev.md` 為 Active Living Spec（保留 `verify_repo_meta.py` `--living-specs` 暫留至 2.0 文檔轉正）；實機以 `dev release` 產出 `core` + `dev` 本地發布倉，於乾淨工作區透過真實 `core_v2/yscb.py init / install / dev check / dev test / --profile` 驗證 3+1 JSONL 日誌（`.cache/logs/{daemon,daily,perf,modules}/`）與效能樹輸出。

---

## 3. 開放議題與確認紀錄

- 全部 6 項決策（`[P00:DR-01]` ~ `[P00:DR-06]`）均已獲開發者明確拍板，授權進入 `/auto` 連續推進至 P06 驗收守門。
