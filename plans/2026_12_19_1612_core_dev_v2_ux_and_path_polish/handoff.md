# 當前進度與暫停交接現場 (Handoff Context)

> 暫停時間：2026-12-19 16:12  
> 所屬計畫：`2026_12_19_1612_core_dev_v2_ux_and_path_polish`  
> 當前所在階段：Phase 00 (狀態: Discussing)  
> 模型：Gemini Neon (High)  
> 模板版本：v1.2  

---

## 1. 現場已完成事項
- [x] 完成 `2026_12_13_1140_core_v2_dev_toolchain_umbrella / sub_06_dev_release_and_active_spec` 全量實作、9 步空白目錄實機自舉試用驗收與母傘狀計畫正式結案。
- [x] 開立本獨立後續計畫目錄 `plans/2026_12_19_1612_core_dev_v2_ux_and_path_polish/` 並落檔 `P00_discuss.md` 與 `changelog.md`，完成前序試用數據量測與影響面初步盤點。

---

## 2. 現場未完成 / 進行中待辦
- [ ] 完成 `P00_discuss.md` 第 3 節 2 項開放議題確認（是否納入可選 3 項延伸打磨；`config.local`/`storage.local` 確認零舊路徑相容乾淨切換），確認後將 `P00_discuss.md` 轉 `Confirmed`。
- [ ] 進入 P01–P05 規格與實作（含 1:1 同步 `core_v2/sub_module_design/` 活規格、`verify_repo_meta.py`、`dev test dev --all-scopes` 與 `dev test core` 回歸）。

---

## 3. 踩坑與注意事項 (Gotchas & Blockers)
- [WARN] **嚴禁異動 1.x 主線**：`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`、`AGENTS.md`、`.agents/**` 維持唯讀；僅可讀取 1.x CLI Help 實作作為排版對標參考。
- [WARN] **方案維持 JSON 不改 binary**：開發者已明確拍板 `tasks.index.json` 維持 JSON 格式（實測 60.5 KB / DEFLATE 4.9 KB / C `json.loads` 0.67 ms）。
- [WARN] **`.config.local` / `.storage.local` 範圍完整度**：更名必須同步涵蓋 VFS 掛載、Space 控制面保護與 `core/gitignore`、ConfigStore、Installer/Deployer/SnapshotVault、Launcher `core_v2/yscb.py`、Dev `testing/sandbox`、全部 Core/Dev 測試與活規格（避免殘留 `.config.local` / `.storage.local` 導致路徑分裂或控制面保護缺口）。

---

## 4. 上下文交接 (Compressed Task Context)
- **任務核心脈絡與定案清單**：
  - **已確認必做（3 項）**：
    1. **本地語意目錄去 `.` 前綴**：`ys_codebase/.config.local/` → `ys_codebase/config.local/`、`ys_codebase/.storage.local/` → `ys_codebase/storage.local/`（語意協議仍為 `config.local://` 與 `storage.local://`；掃描 `core_v2/` 影響 `.config.local` 30 檔、`.storage.local` 22 檔；同步確認 `core/gitignore` 自動忽略 `config.local/` 與 `storage.local/`）。
    2. **修正假陽性 `[Launcher Update]`**：空白目錄 `yscb init --provider=<local_release>` 安裝完 `core` 後，本地 `yscb.py` 與發布倉 `yscb.py` 位元完全相同，執行 `yscb install dev` / `dev create` / `file-lock status` 等指令仍於 `stderr` 印出 `[Launcher Update] Newer yscb.py detected. Run 'yscb self-update' to sync.`；須排查 `core_v2/yscb.py` 與 `core_v2/source/core/core/surface/cli/entrypoint.py` 之版本/雜湊比對邏輯。
    3. **CLI `-h / --help` 對標 v1 打磨版**：目前 `yscb --help` 與 `yscb dev --help` 的巢狀 `TaskGroup` 顯示泛用 `Command group '<name>'`（`config / contributes / daemon / env / file-lock / fs / gitignore / schema / uri / change / manifest`），須對標 1.x 已打磨過的 `-h / --help` 排版與群組摘要規則（保留零匯入快路徑）。
  - **待下次接手拍板之可選延伸項（3 項）**：
    4. **Launcher 冷啟動耗時最佳化**：Step 9 `--profile` 實測 `hello_demo status` 常駐熱路徑 `DaemonRPC` 僅 **0.26 ms**（冷啟動 `CreateKernel = 579 ms`），但 `Bootstrap/Launcher` 在 Windows 均耗時 **1,157–1,334 ms**，為最大體感瓶頸。
    5. **Core 內建指令人類輸出美化**：`install` / `list` / `file-lock status` / `daemon status` 人類模式目前輸出「單行標題 + raw JSON」，可評估改為精簡人類摘要（`--json` 維持完整結構化封套）。
    6. **零星收邊**：`core_v2/source/dev/manifest.json` `description` 補齊 `test runner` 與 `release pipeline`、`core_v2/source/dev/dev/releaser.py:480` 改複用 `has_control_chars`、檢視 `.modules/<mod>/.yscb_schemas_probed` 放置位置。
- **關鍵檔案與行號座標**：
  - 掛載與空間規則：`core_v2/source/core/core/filesystem/vfs/mount.py`、`core_v2/source/core/core/filesystem/space/rules.py`、`core_v2/source/core/core/metadata/contributes/workspace_builtins.py`
  - 組態與安裝器：`core_v2/source/core/core/metadata/config/matrix.py`、`core_v2/source/core/core/packaging/installer/{deployer,engine,snapshot}.py`
  - 啟動器與 CLI Help / 更新提示：`core_v2/yscb.py`、`core_v2/source/core/core/surface/cli/{entrypoint,index,help_renderer}.py`（或對應 Help 模組）、`core_v2/source/core/core/surface/bootstrap/{factory,system_module}.py`
  - 1.x `-h` 參考（唯讀）：`ys_codebase/source/core/` 內 CLI parser / help 格式化模組
  - Dev 測試沙盒與清單：`core_v2/source/dev/dev/testing/{fixtures,sandbox}.py`、`core_v2/source/dev/manifest.json`、`core_v2/source/dev/dev/releaser.py:480`

---

## 5. 下一次接手時的第 1 步 (Immediate Next Action)
1. 讀取 [P00_discuss.md](./P00_discuss.md) 第 3 節開放議題，先向開發者確認：上述 3 項可選延伸項（Launcher 1.2s 啟動最佳化、Core 內建指令人類輸出美化、零星收邊）是否一併納入本計畫，以及 `config.local`/`storage.local` 採零舊路徑相容乾淨切換。
2. 獲確認後轉 `P00_discuss.md` 為 `Confirmed`，精準檢索 1.x `--help` 格式與 `core_v2` `[Launcher Update]` 觸發源頭後展開實作（或依開發者指示直接 `/auto`）。
