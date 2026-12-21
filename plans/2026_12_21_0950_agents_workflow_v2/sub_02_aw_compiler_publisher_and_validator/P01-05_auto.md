# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_02_aw_compiler_publisher_and_validator  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 統一巨集詞法與區間掃描器 | 實作 `macro_parser.py` 支援 `@{fn}(args...)` 與 `@{fn.begin}/.<clause>/.end`、純字面量 `str\|int\|bool` 位置/具名參數、同種巢狀深度計數、`parse_inner=False` 豁免掃描、獨佔整行無痕吞行、HTML 註解略過與 `MacroSpec.params` 靜態型別檢驗 | P0 | [P00:DR-01] |
| **FR-02** | 8 顆官方自貢獻巨集 `@task` | 實作 `ignore`/`slot`/`include`/`literal`/`if`/`path`/`locale`/`skill` 批次求值引擎並註冊為模組 `@task`；`slot` 依 `ProvenanceGraph` 守門多 `replace`；`if` 強制 `<module>:<dotted.key>` 並對已安裝模組以 `core.config.inspect` 驗證 Schema 與拒機密欄位；`path` 支援 `skill://` 與任意 VFS URI；`locale` 強制核對 `definition.json` 與活躍 `nouns-*.json` 零漏鍵 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-03** | 雙階段批次編譯管線與 9 大靜態門禁 | 實作 `compiler.py`：Stage 1 閉包上限 8 輪（含 `include` 環路偵測）；Stage 2 先跑 `SKILL.md` 存活不動點（上限 4 輪）與空檔自動剔除，再對非空技能執行 Post-Stage-2 stdlib YAML 檢核與 `name:` 改寫，隨後編譯 `references/*.md`、Tier 3（全量活躍 `release_targets`）與 Tier 1；三層統一 `(output_uri -> active_targets)` 多宿主並聯、`table_row` `\|` 轉義、`link_destination` 首位目標，以及孤兒 `reference` `WARN` 與衝突 `EntryProjectionSpec` 攔截 | P0 | [P00:DR-02], [P00:DR-03] |
| **FR-04** | 三層物化發布器與動態空間同步 | 實作 `releaser.py`：`release_manifest.json` SHA-256 單一帳本、發布前呼叫 `ctx.spaces.set_dynamic("readonly", ...)` 與 `set_dynamic("gitignore", ...)`（受管單一技能子目錄粒度 `/{skills_dir}/{eff_name}/`，絕不整目錄忽略）、`write_*_through_readonly`（`scripts/*` 賦 `executable=True`）、純 2.0 `<!-- === {marker} BEGIN/END === -->` 注入與軟剝離、空檔與舊名孤兒目錄自動清除 | P0 | [P00:DR-04] |
| **FR-05** | Packaging CLI 與事件生命週期 | 註冊 `compile`/`release`/`target [list\|add\|remove\|set]`/`list [skills\|standards\|templates\|slots\|macros\|targets]` CLI（`target list` `SAFE`，`add/remove/set` `CONDITIONAL`）；事件僅訂閱 `CONFIG_CHANGED_EVENT` + `WORKSPACE_RELOADED_EVENT`（加 `lock="agents-workflow:release"` 防雙跑）與自身卸載 `MODULE_REMOVING_EVENT` | P0 | [P00:DR-05] |
| **FR-06** | `dev check` 外部貢獻驗證器 | 實作 `dev_validator.py`（`optional` 零硬依賴本地 DTO 兜底），對待檢源碼模組覆蓋其 `contributes/agents-workflow.json` 執行乾跑編譯、雙源任務存在性查驗（待檢模組用 `core.compile_contracts`，其餘用 `core.tasks.list`）並回傳區分 `FAIL` 與 `WARN` 之 `CheckFinding` | P0 | [P00:DR-06] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 未知巨集名、未閉合 `.begin`、無頭 `.<clause>` 或參數型別錯誤 | 報出精準行號與 `difflib` 候選提示並阻斷編譯 |
| **EC-02** | `if(config=...)` 缺模組前綴、查未知鍵/非法 enum、引用 `secret_field` 或查未安裝模組 | 缺前綴/未知鍵/非法值/機密欄位一律 `ERROR` 攔截；未安裝模組安全判 `False` |
| **EC-03** | `antigravity` + `codex` 共用 `.agents/skills/` 與 `AGENTS.md`，含 GFM `table_row` 與 `link_destination` | 統一按 `output_uri` 分組並聯，`table_row` 轉義 `\|`，`link_destination` 取首位目標 |
| **EC-04** | 全文包覆 `if` 編譯後為空（檔案或整顆 `SKILL.md`）或切換 `skill_prefix` | 自動不落盤、透過 `release_manifest.json` 清除舊檔/舊目錄且同步更新 `has_skill` |
| **EC-05** | 同層多筆 `mode="replace"` 或 `EntryProjectionSpec` 衝突，或專案層單筆 `replace` 覆寫模組層 | 同層多筆 `replace` 與 `EntryProjectionSpec` 衝突報 `ERROR`；專案層單筆 `replace` 合法覆寫模組層 |
| **EC-06** | `target remove` 目標入口檔外部含使用者手寫區，或 `dev check` 檢測孤兒 `references/*.md` | Soft-Unmerge 僅剝除託管區塊保留手寫文字；孤兒 `reference` 於 `dev check` 發 `WARN`（非 `--strict` 不阻斷） |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 隔離與靜態紀律 | 全模組零 `global`/`os.path`/`pathlib`/`Any`/`print`，通過 `dev check --all --strict` 與 Python 3.11 審計 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `agents-workflow/gitignore` 嚴禁輸出父目錄 `/.agents/skills/`，必須僅列受管單一技能子目錄 `/{skills_dir}/{eff_name}/`；`aw target add/remove/set` 呼叫 `core.config.set` 會發 `CONFIG_CHANGED_EVENT`，須防單指令重複寫盤。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
ContributesAggregator (+ optional dev check source overlay)
  ├── macro_parser.py       (詞法/巢狀/獨佔行吞噬/靜態參數驗核)
  ├── builtins_macros.py    (8 顆內建巨集 + Schema/Locale/Path 解算)
  ├── compiler.py           (Stage 1 閉包 -> AST regions -> Stage 2 不動點 -> 9 門禁 -> CompiledBundle)
  ├── releaser.py           (dynamic readonly+gitignore -> manifest diff -> Tier 1/2/3 穿隧寫入 & Soft-Unmerge)
  ├── dev_validator.py      (agents-workflow.validate_module_contributes)
  └── module_entry.py       (CLI compile/release/target/list + 8 macro tasks + events)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/agents_workflow/macro_parser.py` | New | 巨集詞法、巢狀配對、獨佔行計算與參數驗證 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/builtins_macros.py` | New | 8 顆官方巨集批次求值器與 Schema/Locale 檢核 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/compiler.py` | New | 雙階段純記憶體編譯管線與 9 大靜態門禁 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/releaser.py` | New | 三層差量物化發布器、動態空間與軟剝離引擎 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/dev_validator.py` | New | `dev check` 外部驗證器實作 |
| `core_v2/yscb/source/agents-workflow/module_entry.py` | Modify | 掛載 CLI 群組、8 巨集 `@task`、驗證器與事件監聽 |
| `core_v2/yscb/source/agents-workflow/tests/test_compiler_and_releaser.py` | New | 編譯器、9 門禁、發布器、多宿主與 `dev check` 測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `CompileSession` 採單次編譯實例物件（零模組全域狀態），使 `aw compile`、`aw release` 與 `dev check` 源碼疊加層共享 100% 同一條編譯邏輯。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
def parse_macro_invocations(
    text: str,
    specs: Mapping[str, MacroSpec],
    *,
    stage: Literal["stage1", "stage2"],
    html_comment_spans: Sequence[tuple[int, int]] = (),
) -> tuple[tuple[ParsedMacroCall, ...], tuple[MacroDiagnostic, ...]]: ...

def compile_workspace_bundle(
    ctx: TaskContext,
    *,
    target_filter: Optional[str] = None,
    donor_overlay: Optional[DonorCompileOverlay] = None,
) -> CompiledWorkspaceBundle: ...

def materialize_workspace_bundle(
    ctx: TaskContext,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> ReleaseReport: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：編譯違規收集為結構化 `MacroDiagnostic`（`severity="ERROR"|"WARN"`），不靜默跳過；`release` 於編譯含 `ERROR` 時直接阻斷寫盤。
- **階段決策紀錄**：`[P03:DR-01]` 單次 `release` 以 manifest SHA-256 差集實作冪等，即使事件與顯式指令先後到達亦零多餘寫盤。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 皆已於介面簽名與實作中完整對齊
- [x] **邊界防護**：EC-01 ~ EC-06 皆有具體錯誤攔截與降級策略
- [x] **依賴純淨**：100% 符合 NFR-01 指標約束
- **靈魂拷問與防護解法**：`SKILL.md` 的 `has_skill` 相互依賴以單調不動點迴圈收斂（最多 4 輪），避免依賴順序敏感；雙層巢狀 `literal` 依同種深度計數精確剝除外層開關。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | 新增編譯器/發布器模組 Docstrings | Modify | 完整公開函式與模組 Docstring |

- **決策定稿**：**[P04:DR-01]** 鎖定 `sub_02` 規格，進入實作與自測。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `macro_parser.py` 與 `builtins_macros.py`（8 顆內建巨集 + Schema/Locale/Path 解算）
- [x] **TASK-02**：實作 `compiler.py`（雙階段管線、不動點存活與 9 門禁）與 `releaser.py`（三層發布器、動態空間、Soft-Unmerge）
- [x] **TASK-03**：實作 `dev_validator.py`、接線 `module_entry.py` CLI/事件，編寫完整測試並通過 `dev check --all --strict` 與沙盒測試

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Medium | 實測發現 Core 2.0 `SpaceRegistry.build_stateless_readonly_*` 於同行程 `YscbClient.local` 內重複開關 `state.db` 導致 POSIX `fcntl` 釋鎖、`disk I/O error` 與 `READONLY_VIOLATION`，且新建 WAL 表未於無閒置讀者前 checkpoint 致 `virtiofs` 觸發 `SIGBUS`。依零敷衍原則就地根治 `core/filesystem/space/registry.py`（同行程 WeakSet 記憶體快照 + 動態庫指紋刷新 + 單交易建表後 checkpoint）與 `core/filesystem/storage/database.py`（bootstrap 後單連線 checkpoint） | 已實作並通過 `dev check core --strict` 與全套 14 項 `agents-workflow` 測試 |
