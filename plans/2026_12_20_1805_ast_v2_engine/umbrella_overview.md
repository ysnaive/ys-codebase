# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：ast 2.0 靜態語法樹與確定性符號圖譜引擎實作 (`ast_v2_engine`)  
> 建立日期：2026-12-20  
> 計畫狀態：In Progress  
> Umbrella 模式：Pre-planned (預先規劃型)  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：於 `core_v2/yscb/source/ast/` 落地 `Core 2.0` 生態系首個 Tier 1 業務模組 `ast 2.0`（純唯讀多語言語法樹、L0 雙原語 `SymbolNode` + `SyntaxRegion`、SQLite WAL 五表確定性符號圖譜、兩段式等價重連與 12 支 CLI 讀碼門面），為下游 `agents-workflow 2.0`（依賴 L0 `ast.query_regions` + `aw-markdown`）與 `knowledge-db 2.0`（依賴 L1 `AST_INDEX_UPDATED_EVENT` 與符號圖譜）奠定上游基石。
- **架構邊界**：
  - **本體空間**：`core_v2/yscb/source/ast/`、`core_v2/yscb/source/dev/`（僅 `sub_01` 補齊 Tier 1 測試沙盒與 `.venv` 解析支援）、`core_v2/_meta/bootstrap_cabin.py`（選配 Tier 1 自舉支援）與 `core_v2/yscb.config.json`。
  - **1.x 零觸碰紅線**：嚴禁修改 `ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`、`AGENTS.md`、`.agents/**` 與既有未追蹤/IDE 變更 `.vscode/settings.json`。
  - **核心契約鎖定**：`Core 2.0` `core.surface.sdk`（57 符號）與 `sdk.advanced`（38 符號）零破壞擴張；`ast` 根目錄嚴守 `[DN-AST-01]`（無 `__init__.py`、無 `ast/` 子目錄）、純唯讀零寫檔原語、零 `typing.Any` / `print` / `getattr` / `networkx` / `pickle`。
  - **遠端規格小修補吸收機制**：因遠端可能持續對 `core_v2/_meta/sub_module_design/ast/ast.md` 進行微調，各子計畫於啟動 `P00` 前先比對最新規格差異，確保契約單一真理不漂移。

---

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

> 詳細架構對照稽核、Core/Dev 2.0 契約校準清單與粒度方案評比見主計畫調研報告：[R01_ast_v2_architecture_and_granularity.md](./R01_ast_v2_architecture_and_granularity.md)。

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_tier1_toolchain_and_ast_scaffold` | Full Track | `Completed` | 打通 `dev test` Tier 1 `.venv` 測試沙盒基建 + 建立 `ast` 骨架、`manifest.json` v2、`sdk.py`（`yscb.ast.sdk` 契約、`parse_selector`、`Contributes 2.0` 雙扁平擴充點）與 `GrammarRegistry` |
| **sub_02** | `sub_02_l0_treesitter_and_regions` | Full Track | `Completed` | 零特例雙層 Tree-sitter 驅動（`QueryCursor`）、`.regions.scm` 通用區段引擎、三雜湊指紋、7 內建語言查詢檔自我注入、`ast.parse_files` 與 `ast.query_regions` |
| **sub_03** | `sub_03_l0_custom_parsers_outline_slicer` | Full Track | `Completed` | 移植 `html`/`css`/`spice` 為自注入 `parser_task`、`post_parse_tasks` 三護欄管線與 `ast.refine_markdown`、無損部位切片 `slicer.py`（含 `skeleton` 真實行號跳接）與 `ast.outline` / `ast.slice_parts` |
| **sub_04** | `sub_04_l1_sqlite_store_and_4pass_linker` | Full Track | `Completed` | `storage.local://ast/index.db` SQLite WAL 五表持久化與冷庫游標自癒、4-Pass 確定性連結器（`compile_dag` Type DAG）與 100% 等價兩段式增量重連（`body_only` / `contract_relink`） |
| **sub_05** | `sub_05_l1_query_traverse_and_cli_surface` | Full Track | `Completed` | L1 選擇器解析、`WITH RECURSIVE` 多跳拓撲查詢、三態智慧追平、零鎖重入併發協調（`PREEMPT` 搶占與 `background_only=True` 事件折疊）、`ast.clean` 與 12 支 CLI 門面高信噪比渲染 |
| **sub_06** | `sub_06_integration_perf_and_docs` | Full Track | `Completed` | 全場景 `S01`～`S08` 端到端與 Daemon 併發回歸、外部語言／`aw-markdown` 平權擴充驗證、`< 5 ms` `body_only` 效能驗證、`contributes/agents-workflow.json`、`README.md` 與活規格收口 |
| **sub_07** | `sub_07_core_hardening_and_refactor` | Full Track | `Completed` | Wave H1 基座加固與結構清理：Gate 0 同檔友元規則與 9 處 `WeakKeyDict` 移除、Domain 3 後門遷出、`system_module.py`/`factory.py` 拆分、FTS5/Config/Space/Watcher/DaemonProbe P0+P1 修復與 `WorkerMemoryHealthMonitor` 移植 |
| **sub_08** | `sub_08_ast_v2_parity_and_perf` | Full Track | `Completed` | Wave H2 AST 2.0 完備與效能加固：6 項 P0（點路徑、`section` 全段 span、`file_spaces` M:N + `since_gen`、`body_only` 保 `folded_groups`、`__file__` 遍歷、C/C++ `.h/.hpp` 原型）、v1 查詢與多語言解析補齊、真零讀他檔 `body_only` 與 `ts.Query`/`ts.Parser` 快取 |
| **sub_09** | `sub_09_dev_guardrails_and_cabin` | Full Track | `Passed` | Wave H3 Dev 2.0 守門補齊與開發艙瘦身：`config/dev` `core` 豁免、`contributes/*.json` 驗證、Tier 1 測試沙盒修復、Daemon 安全 AST 規則補齊、`check_validators` 擴充點與 `bootstrap_cabin.py` 純 Day-0 瘦身（抵達 P06 Windows 總驗收 Checkpoint） |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1（調研與契約校準拍板）**：完成 `R01` 規格差距稽核與 6 項架構校準決策確認（已合入 `5780430`）。
- [x] **里程碑 2（Tier 1 測試基建與 `yscb.ast.sdk` 鎖定 — `sub_01`）**：`dev test` 原生支援 Tier 1 `.venv`，`ast` 通過 `dev check` / `dev build` 合約編譯與 `sdk.py` 單測（12/12 PASSED）。
- [x] **里程碑 3（L0 全原語就緒，解鎖 `aw 2.0` 上游依賴 — `sub_02` + `sub_03`）**：10 大內建語言、`aw-markdown` 方言、`parse_files`、`query_regions`、`outline` 與 `slice -p skeleton` 100% 通過驗證（`S01`～`S04`）。
- [x] **里程碑 4（L1 確定性圖譜與 12 支 CLI 閉環 — `sub_04` + `sub_05`）**：SQLite WAL 五表、4-Pass 連結、兩段式等價重連、三態智慧追平與全套 CLI 渲染 100% 通過（`S05`～`S08`）。
- [x] **里程碑 5（全場景驗收與活規格收口 — `sub_06`）**：Linux `/tmp` 與 Windows 原生 NTFS 全綠（`0 ResourceWarning`），`ast` 正式納入 `core_v2` 艙內自舉工作流。
- [x] **里程碑 6（Core 2.0 基座解鎖與結構純化 — `sub_07`）**：下游 P0 阻斷清零、Domain 3 後門與 9 處 `WeakKeyDict` 清除、上帝檔拆分、`WorkerMemoryHealthMonitor` 上線，全量 dogfooding 測試與 `verify_repo_meta.py` 全綠。
- [x] **里程碑 7（AST 2.0 完備與 v1 平權加固 — `sub_08`）**：6 項 P0 與多語言／效能 P1 清零，直接於 `core_v2` dogfooding 通過全量測試與實機驗證。
- [ ] **里程碑 8（Dev 2.0 守門補齊與開發艙純淨閉環 — `sub_09`）**：`dev check --all`、`dev test core/dev/ast` 與 `dev release-check core/dev/ast` 全綠，`bootstrap_cabin.py` 瘦身為純 Day-0。
