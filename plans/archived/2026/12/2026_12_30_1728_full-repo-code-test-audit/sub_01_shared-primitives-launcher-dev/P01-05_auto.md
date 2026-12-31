# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-30  
> **上游討論**：[../R01_code-audit.md](../R01_code-audit.md)、[../R02_test-audit.md](../R02_test-audit.md)、[../batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | 跨倉 Windows Reparse Point 統一原語 | 於 `core.foundation.primitives` 建立 `is_stat_symlink_or_reparse(st)` 並於 Windows 精準過濾 `st_reparse_tag`（僅攔 `IO_REPARSE_TAG_SYMLINK` / `IO_REPARSE_TAG_MOUNT_POINT`，放行 OneDrive/WOF），經 `core.surface.sdk.advanced` 公開，收斂 `core` 5 檔 7 處與 `dev` 2 檔 2 處裸檢。 | R01 S-1 | P0 |
| **FR-02** | 基礎原語收斂（`rmtree`/型別/JSON/Agent-CI env/CLI 旗標） | 於 `core.filesystem.fs` 建立 `robust_rmtree_nofollow` 收斂 `core` 4 處重複；統一 `TYPE_ALIAS_TYPES`、`SCALAR_VO_TYPES`、`strict_parse_json_value`、Agent/CI env 表與 `YSCB_CALLER_MODE` 優先序（消除 `foundation/profiler.py` 對上層 CLI 旗標之逆向硬編碼）。 | R01 S-5 | P0 |
| **FR-03** | `yscb.py` 跨版本刪樹與懶驗證／協定修復 | 移除 `shutil.rmtree(..., onerror=...)` 改為純 stdlib 後序迭代安全刪樹（防新版 `TypeError` 與 Windows Junction 穿透）；修 `_maybe_lazy_verify_and_auto_restore` 重載 `base_cfg`、保留 `--json` 封套、跳過 `--approve <tok>` 值位；修協定版本缺失 Fail-Closed 與 `_BOOT_VALUE_PREFIX_FLAGS`／CI 真值對齊。 | R01 §2.4 | P0 |
| **FR-04** | `dev` 範本同步、缺陷修復與 Mode-A `D2` 清理 | `config.project.json.tmpl` 補齊 `FORBIDDEN_UNMANAGED_THREAD`；移除 `fixtures.py:148` 違規 `shutil.rmtree` 回退；修 `releaser`/`sdk` `--dry-run --sync-launcher` 靜默 `rc=1`、`sandbox.py` `sys._base_executable` 與 `sysconfig` site-packages、`worker.py` 保留根因錯誤、`checker.py` 快取與 `discovery.py`、`builder.py` 寫前保底；清除雙檢 `D2` 死碼與 7 組別名。 | R01 §2.4 | P0 |
| **FR-05** | `dev/tests` 全量淨化與 `T-06` 補測 | 移除 `test_checker.py` 靜態 `SKILL.md` doc-grep（`T-04`）與 `test_testing_kit.py` 順序相依／吞 `os.symlink`（`T-01`）；拔除 5 處 `@build --approve=` 退避；併檔刪除 `test_progress.py` 與 `dev release` 3 行墓碑；補 `bump --dry-run --sync-launcher`/`change add`/`index-patch`/worker 崩潰 `T-06` 用例。 | R02 §2.3 | P0 |
| **EC-01** | `yscb.py` 零第三方依賴與單檔不變量 | `yscb.py` 保持單檔純 stdlib，`python yscb.py dev check workspace-launcher --strict` 必過 0 fails/0 warns。 | R01 §2.4 | P0 |
| **NFR-01** | `core` 單向 DAG 與 PEP 562 門面守恆 | `foundation` 零依賴上層域；`foundation/__init__.py`、`fs/__init__.py`、`sdk/advanced.py` 之 `_LAZY_EXPORTS == sorted(__all__)`；全套 `dev test core -j 2` 與 `dev test dev -j 2` 100% 通過。 | R01 §2.3 | P0 |

- **既有踩坑與限制備忘**：`core.surface.sdk` 與 `core.surface.sdk.advanced` 受 `test_surface_sdk.py` 精確 `__all__` 集合斷言守衛；修改 `dev/checker.py` 或 `releaser.py` 須核對 `checker.py:1167` `_PY_AUDIT_ENGINE_URIS`；`dev/models.py` 須保留單一 SDK 身分。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：基礎無 I/O 原語落點 `core.foundation.primitives`（含 Reparse 判斷、`TYPE_ALIAS_TYPES`、`SCALAR_VO_TYPES`、JSON 非有限數守衛、Agent/CI env 偵測）；防 symlink 刪樹落點 `core.filesystem.fs.atomic`；`core.surface.sdk.advanced` 轉匯 `is_stat_symlink_or_reparse` 供 `dev`（Tier 0）合法匯入；`yscb.py` 維持純 stdlib 自足實作。
- **測試策略歸類**：Bug 修正 ＋ 重構淨化 → 擴充 `yscb/source/core/tests/test_foundation_fs.py`、`yscb/source/core/tests/test_surface_sdk.py`、`yscb/source/core/tests/test_launcher_audit.py`，以及淨化重整 `yscb/source/dev/tests/` 全部 9 檔（併刪 `test_progress.py`）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/primitives.py` & `__init__.py` | Modify | 新增 `is_stat_symlink_or_reparse`、`TYPE_ALIAS_TYPES`、`SCALAR_VO_TYPES`、Agent/CI env 偵測原語並註冊 PEP 562 匯出 |
| `yscb/source/core/core/filesystem/fs/atomic.py` & `__init__.py` | Modify | 新增 `robust_rmtree_nofollow` 並改用 `is_stat_symlink_or_reparse` |
| `yscb/source/core/core/{foundation/observability,foundation/profiler,filesystem/vfs/provider,filesystem/vfs/scoped,filesystem/space/registry,metadata/config/snapshot,packaging/env/spec,packaging/installer/models,packaging/installer/deployer,execution/runtime/worker_pool,surface/sdk/client,surface/sdk/advanced,surface/sdk/declarative,surface/cli/caller_mode,surface/cli/index,surface/cli/index_compiler,surface/bootstrap/system_access}.py` | Modify | 統一改用 `is_stat_symlink_or_reparse`、`robust_rmtree_nofollow`、共用型別／JSON／Agent-CI env 與 CLI 旗標原語 |
| `yscb.py` | Modify | 改純 stdlib 後序安全刪樹、修懶驗證 3 連錯、協定版本 Fail-Closed、`_BOOT_VALUE_PREFIX_FLAGS` 與 CI env 真值對齊 |
| `yscb/source/dev/configurable/config.project.json.tmpl` & `yscb/source/dev/{sdk.py,dev/*.py,dev/testing/*.py}` | Modify | 補 `FORBIDDEN_UNMANAGED_THREAD`、移除 `fixtures.py` `shutil.rmtree` 回退、改用 SDK `is_stat_symlink_or_reparse`、修 `releaser`/`sandbox`/`worker`/`checker`/`discovery`/`builder` 缺陷與清理 `D2` 死碼 |
| `yscb/source/core/tests/{test_foundation_fs,test_surface_sdk,test_launcher_audit}.py` & `yscb/source/dev/tests/*` | Modify / Delete | 補新原語與啟動器測試；淨化 `dev/tests/`（刪 `test_progress.py` 與 `dev release` 墓碑，補 `T-06` 負向案例） |

- **ADR-01**：將 `is_stat_symlink_or_reparse` 置於 `core.foundation.primitives` 並經 `core.surface.sdk.advanced` 公開，既滿足 `core` 六域單向 DAG（`sdk/client.py` 禁匯 `filesystem.fs`），又讓 `dev` 與未來模組零重複引用單一 SSOT。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
# core.foundation.primitives (re-exported via core.foundation & core.surface.sdk.advanced)
def is_stat_symlink_or_reparse(st: os.stat_result) -> bool: ...
def is_path_symlink_or_reparse(path: str | os.PathLike[str]) -> bool: ...

# core.filesystem.fs.atomic (re-exported via core.filesystem.fs)
def robust_rmtree_nofollow(
    target: Path,
    *,
    max_retries: int = 6,
    ignore_missing: bool = True,
) -> None: ...
```

- **錯誤與例外契約**：`is_stat_symlink_or_reparse` 為純判斷函式不拋錯；`robust_rmtree_nofollow` 遇 symlink/junction 僅 `unlink` 連結本身絕不穿透目標目錄，逾重試上限拋 `OSError`；`yscb.py` 自動還原失敗於 `--json` 模式必輸出標準錯誤 JSON 封套至 `stdout`。
- **Bottom-Up 實作順序**：(1) `core` 原語與消費端收斂 → (2) `yscb.py` 啟動器修復 → (3) `dev` 生產碼與範本修復 → (4) `core/tests` + `dev/tests` 驗證與 Track A `@build` 狗食。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若 `core` 新增 `sdk/advanced.py` 匯出卻漏更 `test_surface_sdk.py` 精確 `__all__` 集合或 `core` 尚未 `@build` 熱部署就測 `dev`，將觸發契約測試或匯入失敗；故 `sub01-core-prims` 先更新 `core` 並由驗證器熱部署 `core@build` 後再跑 `dev test dev -j 2`。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/foundation.md`、`docs/core/reference.md` | Modify | 補錄 `is_stat_symlink_or_reparse`、`robust_rmtree_nofollow` 與 `sdk.advanced` 公開契約 |
| **微觀 (Docstrings)** | 上列異動之 `core`/`dev`/`yscb.py` 源碼 | Modify | 補齊新原語 Docstring 與 Why-Driven 註解（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `core` 跨倉基礎原語（Reparse、`robust_rmtree_nofollow`、型別/JSON/Agent-CI env/CLI 旗標）並收斂 `core` 消費端與 `core/tests`
- [x] **TASK-02**：修復 `yscb.py` 跨版本後序刪樹、懶驗證 3 連錯、協定版本 Fail-Closed 與 CI/旗標對齊
- [x] **TASK-03**：修復 `dev` 範本同步、生產碼 `P0`/`P1`/`D2` 並完成 `dev/tests` 全量淨化與 `T-06` 補測
- [x] **TASK-DOC**：同步更新公開介面 Docstrings 與 `docs/core/{foundation,reference}.md`，全量驗證 `dev check --strict`、`dev test -j 2`、`kdb docs check`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `core.surface.sdk.advanced.__all__` 因新增 `is_stat_symlink_or_reparse` 由 45 增為 46；`profiler.py` 改以 `CliRedactionFlagSpec` 注入、`RESERVED_GLOBAL_CLI_FLAGS` 收斂至 `core.execution.runtime.cli_contracts` | 已同步更新 `test_surface_sdk.py` 與 `docs/core/reference.md` |
| TASK-03 | Minor | `dev/sdk.py::ReleaseModuleOutput` 新增相容欄位 `launcher_dry_run: bool = False`；`test_progress.py` 原 3 支測試依 1:1 歸屬無損分流為 4 支並刪除原檔 | 已同步驗證 84/84 全綠 |
