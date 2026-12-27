# 測試計畫與驗收報告 (`P06`)

> **計畫目錄**：`plans/2026_12_27_1332_downstream_ux_improvements/sub_04_ast_and_kdb_downstream_ux/`  
> **對應規格**：[P01-05_auto.md](./P01-05_auto.md)  

---

## 1. 測試案例矩陣與需求追溯

| 測試編號 | 對應需求 | 測試類型 | 測試檔案與函式 | 預期結果 |
| :--- | :---: | :---: | :--- | :--- |
| **FT-01** | FR-01, FR-02, EC-01 | 整合 | `yscb/source/ast/tests/test_l1_queries_and_cli.py::test_cold_large_dirty_nonblocking_returns_stale_until_explicit_sync` | 冷空庫 `>5` 檔輸出 `[INDEX NOT BUILT:` 且不建庫；`ast.health_check` 純唯讀回報 `ast.db_missing`（不建庫），`--sync` 後回報 `ok` |
| **FT-02** | FR-02, EC-01 | 憲法靜態審計 | `yscb/source/ast/tests/test_e2e_scenarios_and_extensions.py::TestAstConstitutionalAudit` | `ast/contributes/core.json` 僅允許宣告 `health_checks`（零 `spaces`/`uri_schemes`/`gated_allow_rules` 侵入） |
| **FT-03** | FR-03, FR-04, EC-01 | 單元 | `yscb/source/knowledge-db/tests/test_governance_and_e2e.py::test_status_unwatched_hints_docs_check_ast_warning_and_health_check` | `AST_CATCH_UP_SYNC_REF` 失敗時寫入 `ast_sync_warning` 並呈現於 `DocsCheckOutput`；`KdbStatusOutput` 顯示 `[STALE]`、未監看空間警告與修復提示；`health_check` 於缺庫時純唯讀回報 `kdb.db_missing` |
| **ET-01** | EC-01, NFR-01 | 靜態合規 | `dev check {ast,knowledge-db} --strict --cold` | 0 fails / 0 warns |
| **RT-01** | FR-01~FR-04, NFR-01 | 預設 scope 回歸 | `dev test {ast,knowledge-db} -j 2 --cold` + `python yscb.py doctor --cold` | `ast` 58/58、`knowledge-db` 17/17 全過；`doctor` 正確呈現 `ast` 與 `knowledge-db` 探針狀態 |

---

## 2. 自動化測試實測紀錄

- `python yscb.py dev check ast --strict --cold`：`[PASS] ast (files=29, contract=ok, fails=0, warns=0)`
- `python yscb.py dev check knowledge-db --strict --cold`：`[PASS] knowledge-db (files=23, contract=ok, fails=0, warns=0)`
- `python yscb.py dev test ast -j 2 --cold`：`[PASS] ast (passed=58, failed=0, errors=0, skipped=0)`
- `python yscb.py dev test knowledge-db -j 2 --cold`：`[PASS] knowledge-db (passed=17, failed=0, errors=0, skipped=0)`
- `python yscb.py doctor --cold`：`ast/AST Index Status` `[OK]`；`knowledge-db/Knowledge DB Docs & Sync` 精準回報 `kdb.spaces_stale` 與 `Recommended Fixes: $ python yscb.py kdb docs check`。

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：實機驗證 `ast` 未建庫橫幅／`STORAGE_CORRUPT` 修復建議與 `ast`/`knowledge-db` `doctor` 唯讀探針 [跳過/免測]（依母計畫 [../batch_blueprint.md](../batch_blueprint.md) §3 已簽核之中繼子計畫停靠豁免授權，統一收斂至 `aw.batch-review` 總驗收）
