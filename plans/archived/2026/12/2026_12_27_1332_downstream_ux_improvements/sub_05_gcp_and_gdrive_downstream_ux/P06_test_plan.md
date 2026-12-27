# 測試計畫與驗收報告 (`P06`)

> **計畫目錄**：`plans/2026_12_27_1332_downstream_ux_improvements/sub_05_gcp_and_gdrive_downstream_ux/`  
> **對應規格**：[P01-05_auto.md](./P01-05_auto.md)  

---

## 1. 測試案例矩陣與需求追溯

| 測試編號 | 對應需求 | 測試類型 | 測試檔案與函式 | 預期結果 |
| :--- | :---: | :---: | :--- | :--- |
| **FT-01** | FR-01, FR-02, EC-01 | 單元 | `yscb/source/gcp-support/tests/test_transport_and_cli.py::test_auth_status_tiered_guidance_and_local_health_check` | `AuthStatusOutput` 依三階狀態輸出對應引導與自動刷新說明；`gcp-support.health_check` 純本地回報 `gcp.client_missing` / `gcp.credentials_missing` / `ok` |
| **FT-02** | FR-03, FR-04, FR-05, EC-01 | 單元 | `yscb/source/gdrive-workspace/tests/test_watcher_and_cli.py::test_watch_pause_disclosure_auto_resume_offline_render_and_health_check` | `StatusOutput` 呈現 `PAUSED` 原因、`offline` 標註、衝突修復建議與 0 opt-in 提示；`on_config_changed` 於重新登入後自動解除 `_watch_auth_paused`；`health_check` 未綁定純本地回報 `gdws.not_bound` |
| **ET-01** | EC-01, NFR-01 | 全倉靜態合規 | `python yscb.py dev check --all --strict --cold` | 10/10 模組 0 fails / 0 warns（含 `onboarding` 與 `health_checks` 契約校驗） |
| **RT-01** | FR-01~FR-05, NFR-01 | 預設 scope 回歸 + 實機總診斷 | `dev test {gcp-support,gdrive-workspace} -j 2 --cold` + `python yscb.py doctor --cold` | `gcp-support` 11/11、`gdrive-workspace` 27/27 全過；`doctor` 全 7 模組探針運作正常 |

---

## 2. 自動化測試實測紀錄

- `python yscb.py dev check --all --strict --cold`：10/10 模組全過（0 fails / 0 warns）
- `python yscb.py dev test gcp-support -j 2 --cold`：`[PASS] gcp-support (passed=11, failed=0, errors=0, skipped=0)`
- `python yscb.py dev test gdrive-workspace -j 2 --cold`：`[PASS] gdrive-workspace (passed=27, failed=0, errors=0, skipped=0)`
- `python yscb.py doctor --cold`：全 7 下游模組探針（`agents-workflow` / `ast` / `dev` / `gcp-support` / `gdrive-workspace` / `knowledge-db` / `vscode-support`）純本地零網路完成彙總與修復指令輸出。

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：實機驗證 `gcp-support` 與 `gdrive-workspace` UX 增強及全 7 下游模組 `python yscb.py doctor` 總診斷 [跳過/免測]（依母計畫 [../batch_blueprint.md](../batch_blueprint.md) §3 已簽核之中繼子計畫停靠豁免授權，統一收斂至 `aw.batch-review` 總驗收）
