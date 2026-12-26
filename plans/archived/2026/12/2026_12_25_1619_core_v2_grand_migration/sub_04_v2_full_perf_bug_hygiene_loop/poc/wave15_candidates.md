# Wave 15 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`9213bf55`（`poc/wave14_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `4f0bca09`、BUG `02172061`、潔淨度 `55e7502e` **`AUDIT_CONVERGED: 0 FINDINGS`**）
- **候選總數**：3 項（效能 2 項、BUG 1 項 P1、潔淨度 **0 項已全倉收斂**）

---

## A. 效能候選 (2 項)

### `W15-P1` — `core/metadata/contributes/{aggregator.py, validator.py}`: Contributes 合併期剪枝非聯集重複校驗、無 `unique` 子樹遍歷與 `collections.abc.Mapping`
- **座標**：`core/metadata/contributes/aggregator.py:15,483-497,596-637`、`core/metadata/contributes/validator.py:18`
- **提案**：
  1. `_ctb_select_branch_for_value` 補 `if len(cands) <= 1: return cands[0] if cands else ctb_deref_schema(schema, defs)`（對齊 `:508`），免對 95%+ 非聯集節點重跑 `ctb_schema_branch_matches_strict`。
  2. `_CtbMergeCtx` 新增單次呼叫生命週期 `unique_schema_memo`（零全域狀態，對暫態 dict 保留強參照防 `id()` ABA），`_ctb_seed_unique_owners_recursive` 先檢 Schema 子樹（含 `$ref`/`properties`/`additionalProperties`/`items`/`prefixItems`/`anyOf`/`oneOf`/`allOf`）是否含 `"x-yscb-merge": "unique"`，無則直接剪枝。
  3. 兩檔改自 `collections.abc` 匯入 `Mapping` 取代 `typing.Mapping`，消除 21,796× `_SpecialGenericAlias.__instancecheck__`。
- **預估**：`03_dev_check_all_cold`（1168.5ms, IQR 29.0ms）淨降 **`~80–95ms`（`-6.8% ~ -8.1%`，>2.7× IQR）**。

### `W15-P2` — `core/filesystem/space/registry.py` + `core/foundation/{codec.py, primitives.py}`: 單次呼叫父目錄 `HostPath` 規範化去重（消除雙端 6,400× `lstat`）
- **座標**：`core/filesystem/space/registry.py:2235-2244`、`core/foundation/codec.py:1625-1635,2265-2270`、`core/foundation/primitives.py:1020-1044`
- **提案**：
  1. `_evaluate_space_file_set` 以呼叫局部 `dict[str, HostPath]` 依 `os.path.split(r.abs_path)` 快取父目錄 `HostPath`，改走公開 `parent_hp.join(tail)`（不增新跨包匯出）。
  2. `DataclassCodec.decode` 單次呼叫傳入局部 `parent_realpath_memo: dict[str, str]` 供同包 `core.foundation.primitives` 驗證葉段 `os.path.islink` 並複用父目錄 `safe_realpath`（結束即回收；Windows 或尾斜線／`.venv` 啟動器回退原 `_resolve_canonical_host_path`）。
- **預估**：`06_ast_grep_multi_warm`（382.7ms, IQR 9.2ms）淨降 **`~20–26ms`（`-5.2% ~ -6.8%`，>2× IQR）**。

---

## B. BUG 候選 (1 項，P1)

### `W15-BUG-01` [P1] — `ast/ast_engine/{sync_engine.py:638-677, store.py:1612-1650}`: 純非程式碼增量快路徑漏重連符號名引用，破壞與 `--rebuild` 數學等價性
- **缺陷**：`_build_workspace_index` 將非程式碼檔（Markdown 標題等）符號併入全域 `syms_by_name`/`syms_by_fqn` 供 Pass 4 Tier 4 消歧；但 `find_non_code_affected_referrers` 僅查 `edge_kind='references'` 且 `target_file IN touched_files` 或 `target_expr LIKE '%<basename>%'`，導致新增／更名／刪除 Markdown 標題時，既有文件以反引號符號名（如 `` `AlphaTarget` ``）引用該標題的邊未重連（殘留 `unresolved` 或 `resolved` 而非 `resolved`/`ambiguous`），與 `--rebuild` 不等價。
- **提案**：進入 `use_non_code_fast` 前收集 `touched_non_code` 異動前後之符號 `(name, fqn)` 集合（來自 DB 舊 `symbols` 表 + `parsed_map` 新 `FileSymbolGraph`），於 `find_non_code_affected_referrers` 放寬：① `target_file IN touched` 不限 `edge_kind`；② 追加比對受異動符號名／FQN 影響之入邊來源檔併入 `affected_referrers` 重連。

---

## C. 程式碼潔淨度候選 (0 項)

- Wave 15 盲眼潔淨度審計（`55e7502e`）於全倉 254 支 `.py` 檔回報 **`AUDIT_CONVERGED: 0 FINDINGS`**。
