# Core 2.0 開發艙操作手冊 (`core_v2/_meta/README.md`)

`core_v2/` 是 YS-Codebase 2.0 的真實母倉鏡像開發艙（`"yscb_root": "./yscb"`），所有 2.0 模組開發、靜態守門、建置與隔離沙盒測試皆直接透過 `core_v2/yscb.py` 執行。

## 1. 目錄分工與 1.x 邊界

- **`core_v2/yscb/source/<module>/`**：2.0 模組唯一真理源碼（`module.source://`）。
- **`core_v2/yscb/config/`**：2.0 艙內自引用組態（`config://`）。
- **`core_v2/_meta/`**：2.0 過渡期規格、路線圖、元稽核與自舉工具（總遷移時獨立歸檔或轉正至 `docs/`，不混入宿主根目錄）。
- **1.x 根目錄邊界**：直到最小可自舉集合（`core` + `dev` + `ast` + `agents-workflow` 三模組 + `knowledge-db`）完成並執行總遷移前，`plans/`、`.agents/skills/`、`AGENTS.md` 與日常代碼檢索一律維持根目錄 1.x 單一真理，不在 `core_v2/` 建立第二套計畫或技能帳本。

## 2. Day-0 首次冷種子自舉（僅供全新 Clone）

新環境 Clone 或刪除 `core_v2/yscb/.modules/{core,dev}` 後，執行單行指令冷種子最小自舉對（`core` + `dev`，寫入 `2.0.0.build` 版號並執行真實 `dev build` 原子解包至 `.modules/`）：

```bash
python core_v2/_meta/bootstrap_cabin.py
```

- **已自舉保護**：若 `core_v2/yscb/.modules/core` 與 `core_v2/yscb/.modules/dev` 皆已存在，直接印出日常更新指引並以狀態碼 0 退出（不覆寫 `yscb.config.json` 或 `.modules/`）。
- 強制重新冷種子 Day-0 `core` + `dev`：`python core_v2/_meta/bootstrap_cabin.py --force-reseed`
- 僅冷種子不執行 `dev build`：`python core_v2/_meta/bootstrap_cabin.py --force-reseed --skip-build`
- 必要時跳過靜態檢查：`python core_v2/_meta/bootstrap_cabin.py --force-reseed --no-check`

## 3. 日常 2.0 開發閉環指令（從倉庫根目錄或 `core_v2/` 皆可執行）

```bash
# 查看艙內狀態與可用指令
python core_v2/yscb.py --cold status
python core_v2/yscb.py --cold dev -h

# 日常更新或安裝開發中模組（建置 @build 並熱部署至 .modules/）
python core_v2/yscb.py --cold dev build <module>
python core_v2/yscb.py --cold install <module>@build --force

# 新建下游 2.0 模組骨架
python core_v2/yscb.py --cold dev create <module>

# 靜態與契約檢查（34 條紅線）
python core_v2/yscb.py --cold dev check <module>

# 執行隔離沙盒測試（開發中請優先使用 -k 單點靶向）
python -O -B -W error::ResourceWarning core_v2/yscb.py --cold dev test <module> --no-check -k <pattern>
python -O -B -W error::ResourceWarning core_v2/yscb.py --cold dev test <module> --all-scopes

# 倉庫級元稽核（啟動器 pure-stdlib + 全模組 Py3.11 + 活規格 1:1 對齊）
python -O -B -W error::ResourceWarning core_v2/_meta/verify_repo_meta.py
```

> **受限 `virtiofs` 容器備註**：於本機 Windows（NTFS）或原生 Linux（ext4/overlay/tmpfs）上，以上指令皆可直接原地執行。若於 `/workspace` 為 `virtiofs`（禁止 `os.symlink` 且不支援跨執行緒 WAL `-shm` mmap）之 DevContainer 內執行 `dev test`，請將 `core_v2/yscb/.cache` 掛載為 `tmpfs` 或將 `core_v2/` 複製至本機 `/tmp` 後執行 `bootstrap_cabin.py` 與 `dev test`（日常 `status`、`dev check`、`dev build`、`contributes check` 均可直接原地運作）。

## 4. 總遷移路線

`艙內自舉整備` → `ast 2.0` → `agents-workflow 2.0`（三模組）→ `knowledge-db 2.0` → **根目錄乾淨總遷移** → `vscode-support` / `gdrive-support`。
