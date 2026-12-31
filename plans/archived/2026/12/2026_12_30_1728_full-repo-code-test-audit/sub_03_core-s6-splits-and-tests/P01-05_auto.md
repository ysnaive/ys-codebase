# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-30  
> **上游討論**：[../R01_code-audit.md](../R01_code-audit.md)、[../R02_test-audit.md](../R02_test-audit.md)、[../batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `core` 低層 7 檔 `D1/S6` 正交軸拆檔 | 依正交變更軸拆解 `foundation/profiler.py`、`foundation/observability.py`、`filesystem/space/registry.py`、`metadata/config/matrix.py`、`metadata/contributes/aggregator.py`、`metadata/contributes/validator.py`、`packaging/installer/engine.py`，嚴守 No-Split Gate（保留核心狀態機內聚），同步更新對應 `__init__.py` `_LAZY_EXPORTS == sorted(__all__)` 與受管 `docs/core/` `source_paths`。 | R01 §2.3 | P0 |
| **FR-02** | `core` 高層 6 檔 `D1/S6` 正交軸拆檔 | 依正交變更軸拆解 `execution/runtime/module_slot.py`、`execution/rpc/channel.py`、`execution/daemon/service.py`、`execution/runtime/worker_pool.py`（嚴守 `parents[3]` 層級）、`surface/sdk/client.py`、`surface/cli/entrypoint.py`（拆解 732L `main()`），同步 `bootstrap/contract_compiler.py:362-370` 硬編碼 mtime 源檔清單與 `docs/core/`。 | R01 §2.3 | P0 |
| **FR-03** | `core/tests` 13 項 `P0` 缺陷修復與 `T-06` 補測 | 移除 `_e2e_fixture.py` `_reap_before_assert_orphans = True` 假綠並將孤兒收割推廣至 6 支 CLI E2E；修 `_rc_e2e_suite` PTY fd 與鎖競爭斷言；修 `encode_typed` `patch.object`；刪 `_harness` 341L 死字串與 `test_core_architecture` 310L 合成引擎及過時 3 條 allowlist；修 `os.symlink` 吞錯假綠；補齊 `core.doctor` E2E、`_detect_module_drift_fast`、`FastHotCliSession`、`foundation/health.py` 與 `test_launcher_audit` 協定/旗標同步測試。 | R02 §2.2 | P0 |
| **FR-04** | `core/tests` 1:1 子系統歸位與巨石套件解構 | 維持 `test_rc_e2e_{a,b}.py`、`test_runtime_daemon_{a,b}.py`、`test_surface_cli_e2e_*.py` `-j 2` 並行檔案粒度；解構 3 支私有巨石套件（`_cli_e2e_suite`/`_runtime_daemon_suite`/`_rc_e2e_suite`）與 4 支單元巨石檔；將 Logical 單元測試遷出 E2E 類別；併刪 `test_cli_progress.py`；零有效覆蓋流失。 | R02 §2.2 | P0 |
| **EC-01** | 全量 Logical + E2E 覆蓋無退化 | `python yscb.py dev test core --all-scopes -j 2` 100% 通過（含所有 E2E 孤兒偵測與解構後套件），零殘留孤兒進程或髒 `git status`。 | R02 §2.2 | P0 |
| **NFR-01** | 零行為漂移、DAG 與文檔守恆 | `dev check --all --strict` 10/10 `[PASS]`、`kdb docs check` 0 errors/0 warns、`doctor` `[OK]`、零工單編號註解。 | R01 §2.3 | P0 |

- **既有踩坑與限制備忘**：`worker_pool.py` 拆檔子模組必須維持同層級目錄以守 `parents[3]`；凡新增內部子模組須同步 `test_core_architecture.py`（`_ALLOWED_CORE_IMPORTS_BY_PREFIX`）與 `bootstrap/contract_compiler.py:362-370`；`core/surface/sdk/__all__`（63）與 `advanced/__all__`（46）門面符號簽章 100% 不變。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：13 檔 `S6` 拆檔均屬同領域包內抽取無狀態／正交子模組（原有公開匯入路徑由原檔或所屬 `__init__.py` `_LAZY_EXPORTS` 保持 100% 等價）；`core/tests/` 依領域 1:1 對應並維持 `dev test -j 2` 檔案並行分片。
- **測試策略歸類**：重構與測試套件淨化 → 拆解並擴充 `yscb/source/core/tests/`（併刪 `test_cli_progress.py`、`_*_suite.py` 或縮減為精簡共用輔助），並執行 `dev test core --all-scopes -j 2` 驗證。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/{foundation,filesystem,metadata,packaging}/**/*.py` | Modify / New | 低層 7 檔 `S6` 拆檔與對應 `__init__.py` 匯出同步 |
| `yscb/source/core/core/{execution,surface}/**/*.py` | Modify / New | 高層 6 檔 `S6` 拆檔與 `contract_compiler.py` mtime 清單同步 |
| `yscb/source/core/tests/**/*.py` | New / Modify / Delete | 13 項測試 P0 修復、1:1 子系統拆檔、刪死碼/墓碑/碎片檔、`T-06` 補測 |
| `docs/core/*.md` | Modify | 同步新增子模組之 `source_paths` 與說明 |

- **ADR-01**：嚴格遵守 No-Split Gate（核心狀態機保留於主檔，僅抽出正交輔助軸如 DDL/Schema 驗證器/脫敏器/編排子階段/進程協議編解碼），並於本子計畫結尾執行 `core --all-scopes -j 2` 一次驗收 `sub_01`–`sub_03` 全部 Logical + E2E 路徑。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：本子計畫為行為等價之 `S6` 拆檔與測試淨化，所有既定公開 API 簽章與錯誤碼契約維持 100% 不變（原模組門面與 `core.surface.sdk` / `core.surface.sdk.advanced` 匯出集合不變）。

```python
# All public re-exports preserved verbatim via core.<domain>.__init__._LAZY_EXPORTS
# and core.surface.sdk / core.surface.sdk.advanced (__all__ unchanged: 63 / 46).
```

- **錯誤與例外契約**：不變更任何既有 `ErrorCode` 或例外語意；E2E 夾具改為「先斷言零孤兒、後強制清理」，任何洩漏子行程必觸發測試失敗。
- **Bottom-Up 實作順序**：(1) 低層 7 檔 `S6` 與高層 6 檔 `S6` 並行拆檔 → (2) `core/tests/` P0 修復、allowlist 同步、1:1 拆解與 `T-06` 補測 → (3) 全量 `dev check --all --strict` + `dev test core --all-scopes -j 2` + `kdb docs check` + `@build` 熱部署。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若拆檔造成內部跨子模組反向引用或遺漏 `contract_compiler.py:362-370` mtime 源檔清單，將破壞熱編譯或觸發 `test_core_architecture.py` DAG 門禁；故每個拆檔後必跑 `test_core_architecture` 與 `kdb docs check`。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/{foundation,filesystem,metadata,packaging,execution,spec}.md` | Modify | 同步新增子模組 `source_paths` 與檔案佈局說明 |
| **微觀 (Docstrings)** | 新增之子模組檔 | New | 模組級與公開函式 Docstring（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：完成 `core` 低層 7 檔 `D1/S6` 正交軸拆檔與 `docs/core/` 同步
- [x] **TASK-02**：完成 `core` 高層 6 檔 `D1/S6` 正交軸拆檔與 `contract_compiler.py` / `docs/core/` 同步
- [x] **TASK-03**：完成 `core/tests` 13 項 `P0` 修復、1:1 子系統拆分、`T-03` 死碼清理與 `T-06` 補測
- [x] **TASK-DOC**：全量通過 `dev check --all --strict`、`dev test core --all-scopes -j 2`、`kdb docs check`、`doctor` 並熱部署 `core@build`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 / 02 | Minor | `foundation/{profiler,observability}` 改為同名子套件維持 100% 既有匯入路徑；同步更新 `yscb/config/dev/config.project.json` 之 `core` `rule_overrides` 對應新拆檔路徑；`client_support.py` 保留 `_SdkBootstrapRegistry` 私有命名通過 AST 鎖稽核 | 已同步更新並通過 `dev check --all --strict` 10/10 |
| TASK-03 | Minor | 全量 `--all-scopes` 攔出 `sub_01` 於 `yscb.py` `_scan_bootstrap_flags()` 之 `--owner --json item1` 誤吞回歸，已原地修正並移除 `_is_boot_trailing_global_tail` | 已同步驗證 201/201 全過 |
