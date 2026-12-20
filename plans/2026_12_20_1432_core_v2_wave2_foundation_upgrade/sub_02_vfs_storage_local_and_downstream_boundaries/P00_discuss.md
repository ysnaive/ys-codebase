# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 `storage.local://` 跨模組唯讀、同倉唯讀邊界對齊與下游契約補強 (`sub_02`)
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 狀態：Confirmed
> 模型：Unknown

> 計畫類型：Feature
> 模板版本：v1.2

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據已定案之 [R01_core_v2_wave2_upgrade_assessment.md](../R01_core_v2_wave2_upgrade_assessment.md) 與 [umbrella_overview.md](../umbrella_overview.md)，接續啟動 `sub_02_vfs_storage_local_and_downstream_boundaries`，一次收口 `REV-01` 與下游 `agents-workflow 2.0` / `knowledge-db 2.0` 阻塞之 VFS、權限、組態、URI 綁定及任務查詢契約缺口。
- **核心目標**：
  1. **`REV-01`（`storage.local://` 跨模組唯讀開放）**：將 `ScopedVfs` 跨模組讀隔離收斂為僅保護機密 `config.local://`，移除 `allow_storage_local_root` 特例，維持所有跨模組寫入阻斷。
  2. **同倉唯讀邊界放寬（方案 I 黑名單模型）**：在 `ScopedVfs`、`core.uri.*` 控制面檢視（`_verify_uri_inspection_access`）與 `core.space.*` 檔案可見度（`_is_space_file_visible_to_caller`）統一收斂「同工作區唯讀/解析黑名單」——僅封鎖機密（`config.local://`、`yscb.config.local.json`、`.temp`/`.staging_*`/`.tmp_*`）與 4 個純內核實作目錄（`yscb://`、`yscb.venv://`、`snapshot://`、`module.mirror://`），放行同倉 `storage.local://`、`cache://`、`yscb.host://`（機密檔除外）、`module://` 及所有未來模組貢獻之自訂協議。
  3. **`G-01`（同倉跨模組已脫敏 2x2 組態唯讀）**：放寬 `core.config.{list,get,inspect}` 於同工作區之跨模組唯讀權限，僅透過既有機密遮蔽管線回傳脫敏值；跨工作區與任何寫入維持封鎖。
  4. **`G-03`（`uri_schemes.config_binding` 支援 `SemanticUri`）**：擴充 `extract_validated_uri_schemes`，當綁定組態值包含 `"://"` 時改以 `SemanticUri.parse` 解析並複用 `ctb_check_contributed_target_uri` 與 `bind_module` 安全校驗。
  5. **`G-04`（`ReadonlyPolicy` POSIX 保留 `+x` 位元）**：鎖定時僅移除寫入位元（`& ~0o222`），解鎖時補回擁有者寫入位元（`| 0o200`），避免剝除 `scripts/*` 可執行權限。
  6. **`core.tasks.list`（`Exposure.SDK_ONLY`）**：新增唯讀內部任務，供下游模組經 `ctx.call` 靜態盤點已註冊任務之元資料（零新增 CLI 命令或旗標）。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用 `workspace_builtins.py` 既有之 `is_control_plane_reserved_path(..., allow_any_module_storage=True)` 作為 `core.space.*` 同倉檔案可見度守門。
  - 復用 `ConfigStore.get_module_redacted_dict` 既有機密遮蔽管線承載 `G-01`，不另建平行組態查詢器。
  - 復用 `ctb_check_contributed_target_uri` 與 `SemanticUri.bind_module` 承載 `G-03`，不重複實作協議安全規則。
  - 復用既有機制提供 `core.tasks.list` 之任務快照來源（不變更 `tasks.index.json` `schema_version = 2`）。
- **邊界排除 (Explicitly Excluded)**：
  - 不新增 `CoreUriSchemeContribution.readonly` 欄位（已拍板 `D2 = 2A`，別名指向他模組 `storage.local` 寫入維持拋 `ErrorCode.ACCESS_DENIED`；`core_v2_wave2_addendum.md` 文本校準歸 `sub_04`）。
  - 不放寬任何寫入隔離（跨模組 `storage.local`/`cache`/`storage`、`yscb.host`、`module` 及 `config` 寫入維持原封鎖），不放寬跨工作區 RPC 讀取與組態讀取邊界，不開放 `config.local://` 或 `yscb.config.local.json` 讀取。
  - 不含 `REV-03` 共用模組別名 CLI 路由（歸 `sub_03`）、不含 `verify_repo_meta.py` `_DRAFT_SPECS` 登記與下游草稿檔修訂（歸 `sub_04`）。
  - 不異動 `core.surface.sdk`（57 符號）與 `sdk.advanced`（38 符號）門面符號集合；**1.x 主線零觸碰**。
- **架構影響範圍**：
  - `core_v2/source/core/core/filesystem/vfs/{scoped.py,readonly.py}`
  - `core_v2/source/core/core/metadata/contributes/surface_helpers.py`
  - `core_v2/source/core/core/surface/bootstrap/system_module.py`
  - 活規格：`core_v2/sub_module_design/filesystem/vfs.md`（及受影響之 Core 活規格）
  - 測試：`core_v2/source/core/tests/{test_vfs_storage_space.py,test_metadata_packaging.py,_cli_e2e_suite.py}`

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `REV-01` 與同倉唯讀黑名單（方案 I，承襲 R01 D3/D4-a）**：
  - `ScopedVfs` 與 `_verify_uri_inspection_access` 對**同工作區**非 `core` 模組之讀取／解析統一採最小黑名單：僅封鎖機密（`config.local://`、`yscb.config.local.json`、`.temp`/`.staging_*`/`.tmp_*`）與 4 個純內核實作目錄（`yscb://`、`yscb.venv://`、`snapshot://`、`module.mirror://`）；放寬 `storage.local://`、`cache://`、`yscb.host://`（除 `yscb.config.local.json` 外）、`module://` 與所有未來模組貢獻之自訂協議。
  - 寫入防線維持以既有 `_KERNEL_ONLY_SCHEMES` 與 `_MODULE_ISOLATED_SCHEMES` 全鎖；`import_tree_dereferencing_symlinks` 維持禁止匯入 `config.local://`、4 內核目錄與控制面機密檔。
- **[P00:DR-02] 別名寫入錯誤碼契約維持精簡（承襲 R01 D2=`2A`）**：
  - 不於 `CoreUriSchemeContribution` 新增 `readonly` 欄位；他模組透過別名寫入非自身 `storage.local://` 依既定路由驗證順序拋 `ErrorCode.ACCESS_DENIED`。
- **[P00:DR-03] `core.space.*` 同倉跨模組檔案可見度對齊（承襲 R01 D3）**：
  - `_is_space_file_visible_to_caller` 對同工作區非 `core` 模組傳入 `allow_any_module_storage=True`，使非 `core` 模組之 `storage`/`storage.local`/`.cache` 資產可被 `core.space.*` 唯讀索引（`config`/`config.local`/保留子段仍由 `is_control_plane_reserved_path` 封鎖；跨工作區維持 `allow_any_module_storage=False`）。
- **[P00:DR-04] 同倉跨模組組態讀取維持脫敏唯讀（承襲 R01 D1 `G-01`）**：
  - `_verify_config_read_access` 允許同工作區非 `core` 模組透過 `core.config.{list,get,inspect}` 唯讀查詢他模組已脫敏（`secret_field` 遮蔽）組態；跨工作區與 `_verify_config_write_access` 維持不變。
- **[P00:DR-05] `uri_schemes.config_binding` 支援 `SemanticUri` 與 `ReadonlyPolicy` `+x` 保留（承襲 R01 D1 `G-03`/`G-04`）**：
  - `extract_validated_uri_schemes` 遇含 `"://"` 之組態綁定值走 `SemanticUri.parse` + `ctb_check_contributed_target_uri` + `bind_module`；保留既有非 `core` 跨專案外路徑限制與 `!undefined` 語意。
  - `ReadonlyPolicy._set_file_readonly_verified_locked` 於非 Windows 改以 `st.st_mode & 0o777` 運算（鎖定 `& ~0o222`、解鎖 `| 0o200`），確保 lock/unlock 冪等保留 POSIX `+x` 位元。
- **[P00:DR-06] `core.tasks.list` 鎖定為 `Exposure.SDK_ONLY`（承襲 R01 D4-b）**：
  - 於 `system_module.py` 註冊唯讀 `core.tasks.list`（`Exposure.SDK_ONLY`、`SecurityTier.SAFE`、`DispatchMode.HYBRID`），零新增 CLI 指令或旗標，回傳當前工作區已註冊任務之結構化元資料（涵蓋 `core`、已安裝模組與記憶體內模組）。

---

## 3. 開放議題與確認紀錄

- 所有設計決策（D1～D4）已於父計畫 [R01_core_v2_wave2_upgrade_assessment.md](../R01_core_v2_wave2_upgrade_assessment.md) 經開發者拍板定案，無未決開放議題；五維度防放水探針全數收斂完畢。
