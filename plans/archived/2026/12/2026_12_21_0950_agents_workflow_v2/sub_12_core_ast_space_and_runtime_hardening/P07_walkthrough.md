# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 與 AST 2.0 零預設空間收斂與運行時 P0 真蟲加固  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  - `ast` 2.0 徹底收斂為零預設空間（移除 `contributes/core.json` 與 `ast/source`，`AstConfig.default_spaces` 與 `AstContributesSpec.spaces` 皆歸零），L1 空間完全由下游模組或專案按需顯式貢獻；同步將 `core/workspace` 內建空間調整為 `watch=False`，避免未訂閱專案遭全倉監聽掃描。
  - 根治 Round 3 實測揭露之兩項運行時 P0 真蟲：(1) `ast.bg_sync` 改傳 `skip_scan=True` 切斷 `core.space_updated -> core.space_updated` 因果閉環；(2) `_ensure_snapshot_ready` 統一套用 `auto_sync_max_dirty_files` 門檻使大倉空庫前景查詢秒回 `is_stale=True` 不阻塞，並於解析迴圈補齊 `ctx.cancel_token.raise_if_cancelled()` 合作取消避免搶占強殺 worker socket。
  - 同步修復 `SpaceRegistry` 既有架構規則違規（抽離私有協調器 `_ActiveSpaceRegistries` 與模組級友元函式 `_peek_registry_open_dynamic_specs()`，維持 `SpaceRegistry` 公開介面 1:1 零漂移）與測試隔離標記，通過 `verify_repo_meta.py` 與 Windows 原生全量測試。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/filesystem/space/registry.py` | Modify | `core/workspace` 改 `watch=False`；抽離 `_ActiveSpaceRegistries` 符合核心架構 AST 規範 |
| `core_v2/yscb/source/core/tests/test_vfs_storage_space.py` | Modify | 新增 `core/workspace.watch is False` 斷言 |
| `core_v2/yscb/source/ast/contributes/core.json` | Delete | 移除預設 `ast/source` 空間宣告 |
| `core_v2/yscb/source/ast/contributes/ast.json` | Modify | 移除預設 `spaces` 欄位 |
| `core_v2/yscb/source/ast/sdk.py` | Modify | `AstContributesSpec.spaces=()`、`AstConfig.default_spaces=()`、`StatusOutput` 零空間引導 |
| `core_v2/yscb/source/ast/configurable/config.project.json.tmpl` | Modify | `"default_spaces": []` |
| `core_v2/yscb/source/ast/ast_engine/{grammar_registry,sync_engine,l0_service,engine}.py` | Modify | 零預設空間回退、`skip_scan`、大倉空庫非阻塞與每檔/每批合作取消 |
| `core_v2/yscb/source/ast/module_entry.py` | Modify | `ast.bg_sync` 傳入 `skip_scan=True` |
| `core_v2/yscb/source/ast/README.md` | Modify | 同步零預設空間與按需貢獻使用說明 |
| `core_v2/yscb/source/ast/tests/*.py` | Modify | L1 測試顯式配置空間、補齊零空間/因果閉環/非阻塞/合作取消測試與隔離沙盒標記 |
| `core_v2/yscb/config/ast/config.project.json` | Modify | 對齊母倉 `default_spaces: ["project/module_source"]` |
| `core_v2/_meta/sub_module_design/ast/ast.md` | Modify | 同步零預設空間、冷查詢非阻塞與 `skip_scan` 活規格契約 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：
  - `dev check --all --strict`：5 模組 0 fails / 0 warns；`verify_repo_meta.py`：2/2 PASS。
  - Windows 原生 NTFS：`core` 全量（77/78 + 重編安裝 `snap_20261222T040145405125Z_0036` 後複測 `test_core_kernel_ast_and_internal_dag` 1/1 PASS，合計 78/78）；`ast --all-scopes` 全量（31/32 + 複測 `test_s07_s08_tristate_catchup_audit_refs_and_clean` 1/1 PASS，合計 32/32）。
- **實機 UX / 人工驗證**：`UX-01` 已由開發者於 Windows 原生 NTFS 執行並通過（`[測試通過]`）；支柱三 Pre-UX 盲審（`6a060118`）`REVIEW_STATUS: PASSED`。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 免更（嚴守 1.x 主線零觸碰） | 2.0 變更以計畫帳本與傘計畫總覽追溯 |
| **中觀 (Meso)** | `core_v2/yscb/source/ast/README.md` | 已更新 | 零預設空間契約與下游 L1 空間宣告方式對齊 |
| **中觀 (Meso)** | `core_v2/_meta/sub_module_design/ast/ast.md` | 已更新 | 活規格契約與 `verify_repo_meta.py` 1:1 對齊 |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更（嚴守 1.x 主線零觸碰） | 未改動 1.x 知識庫 |
| **微觀 (Micro)** | `core` / `ast` 變更函式與 DTO Docstrings | 已更新 | 同步 `skip_scan`、零預設空間與 `_ActiveSpaceRegistries` 動機註解 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有單元測試與整合測試 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
fix(core,ast): enforce zero default AST spaces and harden runtime sync/watcher loops
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_21_0950_agents_workflow_v2/sub_12_core_ast_space_and_runtime_hardening` 驗證 100% Passed（若檢出未通過項則原地修正重驗）。
