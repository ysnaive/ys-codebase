# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：完成 `sub_01` 跨倉基礎原語下沉（`core.foundation.primitives.is_stat_symlink_or_reparse`、`core.filesystem.fs.robust_rmtree_nofollow`、共用型別／JSON／Agent-CI env／CLI 保留旗標原語）、`yscb.py` 跨版本無 `shutil.rmtree` 後序刪樹與懶驗證／協定修復，以及 `dev` 範本同步、全量 `P0`/`P1`/`D2` 收斂與 `dev/tests/` 淨化。
- **關鍵設計取捨**：將 Reparse Point 判斷原語置於 `core.foundation.primitives` 並經 `core.surface.sdk.advanced` 公開，維持 `core` 六域單向 DAG 且供 `dev` 合法消費；`yscb.py` 維持 100% 單檔純 stdlib；`foundation/profiler.py` 透過 `CliRedactionFlagSpec` 注入徹底解除對上層 CLI 旗標的逆向知識依賴。
- **驗證成果摘要**：`dev check --all --strict` 10/10 `[PASS]`、`dev test core -j 2` 117/117 `[PASS]`、`dev test dev -j 2` 84/84 `[PASS]`、`kdb docs check` 48 份 0 errors/0 warns、`python yscb.py doctor` `[OK]`；UX 依母計畫批次授權 `[跳過/免測]`。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/{primitives,__init__,observability,profiler}.py` | Modify | 新增 Reparse／型別／JSON／Agent-CI 原語，移除 `profiler.py` 逆向 CLI 旗標硬編碼 |
| `yscb/source/core/core/filesystem/{fs/atomic,fs/__init__,vfs/provider,vfs/scoped,space/registry}.py` | Modify | 新增 `robust_rmtree_nofollow` 並全面切換至 `is_stat_symlink_or_reparse` |
| `yscb/source/core/core/{metadata,packaging,execution,surface}/**/*.py` | Modify | 收斂 4 份重複 `rmtree`、Agent-CI env、`RESERVED_GLOBAL_CLI_FLAGS`、Reparse 檢查並經 `sdk.advanced` 匯出 |
| `yscb.py` | Modify | 純 stdlib 後序安全刪樹、懶驗證 3 連錯修復、協定 Fail-Closed 與 CI/旗標對齊 |
| `yscb/source/dev/configurable/config.project.json.tmpl` & `yscb/source/dev/{sdk.py,dev/**/*.py}` | Modify | 補 `FORBIDDEN_UNMANAGED_THREAD`、移 `fixtures.py` `shutil.rmtree` 回退、改用 SDK Reparse 原語、修 `releaser`/`sandbox`/`worker`/`checker`/`discovery`/`builder` 與 `D2` 清理 |
| `yscb/source/core/tests/*` & `yscb/source/dev/tests/*` | Modify / Delete | 補新原語與 `T-06` 負向回歸；刪除 `dev/tests/test_progress.py`（無損併入 4 檔）與墓碑／doc-grep |
| `docs/core/{foundation,reference}.md` | Modify | 同步記錄新公開原語與 `sdk.advanced` 契約 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/core/foundation.md`、`docs/core/reference.md` | 已更新 | 已同步 `is_stat_symlink_or_reparse`、`robust_rmtree_nofollow` 與 `sdk.advanced` 匯出清單，並通過 `kdb docs check` 0 errors/0 warns |
| **中觀 (`DESIGN_NOTES.md`)** | 免更 | 免更 | 本子計畫收斂均屬落實既有不變量，無新增反直覺妥協 |
| **微觀 (Docstrings)** | 上列異動之 `core`/`dev`/`yscb.py` 源碼 | 已更新 | 公開原語與修改點均補齊 Docstring，零工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
fix(core,dev,launcher): unify reparse/rmtree/shared primitives, fix yscb.py & dev defects, and purify dev tests
```
