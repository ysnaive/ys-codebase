# 專題調研與分析報告：Core 2.0 Wave-2 基座升級評估與子計畫拆分 (R01_core_v2_wave2_upgrade_assessment.md)

> 調研主題：Core 2.0 Wave-2 微內核升級可行性、規格落差與下游契約缺口全面評估
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 調研狀態：Concluded
> 模型：Unknown
> 模板版本：v1.2

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：遠端最新同步回 6 份規格文件，包含微內核增補規格 [core_v2_wave2_addendum.md](../../core_v2/core_v2_wave2_addendum.md)（涵蓋 `REV-01`、`REV-02`、`REV-03`）與 5 份 `agents-workflow 2.0` 三模組家族規格（`aw_*.md`），加上先前已落檔的 [ast.md](../../core_v2/sub_module_design/ast/ast.md)。在啟動 Core 2.0 升級前，必須先對照 `core_v2/source/core/` 現碼、Gate 0 (`test_core_architecture.py` / `verify_repo_meta.py`) 與現有測試集進行第一手事實核驗，杜絕照單全收遠端規格而觸發架構回歸或遺漏下游阻斷缺口。
- **調研目標與範疇**：
  1. 逐條查驗 `REV-01`（VFS `storage.local://`）、`REV-02`（`core.foundation.dag` + SDK 53→57 + 內核收斂）、`REV-03`（共用模組別名 Prefix-Trie CLI 路由）之實作可行性、隱藏陷阱、Gate 0 約束與既有測試衝擊。
  2. 橫向掃描 `aw_*.md`（5 份）與 `ast.md` 對 `Core 2.0` 之所有契約假設，辨識 `addendum.md` 尚未涵蓋的隱藏基座缺口或規格簽名矛盾。
  3. 提出高內聚、零循環依賴的 Umbrella 傘計畫與子計畫拆分藍圖，並列出需開發者拍板之關鍵決策點。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 `REV-01`（`storage.local://` 跨模組唯讀）實證評估

- **寫入與機密防線驗證 (`[VERIFIED_SAFE]`)**：
  - `ScopedVfs` 寫/刪/建/搬/匯入目標防線（`scoped.py:124, 220, 406-456, 1121, 1152, 1270-1271, 1664, 1686-1695`）、`ModuleDatabase`/`BlobVault`（`database.py:70-152`、`blob_vault.py:143-162`）、`ContributesAggregator` 擁有者邊界（`aggregator.py:988-994, 1065-1135`）、`SnapshotVault`（`snapshot.py:60-63`）與 `WorkspaceDaemon` 均無寫入提權風險。
- **發現之規格矛盾與跨層漏網**：
  1. **【P0 規格矛盾】別名寫入錯誤碼與規格不符**：`addendum.md` §2.3 (`L62`) 與 §5.2 (`L319`) 宣稱寫入 `standard://std.md` 會在別名掛載層優先拋 `READONLY_VIOLATION`；但現碼 `CoreUriSchemeContribution`（`workspace_builtins.py:459-466`）無唯讀欄位、掛載規則（`factory.py:380-409`、`services.py:637-664`）一律賦予 `WRITABLE`，且 `scoped.py:406-416` 先驗 `route.terminal_uri` 跨模組寫入（拋 `ACCESS_DENIED`），早於 `L455` 才驗 `WRITABLE`。若不調整，§5.2 驗收案例必敗。
  2. **【P0 跨層漏網】`system_module.py` 控制面仍阻斷 SDK 解析他模組 `storage.local`**：`_verify_uri_inspection_access`（`system_module.py:2639-2658`）仍明確攔截他模組 `storage.local`/`cache` 並呼叫 `is_reserved_control_plane_path(..., owner=caller_mod.value)`（預設 `allow_any_module_storage=False`），導致下游模組經 SDK 呼叫 `core.uri.resolve("standard://...")` 必拋 `ACCESS_DENIED`。註：`workspace_builtins.py:385-400` 早就內建 `allow_any_module_storage=True`（自動放行非 `core` 模組 `storage`/`storage.local`/`.cache`，同時鎖死 `config`/`config.local`/保留二級段），可乾淨對齊。
  3. **【中優先語意邊界】`core.space.*` 跨模組檔案可見度**：`system_module.py:2754-2765, 2842-2885` 的 `_is_space_file_visible_to_caller` 仍預設隱藏指向他模組 `storage.local` 的 Space 檔案。若後續 `knowledge-db` 需透過 Space 索引 `standard://` / `template://`，須確認是否同步放行非 `core` 模組 `storage.local` Space 唯讀可見。
  4. **既有測試衝突（7 處必同步更新）**：`core_v2/source/core/tests/test_vfs_storage_space.py` 之 `L1980, 1982, 1994-1995, 1997, 1999-2003, 2291-2294, 2310, 2330-2333` 明確斷言他模組 `storage.local` 不可讀/不可列舉；翻轉為允許唯讀時，須改以 `config.local` 維持跨模組讀隔離不退化斷言。

### 2.2 `REV-02`（`core.foundation.dag` + SDK 53→57 + 內核收斂）實證評估

- **Gate 0 與活規格 3 項硬阻斷點（必須一次同步）**：
  1. **`CompiledDag` 私有欄位雙重攔截**：`addendum.md` §3.2 之 5 個 `_rank_by_id` 等私有欄位漏寫 `init=False`，會觸發 `verify_repo_meta.py:1122-1124`（`leaks private __init__ params`）；加 `init=False` 後以 `object.__setattr__` 凍結寫入 `MappingProxyType` 則須透過模組級輔助函式 `_mint_compiled_dag` 並同步加入 `test_core_architecture.py:403, 425` `_ALLOWED_FROZEN_INIT_FNS` 白名單（避免觸發 `L1018` 跨協作者私有存取）。
  2. **模組 DAG 白名單與 SDK 53→57 符號鎖**：
     - `test_core_architecture.py:530-594, 814-816` 須新增 `core.foundation.dag` 條目，並於 `core.filesystem.space`（`L579`）補放行 `"core.foundation.dag"`。
     - `test_surface_sdk.py:624-727` 硬編碼 53 符號鎖；須連同 `sdk/__init__.py`、`sub_module_design/surface/sdk.md`、`foundation.md`（補 7 公開符號 + `TDagKey` TypeVar，不入 `__all__`）、`sdk_advanced.md`（敘述計數）原子同步。
  3. **靜態與 Py3.11 規範細節**：零 `Any`、禁殘留未用 `Final` import（`L948`）、禁 `assert`、註解禁出現 `R1~R5`/`REV-02` 等票號（`L309`）、f-string `{...}` 禁反斜線（`verify_repo_meta.py:1413`）；`DagSortKey` 遞迴 `TypeAlias` 在 `dag.py` 內可通過 `get_type_hints` (`[VERIFIED_SAFE]`)。
- **既有 4 處內核收斂差異比對**：
  - `aggregator.py:189-239`：`[VERIFIED_SAFE]`；鍵/排序/缺失忽略/環路降級完全一致，呼叫端保留 `dep_id != mid` 過濾自引用。
  - `solver.py:574-605`：`[VERIFIED_SAFE]`；DFS 轉 Kahn min-heap 屬預期收斂，保留 `dep_id != mod_id` 過濾與 `core` 置首。
  - `registry.py:708-854`：**須先解析 `_resolve_preset_targets` 與 `compose` 目標以維持 `ErrorCode.SPACE_NOT_FOUND`**（不可直接交給 `compile_dag` 轉 `ValueError`），捕獲 `DagCycleError` 轉 `SPACE_CYCLE`；且 `dag.py` 建圖階段**必須先對 `(dep -> node)` 平行邊去重再計算 `in_degree`**，防範 `pos_compose`/`neg_compose` 或重複 `after`/`before` 造成誤判環路。
  - `mount.py:900-944`（實名為 `_resolve_alias_chain`）：單鏈走訪同步折疊 `&` 能力遮罩與 `override_providers` 截斷，維持現狀 `[VERIFIED_SAFE]`，免動 `core.filesystem.vfs` DAG 白名單。

### 2.3 `REV-03`（共用模組別名 Prefix-Trie 路由）實證評估

- **低耦合不變量驗證 (`[VERIFIED_SAFE]`)**：`WorkspaceTasksIndexCache` 自動重建（`index.py:1296-1371`）、`entrypoint.py` 預派發錯誤自動走 `--json` 單物件與退出碼 2（`L919-1197`）、`ApprovalTokenStore` / `FlightLogRouter` 100% 綁定正式 `TaskId`、以及既有防劫持與 `cli=()` E2E 測試（`_cli_e2e_suite.py:360-488, 3161-3232, 4330-4360, 8597-8607`）皆零衝突。
- **發現之結構缺口與 5 項邊界陷阱**：
  1. **【高】R3 vs R4 狀態於 `CliCommandNode` 上同構無法區分**：僅加 `shared_modules`/`ambiguous_owners` 並清 `default_task=None` 時，「多模組無參數 `cli=()` 碰撞（R4 須允許下鑽至明確子命令）」與「帶位置參數 `args` 葉任務 vs 子命令群組碰撞（R3/R4 須於該節點立即截斷）」無法區分。**解法**：新增內部欄位 `_blocks_subcommand_descent: bool = field(default=False, init=False, repr=False, compare=False)`（不擴張公開簽名，合規於 `verify_repo_meta.py:1123`），並於 `extract_contextual_global_flags`（`parser.py:937`）遇阻塞節點立即停止 `in_cmd_prefix`，防止下游同名選項吞掉 `--json`/`-h`。
  2. **【高】空 tail 提前回傳 HELP 漏洞**（`parser.py:1042-1045`）：無 `--help` 呼叫碰撞根/群組時，現行 `cur.default_task is None and not tail_tokens` 會誤回 `HELP` 而非拋歧義錯；須將 `ambiguous_owners` 攔截置於該分支之前。純葉碰撞附 `--help`（`not cur.children`）統一拋 `CODEC_VALIDATION_FAILED`，具子命令碰撞群組 `--help` 則回傳 `HELP` 並由 `HelpRenderer` 標註歧義警語。
  3. **【中】合併順序依賴與兩階段子命令別名掛載**：須對稱處理「先帶 `args` 葉後群組」與反向順序，且單模組內合法 DN-13 不可誤轉碰撞；子命令別名須採「兩階段掛載（先掛全數正式路徑，再掛子別名並追蹤來源模組）」，防止後掛正式子命令覆蓋先建碰撞哨兵或 3+ 模組漏列。
  4. **【中】單模組重複 `module_aliases` 自撞**：`index.py:756` 未去重，收集 `holders` 須以 `dict.fromkeys(mod_idx.module_aliases)` 去重並排除 `reserved_root_tokens` 與零 `CLI_AND_SDK` 模組。
  5. **【低】輸出與渲染細節**：根碰撞 `subpath == ()` 避免尾隨空格、3+ 模組動態組裝 `remediation`、多模組共用群組優先採非預設 `group_summaries` 避開 `_cli_e2e_suite.py:381` 禁用之 `"Command group '"` 佔位文案；頂層 `HelpRenderer`（`help_renderer.py:116-118`）過濾虛擬聚合節點。

### 2.4 跨下游規格（`aw_*.md` 5 份 + `ast.md`）額外缺口掃描

除 `addendum.md` 已列之 `REV-01`~`03` 外，獨立掃描下游 6 份規格發現 **5 項未涵蓋之 Core 基座缺口**與 **3 項下游規格自身簽名落差**：

| 嚴重度 | 編號 | 缺口／衝突項目 | 證據座標（下游需求 vs. Core 現碼） | 建議處置方向 |
| :---: | :---: | :--- | :--- | :--- |
| **P0** | **G-01** | 跨模組「非機密 2x2 生效組態」無唯讀通道 | `aw_packaging_mechanism.md:49-50,125` vs `system_module.py:2587-2602`（`_verify_config_read_access` 硬拒跨模組） | 於 `sub_02` 開放同工作區非 `core` 模組唯讀存取他模組**已脫敏（`secret_field` 全遮蔽）**之 2x2 組態值（禁止讀 `config.local` 原檔、禁跨工作區、禁寫入） |
| **P0** | **G-02** | `REV-01` 漏同步控制面檢查 + 別名寫入錯誤碼矛盾 | `system_module.py:2639-2658`、`workspace_builtins.py:459-466`、`scoped.py:406-455` vs `addendum.md:62,319` | `sub_02` 必同步放行 `_verify_uri_inspection_access`；並由開發者拍板別名協議是否新增 `readonly: bool` 或將規格校準為 `ACCESS_DENIED` |
| **P1** | **G-03** | `uri_schemes.config_binding` 不支援 `SemanticUri` 值 | `aw_packaging_mechanism.md:181-199` vs `surface_helpers.py:587-631`（僅當 OS 路徑解析並靜默丟棄） | 於 `sub_02` 擴充 `extract_validated_uri_schemes`，偵測 `"://"` 時走 `SemanticUri.parse` + 既有 `ctb_check_contributed_target_uri` 安全校驗 |
| **P1** | **G-04** | `ReadonlyPolicy` POSIX 寫死 `0o444`/`0o644` 剝除 `scripts/*` 可執行位元 | `aw_packaging_mechanism.md:71` vs `readonly.py:185` | 於 `sub_02` 順修：POSIX 鎖定保留既有 `+x` 位元（`st.st_mode & ~0o222`，使 `0o755 -> 0o555`、`0o644 -> 0o444`），解鎖補回 `0o200` |
| **P1** | **G-05** | `yscb.host://` 對非 `core` 阻斷解析 | `aw_packaging_mechanism.md:36`（`@{path}("yscb.host://yscb.py")`）vs `scoped.py:75-83` & `system_module.py:2620-2650` | **待拍板**：選項 A 維持 `yscb.host://` 內核專屬，改由 `aw` 內建專屬巨集讀取啟動器路徑；選項 B 僅開放 `yscb.host://` 唯讀路徑查詢 |
| **P2** | **G-06** | 下游規格簽名落差（3 處）與 `verify_repo_meta.py` 孤兒檢查 | `ast.md:187-191`（`ExtensionPointSpec` 參數名誤植）、`aw_packaging_mechanism.md:83`（`@on_init` / `ModuleEnv` 無 `ctx.call`）、`aw_plan_mechanism.md:522`（無官方 `core.tasks.list`）；`verify_repo_meta.py:1291-1297`（5 份 `aw_*.md` 尚缺 `_DRAFT_SPECS` 登記且需檢 `"Draft"` 標記） | 於 `sub_04` 同步登記 `_DRAFT_SPECS` 並修訂下游草稿規格簽名落差（`core.tasks.list` 視需求決定是否補極簡唯讀查詢） |

---

## 3. 結論與待開發者裁決清單 (Conclusion & Decision Points)

- **核心結論**：`core_v2_wave2_addendum.md` 三項微內核增補方向正確且與 `Core 2.0` 六大功能域架構高度契合，但**不建議直接按原文盲目實作**——必須同時吸收上述 Gate 0 白名單、`CompiledDag` 凍結初始化、平行邊去重、`_blocks_subcommand_descent` 狀態區分，以及影響 `agents-workflow 2.0` 落地的 **P0/P1 下游缺口（G-01～G-04）**。
- **建議傘計畫拆分（見 [umbrella_overview.md](./umbrella_overview.md)）**：
  1. `sub_01_dag_primitive_and_sdk_expansion`（Full Track）：`REV-02` 獨立落地（Domain 1 最底層，零上層依賴）。
  2. `sub_02_vfs_storage_local_and_downstream_boundaries`（Full Track）：`REV-01` + `G-01`～`G-04`（及經裁決之 `G-05`）。
  3. `sub_03_shared_alias_cli_routing`（Full Track）：`REV-03` + 6 項邊界補強。
  4. `sub_04_governance_meta_and_downstream_spec_sync`（Fast Track）：`G-06` 治理同步與全套核心回歸。
- **進入實作前需拍板之 4 項設計裁決（已於 2026-12-20 拍板定案，走出口 ① 啟動傘計畫）**：
  1. **D1（P0 `G-01` + P1 `G-03`/`G-04` 納編）**：**已採納**，全數納入 `sub_02`。
  2. **D2（P0 `G-02` 別名唯讀契約）**：**已拍板 `2A`**，維持 `CoreUriSchemeContribution` 不擴欄位，於 `sub_02`/`sub_04` 校準 `addendum.md` §2.3/§5.2 為他模組寫入 `standard://` 拋 `ErrorCode.ACCESS_DENIED`。
  3. **D3（`REV-01` 延伸：`core.space.*` 跨模組可見度）**：**已拍板放寬**，同工作區 `_is_space_file_visible_to_caller` 採 `allow_any_module_storage=True`（跨工作區維持原收緊邊界）。
  4. **D4（P1 `G-05` `yscb.host://` 與 P2 `core.tasks.list`）**：**已拍板方案 I + `SDK_ONLY`**——黑名單僅留 `config.local` + `yscb.config.local.json` + 4 個純內核實作目錄（`yscb`/`yscb.venv`/`snapshot`/`module.mirror`），放寬同工作區 `storage.local`/`cache`/`yscb.host`/`module` 及所有未來模組協議唯讀與解析；新增 `core.tasks.list` 設為 `Exposure.SDK_ONLY`。
