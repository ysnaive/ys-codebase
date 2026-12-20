# 專題調研與分析報告：`ast 2.0` 規格落地可行性稽核、Core/Dev 2.0 契約校準與子計畫粒度規劃 (R01_ast_v2_architecture_and_granularity.md)

> 調研主題：ast 2.0 實作前置技術稽核與子計畫拆解評估  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：
  - `Core 2.0` 微內核、`Dev 2.0` 工具鏈與 `core_v2/` 艙內自舉鏡像已穩定落地（`07be0eb`），接續進入下游業務模組落地期。
  - `ast 2.0` 為下游第一棒（`agents-workflow 2.0` 強依賴其 L0 `ast.query_regions` 與 `aw-markdown` 方言；`knowledge-db 2.0` 依賴其 L1 符號圖譜與 `AST_INDEX_UPDATED_EVENT`），同時也是 `Core 2.0` 生態系**首個 Tier 1 模組**（攜帶 `venv_group: "ast"` 與 8 顆 `tree-sitter*` binary wheels）。
  - 既有預實作設計規格為 `core_v2/_meta/sub_module_design/ast/ast.md`（1,285 行）與 `ast_scenarios.md`（309 行），遠端可能仍有局部細節微調。
- **調研目標與範疇**：
  1. 逐一交叉比對 `ast.md`、`ast_scenarios.md` 與 `aw_packaging_mechanism.md` 對比實際已落地之 `Core 2.0` SDK / Runtime / Storage / Space / Contributes 及 `Dev 2.0` 靜態規則與測試沙盒，提前揪出實作期阻礙或契約落差。
  2. 盤點本機 `tree-sitter` 版本 API 與 1.x `ys_codebase/source/ast/` 可復用／須重寫資產。
  3. 橫向比較三種 Umbrella 子計畫拆解粒度方案，產出最利於增量驗證與吸收遠端微調的執行藍圖。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 `ast.md` 對比實作中 `Core 2.0` / `Dev 2.0` 之 8 項實證落差與阻礙清冊

透過唯讀全盤程式碼交叉稽核（核對 `core_v2/yscb/source/{core,dev}/` 與實機探測 `tree-sitter 0.26.0`），確認 `ast.md` 引用之 25+ 個 `Core 2.0` SDK 符號 100% 存在且無須擴張 `core.surface.sdk`（維持 57 + 38 符號鎖定），但實作前必須先對齊以下 **8 項具體契約落差**（按嚴重度排序）：

| 編號 | 分類 | 實證落差與原始碼座標 | 建議校準方案（落地處） |
| :---: | :---: | :--- | :--- |
| **G-01** | **測試阻礙<br>(High)** | **`dev test` 尚未支援 Tier 1 `.venv` 沙盒**：`dev/tester.py:140` 寫死以 Tier 0 `sys.executable` 啟動測試 Worker；`dev/sandbox_provisioner.py:217-297` 未將 `.venv` 傳入沙盒，導致 `LogicalTestFixture` 無法 `import tree_sitter`，`WorkspaceTestFixture` 呼叫 Tier 1 `ast` 任務時 `client.py:680` 回傳未就緒哨兵。 | 於 **`sub_01`** 擴充 `dev/tester.py` 與 `sandbox_provisioner.py`：若目標模組為 Tier 1，依宿主已建置 `.venv`（或離線 wheel cache）解析對應虛擬環境 Python 與共享沙盒唯讀 `.venv` 掛載，一次解鎖 `ast` 與後續 `kdb` 測試。 |
| **G-02** | **契約碰撞<br>(High)** | **`Contributes 2.0` `MergeStrategy.UNIQUE` 會將跨模組重複元素判為嚴格 `ERROR`**：`aggregator.py:678-722` 對 `UNIQUE` 容器遇重複項直接回報衝突，導致多模組同時貢獻 `spaces`、共用 `query_files` 或別名時編譯失敗。 | `AstContributesSpec` 與 `LanguageSpec` 內所有可累加列表欄位（`spaces`, `extensions`, `query_files`, `region_query_files`, `barrel_filenames`, `post_parse_tasks`, `eof_container_nodes`, `self_aliases`, `super_aliases`, `header_extensions`, `impl_extensions`）全面改用 **`MergeStrategy.EXTEND`**（內建 `dedupe=True` 且保序維持 `compile_dag` 拓撲序）。 |
| **G-03** | **Schema 結構<br>(High)** | **`ExtensionPointSpec` 單點包裹造成多一層 `"ast"` 巢狀**：`compiler.py:546-556` 會將每個 `ExtensionPointSpec(name=...)` 包在 `properties[spec.name]` 下。若採單一 `ExtensionPointSpec(name="ast", payload_type=AstContributesSpec)`，則 `contributes/ast.json` 必須寫成 `{"ast": {"spaces": [...], "languages": {...}}}`，與 `ast_scenarios.md:171` 及 `aw_packaging_mechanism.md:403` 之扁平 `{"languages": {...}}` 矛盾。 | 對齊 `core` 內建模式（`workspace_builtins.py:432-455`），改宣告**兩組扁平擴充點**：`ExtensionPointSpec(name="spaces", payload_type=...)` 與 `ExtensionPointSpec(name="languages", payload_type=...)`（或單一 `ast` 根包裝由全生態系統一；推薦**雙扁平擴充點**以保持 `contributes/ast.json` 為乾淨的 `{"spaces": [...], "languages": {...}}`）。 |
| **G-04** | **併發失效<br>(High)** | **`_bg_sync` 用 `SERIALIZE` 將導致前景 `PREEMPT` 無法搶占，且缺 `background_only=True`**：`coordinator.py:422-426` `_can_preempt_holder` 對持有者為 `SERIALIZE` 時恆回 `False`（會反向升權阻塞等待）；且 `dispatcher.py:1627-1648` 未設 `background_only=True` 之 `@on_event` 訂閱者會在 `HOT_FOREGROUND` 同步執行，拖慢 `core.space.scan`。 | `_bg_sync` 改宣告 **`concurrency=ConcurrencyMode.PREEMPT`**（`coordinator.py:426` 已保證背景 `PREEMPT` 無法搶占前景，而前景 `PREEMPT` 可正常搶占背景 `PREEMPT`），並於 `@on_event(SPACE_UPDATED_EVENT, mapper=..., background_only=True)` 顯式標記僅背景排空。 |
| **G-05** | **套件 API<br>(Med)** | **`tree-sitter 0.26.0` 與 `tree_sitter_typescript` 實機 API 差異 + `getattr` 禁令**：實機探測 `ys_codebase/.venv/py312` 確認 ① `tree-sitter 0.26.0` 已移除 `Query.captures()` / `Query.matches()`，必須改用 **`QueryCursor(query).matches(node)`**；② `tree_sitter_typescript 0.23.2` 無 `.language()`，僅有 `language_typescript` 與 `language_tsx`；③ `dev/ast_rules.py:21-26` 封殺 `getattr()`。 | ① `treesitter_driver.py` 統一採 `QueryCursor`；② `contributes/ast.json` 之 `typescript` 顯式宣告 `"grammar": "tree_sitter_typescript:language_typescript"` 與 `grammar_by_extension[".tsx"]`；③ `grammar_registry.py` 改用 **`inspect.getattr_static(pkg, fn_name)`** 通過 `dev check` 並保持延遲匯入（讓 `core.compile_contracts` 在無 `.venv` 時也能零錯編譯契約）。 |
| **G-06** | **路徑語意<br>(Med)** | **`SpaceId.parse` 拒絕裸 `"source"`**：`contracts.py:1185` 要求 `SpaceId` 必含 `'/'`（如 `"/source"` 或 `"<owner>/<name>"`），而 `ast.md` 預設為 `("source",)`。 | `AstConfig.default_spaces` 與 `contributes/ast.json` 預設採 `("/source",)`，並於 `AstService` 入口邊界將無 `'/'` 之使用者輸入（如 CLI `-s source`）自動正規化為 `"/source"`。 |
| **G-07** | **CLI / SDK<br>(Low)** | **方法名、缺省匯入與布林旗標微調**：① 實際方法為 `ModuleDatabase.read_snapshot()`、`write_transaction()`、`mark_generation_bumped()` 與 `env/ctx.load_contributes()`；② 須額外匯入 `SchemaMigration` 與 `DagNodeSpec`；③ `OutlineInput.no_doc: bool = False` 會由 Core CLI 自動衍生 `--no-no-doc`；④ `cli=("outline",)` 不可重複前綴 `"ast"`。 | 實作端嚴格對齊實際 SDK 簽名；`OutlineInput` 改宣告 `doc: bool = True`（Core CLI 原生導出 `--no-doc`，無雙重否定）；`ast.status` / 三態追平透過零鎖 `ctx.spaces.diff()` 並按註冊副檔名過濾計算 `pending_dirty_files`。 |
| **G-08** | **冷庫回復<br>(Low)** | **外部刪庫後游標漂移與 Windows `ast.clean` 檔案鎖**：若 `index.db` 被手動刪除，`SpaceScanner` 之 `consumer_cursors` 仍停於舊 `acked_gen`，導致 `diff()` 回空集合；`ast.clean` 若未先關閉 `ModuleDatabase` 即刪檔將於 Windows 觸發鎖檔錯誤。 | `ast.sync` 偵測 `ast_generation == 0`（空庫或無水位）時先呼叫 `reset_cursor` 或走 `list_files` + `ack_cursor`；`ast.clean` 實作先顯式關閉 DB 句柄再刪除 `index.db*` 並重設各空間游標。 |

### 2.2 1.x `ast` 資產盤點與本機環境實況

- **1.x 總量盤點（`ys_codebase/source/ast/`，24,304 LOC）**：
  - **可直接借鑑／移植（約 2,436 LOC）**：
    - `assets/queries/*.scm`（7 檔，337 LOC）：既有節點匹配模式可作基礎，需擴充 `parts` 部位捕獲並新增 7 份 `*.regions.scm` ＋ `markdown.inline.regions.scm`。
    - `ast_engine/parsers/{html_parser,css_parser,spice_parser}.py`（1,125 LOC）：HTML/CSS/SPICE 狀態機與正則規則可直接轉寫為 `SDK_ONLY` 批次 `@task`（`ast.parse_html` / `parse_css` / `parse_spice`）輸出不可變 `FileSymbolGraph`。
    - `ast_engine/dialects/*.py`（974 LOC）：C#、C++、Python、Markdown 等語言規則清單可直接收斂轉譯為宣告式 `contributes/ast.json` ＋ `ast.refine_markdown`。
    - `tests/*.py`（5,390 LOC）：多語言深水區（`partial`、多載、`::`、SPICE `.subckt`）測試素材可直接重寫至 2.0 `LogicalTestFixture` / `WorkspaceTestFixture`。
  - **徹底淘汰重寫（約 15,900+ LOC）**：`schema.py`、`engine.py`、`linker.py`、`bundler.py`、`resolver.py`、`treesitter.py`、`formatter.py`、`graph.py`（`networkx`）、`provisioner.py`（執行期 `pip`）與 1.x `UnifiedSymbol` 雙軌結構全數歸零。
- **本機相依與 `virtiofs` 環境現況**：
  - 本機 `ys_codebase/.venv/py312` 已存在全套 8 顆 `tree-sitter*` 套件（`tree-sitter 0.26.0`、`python 0.25.0`、`c-sharp 0.23.5`、`cpp 0.23.4`、`c 0.24.2`、`javascript 0.25.0`、`typescript 0.23.2`、`markdown 0.5.1`），可作為離線測試參考版本基線。
  - Linux 容器 `/workspace` 為 `virtiofs`（不支援 `os.symlink()`，含 `python3 -m venv` 之 `lib64 -> lib`），故 Tier 1 `.venv` 建置與完整 `WorkspaceTestFixture` 跑測須於 Linux `/tmp` 副本（`overlay`）或 Windows 原生 NTFS 執行。

### 2.3 子計畫拆解粒度方案對比

| 比較維度 | 方案 A：粗粒度（3 子計畫）<br>骨架+L0 / L1 全包 / 整合 | 方案 B：均衡分層（6 子計畫，推薦）<br>基建骨架 / L0 TS / L0 自訂+切片 / L1 存儲連結 / L1 查詢+CLI / 整合收口 | 方案 C：細粒度（9 子計畫）<br>逐語言與逐指令拆開 |
| :--- | :--- | :--- | :--- |
| **單子計畫代碼量** | 2,500～4,000 LOC（過重） | **800～1,500 LOC（甜區）** | 300～600 LOC（過度破碎） |
| **階段可驗收性** | 低：L0 與 L1 內部錯誤混雜，除錯半徑大 | **高**：每計畫具獨立契約與場景門禁（`sub_01` 契約、`sub_02/03` 完成 L0、`sub_04/05` 完成 L1、`sub_06` E2E） | 中：跨子計畫接縫過多，需反覆撰寫暫態 stub |
| **吸收遠端小修補彈性** | 差：單次週期長，中途合入易大面積衝突 | **優**：`sub_01` 先鎖契約與 `sdk.py`，各子計畫開 `P00` 時逐層核對遠端最新 `ast.md` 即可無痛對齊 | 中：頻繁合入增加 P00/P07 行政開銷 |
| **對下游 `aw 2.0` 解鎖速度** | 慢：須等整個 L0 大包完成 | **快**：完成 `sub_01`～`sub_03` 即 100% 就緒 L0 `query_regions` + `aw-markdown`，必要時可提早解鎖 `aw 2.0` 驗證 | 慢：碎片化拖長整體工期 |
| **Context 與審查效率** | 差：單次 `/auto` 與盲審易逼近上限 | **優**：單子計畫可一輪 `/auto` + 單次精準盲審收斂 | 差：9 輪 SOP 開銷過高 |

### 2.4 推薦 6 子計畫依賴拓撲與遠端微調對齊策略

```mermaid
flowchart LR
    S1["sub_01: Tier 1 dev test 基建 + ast 骨架/sdk.py/Registry"] --> S2["sub_02: L0 通用雙層 Tree-sitter + .regions.scm + 7 語言"]
    S2 --> S3["sub_03: L0 html/css/spice + post_parse + outline/slice"]
    S3 --> S4["sub_04: L1 SQLite 五表 + 4-Pass Linker + 兩段重連"]
    S4 --> S5["sub_05: L1 選擇器/CTE 查詢 + 三態追平 + 12 CLI"]
    S5 --> S6["sub_06: S01~S08 E2E/Daemon/效能 + 文檔與活規格收口"]
```

- **各子計畫精準門禁對照**：
  1. **`sub_01`**：打通 `Dev 2.0` Tier 1 `.venv` 測試（惠及 `ast` 與後續 `kdb`）＋鎖定 `sdk.py`、`Contributes 2.0`、`GrammarRegistry`（`dev check 0 FAIL/0 WARN`）。
  2. **`sub_02`**：零特例雙層 Tree-sitter + `.regions.scm` + 7 語言自我注入 + `parse_files` / `query_regions`（驗 `S03`、`aw-markdown` `extensions=()`）。
  3. **`sub_03`**：`html`/`css`/`spice` 自注入 `parser_task` + `post_parse_tasks`（`ast.refine_markdown`）+ `slicer.py`（`skeleton` 真實行號）+ `outline` / `slice`（驗 `S01`、`S02` L0、`S04`）。
  4. **`sub_04`**：SQLite WAL 五表 + 冷庫游標自癒 + 4-Pass 連結（`compile_dag`）+ `body_only` / `contract_relink` 等價重連（驗 `S06`）。
  5. **`sub_05`**：L1 `selector.py` + `WITH RECURSIVE` 拓撲 + 三態智慧追平 + `PREEMPT` / `background_only=True` 併發 + `ast.clean` + 12 支 CLI 渲染（驗 `S02` merged、`S05`、`S07`、`S08`）。
  6. **`sub_06`**：全套 `S01`～`S08` 沙盒/Daemon 實戰回歸、外部模組擴充平權測試、`< 5 ms` 效能門禁、`contributes/agents-workflow.json`、`README.md` 與活規格對齊。

---

## 3. 結論 (Conclusion)

- **核心結論**：`ast 2.0` 與現行 `Core 2.0` 微內核契合度極高（`core.surface.sdk` 57+38 符號零擴張即可完整支撐），惟實作前必須先收斂 `R01 §2.1` 揭露的 **8 項實證落差（G-01～G-08）**——特別是 `G-01`（`dev test` Tier 1 `.venv` 沙盒）、`G-02/G-03`（`Contributes` 採 `EXTEND` + 雙扁平擴充點）、`G-04`（`_bg_sync` 採 `PREEMPT` + `background_only=True`）與 `G-05`（`tree-sitter 0.26` `QueryCursor` + `inspect.getattr_static`）。建議採 **方案 B（6 子計畫均衡分層）** 推進，兼顧單次開發體量、L0/L1 里程碑隔離與吸收遠端規格微調之彈性。
- **後續建議（待確認拍板點）**：
  1. 是否採納 **方案 B（6 子計畫）** 作為 Umbrella 藍圖？
  2. 對 **`G-01`～`G-08`** 校準處方（尤其 `G-01` 於 `sub_01` 補齊 `Dev 2.0` Tier 1 測試支援、`G-03` 採雙扁平擴充點 `spaces` + `languages`、`G-04` `_bg_sync` 改 `PREEMPT` + `background_only=True`、`G-07` `OutlineInput` 用 `doc: bool = True` 導出 `--no-doc`）是否一併同意並同步反寫 `ast.md`（或留待與遠端合流時統一同步）？
  3. 確認出口後，是否立即啟動 **`sub_01_tier1_toolchain_and_ast_scaffold`**？
