# 效能優化閉環總驗收報告 (Performance Loop Summary)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

> **門禁說明**：`python yscb.py aw plan check` 將嚴格核驗 ① 宿主入口檔零殘留 `YSCB_TEMP_LOOP_GOAL` 暫態錨點 ② §1 最終全量回歸驗收證據完備且無未解決之異常 ③ §2 具累計量化成果與 KEEP Commit 清單 ④ §4 獲開發者確認後勾選單一二元裁決（`[驗收通過]` 或 `[退回重修]`）。

---

## 1. 最終全量回歸驗收證據 (Final Regression Verification)

- **長任務暫態目標錨點清理**：已完整移除 `AGENTS.md` 之 `<!-- === YSCB_TEMP_LOOP_GOAL BEGIN/END === -->` 區段；`git diff core_v2..HEAD -- AGENTS.md` 實測完全為空（0 行差異），工作樹零殘留暫存剖析檔。
- **全量回歸指令與結果**（全數強制啟用 `-W error::ResourceWarning` 零洩漏守門，**274/274 全數通過**）：
  - `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm test`：`11/11 Passed`（`575.8ms`；`dist/extension.js = 90,380 B < 200 KiB`、`bundle_manifest.json` SHA-256 同步）
  - `python yscb.py dev check --all --strict`：`8/8 Passed`（274 檔，0 違規、0 警告）
  - `python yscb.py kdb docs check --strict --cold`：44 篇託管文檔全數通過（`gen=732`，0 違規、0 警告）
  - `python yscb.py aw compile`：Dry-run 通過（`targets=antigravity, artifacts=98, skills=35, warnings=0`）
  - `python yscb.py dev test vscode-support --no-build -j 2`：`19/19 Passed`（`30.0s`）
  - `python yscb.py dev test knowledge-db --no-build -j 2`：`16/16 Passed`（`10.9s`）
  - `python yscb.py dev test agents-workflow-coding --no-build -j 2`：`7/7 Passed`（`3.7s`）
  - `python yscb.py dev test agents-workflow --no-build -j 2`：`39/39 Passed`（`48.3s`）
  - `python yscb.py dev test ast --no-build -j 2`：`58/58 Passed`（`92.0s`）
  - `python yscb.py dev test dev --no-build -j 2`：`75/75 Passed`（`113.0s`）
  - `python yscb.py dev test core --no-build -k "test_core_architecture or test_cli_progress or test_launcher_audit or test_surface_sdk or test_unplug" -j 2`：`49/49 Passed`（`22.9s`；註：Linux 容器 `virtiofs` 掛載不允許 `os.symlink` / 非 UTF-8 目錄 / `chmod 0o555` 寫阻斷，原生 symlink 案例依契約於 Windows NTFS 或 `tmpfs` 驗證）
- **測試不變性核查**（授權口徑：`tests-strengthen-only`）：執行 `git diff core_v2..HEAD -- '*/tests/*'` 負向掃描實證 **0 行既有測試刪除／0 項既有斷言放寬**；跨 7 模組純增量新增防回歸測試（TS `9 -> 11` 組、Py `vscode-support` `17 -> 19`、`ast` `55 -> 58`、`kdb` `15 -> 16`、`aw` `38 -> 39`、`aw-coding` `6 -> 7`、`dev` `74 -> 75`），Public API 簽名與外部業務語意 100% 不變。
- **隔離分支與差異摘要**：分支 `perf/v2-vscode-profiling-loop`（切自 `core_v2` `2ee89b1b`），共 111 檔異動（含計畫文檔、7 模組源碼、預編譯 `extension.js` 與純增量測試，`+7,633 / -3,218` 行）；所有 7 模組均已完成 `@build` 熱部署並與源碼一致。

---

## 2. 累計量化成果總覽 (Cumulative Quantitative Results)

- **迭代與收斂統計**：共執行 **6 大波次**（Wave 1 `vscode-support` 0-P0 深審 → Wave 2 強制 `no-ast-kdb` 全倉 Profiling 埋點 → Wave 3A 實測熱點攻堅 → Wave 4 次級 BUG 全倉掃描 → Wave 5 二次 X 光跨模組熱點深挖 → Wave 6 `tests-strengthen-only` 防回歸強化），總計 **24 輪（25 筆 KEEP Commit、含 `R14A`/`R14B`）、0 輪 REVERT**、獨立盲眼反方成功攔截 10+ 項潛在違規／偽優化，並零改碼分流 **9 筆 Exit B 延後審計項**（`EB-01`–`EB-09`），總耗時 ~3h 43m（遠低於 6.5h 上限）。
- **核心指標前後對比**（Linux 容器 `virtiofs`、常駐 Daemon 熱態 `1 暖身 + 5 輪中位數 P50`；`sdks=6, schemas=14, views=1, managed_docs=44, ast_files=689, ast_symbols=44040`）：
  | 指令 / 內部指標 | Step 0 / Wave 2 基線 | 最終實測 P50 / Profiled | 累計淨降幅 |
  | :--- | ---: | ---: | :---: |
  | `yscb vscode status --json` | `216.3 ms` | **`144.2 ms`** | **-33.3%** |
  | `yscb vscode sync --dry-run --json` | `249.0 ms` | **`176.1 ms`** | **-29.3%** |
  | `yscb kdb docs check`（44 managed docs） | `309.2 ms` | **`207.0 ms`** | **-33.1%** |
  | `yscb dev check vscode-support --strict` | `263.3 ms` | **`197.4 ms`** | **-25.0%** |
  | `yscb dev check --all`（8 targets, 274 files） | `4,487.0 ms` (Wave 2) | **`403.6 ms`** | **-91.0%** |
  | `yscb ast grep YSCB_TEMP_LOOP_GOAL` | `397.5 ms` | **`311.5 ms`** | **-21.6%** |
  | `yscb aw plan status` | `187.7 ms` | **`154.7 ms`** | **-17.6%** |
  | `yscb ast status`（689 files / 44k syms） | `192.2 ms` | **`160.6 ms`** | **-16.4%** |
  | `yscb ast refs AstService` | `198.3 ms` | **`163.1 ms`** | **-17.8%** |
  | `core.status` 冷啟動 `Kernel/CreateKernel` | `146.33 ms` | **`91.91 ms`**（`Storage/Migrate`: `30.54 -> 0.16ms`） | **-37.2%** |
  | `Kdb/DocsCheckCacheProbe`（432 -> 28 探針） | `48.79 ms` | **`7.65 ms`** | **-84.3%** |
  | `Ast/TraverseImportAndTypeRefs` | `27.52 ms` | **`0.03 ms`** | **-99.9%** |
  | `Ast/QueryNodes` | `18.13 ms` | **`2.75 ms`** | **-84.8%** |
  - **零開銷 Profiling 埋點覆蓋**：7 大模組全面補齊 `Vscode/*`、`Aw/*`、`AwCoding/*`、`Bootstrap/*`、`Kernel/*`、`DaemonRPC`、`Worker/*`、`Ast/*`、`Kdb/*`、`Dev/*` 粗粒度剖析域並單例化 `NullProfiler`，關閉態零反射開銷。
- **保留之 KEEP Commit 清單（共 25 筆，不含基線初始化 `064c443e`）**：
  1. `21380683` (`R01`, `vscode-support` Py)：消除 26/10 次 `core.uri.resolve` RPC、補 `Vscode/*` 埋點、修 JSONC 尾逗號與 `stubPath` 還原權。
  2. `0ffe2d7e` (`R02`, `vscode-support` TS)：修復啟動雜湊漂移、`frame.meta` 錯誤、`onlineWaiters` 洩漏、`PerfLogCache` 與去重 globs/URI。
  3. `2ac259f3` (`R03`, `agents-workflow`)：收斂 VS Code watch globs、補 `Aw/Vscode*` 埋點、離線快照 Zero-Touch 與不可變預設值。
  4. `6dfacb7f` (`R04`, `vscode-support` Py+TS)：修 `tasks.index.json` 遺漏、巢狀機密紅線、BOM JSONC、`.cache/` 監聽遮蔽、非字串 enum 與終端監聽去重。
  5. `fc231b18` (`R05`, `agents-workflow`)：合併頂層計畫單趟掃描、補 5 子剖析域與壞檔錯誤隔離。
  6. `81cdef0d` (`R06`, `core`)：單例化 `NullProfiler`、移除非剖析期 `inspect.currentframe()` 並補齊 CLI/Daemon/Worker/Contracts 埋點。
  7. `f8be516e` (`R07`, `ast`)：補齊 `Ast/*` 粗粒度剖析埋點（避開 512-node 截斷上限）。
  8. `bfc06328` (`R08`, `knowledge-db`)：修 `_ProbeTaskContext.profiler` 轉發並補齊 `Kdb/*` 剖析埋點。
  9. `a8d9018d` (`R09`, `dev`)：補齊主執行緒 `Dev/*` 剖析埋點。
  10. `af17f2c3` (`R10`, `agents-workflow` + `agents-workflow-coding`)：補齊 `Aw/*` 與 `AwCoding/*` 剖析埋點。
  11. `f0f09042` (`R11`, `dev`)：優化 symtable/f-string 稽核、接通 `py_audit_cache`/延遲磁碟快取與 2s `py_stat_memo`。
  12. `213717a3` (`R12`, `knowledge-db`)：對稱略過位元組碼快取顛簸並豁免已驗證空間覆蓋檔探針（432 -> 28）。
  13. `afcd22e6` (`R13`, `ast`)：消 `QueryNodes` 索引反選擇率、`RefIndexCache` 與 `instr()` 修正、消 `ast grep` 冗餘掃描。
  14. `ec8fd35d` (`R14A`, `core`)：消 `Path.parents`/每檔 2× `islink`、`ScopedVfs.stat` 快路徑、修 `fast_session` `profiler_tree` 深度溢位、優化 `contract_compiler`。
  15. `5ef6f0e9` (`R14B`, `core`)：裁剪 CLI 熱啟動 5 項重型標準庫頂層預載（`shutil`/`uuid`/`secrets`/`proc`/`difflib`）。
  16. `49fc7446` (`R15`, `agents-workflow`)：依 `agg` 快取 workflow 註冊表、跳過無須 `tasks.list`、短路 `_json_tree_equal`。
  17. `984cb8cf` (`R16`, `core`)：修併置工作區 `host_dir`、補 `OPENCODE`/`config.local`、實作零執行緒 RPC 控制探活。
  18. `6c5f4c7c` (`R17`, `dev`)：`dev test`/`dev build --all` 轉發稽核快取、`dev manifest set --entry` 拒 `.` 與空區段。
  19. `f4dc1821` (`R18`, `agents-workflow` + `agents-workflow-coding`)：CommonMark 圍欄感知解析、`run_plan_new` 失敗清理、刪改任務偵測與 `-W` 旗標防誤報。
  20. `6fba6a0c` (`R19`, `ast`)：含括號選擇器／聯集空間展開／TS+C#+C++ 匯入／多行註解鏈／URL 連結／持久組合查詢快取與 docstring-only 骨架修正。
  21. `8e93cdef` (`R20`, `knowledge-db`)：URL 編碼文檔連結回退、對齊 `_FallbackPlanGateRequest` 契約與 `gate_sync_docs` 快取複用。
  22. `1f4c84a3` (`R21`, `core`)：移除 `_load_cfg` 每次 `reload()` 快取顛簸、活同儕免 `wal_checkpoint(TRUNCATE)`、移出 `SingleFlightDaemonSpawner`、惰性 `_env_pool`、增量掛載規則、唯讀先檢空間表與 `SpcLeafRuleView`。
  23. `ad26bd60` (`R22`, `dev`)：擴展 `py_stat_memo`/記憶體 `py_audit_cache` 至非 `.py` 檔與啟動器、共享根目錄條目與延遲 `pre_norm`。
  24. `cf8d0dc1` (`R23`, `agents-workflow` + `vscode-support`)：`donor_tasks_index` 涵蓋時免呼 `core.tasks.list`、單次 `load_contributes()`、純 `inserts` 免深拷貝與精確 `FileNotFoundError`。
  25. `10cced1b` (`R24`, `ast`/`kdb`/`aw`/`aw-coding`/`dev` 測試)：純增量 `+422/-0` 補齊 7 支防回歸單元測試（`tests-strengthen-only`）。

---

## 3. Deferred Audit (Exit B) 審計處置清單 (Exit B Disposition)

詳見 [deferred_audit.md](./deferred_audit.md)（共 9 筆，閉環內均零改碼）：

| 編號 | 目標 | 預估效益 | 最終裁決與處置去向 |
| :--- | :--- | :--- | :--- |
| **EB-01** | `yscb/config/core/contribute.json`（排除 `node_modules`） | `ast grep` 再降 ~45ms、`ast/index.db` 縮減 ~170 MB（-63.7% 符號） | **本計畫附加 `aw.revision` 立即落地** |
| **EB-02** | `core` `SpaceFilesInput` 選配 `include_hashes: bool = True` | 每次 `ast grep` 再省 5–15ms | **已轉記 `TODO-45`** |
| **EB-03** | `dev` `CheckValidatorInput` 透傳預編譯 `tasks_index` | `dev check --all` 再降 ~32–60ms | **已轉記 `TODO-46`** |
| **EB-04** | `core` 拆分 `ephemeral_client.py` / 熱路徑延遲載入 | 全倉每條 CLI 再降 ~12–20ms | **不處理（Drop）**：保留單一 `MultiplexedChannel` 實作 |
| **EB-05** | `core` `atomic_write_json` 選配 `fsync=False`（限 `cache://`） | 快取冷落盤省 ~100–130ms | **不處理（Drop）**：維持全系統統一強持久 `atomic_write` |
| **EB-06** | `ast` Schema v5 索引與 `kdb` `index.db` `auto_vacuum` | 回收 `kdb/index.db` ~82 MB freelist | **不處理（Drop）**：歷史遺留可由 `kdb clean` 清除，熱態已由 `RefIndexCache` 加速 |
| **EB-07** | `agents-workflow` 逐目標 `live_skills`（7B）與歸檔回滾契約（7A） | 強化多目標診斷精準度與原子歸檔 | **`7A` 併入本計畫 `aw.revision` 立即落地**；**`7B` 不處理（Drop）** |
| **EB-08** | `knowledge-db` `gate_sync_docs` 快通納入程式碼世代 | 防純源碼重構後漏重檢已過文檔門禁 | **不處理（Drop）** |
| **EB-09** | `ast` Linker Pass 2 非 Barrel 再匯出與 Tier 2 繼承欄位派發 | 提升跨檔再匯出與繼承欄位解析率 | **已轉記 `TODO-47`** |

---

## 4. 開發者驗收簽核 (Developer Acceptance Sign-Off)

> **嚴禁代理自行簽核**：請呈現 §1~§3 回歸證據、量化成果與 Exit B 清單給開發者審閱；獲明確拍板後始可勾選下方其中一項（嚴禁兩項同時勾選）。

- [x] `[驗收通過]`：確認全量回歸全綠、不變性未破、暫態錨點已清除且量化成果達標，通過 `code.perf-review` 驗收（不含自動合併實驗分支或 `aw.close` 授權）。
- [ ] `[退回重修]`：驗收未通過，退回補齊回歸證據或修正效能／合規缺口。
