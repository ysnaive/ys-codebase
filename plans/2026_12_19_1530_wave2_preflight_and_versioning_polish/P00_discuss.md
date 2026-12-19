# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Wave 2 開工前置與零 CLI 膨脹外部版控收口  
> 建立日期：2026-12-19  
> 所屬主計畫：Core 2.0 Wave 1 -> Wave 2 銜接收口  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：先補齊 `M-01 + M-02`，並從外部下游與歷史歸檔計畫檢視 2.0 對外版控與更新阻礙；經兩輪獨立盲審（原型 ③ Devil's Advocate 與 CLI 表面 ROI 盲審）後，拍板採納「零 CLI 膨脹黃金組合（+0 新指令 / +0 新群組 / +0 新旗標）」以 `/auto` 推進落地。
- **核心目標**：
  1. 解鎖 Wave 2 Tier 0 模組（特別是 `gdrive-support` 同步跨模組 `storage://`）並封堵 `config://core/` 與 `storage://core/` 自提權缺口（`M-01`）。
  2. 精準化 `dev check` 之 `.cwd()`/`.abspath()` 接收者追蹤、明文化 `dev/testing/` 宿主橋接契約與移除靜默 `skipTest`（`M-02`）。
  3. 零 CLI 膨脹修復外部下游更新鏈之實質回歸與盲區：`yscb.py` 版號方向性比對、`UpdateChecker` DN-15 同 Major／`core` 相容過濾與 `CRITICAL` 摘要呈現、`list --remote` 降冪與升級／跨主版預覽、`releaser` 剔 `yanked` 與補 `released_at`、`status` 併入歷史快照清單與 `git pull` 版本漂移偵測、`restore` 穩定 `installed_at` 與 Daemon `quiesce` 租約對齊 `300s`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 更新預覽直接併入既有 `SAFE` 指令 `yscb list --remote`（復用其既有 `ProviderClient.fetch_index` 流程與 `UpdateChecker` 評估邏輯）。
  - 快照清單直接併入既有 `SAFE` 指令 `yscb status`（復用 `SnapshotVault.list_snapshots()`，避免為至多 3 筆快照新開群組）。
  - 既有 `core.packaging.installer.solver.ins_version_satisfies_constraint` 直接復用於 `UpdateChecker` 之 `core` 相容過濾。
- **邊界排除 (Explicitly Excluded)**：
  - 不新增 `bootstrap.json` 遠端重導向協定與自動改寫 `yscb.config.json`（YAGNI，待未來有真實換倉需求再議）。
  - 不新增 `yscb outdated`、`yscb snapshot list` 或 `yscb update --allow-major`（跨主版維持顯式 `yscb install mod@>=X.0.0.0`）。
  - 不開放企業 Proxy / `PIP_INDEX_URL`、不變更斷網環境策略。
  - 嚴守 1.x 主線（`ys_codebase/source/**`、`docs/**`、根 `yscb.py`、`AGENTS.md`、`.agents/**`）與 `.vscode/settings.json` 零觸碰；`core.surface.sdk` (53) + `sdk.advanced` (38) 符號表零增減。
- **架構影響範圍**：`core_v2/yscb.py`、`core_v2/source/core/core/{filesystem/vfs,execution/runtime,packaging/installer,surface/bootstrap,surface/cli}/`、`core_v2/source/dev/dev/{ast_rules,releaser}.py`、對應自託管測試與 Active Living Specs（`vfs.md`、`installer.md`、`composition_and_bootstrap.md`、`dev.md`）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** **`M-01` 最小特權精確設計**：核對 `scoped.py` 與 `readonly.py` 確認 `project://`、`workflow.*://` 與模組自身宣告之 `readonly` 穿隧（`can_owner_tunnel`）皆已原生支援；本次僅將 `storage` 移出 `_MODULE_ISOLATED_SCHEMES`（嚴禁放進 `_EXTRA_GRANTABLE_SCHEMES` 以免阻斷一般模組寫自身 `storage://@/`），於 `scoped.py` 補 `"storage" not in granted_schemes` 判定，`authorized_readonly_schemes` 排除 `storage`/`config` 防分裂腦，並補鎖非 `core` 寫入 `config://core/` 與 `storage://core/` 防自提權。
- **[P00:DR-02]** **`M-02` AST 別名完整追蹤與測試契約**：`dev/ast_rules.py` 針對 `FORBIDDEN_IMPLICIT_CWD` 完整追蹤 `os.path`/`posixpath`/`ntpath`/`from os import path` 與 `pathlib.{Path,PosixPath,WindowsPath}` 別名及 `Path(...).cwd()` 呼叫，避免誤殺合法領域方法同時不漏網；`dev.md` 明文化 `dev/testing/` 宿主橋接層；`test_runner.py:229` 改為顯式斷言。
- **[P00:DR-03]** **啟動器版號方向比對（零 `bootstrap.json` 膨脹）**：於 `core_v2/yscb.py` 宣告 `__version__ = "2.0.0.0"` 與預留常數 `BOOTSTRAP_PROTOCOL_VERSION: Final[int] = 2`；`UpdateChecker` 透過靜態解析（嚴禁 `import yscb`）讀取本地與遠端 `__version__`，僅在 `remote > local` 時回報新版（無法解析版號時回退原 LF-SHA256 漂移比對），消除遠端較舊或本地微調誤報。
- **[P00:DR-04]** **DN-15 更新篩選與零膨脹呈現**：`UpdateChecker` 補回同 Major 鎖定與以 `max(installed_core, candidate_core)` 為基準之 `core` 相容過濾（`core@build` 免過濾）；`entrypoint.py` 維持一般更新 `[Update Available]` 文案相容既有測試，僅 `CRITICAL` 升格 `[CRITICAL UPDATE]` 並次行限量列摘要；`yscb list --remote` 改降冪取最新 5 版並過濾 `yanked`/`.build`，同時直接附加同 Major 升級建議、緊急度與跨主版提示。
- **[P00:DR-05]** **`releaser` 雙軌索引精準化**：`dev/releaser.py` 於 `_apply_retention_window` 之後再自 `versions` 剔除 `yanked: true`（防撤回 `.zip` 永不淘汰），並於 `releases[ver]` 補寫 UTC ISO-8601 `released_at`（不補已由 `urgency` 取代之 `type`）。
- **[P00:DR-06]** **團隊協作漂移偵測、穩定 `installed_at`、快照清單與租約對齊**：`yscb status` 併入近期 `SnapshotVault` 清單（至多 3 筆）與 `yscb.config.json` vs `.modules/<mod>/manifest.json` 漂移清單（缺目錄／多餘模組／版號不符）；CLI 入口（排除 `--json`/`restore`/`init`）於偵測到漂移時輸出單行提示建議 `yscb restore`（探索層禁直寫 `stderr`）；無版號變動之 `restore` 比對 `host_cfg.installed_modules` 保留原 `installed_at`，且 `restore --force` 重物化 `core` 必標 `core_mutated=True`；Daemon `quiesce` 租約自 `150s` 調至 `300s`。

---

## 3. 開放議題與確認紀錄

- 所有範圍、盲審糾偏與零 CLI 膨脹黃金組合均已由開發者於本輪確認並顯式授權 `/auto` 推進（無未決開放議題）。
