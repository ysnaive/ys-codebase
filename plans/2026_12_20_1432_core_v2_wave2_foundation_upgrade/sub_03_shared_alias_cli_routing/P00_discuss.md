# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：共用模組別名 Prefix-Trie 虛擬聚合路由與惰性碰撞攔截 (`REV-03`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依傘計畫 [umbrella_overview.md](../umbrella_overview.md) 與前置調研 [R01_core_v2_wave2_upgrade_assessment.md](../R01_core_v2_wave2_upgrade_assessment.md) §2.3 啟動 `sub_03_shared_alias_cli_routing` 評估，將 [core_v2_wave2_addendum.md](../../../core_v2/core_v2_wave2_addendum.md) §4（`REV-03`）落地至 `core.surface.cli`，使多模組家族（如 `agents-workflow` 三模組共享別名 `aw`）可透過統一別名無縫路由並於碰撞節點惰性攔截。
- **核心目標**：
  1. 擴充 `CliCommandNode` 公開選配欄位 `shared_modules`、`ambiguous_owners`（預設 `()`），並於 `parser.py` 定義私有子類 `_SharedCliCommandNode(CliCommandNode)` 承載 `blocks_subcommand_descent: bool = False`，以精確區分「帶參數葉 vs 群組碰撞（阻斷下鑽）」與「多無參數 `cli=()` 碰撞（允許下鑽至明確子命令）」，同時 100% 符合 Gate 0 禁跨協作者私有屬性存取規則。
  2. 於 `build_cli_command_tree` 實作 `R1`~`R4` 規則：保留 `core` 保留字與正式 `ModuleId` 絕對防劫持優先權、單一別名維持輕量 `alias_to_child`、多模組共用別名建構對稱且順序無關之 Prefix-Trie 虛擬聚合子樹，並採兩階段子命令別名掛載與單模組 `module_aliases` 去重。
  3. 於 `extract_contextual_global_flags` 與 `resolve_cli_invocation_with_tree` 實作 `R4`/`R5` 惰性碰撞攔截：在空 tail 提前回傳 `HELP` 之前攔截 `ambiguous_owners`，於阻塞節點即時停止命令前綴下鑽，並輸出含完整模組全名呼叫範例的 `ErrorCode.CODEC_VALIDATION_FAILED`。
  4. 更新 `HelpRenderer`：頂層 `yscb --help` 過濾虛擬聚合節點且保留成員模組 `(alias)` 標記；共用別名與共用群組說明頁於 `HUMAN_TTY` 與 `AGENT`/`NON_TTY` 雙模下渲染來源模組清單、子命令歸屬 `(module_id)` 與 `[AMBIGUOUS]` 警語。
  5. 原子同步活規格 [cli.md](../../../core_v2/sub_module_design/surface/cli.md) 與 CLI 測試集，維持零匯入冷啟動與既有 E2E 全綠。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 直接復用既有 `CliCommandNode`、`build_cli_command_tree`、`_prune_inactive_node_aliases`、`extract_contextual_global_flags`、`resolve_cli_invocation_with_tree`、`HelpRenderer` 與 `entrypoint.py` 預派發錯誤／`--json` 封套管線；**零新增公開類別或獨立路由器**。
  - `tasks.index.json` 維持 `TASKS_INDEX_SCHEMA_VERSION = 2` 零變動，`WorkspaceTasksIndexCache` 自動重建機制直接復用。
- **邊界排除 (Explicitly Excluded)**：
  - 不變更 `tasks.index.json` Schema 版本與欄位、不變更 `core.surface.sdk`（57 符號）與 `sdk.advanced`（38 符號）門面、不引入新 CLI 旗標。
  - 不變更 `TaskId`、SDK RPC、`ApprovalTokenStore`、`FlightLogRouter`、`ConfigStore`、`ScopedVfs` 之正式 `ModuleId` 綁定契約。
  - `verify_repo_meta.py` `_DRAFT_SPECS` 登記與遠端規格漂移校準保留於 `sub_04`；1.x 主線（`ys_codebase/source/**`、`docs/**`、`yscb.py`、`AGENTS.md`、`.agents/**`）零觸碰。
- **架構影響範圍**：
  - 生產源碼：`core_v2/source/core/core/surface/cli/parser.py`、`core_v2/source/core/core/surface/cli/help_renderer.py`（`entrypoint.py`、`index.py`、`__init__.py` 預估零改動，實作前於 Pre-Code 核驗）。
  - 活規格：`core_v2/sub_module_design/surface/cli.md`（§4 與 §5 `CliCommandNode` 1:1 AST 對齊）。
  - 測試：`core_v2/source/core/tests/_cli_e2e_suite.py`（補全 `REV-03` 專項與雙模 `HelpRenderer` 驗證，既有防劫持／`cli=()` 測試零退化）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 碰撞下鑽狀態解耦（R3 vs R4）**：維持 `CliCommandNode` 與規格 1:1 零私有欄位（僅追加 `shared_modules`、`ambiguous_owners`），改於 `parser.py` 內部定義 `@dataclass(slots=True) class _SharedCliCommandNode(CliCommandNode)` 承載 `blocks_subcommand_descent: bool = False`（比照同檔 `_ContextualRemainingTuple` 模式，同時通過 Gate 0 禁私有屬性存取與 `verify_repo_meta.py` 雙重守門）；當節點存在跨模組帶參數葉與群組碰撞或跨模組子別名碰撞哨兵時設為 `True`，於 `extract_contextual_global_flags` 與 `resolve_cli_invocation_with_tree` 立即停止下鑽並攔截；若僅為多個無位置參數 `cli=()` 競爭則維持 `False`，允許明確子命令直通下鑽。
- **[P00:DR-02] 兩階段子命令別名掛載與對稱合併**：虛擬子樹建構採「階段一掛載全數正式 `command_path` 與根預設任務、階段二彙整跨模組子命令 `aliases`」並對每模組 `module_aliases` 以 `dict.fromkeys` 去重（排除保留字與零 `CLI_AND_SDK` 模組）。確保「先帶參葉後群組」與反向順序完全對稱、單模組內合法 DN-13 不誤轉碰撞、正式子命令名絕對優先於他模組子別名，且 3 個以上模組碰撞時全數納入 `ambiguous_owners` 與動態 `remediation`。
- **[P00:DR-03] 碰撞節點 `--help` 與空 tail 攔截順序**：`resolve_cli_invocation_with_tree` 先攔截碰撞狀態再進入空 tail 回傳 `HELP` 分支。未帶 `--help` 呼叫碰撞節點（含空 tail 或未知位置參數）一律拋 `ErrorCode.CODEC_VALIDATION_FAILED`；帶 `--help` 時，純葉碰撞（`not cur.children`）或因 `_blocks_subcommand_descent` 截斷且攜帶尾端 Token（如 `yscb aw plan list --help`）亦拋 `CODEC_VALIDATION_FAILED`，具子命令之碰撞群組直接查說明（如 `yscb aw --help`、`yscb aw plan --help`）則回傳 `HELP` 並由 `HelpRenderer` 顯示 `[AMBIGUOUS]` 警語與子命令列表。
- **[P00:DR-04] `HelpRenderer` 雙模渲染與無佔位摘要**：頂層 `yscb --help` 過濾 `owner_module is None and bool(shared_modules)` 之虛擬聚合節點，並於 `_prune_inactive_node_aliases` 保留成員模組 `(alias)` 顯示；虛擬聚合根節點於 `HUMAN_TTY` 渲染 `YS-Codebase Shared Alias: <alias>` 橫幅，凡 `node.shared_modules` 非空均輸出 `Modules  : ...` 並為單一歸屬子命令標註 `(owner_module)`、為碰撞子節點輸出 `[AMBIGUOUS]` 摘要；多模組共用中間群組優先採非預設 `group_summaries`，避免殘留預設佔位文案。

---

## 3. 開放議題與確認紀錄

- 本子計畫已完整涵蓋 `R01` §2.3 辨識之 6 項邊界陷阱且無額外跨模組契約歧義；請開發者確認上述 `[P00:DR-01]`～`[P00:DR-04]` 與 Full Track 分流，確認後即可推進 Phase 01（或以 `/auto` 連續執行 Phase 01~05）。
