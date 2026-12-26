# Wave 16 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`ab8d2c39`（`poc/wave15_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `cb8281ff`、BUG `13ed27c9`、潔淨度 `15fc99e9`）
- **候選總數**：5 項（效能 1 項、BUG 3 項含 1 P1、潔淨度 1 項僅為同子包 19L 去重）

---

## A. 效能候選 (1 項；其餘 9 場景收斂)

### `W16-P1` — `knowledge-db`: `docs_check` 實例級 VFS 探針複驗快取
- **座標**：`knowledge-db/module_entry.py:157-164,486-522`、`knowledge-db/knowledge_db/governance/checker.py:211-233,525-541,1430-1546`
- **提案**：比照同類別 `self._lexicon_cache`，於 `KnowledgeDbModule` 掛載有界實例快取（上限 4 筆，於 `clean`/`on_close` 清空）。每次仍照常執行 `sync_docs_workspace(..., sync_ast=True)` 取得最新 `ast_gen`/`kdb_db_gen`/`space_merkles`；快取鍵 `(clean_prefixes, req.strict, cfg.max_rendered_issues, tuple(doc_types))`；僅於 `ast_gen > 0` 且所有 AST RPC 成功時入庫，綁定 `(ast_gen, kdb_db_gen, space_merkles)` 與全量 VFS 探針（`stat_probes`、`dir_probes`、`read_md_probes` 含 `(stat, blake2b16)` 與 2 秒 racy-clean 防護）；命中時仍發送進度事件並走既有 `stamp_docs_check_gen` 冪等檢查。維持 `run_docs_check` 公開簽名不變。
- **預估**：`09_kdb_docs_check_warm`（494.43ms, IQR 13.88ms）淨降 **`-125 ~ -135ms`（`-25% ~ -27%`，~9× IQR）**。

---

## B. BUG 候選 (3 項，1 P1 + 2 P2)

### `W16-BUG-01` [P1] — `core/surface/cli/entrypoint.py:331-333,448-481`: CLI 安全組態型別損毀未觸發全域 Fail-Closed 降級
- **缺陷**：`ConfigStore.get_module_dict` 以 `tolerate_invalid_schema=True` 讀取時，若 `security.allow_noninteractive_approve`（如 `"yes"`）或 `security.ci_approve_gated`（如 `"true"`）為非 `bool`，`_load_cli_security_policy` 未置 `any_layer_corrupt=True`，導致白名單與 `allow_contributed_gated_rules` 續啟且 `HUMAN_TTY` 未降級；另 `_extract_layer_security_prefixes` 對 `[123]` 靜默略過非字串元素，若被 local 覆寫將漏檢 project 層型別錯誤。
- **提案**：檢查上述型別錯誤（含各層預檢）皆置 `any_layer_corrupt=True`；`_extract_layer_security_prefixes` 遇任一非 `str` 元素回 `(True, None)`。

### `W16-BUG-02` [P2] — `ast/ast_engine/{slicer.py:149-151, selector.py:64-66}`: 參數型別選擇器以 `find("(")` + `rfind(")")` 擷取簽名，遇回傳型別或前置括號即失配
- **缺陷**：對 `def foo(a: int) -> tuple[()]`、`function make(x: number): (ev: string) => void`、`void foo(int x) noexcept(true)`、`public (int a, int b) Parse(string s)` 錯誤截取括號區間導致 `ast slice`/`resolve`/`callers`/`refs` 參數多載失配。
- **提案**：改以呼叫名定位參數左括號（跳過 C# tuple 回傳等前置括號）後以括號深度配對尋找對應右括號。

### `W16-BUG-03` [P2] — `ast/ast_engine/{store.py:840-858, engine.py:1397-1425}`: `ast clean --spaces <subset>` 刪除孤兒檔案後殘留指向已刪目標之 `resolved` 跨空間邊與匯入綁定
- **缺陷**：`DELETE FROM files` 僅對 `source_file` 級聯，未清理其他空間指向已刪孤兒檔之 `edges` 與 `import_bindings`，導致斷鏈仍顯示 `resolved` 且 `ast status` 含幽靈邊。
- **提案**：`clean_space` 刪除 `orphans` 後於同交易內清理指向 `orphans` 之合成邊，並對剩餘引用 `orphans` 之 `source_file` 重連（或重置其跨空間邊與綁定）。

---

## C. 程式碼潔淨度候選 (1 項，全倉其餘 0 缺失)

- **`W16-H-01`** (`ast/ast_engine/parsers/{treesitter_driver.py:440-463, ts_helpers.py:232-250}`): 將 `extract_call_arg_count` 擴充選配 `comment_starts: Optional[list[int]] = None` 並移除 `treesitter_driver.py` 重複之 24 行 `_fast_call_arg_count`。
