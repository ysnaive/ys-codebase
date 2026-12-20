# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：共用模組別名 Prefix-Trie 虛擬聚合路由與惰性碰撞攔截 (`REV-03`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `CliCommandNode` 欄位擴充與下鑽守衛 | `CliCommandNode` 新增公開欄位 `shared_modules: tuple[ModuleId, ...] = ()`、`ambiguous_owners: tuple[ModuleId, ...] = ()`（零私有欄位）；於 `parser.py` 內部以 `_SharedCliCommandNode(CliCommandNode)` 承載 `blocks_subcommand_descent: bool = False`，100% 向後相容既有建構與 Gate 0 / `verify_repo_meta.py` 1:1 AST 檢查 | P0 | [P00:DR-01] |
| **FR-02** | 防劫持優先權與單／多模組別名分流 (`R1`/`R2`) | `reserved_root_tokens` 與已安裝模組正式 `ModuleId` 永遠獨佔；對每個非保留且不撞正式模組名之頂層別名，以 `dict.fromkeys` 去重並依 `module_id` 去重後僅收集含 `CLI_AND_SDK` 任務之模組：單一模組沿用 `root.alias_to_child`，2+ 模組於 `root.children[al]` 建立虛擬聚合節點，並於 `_prune_inactive_node_aliases` 僅於根層（`not node.canonical_path`）保留成員模組 `(alias)` | P0 | [P00:DR-02] |
| **FR-03** | 對稱 Prefix-Trie 合併與兩階段子命令別名掛載 (`R3`/`R4`) | 階段一掛載全數正式 `command_path` 與根 `cli=()`：支援跨模組共用群組遞迴合併、無參數 `default_task` 與純群組共存、對稱處理「帶參數葉 vs 群組」碰撞（設 `blocks_subcommand_descent=True`）及同名葉／多 `cli=()` 碰撞（`default_task=None`、保留單模組 DN-13）；階段二掛載子命令 `aliases`，正式子命令名優先於他模組子別名，跨模組同名子別名於 `children[k]` 建立碰撞哨兵並彙整全部衝突模組 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-04** | 惰性碰撞截斷與上下文旗標保護 (`R4`/`R5`) | `extract_contextual_global_flags` 遇 `blocks_subcommand_descent` 節點即停止 `in_cmd_prefix`；`resolve_cli_invocation_with_tree` 遇 `blocks_subcommand_descent` 即截斷下鑽，且在空 tail 提前回傳 `HELP` 前攔截 `ambiguous_owners`：未帶 `--help` 一律拋 `ErrorCode.CODEC_VALIDATION_FAILED`（動態列出全部衝突模組全名呼叫範例且根碰撞無尾隨空格）；帶 `--help` 時純葉碰撞或阻塞截斷帶 tail 拋歧義錯，具子命令碰撞群組直接查說明回傳 `HELP` | P0 | [P00:DR-01], [P00:DR-03] |
| **FR-05** | `HelpRenderer` 雙模聚合頁與過濾渲染 (`R2`/`R5`) | 頂層 `yscb --help` 過濾 `owner_module is None and bool(shared_modules)` 虛擬節點；虛擬別名根於 `HUMAN_TTY` 渲染 `YS-Codebase Shared Alias: <alias>`，共用節點渲染 `Modules  : ...`，碰撞群組渲染 `[AMBIGUOUS]` 警語；子命令列於共用父節點下對單一歸屬子節點附加 `(owner_module)`、對碰撞子節點固定輸出 `[AMBIGUOUS] Provided by multiple modules (...); use full module name`，共用中間群組優先採非預設 `group_summaries` | P0 | [P00:DR-04] |
| **FR-06** | 活規格 1:1 原子同步 | 同步更新 `core_v2/sub_module_design/surface/cli.md` §4 共用別名路由規範與 §5 `CliCommandNode` 簽名，維持 18 份 Core 活規格 1:1 AST 零漂移 | P0 | [P00:DR-01]~[P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 單一模組宣告重複 `module_aliases=("aw", "aw")` 或零 `CLI_AND_SDK` 任務 | 以 `dict.fromkeys` 去重並濾除零 CLI 任務模組，絕不自撞成虛擬節點 |
| **EC-02** | 正式模組 `beta` 與他模組 `module_aliases=("beta",)` 並存，或與 `core` 保留字重名 | 正式模組 `beta` 與 `core` 保留字 100% 獨佔，絕不觸發虛擬合併或歧義，且失效別名自來源模組剔除 |
| **EC-03** | 「帶參數葉先、群組後」與「群組先、帶參數葉後」掛載順序，或第三模組再加入 | 兩順序結果完全對稱：設 `default_task=None`、`_blocks_subcommand_descent=True`，並將 2+ 模組全數納入 `ambiguous_owners` 與 `shared_modules` |
| **EC-04** | 單一模組合法 DN-13（同模組於 `plan` 同設帶參葉與 `plan init`）與他模組無交集 | `plan` 仍歸單一模組擁有（`shared_modules==()`、`ambiguous_owners==()`），無誤報碰撞 |
| **EC-05** | 兩模組皆定義無參 `cli=()` 根任務，呼叫 `yscb aw`、`yscb aw bad`、`yscb aw --help`、`yscb aw unique-sub` | 前兩者拋 `CODEC_VALIDATION_FAILED`（無尾隨空格）；`yscb aw --help` 渲染含 `[AMBIGUOUS]` 警語與子命令清單之說明頁；`yscb aw unique-sub` 直通目標模組正式 `TaskId` |
| **EC-06** | 跨模組子命令別名碰撞（2 或 3 模組） vs. 他模組子別名撞正式子命令名 | 正式子命令優先於他模組子別名；跨模組同名子別名於 `children[k]` 建哨兵且不殘留於 `alias_to_child` 或子命令顯示別名 |
| **EC-07** | 共用別名下觸發 `yscb aw <cmd> --json` 碰撞報錯或 `GATED` 審批 | 碰撞錯誤經 `entrypoint.py` 自動輸出嚴格單一 JSON 與退出碼 2；正常直通任務之 `TaskId`、審批 `args_hash` 與 `FlightLog` 100% 綁定正式 `ModuleId` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 零匯入與效能 | `build_cli_command_tree`、`resolve_cli_invocation_with_tree` 與 `HelpRenderer` 100% 純記憶體零 I/O、零業務模組匯入；`tasks.index.json` 維持 `schema_version = 2` |
| **NFR-02** | Gate 0 與型別安全 | 零 `typing.Any`、零 `assert`/`print`、零私有 `__init__` 參數洩漏、零票號註解、Py3.11+ 相容、核心 18 份活規格 1:1 AST 通過、SDK 57/38 零變動 |
| **NFR-03** | 向後相容 | 所有既有 CLI 單元測試、防劫持、`DN-13`、雙階段 `extract_global_flags` 與 `test_surface_cli` E2E 100% 無回歸 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** Gate 0 (`_assert_no_cross_collaborator_private_calls`) 禁止模組層級函式直接存取任何 `_` 私有屬性，且 `verify_repo_meta.py` 禁止 `__init__` 洩漏私有參數；故採用私有子類 `_SharedCliCommandNode(CliCommandNode)` 承載公開屬性 `blocks_subcommand_descent: bool = False`。
- **`[!NOTE]`** `_prune_inactive_node_aliases` 保留共享別名之分支必須限定 `not node.canonical_path`（僅根層生效），避免子命令別名碰撞哨兵讓來源子命令誤留衝突別名。
- **`[!NOTE]`** `_cli_e2e_suite.py` 既有斷言禁止多模組共用群組呈現預設佔位文案 `"Command group '"`，合併共用群組時須優先保留任一模組提供的非預設 `group_summaries`。
- **`[!NOTE]`** `extract_contextual_global_flags` 須於 `blocks_subcommand_descent` 節點停止命令前綴下鑽，否則後續子命令同名選項可能吞掉 `--json` 或 `-h`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
ModuleTasksIndex[] (schema_version=2)
  -> build_cli_command_tree()
     [1] core reserved tokens & canonical ModuleId nodes (anti-hijack)
     [2] collect deduped top-level module_aliases (CLI_AND_SDK holders only)
         |- len(holders) == 1 -> root.alias_to_child[al] = mod_name
         `- len(holders) >= 2 -> root.children[al] virtual Prefix-Trie node
            |- Phase A: mount canonical command_paths & root cli=() symmetrically
            |           (track leaf_owners / arg_bearing / group_owners per node)
            `- Phase B: mount subcommand aliases (canonical wins; multi-mod -> sentinel)
     [3] _prune_inactive_node_aliases() (keep active shared aliases on member modules)
  -> extract_contextual_global_flags() (stop in_cmd_prefix on _blocks_subcommand_descent)
  -> resolve_cli_invocation_with_tree()
     [1] descend until flag / missing child / _blocks_subcommand_descent
     [2] intercept ambiguous_owners before empty-tail HELP fallback
         |- no --help -> raise CODEC_VALIDATION_FAILED (full-name remediation)
         `- --help -> pure leaf or blocked-with-tail -> raise; group -> HELP
  -> HelpRenderer.render_node()
     |- is_root: hide virtual shared-alias roots; keep (alias) on member modules
     `- shared node: banner / Modules / [AMBIGUOUS] warning / (owner_module) tags
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/surface/cli/parser.py` | Modify | 擴充 `CliCommandNode` 欄位；實作共用別名虛擬 Prefix-Trie 合併（兩階段別名掛載與對稱碰撞標記）、`_prune_inactive_node_aliases` 共享別名保留、`extract_contextual_global_flags` 阻塞停止與 `resolve_cli_invocation_with_tree` 惰性歧義攔截 |
| `core_v2/source/core/core/surface/cli/help_renderer.py` | Modify | 頂層 `MODULE COMMANDS:` 過濾虛擬聚合節點；共用別名根橫幅、`Modules` 列、群組 `[AMBIGUOUS]` 警語與子命令 `(owner_module)` / `[AMBIGUOUS]` 雙模渲染 |
| `core_v2/sub_module_design/surface/cli.md` | Modify | 同步 §4 共用模組別名路由與渲染規格，以及 §5 `CliCommandNode` 1:1 AST 簽名 |
| `core_v2/source/core/tests/_cli_e2e_suite.py` | Modify | 新增共用別名多模組直通、跨模組群組、對稱 R3/R4 碰撞、兩階段子別名碰撞、防劫持、`--json` 錯誤與雙模 `HelpRenderer` 專項測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 建構期以局部 `_VirtualNodeBuildState`（記錄單節點 `leaf_owners`、`arg_bearing_leaf_owners`、`group_owners` 與 `default_summary_placeholder`）驅動對稱合併，確保 2 模組與 3+ 模組在任意掛載順序下結果 100% 確定且零執行期額外欄位洩漏。
- **[P02:DR-02]** 兩階段子命令別名掛載以 `(id(parent_node), alias_tok)` 收集所有候選 `(ModuleId, canonical_seg)`，於階段一全數正式子命令落盤後統一比對：正式子命令名絕對優先；跨模組同名子別名統一轉為 `children[alias_tok]` 碰撞哨兵並設 `_blocks_subcommand_descent=True`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(slots=True)
class CliCommandNode:
    canonical_path: tuple[str, ...]
    summary: str = ""
    aliases: tuple[str, ...] = ()
    owner_module: Optional[ModuleId] = None
    default_task: Optional[IndexedTaskEntry] = None
    children: dict[str, CliCommandNode] = field(default_factory=dict)
    alias_to_child: dict[str, str] = field(default_factory=dict)
    shared_modules: tuple[ModuleId, ...] = ()
    ambiguous_owners: tuple[ModuleId, ...] = ()
```

> 內部實作註記：`parser.py` 內以不公開子類 `_SharedCliCommandNode(CliCommandNode)`（`blocks_subcommand_descent: bool = False`）與模組輔助函式 `_node_blocks_subcommand_descent(node: CliCommandNode) -> bool` 承載下鑽阻塞狀態，零洩漏至公開門面。

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - 命中跨模組碰撞節點（未帶 `--help`，或帶 `--help` 之純葉碰撞／阻塞截斷帶尾端 Token）一律拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, message, remediation)`；`message` 列出命中命令路徑、共用別名與全部衝突模組全名，`remediation` 動態列出各衝突模組之正式全名呼叫範例（當子路徑為空時無多餘尾隨空格）。
- **階段決策紀錄**：`[P03:DR-01]` 維持 `build_cli_command_tree`、`extract_global_flags`、`resolve_cli_invocation`、`HelpRenderer.render_node` 等既有公開函式簽名 100% 不變，僅於 `CliCommandNode` 尾端追加具空元組預設值之公開欄位。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 皆已於介面簽名與實作規劃中完整對齊
- [x] **邊界防護**：EC-01 ~ EC-07 皆有具體錯誤攔截、順序對稱與降級策略
- [x] **依賴純淨**：100% 符合 NFR-01 ~ NFR-03 約束，零新模組依賴、零 SDK 門面變動
- **靈魂拷問與防護解法**：若三個模組中 A/B 皆為無參 `cli=()`、C 僅提供子命令 `check`，`aw` 根節點之 `ambiguous_owners` 應僅含 `(A, B)` 而非 `(A, B, C)`，且 `yscb aw check` 須直通 C；採獨立追蹤 `leaf_owners` 與 `group_owners` 後可精準分離，僅在 `arg_bearing_leaf_owners` 非空時才將他模組 `group_owners` 一併納入 `ambiguous_owners` 與阻塞下鑽。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格手冊** | `core_v2/sub_module_design/surface/cli.md` | Modify | 同步 §4 共用模組別名路由與 `HelpRenderer` 呈現規範，以及 §5 `CliCommandNode` 1:1 簽名 |
| **微觀註解** | `parser.py` / `help_renderer.py` Docstrings | Modify | 同步更新模組與函式 Docstring，嚴守無票號原則 |
| **1.x 系統文檔** | `docs/**`、`CHANGELOG.md` | N/A | 依傘計畫邊界 1.x 主線零觸碰；根 `CHANGELOG.md` 於 `sub_04` 結案統一更新 |

- **決策定稿**：**[P04:DR-01]** 鎖定 2 生產檔 + 1 活規格檔 + 1 E2E 測試檔之最小正交切分，進入 Pre-Code Analyze Gate。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：於 `parser.py` 實作 `CliCommandNode` 擴充、共用別名 Prefix-Trie 對稱合併、兩階段子命令別名掛載、上下文旗標阻塞停止與惰性碰撞攔截
- [x] **TASK-02**：於 `help_renderer.py` 實作頂層虛擬節點過濾、共用別名／群組標題、`Modules` 列、`[AMBIGUOUS]` 警語與 `(owner_module)` 來源標記渲染
- [x] **TASK-03**：同步更新 `core_v2/sub_module_design/surface/cli.md` 活規格並通過 18 份 Core 活規格 1:1 AST 校驗
- [x] **TASK-04**：於 `core_v2/source/core/tests/_cli_e2e_suite.py` 補齊 `REV-03` 全情境測試並執行靶向與回歸驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | Pre-Code Analyze Gate 檢出模組函式不可直接存取 `_` 私有屬性，改採私有子類 `_SharedCliCommandNode(CliCommandNode)` 承載 `blocks_subcommand_descent`；Pre-UX 盲審補齊重複 `ModuleTasksIndex` 葉保留與拆出 `_finalize_virtual_shared_nodes` / `_mount_virtual_subcommand_aliases` 輔助函式 | 已同步更新 P00/P01-05 規格、實作與測試，Gate 0 與 Pre-UX 盲審 `PASSED` |
