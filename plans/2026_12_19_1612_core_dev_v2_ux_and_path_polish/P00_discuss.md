# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core/Dev 2.0 UX 與本地路徑語意打磨 (`2026_12_19_1612_core_dev_v2_ux_and_path_polish`)  
> 建立日期：2026-12-19  
> 所屬主計畫：None  
> 狀態：Discussing  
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
- **架構影響範圍**：`core_v2/yscb.py`、`core_v2/source/core/**`（約 30 檔含 `.config.local`、22 檔含 `.storage.local`）、`core_v2/source/dev/**`、`core_v2/sub_module_design/**`、`core_v2/verify_repo_meta.py`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `config.local/` 與 `storage.local/` 去 `.` 前綴**：開發者已明確拍板移除 `.config.local` 與 `.storage.local` 的 `.` 前綴（維持 `config.local://` 與 `storage.local://` 語意協議名不變，僅變更底層實體目錄映射與所有控制面保護／gitignore 規則及活規格）。
- **[P00:DR-02] 修復 `[Launcher Update]` 假陽性與對標 v1 `--help`**：開發者已明確確認納入本計畫，`-h / --help` 排版與群組摘要直接對標 1.x 已打磨格式。
- **[P00:DR-03] 維持 `tasks.index.json` JSON 格式**：已實測確認冷啟動瓶頸不在 JSON 解析（< 1 ms），不改 binary。

---

## 3. 開放議題與確認紀錄

- **待下次 `/continue` 確認**：
  1. 是否將可選延伸項（Launcher 1.2s 啟動最佳化、Core 內建指令人類輸出美化、`dev/manifest.json` 敘述收邊）一併納入本計畫，或拆離留待後續？
  2. `config.local` / `storage.local` 更名是否需保留任何過渡相容讀取（考量 2.0 尚未對外正式發版，預設建議零歷史包袱乾淨切換）？
