# 測試計畫與驗收報告 (`P06`)

> **計畫目錄**：`plans/2026_12_27_1332_downstream_ux_improvements/sub_03_aw_and_vscode_sync_ux/`  
> **對應規格**：[P01-05_auto.md](./P01-05_auto.md)  

---

## 1. 測試案例矩陣與需求追溯

| 測試編號 | 對應需求 | 測試類型 | 測試檔案與函式 | 預期結果 |
| :--- | :---: | :---: | :--- | :--- |
| **FT-01** | FR-01, FR-02, EC-01 | 單元 + 整合 | `yscb/source/agents-workflow/tests/test_compiler_and_releaser.py::test_auto_sync_freshness_health_check_and_mismatched_markers` | `AwConfig().auto_sync=True`、孤立標記拋 `YscbError`、`health_check` 依 `missing` / `fresh` / `error_last_release` 回報 `warn`/`ok`/`error` 且純唯讀不寫檔 |
| **FT-02** | FR-03 | 整合 | `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py::test_sole_open_plan_auto_resolve_and_anti_tamper_guidance` | 唯一開放計畫未設 `active_plan` 自動解析；複數開放計畫仍拒絕猜測；`ANTI_TAMPER` 補齊前沿指引 |
| **FT-03** | FR-04 | 單元 | `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py::test_perf_review_w_flag_scrub_and_fenced_backprop_ignore` | `_format_template_ref` 將 `aw.template://` 解析為專案相對實體路徑 |
| **FT-04** | FR-05 | 整合 | `yscb/source/vscode-support/tests/test_jsonc_and_projector.py::test_sync_idempotency_sdk_bridge_and_revert` & `test_utf8_bom_jsonc_and_status_bundle_hash_check` | `vscode status` 輸出 `[STATUS]` 且偵測設定／擴充漂移、首同步輸出 `Install Workspace Extension` 提示、`health_check` 正確回報 `ok`/`warn` |
| **ET-01** | EC-01, NFR-01 | 靜態合規 | `dev check {agents-workflow,agents-workflow-coding,vscode-support} --strict --cold` | 0 fails / 0 warns；三模組沙盒回歸全過且 `aw compile` + `aw release` 0 警告 |
| **RT-01** | FR-01~FR-05, NFR-01 | 全量回歸 | `dev test {agents-workflow,agents-workflow-coding,vscode-support} -j 2 --cold` + `python yscb.py doctor --cold` | `agents-workflow` 54/54、`agents-workflow-coding` 13/13、`vscode-support` 19/19 全過；`doctor` 全探針 `[OK]` |

---

## 2. 自動化測試實測紀錄

- `python yscb.py dev check agents-workflow --strict --cold`：`[PASS] agents-workflow (files=30, contract=ok, fails=0, warns=0)`
- `python yscb.py dev check agents-workflow-coding --strict --cold`：`[PASS] agents-workflow-coding (files=7, contract=ok, fails=0, warns=0)`
- `python yscb.py dev check vscode-support --strict --cold`：`[PASS] vscode-support (files=13, contract=ok, fails=0, warns=0)`
- `python yscb.py dev test agents-workflow --all-scopes -j 2 --cold`：`[PASS] agents-workflow (passed=54, failed=0, errors=0, skipped=0)`
- `python yscb.py dev test agents-workflow-coding --all-scopes -j 2 --cold`：`[PASS] agents-workflow-coding (passed=13, failed=0, errors=0, skipped=0)`
- `python yscb.py dev test vscode-support -j 2 --cold`：`[PASS] vscode-support (passed=19, failed=0, errors=0, skipped=0)`
- `python yscb.py aw compile --cold && python yscb.py aw release --force --cold`：`[PASS] Compile dry-run OK (targets=antigravity, artifacts=99, skills=36, warnings=0)`、`Release completed (written=99, warnings=0)`
- `python yscb.py doctor --cold`：`Workspace doctor report: [OK]`（`agents-workflow` / `dev` / `vscode-support` 3 探針皆 `[OK]`）

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：實機驗證 `agents-workflow` 自動同步與 `doctor` 探針、`vscode status/sync` 漂移檢查與首同步引導 [跳過/免測]（依母計畫 [../batch_blueprint.md](../batch_blueprint.md) §3 已簽核之中繼子計畫停靠豁免授權，統一收斂至 `aw.batch-review` 總驗收）
