# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core/Dev 2.0 UX 與本地路徑語意打磨 (`2026_12_19_1612_core_dev_v2_ux_and_path_polish`)  
> 建立日期：2026-12-19  
> 所屬主計畫：None  
> 狀態：Confirmed  
> 模型：Gemini Neon (High)  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 `sub_06` 9 步空白目錄實機自舉試用後，針對實機觀察到的路徑語意、啟動器假陽性提示與 CLI `-h / --help` 可讀性問題進行集中打磨，立項後先 `/pause` 凍結現場留待下次接續細部確認與實作。
- **核心目標**：
  1. **本地語意目錄去 `.` 前綴（已確認）**：將 `ys_codebase/.config.local/` → `ys_codebase/config.local/`、`ys_codebase/.storage.local/` → `ys_codebase/storage.local/`（仍由 Core `gitignore` 自動排除不入 Git），建立清晰的雙層心智模型：無 `.` 為人／模組語意資產（`config/`、`config.local/`、`storage/`、`storage.local/`、`source/`、`release/`），有 `.` 為純系統黑盒運行區（`.modules/`、`.venv/`、`.build/`、`.cache/`、`.mirror/`、`.snapshots/`）。
  2. **修復假陽性 `[Launcher Update]` 警告（已確認）**：`yscb init` 自本地發布倉安裝 `core` 後，本地 `yscb.py` 與發布倉 `yscb.py` 位元完全相同仍於 `stderr` 印出 `Newer yscb.py detected. Run 'yscb self-update' to sync.`，須根因排查並修復。
  3. **CLI `-h / --help` 對標 v1 打磨格式（已確認）**：全面檢視並升級 Core 2.0 CLI `--help` 排版與巢狀子群組摘要（消除 `config : Command group 'config'`、`change : Command group 'change'`、`manifest : Command group 'manifest'` 等泛用字串，參考 1.x 已打磨格式）。
  4. **待確認可選延伸項（P00 待開發者拍板）**：
     - Launcher 冷啟動耗時最佳化（Step 9 `--profile` 實測常駐熱 RPC 僅 `0.26 ms`，但 `Bootstrap/Launcher` 佔 `1,157–1,334 ms`）。
     - Core 內建指令人類輸出美化（`install` / `list` / `file-lock status` / `daemon status` 目前為「單行標題 + raw JSON」）。
     - 零星收邊（`dev/manifest.json` `description` 同步、`releaser.py` 複用 `has_control_chars`、`.yscb_schemas_probed` 標記檔位置檢視）。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用 `core/filesystem/vfs/mount.py` 標準 14 協議掛載表、`core/filesystem/space/rules.py` 控制面與 `core/gitignore` 規則、`core/surface/cli/` Help 渲染管線與 1.x 既有 `--help` 排版樣式。
- **邊界排除 (Explicitly Excluded)**：
  - `tasks.index.json` 維持 JSON 格式（實測 60 KB / 壓縮 4.9 KB / C `json.loads` `0.67 ms`，已確認不改 binary）。
  - 1.x 主線（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`、`AGENTS.md`、`.agents/**`）零異動。
  - Wave 2/3 生態系模組遷移（`agents-workflow`、`ast`、`knowledge-db`、`git-support` 等）不入本計畫。
- **架構影響範圍**：`core_v2/yscb.py`、`core_v2/source/core/**`（實測 38 檔含 `.config.local`、28 檔含 `.storage.local`）、`core_v2/source/dev/**`、`core_v2/sub_module_design/**`、`core_v2/verify_repo_meta.py`、`core_v2/{ROADMAP,handoff}.md`、以及母倉組態 `ys_codebase/config/core/contribute.json` 與根 `.gitignore`（雙列新舊目錄防雲端外洩，嚴守零異動 1.x `ys_codebase/source/**`）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `config.local/` 與 `storage.local/` 去 `.` 前綴（零舊路徑相容乾淨切換）**：開發者拍板移除 `.config.local` 與 `.storage.local` 之 `.` 前綴且**不保留過渡期舊路徑相容讀取**（語意協議 `config.local://` 與 `storage.local://` 維持不變）；強制前置同步於母倉 `ys_codebase/config/core/contribute.json` 與根 `.gitignore` 雙列新舊目錄防 Git／Google Drive `cloud` 空間外洩，並將 `"config.local"`、`"storage.local"` 顯式加入 `INS_RESERVED_NON_MODULE_IDS` 與各控制面保護集合（嚴守不觸碰 1.x `ys_codebase/source/**`）。
- **[P00:DR-02] 修復 `[Launcher Update]` 假陽性、根治 `self-update` 降級回 1.x 並對標 1.x `--help`**：統一於 `entrypoint.py` 與 `core_v2/yscb.py` 優先由 `host_cfg.default_provider` 推導伴隨 `yscb.py`（與 `.sha256`）來源，消除跨代誤比與誤降級風險；`-h / --help` 於 `tasks.index.json` 編譯期輸出 `TaskGroup` 摘要並對齊 1.x 排版（維持零匯入快路徑）。
- **[P00:DR-03] 維持 `tasks.index.json` JSON 格式**：已實測確認冷啟動瓶頸不在 JSON 解析（< 1 ms），不改 binary。
- **[P00:DR-04] 修復 Python 3.11 啟動相容性（`R01 H-01`）**：修復 `core_v2/yscb.py:836` PEP 701 f-string 反斜線語法，並於 `core_v2/verify_repo_meta.py` 新增全倉 Python 3.11 f-string 語法靜態守門。
- **[P00:DR-05] 納入雙端延遲匯入啟動加速**：對 `core_v2/yscb.py`（`ast`/`urllib`/`http.client`/`zipfile`/`zlib`/`shutil`/`subprocess`）與 `core_v2/source/core/core/surface/cli/entrypoint.py`（`ProviderClient`/`UpdateChecker`/冷啟動重型依賴）實施熱路徑／`--help` 延遲匯入切分，削減冷啟動 283 模組載入耗時。
- **[P00:DR-06] 納入內建指令人類摘要與零星收邊**：為高頻 Core 系統指令（`install`/`list`/`file-lock status`/`daemon status` 等）實作精簡 `HumanRenderable` 輸出（`--json` 零變動）；將 `.modules/<mod>/.yscb_schemas_probed` 遷至 `.cache/core/` 原子維護，同步修復 `dev/releaser.py:493` 複用 `has_control_chars` 與補齊 `dev/manifest.json` 敘述。
- **[P00:DR-07] 同步治理 SSOT 刷新與前期遺留收尾**：本計畫同步刷新 `core_v2/{ROADMAP,handoff}.md`（14 協議、Wave 1 完封與最新基線）及清除測試註解殘留 `COALESCE` 文字；並依授權執行已完成舊計畫歸檔（`1048`/`1140`）、`TODO.md` 清理（核銷 `TODO-35`、正名 `TODO-33`）及 `#7`/`#5` 路線圖藍圖糾偏（`AccessPolicy` 擴充與 `dev check` CWD 規則精準化保留至 Wave 2 前置微計畫）。

---

## 3. 開放議題與確認紀錄

- [x] **議題 1（延伸項範疇）**：已確認全數納入必做 3 項 + `H-01`/`H-02`/`H-03` + 延伸 3 項 + SSOT 刷新（詳 `[P00:DR-04]` ~ `[P00:DR-07]`）。
- [x] **議題 2（路徑切換策略）**：已確認採零舊路徑相容乾淨切換，並前置雙列母倉排除規則防洩密（詳 `[P00:DR-01]`）。
- [x] **議題 3（治理收尾授權）**：已授權歸檔 `1048`/`1140`、解鎖復鎖清理 `TODO.md` 並修訂 `#7`/`#5` 路線圖藍圖（詳 `[P00:DR-07]`）。
