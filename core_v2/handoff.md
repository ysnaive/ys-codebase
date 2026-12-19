# Core 2.0 跨對話與遠端異步開發交接快照 (`core_v2/handoff.md`)

> **最後更新**：`2026-12-19`
> **當前狀態**：**Wave 1 全閉環完工——Wave 1.1/1.2 全內核 6 大功能域 + `Honest-but-Buggy` 骨架瘦身（`2026_12_12_1032`）+ Wave 1.3 `Dev 2.0` 自舉工具鏈與自託管測試框架（`2026_12_13_1140` 全 6 支子計畫）+ Core/Dev 2.0 UX 與本地路徑語意打磨（`2026_12_19_1612`）+ 19 份 Active Living Specs 已全數落地，正式就緒邁入 Wave 2**
> **關聯總路線圖**：[ROADMAP.md](./ROADMAP.md)
> **關聯計畫**：[2026_12_19_1612_core_dev_v2_ux_and_path_polish](../plans/archived/2026/12/2026_12_19_1612_core_dev_v2_ux_and_path_polish/P07_walkthrough.md)（承接 [2026_12_13_1140_core_v2_dev_toolchain_umbrella](../plans/archived/2026/12/2026_12_13_1140_core_v2_dev_toolchain_umbrella/umbrella_overview.md) 與 [2026_12_12_1032_core_v2_skeleton_slimming_umbrella](../plans/archived/2026/12/2026_12_12_1032_core_v2_skeleton_slimming_umbrella/umbrella_overview.md)）
> **封存歷史基線 Tag**：`archive/core-v2-hardened`（`572ecb92`，瘦身前完整加固版）、`archive/core-v2-maximalist`（`9847b1a`）

---

## 1. 目前已完成基線（Wave 1 Core 2.0 微內核 + Dev 2.0 自舉工具鏈 + UX／路徑打磨）

* **威脅模型與內核／工具鏈規模（實測）**：
  - 遵循 `AGENTS.md` §4 **`Honest-but-Buggy`** 基線，本地資產目錄統一無 `.` 前綴（`config/`、`config.local/`、`storage/`、`storage.local/`、`source/`、`release/`），系統運行黑盒區統一帶 `.` 前綴（`.modules/`、`.venv/`、`.build/`、`.cache/`、`.mirror/`、`.snapshots/`）。
  - `core_v2/source/core/core/` 共 **94 支 `.py`、`83,650 LOC`**（100% Python 3.11+ 標準庫、零第三方依賴、零 `Any`、零 `# type: ignore`、零模組／類別層可變預設狀態、Python 3.11+ 語法相容與零 `SyntaxWarning`）：
    - **Domain 1 `foundation/`**（7 檔，`9,196 LOC`）、**Domain 2 `filesystem/`**（21 檔，`14,190 LOC`，Scheme B **14 協議**，`module.release://` 由 `dev` 貢獻）、**Domain 3 `metadata/`**（14 檔，`11,382 LOC`）、**Domain 4 `packaging/`**（14 檔，`9,947 LOC`）、**Domain 5 `execution/`**（22 檔，`20,821 LOC`）、**Domain 6 `surface/`**（15 檔，`18,107 LOC`，雙層 **53+38** SDK 門面、1.x 對標 `HelpRenderer` 與 `group_summaries`、雙端延遲匯入、`SystemResultView` 人類摘要呈現、`.cache/core/schema_probes.json` 探測快取）。
  - `core_v2/yscb.py`（**`2,303 LOC`**）：100% 純標準庫超薄自舉啟動器（冷自舉 stdlib 延遲匯入、`self-update` 依有效 provider 同源推導、Python 3.11+ 語法相容與本地 `.mirror/core/` 回退）。
  - `core_v2/source/dev/`（非測試生產碼 **19 檔、`7,910 LOC`**）：34 條零特例靜態與契約守門（`dev check`）、確定性 `.zip` 與索引打包（`dev build`）、三層沙盒自託管測試執行器（`dev test`）、宣告式變更集與自動版號折疊發布管線（`dev change`/`manifest`/`release`，含 `yscb.py` + `yscb.py.sha256` 同步）。
* **19 份 Active Living Specs 與自託管驗證體系**：
  - 全數 **19 份**正式活規格（18 份 Core + [dev/dev.md](./sub_module_design/dev/dev.md)）均為 `Active Living Spec`，通過 [verify_repo_meta.py](./verify_repo_meta.py)（含 1:1 對齊、`yscb.py` pure-stdlib 與 Python 3.11 f-string 語法守門）。
  - 自託管測試套件：`core_v2/source/core/tests/`（`dev test core --all-scopes`）與 `core_v2/source/dev/tests/`（`dev test dev --all-scopes`）；舊 `core_v2/tests/` 與 `verify_execution_live.py` 已除役。
  - 待辦帳本誠實追蹤：已結案 `TODO-29`、`TODO-30`、`TODO-34`、`TODO-35`、`TODO-36`、`TODO-37`、`TODO-38`；`TODO-32`、`TODO-33` 留作後續選配可觀測性增強。
  - 潔淨室隔離護欄：`ys_codebase/source/**`（1.x 主線）、`docs/**`、根 `yscb.py`、`AGENTS.md`、`.agents/**` 全程零異動；母倉 `ys_codebase/config/core/contribute.json` 與 `.gitignore` 已雙列 `config.local/` 與 `storage.local/` 防 Git／雲端外洩。

---

## 2. 本機拉取驗收指令（Local Acceptance Commands）

1. 拉取雲端同步倉變更：
   ```bash
   python yscb.py gdrive pull
   ```
2. 執行 Core 2.0 自託管測試套件與倉庫級元稽核（舊 `verify_execution_live.py` 已除役）：
   ```bash
   python -B -W error::ResourceWarning core_v2/verify_repo_meta.py
   python yscb.py dev test core --all-scopes --no-check
   ```

---

## 3. 下次對話建議入口（Pick Next）

1. **Wave 2 開工前置微計畫（首選）**：落地 `R01 M-01`（擴充 `AccessPolicy` 支援受控貢獻協議／`project://` 最小特權前綴）與 `R01 M-02`（`dev check` `.cwd()`/`.abspath()` 接收者精準化、`dev.md` 測試橋接層契約明文化與移除 `test_runner.py:229` 靜默 `skipTest`）。
2. **推進 Wave 2：Tier 0 輕模組移植（`vscode-support` / `agents-workflow` / `gdrive-support`）**：基於已鎖定的 **53+38 雙層 SDK 門面**、`yscb.<mod>.sdk` 模組公開契約引用與 `dev 2.0` 工具鏈，將三大 Tier 0 模組純 `Task` 化遷移至 `core_v2/source/`。
3. **排程跟進技術債（選配）**：視需要推進 `TODO-32`（`yscb diag`）與 `TODO-33`（Daemon 活體現場檢視）。
