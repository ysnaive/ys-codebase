# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-29  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

> **填表準則**：`FT-XX`/`ET-XX` 須填入**實際新增或修改之測試檔案與測試方法名**（`code.full` 依 `P02` 歸類對齊 `FR/EC/NFR`）；`RT-XX` 對應既有子系統全量回歸指令（禁止把全部需求打包掛在單一既有回歸逃避補測）。

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 僅匯入 `JsonObject`/`MutableJsonObject`（不匯入 `JsonValue`）之跨模組類別、`SystemResultView` 與 `DagSortKey` 經 `get_type_hints(..., include_extras=True)`、`resolve_dataclass_init_hints`、`DataclassCodec` 雙向編解碼及 `SchemaExporter.export` 全數通過。 | FR-01, FR-03 | `yscb/source/core/tests/test_foundation_fs.py::TestFoundationFs.test_py314_jsonvalue_typealias_and_pep649_annotations` |
| **FT-02** | 單元測試（新增） | `is_valid_type_annotation` 放行 `JsonValue`/`DagSortKey`（`TypeAliasType`），`TaskRef`/`EventMetadata` 接受 `JsonValue`，`_type_satisfies_bound(int/JsonValue, JsonValue)` 回傳 `True`，`_get_own_annotations` 對無 `from __future__ import annotations` 繼承類別僅回傳自身註記且解析完整 MRO 欄位。 | FR-02, FR-04 | `yscb/source/core/tests/test_foundation_fs.py::TestFoundationFs.test_py314_jsonvalue_typealias_and_pep649_annotations` |
| **FT-03** | 單元測試（修改） | `dev.sdk.JsonValue is core.surface.sdk.advanced.JsonValue`，且僅匯入 `CheckValidatorInput` 之跨模組類別可通過 `get_type_hints(..., include_extras=True)`；`dev/sdk.py` 靜態匯入純淨性維持僅限 `core.surface.sdk(.advanced)`。 | FR-03 | `yscb/source/dev/tests/test_sdk.py::TestDevSdkPureContract.test_sdk_identity_and_task_refs_alignment`、`test_sdk_source_has_zero_private_imports` |
| **ET-01** | 邊界／異常測試（新增） | CLI DTO 欄位檢核（`_check_cli_choice_homogeneity_and_is_bool`、`_extract_choices_and_type_name`）遇 `JsonValue` 必拋 `ValueError`（不降級為 `str`）；`is_valid_type_annotation(True/123)` 與 `_type_satisfies_bound(bytes, JsonValue)` 回傳 `False`；模組所屬 `TypeAliasType` 可被 `_node_mentions_module_prefix` 命中供熱卸載清理。 | EC-01, FR-02 | `yscb/source/core/tests/test_foundation_fs.py::TestFoundationFs.test_py314_jsonvalue_typealias_and_pep649_annotations` |
| **RT-01** | 子系統回歸 | `core` 預設軌道（Logical + Contract，含 `TestCoreArchitecture` AST 門禁）全量回歸通過。 | NFR-01 | `python yscb.py dev test core -j 2` |
| **RT-02** | 子系統回歸 | `dev` 預設軌道（Logical + Contract）全量回歸通過。 | NFR-01 | `python yscb.py dev test dev -j 2` |
| **RT-03** | 靜態與 CLI 驗收 | 全倉 9 模組 + `workspace-launcher` 嚴格靜態檢查、`kdb docs check`、`@build` 熱部署後實跑 `doctor --cold`、`config inspect agents-workflow-coding --cold --json`、`aw release --dry-run`。 | NFR-01 | `python yscb.py dev check --all --strict && python yscb.py kdb docs check && python yscb.py doctor --cold && python yscb.py config inspect agents-workflow-coding --cold --json && python yscb.py aw release --dry-run` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

> **實測鐵律**：僅能填寫實際執行後的真實輸出摘要；若失敗須記錄根因並原地修復重跑，嚴禁放寬既有斷言自欺通過。

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / FT-02 / ET-01** | Passed | `python yscb.py dev test core -k "test_py314_jsonvalue_typealias_and_pep649_annotations or TestCoreArchitecture" --no-check -j 2` → `[PASS] core (passed=11, failed=0, errors=0, skipped=0)`（初跑抓出 `codec.py` `__dict__` 反射門禁與 `SystemResultView` 不可變 tuple 比對，已改用 `inspect.get_annotations` 並修復斷言後全過）。 | 2026-12-29 16:36 |
| **FT-03 / RT-02** | Passed | `python yscb.py dev check dev --strict && python yscb.py dev test dev -j 2` → `[PASS] dev (files=30, contract=ok, fails=0, warns=0)`、`[PASS] dev (passed=81, failed=0, errors=0, skipped=0)`；並完成 `dev@2.0.0.0.build` 熱部署。 | 2026-12-29 16:37 |
| **RT-01** | Passed | `python yscb.py dev check core --strict && python yscb.py dev test core -j 2` → `[PASS] core (files=141, contract=ok, fails=0, warns=0)`、`[PASS] core (passed=115, failed=0, errors=0, skipped=0)`；並完成 `core@2.0.0.0.build` 熱部署。 | 2026-12-29 16:38 |
| **RT-03** | Passed | `dev check --all --strict` 全 9 模組 + `workspace-launcher` 皆 `fails=0, warns=0`；`kdb docs check` 48 篇託管文檔 `errors=0, warns=0`；`config inspect agents-workflow-coding --cold --json` 回傳 `{"ok": true, ...}`；`aw release --dry-run` `written=0, unchanged=109, warnings=0`。 | 2026-12-29 16:39 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

> **強制二元標定**：嚴禁未獲開發者確認即代為勾選！獲開發者明確拍板後，始可勾選 `- [x]` 並於同行明確標註 `[測試通過]`（實機驗收無誤）或 `[跳過/免測]`（開發者明示免測，或引用母計畫預先批次授權條款）。

- [x] **UX-01**：[跳過/免測] — 開發者確認免除本地 Python 3.14 人工實測（已於本地 Python 3.12 完成跨模組 `TypeAliasType` / `SystemResultView` / PEP 649 自動化測試與 `@build` CLI 驗證），直接收尾並準備發版。
